import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import requests
from dotenv import load_dotenv
from groq import Groq

PROJECT_ROOT = Path(__file__).resolve().parents[1]
USAGE_FILE = PROJECT_ROOT / "outputs" / "langfuse_usage.jsonl"
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"


class LLMTracker:
    """Per-agent LLM client with local usage logging and optional Langfuse tracing."""

    def __init__(
        self,
        model: Optional[str] = None,
        provider: str = "groq",
        env_file: Optional[Path] = None,
        model_env: Optional[str] = None,
        default_model: Optional[str] = None,
        json_mode: bool = True,
    ) -> None:
        self.provider = provider
        self.env_file = Path(env_file) if env_file else PROJECT_ROOT / ".env"
        load_dotenv(self.env_file, override=True)
        self.model = model or os.getenv(model_env or "") or default_model
        self.json_mode = json_mode

        if self.provider == "openrouter":
            self.model = self.model or "meta-llama/llama-4-scout"
            self.api_key = os.getenv("OPENROUTER_API_KEY")
            if not self.api_key:
                raise RuntimeError(f"OPENROUTER_API_KEY must be set in {self.env_file}.")
            self.client = None
            return

        self.model = self.model or "llama-3.3-70b-versatile"
        self.api_key = os.getenv("GROQ_API_KEY")
        if not self.api_key:
            raise RuntimeError(f"GROQ_API_KEY must be set in {self.env_file}.")
        self.client = Groq(api_key=self.api_key)

    def generate(
        self,
        prompt: str,
        event_name: str,
        metadata: Optional[Dict[str, Any]] = None,
        max_new_tokens: int = 2000,
        temperature: float = 0.2,
    ) -> str:
        if self.provider == "openrouter":
            output, usage = self._generate_openrouter(prompt, max_new_tokens, temperature)
        else:
            output, usage = self._generate_groq(prompt, max_new_tokens, temperature)

        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event_name": event_name,
            "provider": self.provider,
            "model": self.model,
            "metadata": metadata or {},
            "usage": usage,
        }
        USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
        with USAGE_FILE.open("a", encoding="utf-8") as usage_file:
            usage_file.write(json.dumps(record) + "\n")
        self._trace_langfuse(event_name, prompt, output, metadata or {}, usage)
        return output

    def _generate_groq(self, prompt: str, max_tokens: int, temperature: float) -> tuple[str, Dict[str, Any]]:
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if self.json_mode:
            payload["response_format"] = {"type": "json_object"}
        completion = self.client.chat.completions.create(**payload)
        output = completion.choices[0].message.content or ""
        usage = completion.usage.model_dump() if completion.usage else {}
        return output, usage

    def _generate_openrouter(self, prompt: str, max_tokens: int, temperature: float) -> tuple[str, Dict[str, Any]]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": os.getenv("OPENROUTER_SITE_URL", "http://localhost:8000"),
            "X-OpenRouter-Title": os.getenv("OPENROUTER_APP_NAME", "Developer Agent"),
        }
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if self.json_mode:
            payload["response_format"] = {"type": "json_object"}

        try:
            response = requests.post(
                OPENROUTER_API_URL,
                headers=headers,
                json=payload,
                timeout=int(os.getenv("OPENROUTER_TIMEOUT_SECONDS", "600")),
            )
        except requests.RequestException as exc:
            raise RuntimeError(f"OpenRouter request failed: {exc}") from exc

        try:
            response_data = response.json()
        except ValueError as exc:
            raise RuntimeError(
                f"OpenRouter returned HTTP {response.status_code} with invalid JSON."
            ) from exc

        if not response.ok:
            error = response_data.get("error", {})
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise RuntimeError(
                f"OpenRouter returned HTTP {response.status_code}: "
                f"{message or 'Unknown API error'}"
            )

        choices = response_data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise RuntimeError("OpenRouter returned no completion choices.")
        output = choices[0].get("message", {}).get("content")
        if not isinstance(output, str) or not output.strip():
            raise RuntimeError("OpenRouter returned an empty completion.")

        raw_usage = response_data.get("usage") or {}
        usage = {
            "prompt_tokens": int(raw_usage.get("prompt_tokens") or 0),
            "completion_tokens": int(raw_usage.get("completion_tokens") or 0),
            "total_tokens": int(raw_usage.get("total_tokens") or 0),
        }
        return output, usage

    def _trace_langfuse(
        self,
        event_name: str,
        prompt: str,
        output: str,
        metadata: Dict[str, Any],
        usage: Dict[str, Any],
    ) -> None:
        try:
            from observability.langfuse_client import get_langfuse_client

            usage_details = {
                key: value
                for key, value in usage.items()
                if key in {"prompt_tokens", "completion_tokens", "total_tokens"}
                and isinstance(value, int)
            }
            observation = get_langfuse_client().start_observation(
                name=event_name,
                as_type="generation",
                model=self.model,
                input=prompt,
                metadata={**metadata, "provider": self.provider, "env_file": str(self.env_file)},
            )
            observation.update(output=output, usage_details=usage_details)
            observation.end()
        except Exception as exc:
            print(f"[WARN] Langfuse trace skipped: {exc}", flush=True)

