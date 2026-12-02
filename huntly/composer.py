"""Message composer: AI-personalised outreach with strict guardrails and template fallbacks.

Design rules (they keep outreach honest and keep your Gmail account safe):
  * The AI only writes the *body*. Name, links, opt-out line and address are appended by
    code, so the model can never invent URLs, credentials or a different sender.
  * The model is only given facts the user configured plus public facts about the lead.
  * Every AI answer is validated; anything suspicious falls back to a hand-written template.
"""

from __future__ import annotations

import json
import re

from huntly.ai import AIClient, AIError
from huntly.config import Settings
from huntly.models import Lead
from huntly.utils import first_name, truncate

OPT_OUT = 'P.S. Not a fit? Just reply "no thanks" and I won\'t email again.'

SYSTEM_PROMPT = (
    "You write short, honest, personalised outreach for a freelance video editor. "
    "Write like a thoughtful human: plain, warm, specific, no hype, no emojis, no exclamation marks, "
    "no buzzwords. Never invent facts, clients, results, numbers or links - use ONLY the sender "
    "profile and recipient details provided. Never include placeholders such as [Name]. "
    "Do not include a signature or sign-off (it is added automatically). "
    'Reply with ONLY a JSON object: {"subject": "...", "body": "..."}.'
)

REQUIREMENTS = [
    ("Premiere Pro", r"premiere", r"premiere"),
    ("After Effects", r"after\s*effects", r"after\s*effects"),
    ("DaVinci Resolve", r"davinci", r"davinci"),
    ("Final Cut Pro", r"final\s*cut", r"final\s*cut"),
    ("CapCut", r"capcut", r"capcut"),
    ("short-form content", r"short[\s\-]?form|reels|tiktok|shorts", r"short|reels|tiktok"),
    ("long-form YouTube videos", r"long[\s\-]?form|youtube", r"long[\s\-]?form|youtube"),
    ("captions and subtitles", r"caption|subtitle", r"caption|subtitle"),
    ("motion graphics", r"motion\s*graphic", r"motion"),
    ("color grading", r"colou?r\s*(grad|correct)", r"colou?r"),
    ("podcast editing", r"podcast", r"podcast"),
]


# ------------------------------------------------------------------ helpers


