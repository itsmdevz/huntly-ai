"""Huntly AI command line interface (Typer + Rich)."""

from __future__ import annotations

import dataclasses
import sys
import webbrowser
from enum import Enum
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from huntly import __version__, analytics as analytics_mod, pipeline
from huntly.ai import AIClient
from huntly.config import Settings, get_settings
from huntly.errors import ConfigError, HuntlyError
from huntly.models import Lead, Status
from huntly.sheets import CRM, MemoryCRM, SheetsCRM
from huntly.sources.csv_import import import_csv
from huntly.templates import ENV_TEMPLATE
from huntly.utils import redact

app = typer.Typer(
    name="huntly",
    help="Huntly AI - automatic client acquisition for video editors.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()


class SourceChoice(str, Enum):
    youtube = "youtube"
    onlinejobs = "onlinejobs"
    remote = "remote"
    jobs = "jobs"
    all = "all"


# ------------------------------------------------------------------ helpers


def _fail(message: str) -> None:
    console.print(f"[bold red]Error:[/bold red] {escape(redact(message))}")
    raise typer.Exit(code=1)


def _services(settings: Settings, dry_run: bool):
    """Return (crm, gmail, ai). In dry-run mode nothing touches Google."""
    ai = AIClient.from_settings(settings)
    if dry_run:
        return MemoryCRM(), None, ai
    from huntly.gmail import GmailClient

    return SheetsCRM(settings), GmailClient(settings), ai


def _status_style(status: str) -> str:
    return {
        Status.DRAFTED: "yellow", Status.SENT: "green", Status.APPLY_READY: "cyan", Status.REPLIED: "bold green",
        Status.WON: "bold green", Status.BOUNCED: "red", Status.UNSUBSCRIBED: "red", Status.NEW: "white",
    }.get(status, "white")


def _leads_table(leads: list[Lead], title: str) -> Table:
    table = Table(title=title, show_lines=False, header_style="bold")
    for column in ("Score", "Source", "Name", "Role / channel", "Contact", "Status"):
        table.add_column(column, overflow="fold")
    for lead in leads:
        contact = lead.email or "apply via link"
        table.add_row(
            str(lead.score), lead.source, lead.name[:32], (lead.title or lead.url)[:44], contact,
            f"[{_status_style(lead.status)}]{lead.status}[/]",
        )
    return table


def _print_report(report: pipeline.RunReport, settings: Settings, dry_run: bool) -> None:
    if report.leads:
        console.print(_leads_table(report.leads, "Leads handled this run"))
    lines = [
        f"Fetched: {report.fetched}  |  duplicates skipped: {report.duplicates}  |  "
        f"low score: {report.low_score}  |  suppressed: {report.suppressed}",
        f"Email {'drafts created' if settings.mode == 'draft' else 'sent'}: "
        f"{report.drafted if settings.mode == 'draft' else report.sent}"
        f"  |  application messages ready: {report.apply_ready}  |  queued (limit): {report.queued}",
        f"Follow-ups {'drafted' if settings.mode == 'draft' else 'sent'}: "
        f"{report.followups_drafted if settings.mode == 'draft' else report.followups_sent}"
        f"  |  gmail sync updates: {report.synced}  |  new replies: {report.replies}",
    ]
    if report.source_counts:
        lines.append("Sources: " + ", ".join(f"{k}={v}" for k, v in report.source_counts.items()))
    title = "Huntly AI - DRY RUN (nothing was saved or sent)" if dry_run else "Huntly AI - run complete"
    console.print(Panel("\n".join(lines), title=title, border_style="cyan"))
    for error in report.errors:
        console.print(f"[yellow]Warning:[/yellow] {error}")
    if not dry_run and report.apply_ready:
        console.print("[cyan]Tip:[/cyan] run [bold]huntly queue[/bold] to see the application messages ready to submit.")


# ----------------------------------------------------------------- commands


@app.command()
def init() -> None:
    """Create a starter .env and the working folders."""
    env_path = Path(".env")
    if env_path.exists():
        console.print("[yellow].env already exists - leaving it untouched.[/yellow]")
    else:
        env_path.write_text(ENV_TEMPLATE, encoding="utf-8")
        console.print("[green]Created .env[/green] - open it and fill in your name, portfolio and API keys.")
    Path("imports").mkdir(exist_ok=True)
    console.print("Created [bold]imports/[/bold] - drop LinkedIn/Indeed/JobStreet/Glassdoor CSV exports there.")
    console.print("Next: [bold]huntly doctor[/bold], then [bold]huntly auth[/bold], then [bold]huntly auto all --dry-run[/bold].")


@app.command()
def auth() -> None:
    """Sign in to Google (Gmail + Sheets) and create your CRM spreadsheet."""
    from huntly.auth import get_credentials

    settings = get_settings()
    try:
        get_credentials(settings, interactive=True)
        crm = SheetsCRM(settings)
        crm.ensure()
    except HuntlyError as exc:
        _fail(str(exc))
    console.print("[green]Google sign-in complete.[/green]")
    console.print(f"Your CRM sheet: [link={crm.url}]{crm.url}[/link]")


@app.command()
def doctor() -> None:
    """Check that everything is configured correctly."""
    settings = get_settings()
    ai = AIClient.from_settings(settings)
    checks: list[tuple[str, bool, str]] = [
        ("Sender name set", settings.sender_name not in ("", "Your Name"), "HUNTLY_SENDER_NAME"),
        ("Portfolio URL set", bool(settings.portfolio_url), "HUNTLY_PORTFOLIO_URL (strongly recommended)"),
        ("AI provider available", ai.available, "set GROQ_API_KEY / GEMINI_API_KEY / OPENROUTER_API_KEY or run Ollama (templates are used otherwise)"),
        ("YouTube API key", bool(settings.youtube_api_key), "YOUTUBE_API_KEY (needed for the youtube source)"),
        ("credentials.json", settings.credentials_file.exists(), f"download OAuth client to {settings.credentials_file}"),
        ("Google token", settings.token_file.exists(), "run `huntly auth`"),
        ("CRM sheet", bool(settings.sheet_id), "created automatically by `huntly auth`"),
    ]
    table = Table(title=f"Huntly AI doctor (v{__version__})", header_style="bold")
    for column in ("Check", "Result", "Fix"):
        table.add_column(column, overflow="fold")
    for label, ok, fix in checks:
        table.add_row(label, "[green]OK[/green]" if ok else "[yellow]missing[/yellow]", "" if ok else fix)
    console.print(table)
    console.print(f"Mode: [bold]{settings.mode}[/bold]  |  daily limit: {settings.daily_limit}  |  "
                  f"AI providers: {', '.join(ai.names) or 'none (templates)'}  |  follow-ups: Day {settings.followup_days[0]} + Day {settings.followup_days[1]}")


@app.command()
def auto(
    source: SourceChoice = typer.Argument(SourceChoice.all, help="youtube | onlinejobs | remote | jobs | all"),
    limit: int = typer.Option(25, "--limit", "-n", help="Max new leads to process per run."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview only: no Google access, nothing saved or sent."),
    send: bool = typer.Option(False, "--send", help="Send emails instead of creating Gmail drafts."),
    followups: bool = typer.Option(True, "--followups/--no-followups", help="Run Day-3/Day-7 follow-ups."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation when using --send."),
) -> None:
    """Find leads, write personalised messages, create drafts, track in Sheets, follow up."""
    settings = get_settings()
    if send:
        settings = dataclasses.replace(settings, mode="send")
    if settings.mode == "send" and not dry_run and not yes:
        if not sys.stdin.isatty():
            _fail("Send mode needs --yes when running non-interactively (e.g. cron).")
        if not typer.confirm(f"Send up to {settings.daily_limit} real emails today from your Gmail account?"):
            raise typer.Exit()
    try:
        crm, gmail, ai = _services(settings, dry_run)
        console.print(
            f"[bold]Huntly AI[/bold] | source: [cyan]{source.value}[/cyan] | mode: [cyan]{settings.mode}[/cyan]"
            f" | AI: {', '.join(ai.names) or 'templates only'}"
        )
        with console.status("Finding leads and writing messages..."):
            report = pipeline.run_auto(settings, source.value, crm, gmail, ai, limit=limit, dry_run=dry_run,
                                       do_followups=followups)
    except HuntlyError as exc:
        _fail(str(exc))
    _print_report(report, settings, dry_run)
    if dry_run and report.leads:
        sample = next((lead for lead in report.leads if lead.message), None)
        if sample:
            console.print(Panel(f"[bold]{sample.subject}[/bold]\n\n{sample.message}", title=f"Sample message for {sample.name}"))
    elif not dry_run and isinstance(crm, SheetsCRM):
        console.print(f"CRM: [link={crm.url}]{crm.url}[/link]")


@app.command()
def sync(dry_run: bool = typer.Option(False, "--dry-run")) -> None:
    """Update lead statuses from Gmail and create due Day-3/Day-7 follow-ups."""
    settings = get_settings()
    try:
        crm, gmail, ai = _services(settings, dry_run)
        report = pipeline.run_sync_and_followups(settings, crm, gmail, ai, dry_run=dry_run)
    except HuntlyError as exc:
        _fail(str(exc))
    _print_report(report, settings, dry_run)


@app.command("import-csv")
def import_csv_command(
    file: Path = typer.Argument(..., exists=True, readable=True, help="CSV exported from LinkedIn/Indeed/JobStreet/Glassdoor/etc."),
    label: Optional[str] = typer.Option(None, "--source", help="Label for the source column, e.g. linkedin."),
    dry_run: bool = typer.Option(False, "--dry-run"),
    limit: int = typer.Option(50, "--limit", "-n"),
) -> None:
    """Import a CSV of job listings and run the full pipeline on it."""
    from huntly.sources.base import Source

    settings = get_settings()

    class _OneCsv(Source):
        name = "csv"

        def fetch(self, limit: int = 50) -> list[Lead]:
            return import_csv(file, label or "")

    try:
        crm, gmail, ai = _services(settings, dry_run)
        report = pipeline.run_auto(settings, "jobs", crm, gmail, ai, limit=limit, dry_run=dry_run,
                                   do_followups=False, sources=[_OneCsv(settings)])
    except (HuntlyError, ValueError) as exc:
        _fail(str(exc))
    _print_report(report, settings, dry_run)


@app.command()
def queue(
    limit: int = typer.Option(10, "--limit", "-n"),
    open_links: bool = typer.Option(False, "--open", help="Open each job link in your browser."),
) -> None:
    """Show application messages ready to submit (jobs without a public email)."""
    settings = get_settings()
    try:
        leads = pipeline.apply_queue(SheetsCRM(settings))[:limit]
    except HuntlyError as exc:
        _fail(str(exc))
    if not leads:
        console.print("Nothing waiting. Run [bold]huntly auto jobs[/bold] to find more openings.")
        return
    for lead in leads:
        console.print(Panel(lead.message, title=f"[{lead.score}] {lead.title} - {lead.name}", subtitle=lead.url))
        if open_links and lead.url:
            webbrowser.open(lead.url)
    console.print(f"After applying, mark them: [bold]huntly mark {leads[0].id} applied[/bold]")


@app.command()
def leads(
    status: Optional[str] = typer.Option(None, "--status", "-s", help="Filter by status."),
    limit: int = typer.Option(30, "--limit", "-n"),
) -> None:
    """List leads from your Google Sheets CRM."""
    try:
        rows = SheetsCRM(get_settings()).load()
    except HuntlyError as exc:
        _fail(str(exc))
    if status:
        rows = [lead for lead in rows if lead.status == status]
    rows = sorted(rows, key=lambda lead: lead.score, reverse=True)[:limit]
    console.print(_leads_table(rows, f"Leads ({len(rows)})"))


@app.command()
def stats() -> None:
    """Pipeline summary."""
    try:
        rows = SheetsCRM(get_settings()).load()
    except HuntlyError as exc:
        _fail(str(exc))
    counts: dict[str, int] = {}
    for lead in rows:
        counts[lead.status] = counts.get(lead.status, 0) + 1
    table = Table(title=f"Pipeline ({len(rows)} leads)", header_style="bold")
    table.add_column("Status")
    table.add_column("Count", justify="right")
    for status in Status.ALL:
        if counts.get(status):
            table.add_row(status, str(counts[status]))
    console.print(table)


@app.command("analytics")
def analytics_command() -> None:
    """Funnel, reply rate and per-source performance."""
    try:
        rows = SheetsCRM(get_settings()).load()
    except HuntlyError as exc:
        _fail(str(exc))
    data = analytics_mod.summarize(rows)
    totals = data["totals"]
    console.print(f"[bold]{totals['leads']}[/bold] leads | contacted {totals['contacted']} | replied {totals['replied']} "
                  f"| reply rate [bold]{totals['reply_rate']:.0%}[/bold] | avg score {totals['avg_score']}")
    funnel_table = Table(title="Funnel", header_style="bold")
    for column in ("Stage", "Count", "Of previous"):
        funnel_table.add_column(column, justify="left" if column == "Stage" else "right")
    for step in data["funnel"]:
        funnel_table.add_row(step["stage"], str(step["count"]), f"{step['of_previous']:.0%}")
    console.print(funnel_table)
    source_table = Table(title="By source", header_style="bold")
    for column in ("Source", "Leads", "Contacted", "Replied", "Reply rate", "Avg score"):
        source_table.add_column(column, justify="left" if column == "Source" else "right")
    for row in data["by_source"]:
        source_table.add_row(row["source"], str(row["leads"]), str(row["contacted"]), str(row["replied"]),
                             f"{row['reply_rate']:.0%}", str(row["avg_score"]))
    console.print(source_table)


@app.command()
def mark(
    lead_ids: list[str] = typer.Argument(..., help="One or more lead ids (see the id column in your sheet)."),
    status: str = typer.Argument(..., help="e.g. applied, replied, meeting, won, lost, skipped"),
) -> None:
    """Manually set a lead's status (e.g. after you apply or win a client)."""
    if status not in Status.ALL:
        _fail(f"Unknown status '{status}'. Choose from: {', '.join(Status.ALL)}")
    try:
        crm = SheetsCRM(get_settings())
        rows = crm.load()
        picked = [lead for lead in rows if lead.id in set(lead_ids)]
        for lead in picked:
            lead.status = status
        crm.update(picked)
    except HuntlyError as exc:
        _fail(str(exc))
    console.print(f"Updated {len(picked)} lead(s) to [bold]{status}[/bold].")


@app.command()
def sheet() -> None:
    """Print the link to your CRM spreadsheet."""
    settings = get_settings()
    if not settings.sheet_id:
        _fail("No sheet yet. Run `huntly auth` first.")
    console.print(f"https://docs.google.com/spreadsheets/d/{settings.sheet_id}/edit")


@app.command()
def version() -> None:
    """Show the version."""
    console.print(f"Huntly AI {__version__}")


if __name__ == "__main__":  # pragma: no cover
    app()
