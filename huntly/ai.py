"""Free AI providers: Groq, Gemini, OpenRouter and Ollama (local). Plain REST, no SDKs."""

from __future__ import annotations

import time
from typing import Any

from huntly import utils
from huntly.config import Settings
from huntly.errors import HuntlyError


class AIError(HuntlyError):
    """No AI provider could produce a response."""


class Provider:
    name = "base"

    def complete(self, system: str, prompt: str, max_tokens: int, temperature: float) -> str:
        raise NotImplementedError


class OpenAICompatProvider(Provider):
    """Groq and OpenRouter both speak the OpenAI chat-completions protocol."""

    def __init__(self, name: str, url: str, api_key: str, model: str, extra_headers: dict[str, str] | None = None):
        self.name, self.url, self.api_key, self.model = name, url, api_key, model
        self.extra_headers = extra_headers or {}

    def complete(self, system: str, prompt: str, max_tokens: int, temperature: float) -> str:
        data = utils.post_json(
            self.url,
            {
                "model": self.model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                "max_tokens": max_tokens,
                "temperature": temperature,
            },
            headers={"Authorization": f"Bearer {self.api_key}", **self.extra_headers},
        )
        return (data["choices"][0]["message"]["content"] or "").strip()


class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self, api_key: str, model: str):
        self.api_key, self.model = api_key, model

    def complete(self, system: str, prompt: str, max_tokens: int, temperature: float) -> str:
        data = utils.post_json(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
            {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
            },
            headers={"x-goog-api-key": self.api_key},
        )
        parts = data["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts).strip()


class OllamaProvider(Provider):
    name = "ollama"

    def __init__(self, host: str, model: str):
        self.host, self.model = host.rstrip("/"), model

    def complete(self, system: str, prompt: str, max_tokens: int, temperature: float) -> str:
        data = utils.post_json(
            f"{self.host}/api/chat",
            {
                "model": self.model,
                "stream": False,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                "options": {"temperature": temperature, "num_predict": max_tokens},
            },
            timeout=180,
        )
        return (data["message"]["content"] or "").strip()


def _ollama_running(host: str) -> bool:
    try:
        utils.get_json(f"{host.rstrip('/')}/api/tags", timeout=2)
        return True
    except Exception:  # noqa: BLE001
        return False


class AIClient:
    """Tries each configured provider in order until one answers."""

    def __init__(self, providers: list[Provider], min_interval: float = 0.0):
        self.providers = providers
        self.min_interval = min_interval
        self._last_call = 0.0

    @property
    def available(self) -> bool:
        return bool(self.providers)

    @property
    def names(self) -> list[str]:
        return [p.name for p in self.providers]

    @classmethod
    def from_settings(cls, settings: Settings) -> "AIClient":
        choice = settings.ai_provider
        if choice in {"none", "off", "template", "templates"}:
            return cls([], settings.ai_delay)

        built: dict[str, Provider] = {}
        if settings.groq_api_key:
            built["groq"] = OpenAICompatProvider(
                "groq", "https://api.groq.com/openai/v1/chat/completions", settings.groq_api_key, settings.groq_model
            )
        if settings.gemini_api_key:
            built["gemini"] = GeminiProvider(settings.gemini_api_key, settings.gemini_model)
        if settings.openrouter_api_key:
            built["openrouter"] = OpenAICompatProvider(
                "openrouter", "https://openrouter.ai/api/v1/chat/completions", settings.openrouter_api_key,
                settings.openrouter_model, {"X-Title": "Huntly AI"},
            )
        if choice == "ollama" or (choice == "auto" and _ollama_running(settings.ollama_host)):
            built["ollama"] = OllamaProvider(settings.ollama_host, settings.ollama_model)

        order = ["groq", "gemini", "openrouter", "ollama"]
        if choice in built:
            order.remove(choice)
            order.insert(0, choice)
        return cls([built[name] for name in order if name in built], settings.ai_delay)

    def generate(self, system: str, prompt: str, max_tokens: int = 600, temperature: float = 0.7) -> str:
        if not self.providers:
            raise AIError("No AI provider configured (set GROQ_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY or run Ollama).")
        wait = self.min_interval - (time.time() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        errors: list[str] = []
        for provider in self.providers:
            try:
                text = provider.complete(system, prompt, max_tokens, temperature)
                self._last_call = time.time()
                if text:
                    return text
                errors.append(f"{provider.name}: empty response")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{provider.name}: {exc}")
        self._last_call = time.time()
        raise AIError("; ".join(errors))
