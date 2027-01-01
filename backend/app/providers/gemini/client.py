"""Gemini client with singleton SDK caching, explicit API key binding, and health ping.

Design guarantees:
- Loads GEMINI_API_KEY cleanly (stripped of quotes/whitespace) and passes `api_key=...`
  explicitly into `genai.Client(...)` so `GOOGLE_API_KEY` cannot shadow it.
- Reuses process-wide singleton `genai.Client` instances keyed by `(api_key, vertexai)`
  so zero client setup latency is paid inside request handlers.
- Automatically falls back to Vertex AI Express Mode (`vertexai=True`) if an `AQ.` key
  triggers `ACCESS_TOKEN_TYPE_UNSUPPORTED` on the AI Studio endpoint.
- Never wastes retries on deterministic auth/client errors (`401`, `403`, `400`).
- Always exposes a valid non-empty `model` name.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

from app.core.config import ENV_FILE_PATH, get_settings, mask_secret, sanitize_secret

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"

# Singleton cache keyed by (clean_api_key, vertexai_bool)
_SDK_CLIENT_CACHE: dict[tuple[str, bool], Any] = {}


class MissingGeminiKey(RuntimeError):
    def __init__(self) -> None:
        super().__init__("Missing env var GEMINI_API_KEY")


def gemini_model_name() -> str:
    env_model = sanitize_secret(os.environ.get("GEMINI_MODEL"))
    if env_model:
        return env_model
    try:
        settings_model = sanitize_secret(get_settings().gemini_model)
        if settings_model:
            return settings_model
    except Exception:
        pass
    return DEFAULT_GEMINI_MODEL


def resolve_gemini_api_key() -> tuple[str, str]:
    """Return `(clean_key, key_source)` without consulting GOOGLE_API_KEY."""
    env_key = sanitize_secret(os.environ.get("GEMINI_API_KEY"))
    if env_key:
        return env_key, "GEMINI_API_KEY (.env / os.environ)"
    try:
        settings_key = sanitize_secret(get_settings().gemini_api_key)
        if settings_key:
            return settings_key, f"Settings.gemini_api_key ({ENV_FILE_PATH.name})"
    except Exception:
        pass
    return "", "unset"


def require_gemini_api_key() -> str:
    key, _ = resolve_gemini_api_key()
    if not key:
        raise MissingGeminiKey()
    return key


def get_singleton_genai_client(api_key: str, *, vertexai: bool = False):
    cache_key = (api_key, vertexai)
    cached = _SDK_CLIENT_CACHE.get(cache_key)
    if cached is not None:
        return cached
    from google import genai

    client = genai.Client(api_key=api_key, vertexai=vertexai)
    _SDK_CLIENT_CACHE[cache_key] = client
    return client


def _is_non_retryable_auth_error(exc: Exception) -> bool:
    text = str(exc)
    return any(
        token in text
        for token in (
            "401",
            "UNAUTHENTICATED",
            "API_KEY_INVALID",
            "API key not valid",
            "ACCESS_TOKEN_TYPE_UNSUPPORTED",
            "403",
            "PERMISSION_DENIED",
            "400 INVALID_ARGUMENT",
        )
    )


def _format_auth_hint(exc: Exception, api_key: str) -> str:
    raw = str(exc)
    if "401" in raw or "UNAUTHENTICATED" in raw or "ACCESS_TOKEN_TYPE_UNSUPPORTED" in raw:
        if api_key.startswith("AQ."):
            return (
                f"{type(exc).__name__}: 401 UNAUTHENTICATED (ACCESS_TOKEN_TYPE_UNSUPPORTED). "
                "The configured AQ.* key was rejected by both AI Studio (generativelanguage.googleapis.com) "
                "and Vertex Express (aiplatform.googleapis.com). In Google Cloud Console -> Credentials, "
                "restrict the key to 'Generative Language API' (not 'Gemini API') or use a standard "
                "Google AI Studio API key (AIza...)."
            )
        return f"{type(exc).__name__}: 401 UNAUTHENTICATED — check GEMINI_API_KEY in {ENV_FILE_PATH}."
    return f"{type(exc).__name__}: {raw[:260]}"


class GeminiClient:
    def __init__(self, *, model: str | None = None) -> None:
        self.model = sanitize_secret(model) or gemini_model_name()
        self._api_key = require_gemini_api_key()
        self._vertexai = False
        self.last_usage: dict[str, int | None] = {
            "prompt_tokens": None,
            "completion_tokens": None,
        }

    def _sdk(self, *, vertexai: bool | None = None):
        use_vertex = self._vertexai if vertexai is None else vertexai
        return get_singleton_genai_client(self._api_key, vertexai=use_vertex)

    def _call_generate(self, contents: Any, config: Any):
        try:
            return self._sdk(vertexai=self._vertexai).models.generate_content(
                model=self.model,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            # If an AQ.* key fails on AI Studio with ACCESS_TOKEN_TYPE_UNSUPPORTED,
            # automatically try Vertex AI Express Mode once before raising.
            if (
                not self._vertexai
                and self._api_key.startswith("AQ.")
                and ("ACCESS_TOKEN_TYPE_UNSUPPORTED" in str(exc) or "401" in str(exc))
            ):
                try:
                    resp = self._sdk(vertexai=True).models.generate_content(
                        model=self.model,
                        contents=contents,
                        config=config,
                    )
                    self._vertexai = True
                    return resp
                except Exception:
                    raise exc
            raise

    def generate_json(self, contents: Any, max_retries: int = 2) -> dict[str, Any]:
        from google.genai import types

        config = types.GenerateContentConfig(
            temperature=0,
            response_mime_type="application/json",
        )
        last_exc: Exception | None = None
        for attempt in range(max_retries + 1):
            try:
                response = self._call_generate(contents, config)
                usage = getattr(response, "usage_metadata", None)
                if usage is not None:
                    self.last_usage = {
                        "prompt_tokens": getattr(usage, "prompt_token_count", None),
                        "completion_tokens": getattr(usage, "candidates_token_count", None),
                    }
                raw = (response.text or "").strip()
                if raw.startswith("```"):
                    raw = raw.strip("`")
                    if raw.lower().startswith("json"):
                        raw = raw[4:]
                    raw = raw.strip()
                if not raw:
                    raise RuntimeError("Gemini returned an empty response")
                try:
                    parsed = json.loads(raw)
                except json.JSONDecodeError:
                    start = raw.find("{")
                    end = raw.rfind("}")
                    if start < 0 or end <= start:
                        raise RuntimeError("Gemini returned invalid JSON")
                    parsed = json.loads(raw[start : end + 1])
                if not isinstance(parsed, dict):
                    raise RuntimeError("Gemini JSON response must be an object")
                return parsed
            except Exception as exc:
                last_exc = exc
                if _is_non_retryable_auth_error(exc):
                    raise RuntimeError(_format_auth_hint(exc, self._api_key)) from exc
                if attempt < max_retries:
                    time.sleep(0.35 * (attempt + 1))
                    continue
                raise last_exc
        raise last_exc or RuntimeError("Gemini call failed")


def ping_gemini() -> dict[str, Any]:
    """Run a lightweight real ping to Gemini for GET /v1/health/llm."""
    model = gemini_model_name()
    api_key, key_source = resolve_gemini_api_key()
    google_key = sanitize_secret(os.environ.get("GOOGLE_API_KEY"))
    base = {
        "provider": "gemini",
        "model": model,
        "key_loaded": bool(api_key),
        "key_prefix_masked": mask_secret(api_key),
        "key_length": len(api_key),
        "key_source": key_source,
        "env_file": str(ENV_FILE_PATH),
        "google_api_key_conflict": bool(google_key and google_key != api_key),
    }
    if not api_key:
        return {
            **base,
            "status": "error",
            "latency_ms": 0,
            "error_detail": "Missing env var GEMINI_API_KEY",
        }
    started = time.perf_counter()
    try:
        from google.genai import types

        client = GeminiClient(model=model)
        response = client._call_generate(
            "Reply with the single word OK.",
            types.GenerateContentConfig(temperature=0, max_output_tokens=8),
        )
        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        reply = (response.text or "").strip()
        return {
            **base,
            "status": "ok",
            "vertexai_mode": client._vertexai,
            "latency_ms": latency_ms,
            "reply": reply[:32],
            "error_detail": None,
        }
    except Exception as exc:
        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        return {
            **base,
            "status": "error",
            "latency_ms": latency_ms,
            "error_detail": _format_auth_hint(exc, api_key),
        }


def warm_gemini_singleton() -> None:
    """Initialize and log masked Gemini config at FastAPI startup."""
    model = gemini_model_name()
    api_key, key_source = resolve_gemini_api_key()
    google_key = sanitize_secret(os.environ.get("GOOGLE_API_KEY"))
    if api_key:
        get_singleton_genai_client(api_key, vertexai=False)
        logger.info(
            "Gemini client ready | source=%s | env_file=%s | key=%s (len=%d) | model=%s | google_key_conflict=%s",
            key_source,
            ENV_FILE_PATH,
            mask_secret(api_key),
            len(api_key),
            model,
            bool(google_key and google_key != api_key),
        )
    else:
        logger.warning("Gemini client unconfigured | GEMINI_API_KEY not found in %s", ENV_FILE_PATH)