def _join(items: list[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _profile_text(settings: Settings) -> str:
    return " ".join([*settings.specialties, *settings.tools, settings.experience])


def matched_requirements(job_text: str, settings: Settings, limit: int = 3) -> list[str]:
    """Skills a job asks for that the sender *also* listed in their own profile (never overclaims)."""
    profile = _profile_text(settings).lower()
    job = (job_text or "").lower()
    found = [label for label, job_re, me_re in REQUIREMENTS if re.search(job_re, job) and re.search(me_re, profile)]
    return found[:limit]


def _greeting(lead: Lead) -> str:
    name = first_name(lead.contact_name)
    return f"Hi {name}," if name else "Hi there,"


def _experience_sentence(settings: Settings) -> str:
    return f" Background: {settings.experience.rstrip('. ')}." if settings.experience else ""


def _variant(lead: Lead, count: int) -> int:
    try:
        return int(lead.id[:6], 16) % count
    except ValueError:
        return 0


def _hook(lead: Lead) -> str:
    titles = lead.context.get("recent_titles") or []
    return f' and noticed your recent video "{truncate(titles[0], 70)}"' if titles else ""


def signature(settings: Settings) -> str:
    lines = ["Best,", settings.sender_name]
    if settings.portfolio_url:
        lines.append(f"Portfolio: {settings.portfolio_url}")
    if settings.reel_url:
        lines.append(f"{settings.reel_label}: {settings.reel_url}")
    return "\n".join(lines)


def finish_email(body: str, settings: Settings, opt_out: bool = True) -> str:
    parts = [body.strip(), signature(settings)]
    if settings.sender_address:
        parts.append(settings.sender_address)
    if opt_out:
        parts.append(OPT_OUT)
    return "\n\n".join(parts)


# --------------------------------------------------------------- validation

_SIGNOFF = re.compile(r"\n\s*(best|regards|best regards|kind regards|thanks|thank you|cheers|sincerely)[,!.]?\s*(\n.*)?$",
                      re.IGNORECASE | re.DOTALL)
_BAD_BODY = re.compile(r"(\[[^\]]{1,40}\]|\{\{|\}\}|<[^>]+>|https?://|as an ai\b|lorem ipsum)", re.IGNORECASE)


def _strip_signoff(body: str) -> str:
    return _SIGNOFF.sub("", body.strip()).strip()


def valid_ai_output(subject: str, body: str) -> bool:
    words = len(body.split())
    if not subject or len(subject) > 90 or not (35 <= words <= 220):
        return False
    return not _BAD_BODY.search(body) and not _BAD_BODY.search(subject)


def parse_ai_json(raw: str) -> tuple[str, str] | None:
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    subject, body = str(data.get("subject", "")).strip(), _strip_signoff(str(data.get("body", "")))
    return (subject, body) if subject and body else None


def _ask_ai(ai: AIClient | None, prompt: str) -> tuple[str, str] | None:
    if ai is None or not ai.available:
        return None
    for _ in range(2):  # one retry if the first answer fails validation
        try:
            parsed = parse_ai_json(ai.generate(SYSTEM_PROMPT, prompt, max_tokens=500, temperature=0.7))
        except AIError:
            return None
        if parsed and valid_ai_output(*parsed):
            return parsed
    return None


# ------------------------------------------------------------------ prompts


def _profile_block(settings: Settings) -> str:
    lines = [
        f"- Name: {settings.sender_name}",
        f"- Specialties: {_join(settings.specialties)}",
        f"- Tools: {_join(settings.tools)}",
        f"- What I offer first: {settings.offer}",
    ]
    if settings.experience:
        lines.append(f"- Experience (only claim this, nothing more): {settings.experience}")
    return "SENDER PROFILE:\n" + "\n".join(lines)


def _channel_prompt(lead: Lead, settings: Settings) -> str:
    ctx = lead.context
    titles = ctx.get("recent_titles") or []
    recent = ctx.get("recent_30d")
    details = [f"- Channel: {lead.name}", f"- About: {truncate(lead.summary, 280)}"]
    if titles:
        details.append("- Recent uploads: " + " | ".join(f'"{t}"' for t in titles))
    if recent is not None:
        details.append(f"- Videos published in the last 30 days: {recent}")
    return (
        f"{_profile_block(settings)}\n\nRECIPIENT (YouTube creator):\n" + "\n".join(details) + "\n\n"
        "TASK: Write a cold email offering video editing services to this creator.\n"
        "- 70 to 120 words, plain text, 2-3 short paragraphs.\n"
        f'- Start with "{_greeting(lead)}"\n'
        "- Mention ONE specific, true detail about their channel (a recent video title or their topic).\n"
        "- Say what you can take off their plate, then offer the free first step from the profile.\n"
        "- End with one easy yes/no question. No links, no signature, no emojis."
    )


def _job_prompt(lead: Lead, settings: Settings, has_email: bool) -> str:
    wanted = matched_requirements(lead.text, settings)
    details = [f"- Role: {lead.title}", f"- Company: {lead.name}", f"- Posting: {truncate(lead.description or lead.summary, 1200)}"]
    if wanted:
        details.append("- Skills in the posting that the sender really has: " + _join(wanted))
    audience = "an email to the hiring contact" if has_email else "a message to paste into the job platform's apply box"
    return (
        f"{_profile_block(settings)}\n\nJOB POSTING:\n" + "\n".join(details) + "\n\n"
        f"TASK: Write {audience} applying for this video editing role.\n"
        "- 80 to 130 words, plain text, 2-3 short paragraphs.\n"
        f'- Start with "{_greeting(lead)}"\n'
        "- Reference 1-2 real requirements from the posting; claim only skills from the sender profile.\n"
        "- Offer a short test edit on a clip of their choice. End by asking if the role is still open.\n"
        "- No links, no signature, no emojis."
    )


def _followup_prompt(lead: Lead, stage: int, settings: Settings) -> str:
    goal = (
        "a friendly 2-3 sentence nudge that adds one small piece of value (an idea for their content or a concrete "
        "way you would help) and restates the free first step"
        if stage == 1
        else "a graceful final note (2-3 sentences): you will not keep emailing, the offer stays open, wish them well"
    )
    who = lead.name if lead.kind == "channel" else f"{lead.title} at {lead.name}"
    return (
        f"{_profile_block(settings)}\n\nTHE EARLIER EMAIL WENT TO: {who}\nEARLIER EMAIL:\n{truncate(lead.message, 700)}\n\n"
        f"TASK: Write the body of follow-up #{stage}: {goal}.\n"
        f'- Start with "{_greeting(lead)}"\n- Under 70 words. No links, no signature, no emojis, no guilt-tripping.'
    )


# ---------------------------------------------------------------- templates


def _channel_template(lead: Lead, settings: Settings) -> str:
    base = {
        "g": _greeting(lead), "name": lead.name, "hook": _hook(lead),
        "spec": _join(settings.specialties), "tools": _join(settings.tools),
        "exp": _experience_sentence(settings), "offer": settings.offer,
    }
    if _variant(lead, 2) == 0:
        return (
            "{g}\n\nI came across {name}{hook} and wanted to reach out. I'm a video editor who works on {spec}, "
            "using {tools}.{exp}\n\nIf editing is taking time away from creating, I'd be glad to take some of it "
            "off your plate. I can send {offer} so you can judge the quality before deciding anything.\n\n"
            "Would that be useful?"
        ).format(**base)
    return (
        "{g}\n\nQuick note from a video editor: I came across {name}{hook}, and I think I could help with the "
        "editing side ({spec}).{exp}\n\nHappy to start small: I can send {offer}, no strings attached. "
        "Want me to send one over?"
    ).format(**base)


def _job_template(lead: Lead, settings: Settings, has_email: bool) -> str:
    wanted = matched_requirements(lead.text, settings)
    company = f" at {lead.name}" if lead.name and "unknown" not in lead.name.lower() and "employer" not in lead.name.lower() else ""
    intro = (
        f"I'm writing about your {lead.title} opening{company}." if has_email
        else f"I'm interested in your {lead.title} role{company}."
    )
    fit = f" I noticed the role involves {_join(wanted)}, which I work with regularly." if wanted else ""
    portfolio = f"You can see my work here: {settings.portfolio_url}\n\n" if (settings.portfolio_url and not has_email) else ""
    return (
        f"{_greeting(lead)}\n\n{intro} I'm a video editor focused on {_join(settings.specialties)}, "
        f"working in {_join(settings.tools)}.{_experience_sentence(settings)}{fit}\n\n{portfolio}"
        "I'm happy to do a short test edit on a clip of your choice so you can judge my style and quality, "
        "and I can start quickly. Is the role still open?"
    )


def _followup_template(lead: Lead, stage: int, settings: Settings) -> str:
    greeting = _greeting(lead)
    if stage == 1:
        thing = "editing support" if lead.kind == "channel" else "the video editing role"
        return (
            f"{greeting}\n\nJust floating this back to the top of your inbox in case it got buried. "
            f"I'd still be glad to help with {thing} and can send {settings.offer if lead.kind == 'channel' else 'a short test edit on a clip of your choice'} "
            "whenever suits you."
        )
    return (
        f"{greeting}\n\nLast note from me, I don't want to clutter your inbox. If now isn't the right time, no worries "
        "at all. If you ever need an editor, just reply here and I'll jump in. Wishing you a great run with "
        f"{lead.name if lead.kind == 'channel' else 'the hiring'}."
    )


# --------------------------------------------------------------- public API


def _subject_for(lead: Lead) -> str:
    if lead.kind == "channel":
        return f"Editing help for {truncate(lead.name, 50)}"
    return f"Application: {truncate(lead.title, 70)}"


def compose_email(lead: Lead, settings: Settings, ai: AIClient | None) -> tuple[str, str]:
    """Cold email (channels) or application email (jobs with a contact email)."""
    prompt = _channel_prompt(lead, settings) if lead.kind == "channel" else _job_prompt(lead, settings, True)
    ai_result = _ask_ai(ai, prompt)
    if ai_result:
        subject, body = ai_result
    else:
        subject = _subject_for(lead)
        body = _channel_template(lead, settings) if lead.kind == "channel" else _job_template(lead, settings, True)
    return subject, finish_email(body, settings)


def compose_application(lead: Lead, settings: Settings, ai: AIClient | None) -> tuple[str, str]:
    """Ready-to-paste application message for jobs that have no public contact email."""
    ai_result = _ask_ai(ai, _job_prompt(lead, settings, False))
    if ai_result:
        subject, body = ai_result
    else:
        subject, body = _subject_for(lead), _job_template(lead, settings, False)
    parts = [body.strip()]
    if settings.portfolio_url and settings.portfolio_url not in body:
        parts.append(f"Portfolio: {settings.portfolio_url}")
    if settings.reel_url:
        parts.append(f"{settings.reel_label}: {settings.reel_url}")
    parts.append(f"Thank you for your time,\n{settings.sender_name}")
    return subject, "\n\n".join(parts)


def compose_followup(lead: Lead, stage: int, settings: Settings, ai: AIClient | None) -> str:
    """Body of follow-up 1 (Day 3) or 2 (Day 7); the subject is 'Re: <original>'."""
    ai_result = _ask_ai(ai, _followup_prompt(lead, stage, settings))
    body = ai_result[1] if ai_result and len(ai_result[1].split()) <= 90 else _followup_template(lead, stage, settings)
    return finish_email(body, settings)
