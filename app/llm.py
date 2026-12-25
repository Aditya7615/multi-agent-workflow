import json
from typing import Any

import httpx

from app.config import Settings


class LLMClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def enabled(self) -> bool:
        return self.settings.llm_provider in {"openai", "anthropic"}

    def complete_json(self, system: str, user: str) -> dict[str, Any]:
        if self.settings.llm_provider == "openai":
            return self._openai(system, user)
        if self.settings.llm_provider == "anthropic":
            return self._anthropic(system, user)
        return {}

    def _extract_json(self, text: str) -> dict[str, Any]:
        text = text.strip()
        if text.startswith("```"):
            lines = [line for line in text.splitlines() if not line.startswith("```")]
            text = "\n".join(lines).strip()
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1:
            raise ValueError("LLM response did not contain JSON")
        return json.loads(text[start : end + 1])

    def _openai(self, system: str, user: str) -> dict[str, Any]:
        if not self.settings.openai_api_key:
            raise ValueError("OPENAI_API_KEY is required")
        response = httpx.post(
            f"{self.settings.openai_base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {self.settings.openai_api_key}"},
            json={
                "model": self.settings.openai_model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            },
            timeout=self.settings.llm_timeout_seconds,
        )
        response.raise_for_status()
        text = response.json()["choices"][0]["message"]["content"]
        return self._extract_json(text)

    def _anthropic(self, system: str, user: str) -> dict[str, Any]:
        if not self.settings.anthropic_api_key:
            raise ValueError("ANTHROPIC_API_KEY is required")
        response = httpx.post(
            f"{self.settings.anthropic_base_url.rstrip('/')}/messages",
            headers={
                "x-api-key": self.settings.anthropic_api_key,
                "anthropic-version": "2023-06-01",
            },
            json={
                "model": self.settings.anthropic_model,
                "max_tokens": 700,
                "temperature": 0,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            },
            timeout=self.settings.llm_timeout_seconds,
        )
        response.raise_for_status()
        text = "".join(part.get("text", "") for part in response.json().get("content", []))
        return self._extract_json(text)
