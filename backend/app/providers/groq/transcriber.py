"""Groq Whisper speech-to-text.

Audio is sent to Groq. Saved transcript text must be redacted by the voice service.
The API key is read from GROQ_API_KEY or groq_api_key and is never returned to clients.
"""

from __future__ import annotations

import os

import httpx

from app.core.config import get_settings, sanitize_secret
from app.features.translation.language import normalize_language_code
from app.providers.base import Transcriber, TranscriptSegment, TranscriptionResult

GROQ_TRANSCRIPTIONS_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
DEFAULT_GROQ_WHISPER_MODEL = "whisper-large-v3"
ALLOWED_GROQ_MODELS = {"whisper-large-v3", "whisper-large-v3-turbo"}
MAX_AUDIO_BYTES = 25 * 1024 * 1024
REQUEST_TIMEOUT_SECONDS = 120

MIME_EXT = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/mpeg": "mp3",
    "audio/mp4": "m4a",
    "audio/ogg": "ogg",
    "audio/webm": "webm",
}


class MissingGroqKey(RuntimeError):
    """Raised when no Groq API key is configured for Whisper transcription."""


def groq_api_key() -> str:
    for env_name in ("GROQ_API_KEY", "groq_api_key"):
        env_key = sanitize_secret(os.environ.get(env_name))
        if env_key:
            return env_key
    return sanitize_secret(getattr(get_settings(), "groq_api_key", None))


def groq_whisper_model() -> str:
    for env_name in ("GROQ_MODEL", "GROQ_WHISPER_MODEL", "WHISPER_MODEL"):
        env_model = sanitize_secret(os.environ.get(env_name))
        if env_model in ALLOWED_GROQ_MODELS:
            return env_model
    settings_model = sanitize_secret(getattr(get_settings(), "whisper_model", None))
    if settings_model in ALLOWED_GROQ_MODELS:
        return settings_model
    return DEFAULT_GROQ_WHISPER_MODEL


def _normalize_language(raw: str | None) -> str | None:
    return normalize_language_code(raw)


def _error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                return str(error.get("message") or payload)[:240]
            return str(payload.get("message") or payload)[:240]
    except Exception:
        pass
    return (response.text or "")[:240]


class GroqTranscriber(Transcriber):
    def transcribe(
        self,
        audio_bytes: bytes,
        mime_type: str,
        language_hint: str | None = None,
    ) -> TranscriptionResult:
        api_key = groq_api_key()
        if not api_key:
            raise MissingGroqKey(
                "Groq transcriber is not configured: missing env var GROQ_API_KEY"
            )
        if not audio_bytes:
            raise RuntimeError("Audio file is empty")
        if len(audio_bytes) > MAX_AUDIO_BYTES:
            raise RuntimeError("Audio file exceeds the 25 MB Groq Whisper upload limit")

        model = groq_whisper_model()
        ext = MIME_EXT.get((mime_type or "").split(";")[0].strip().lower(), "wav")
        data = {
            "model": model,
            "response_format": "verbose_json",
            "temperature": "0",
            "timestamp_granularities[]": "segment",
        }
        hint = (language_hint or "").strip().lower()
        if hint and hint not in {"unknown", "auto"}:
            data["language"] = hint.split("-")[0]

        try:
            response = httpx.post(
                GROQ_TRANSCRIPTIONS_URL,
                headers={"Authorization": f"Bearer {api_key}"},
                data=data,
                files={"file": (f"recording.{ext}", audio_bytes, mime_type or "application/octet-stream")},
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Groq Whisper request failed: {exc.__class__.__name__}") from exc

        if response.status_code >= 400:
            raise RuntimeError(
                f"Groq Whisper returned HTTP {response.status_code}: {_error_detail(response)}"
            )

        payload = response.json()
        text = str(payload.get("text") or "").strip()
        if not text:
            raise RuntimeError("Groq Whisper returned empty text")

        segments: list[TranscriptSegment] = []
        for item in payload.get("segments") or []:
            if not isinstance(item, dict):
                continue
            seg_text = str(item.get("text") or "").strip()
            if not seg_text:
                continue
            start = item.get("start")
            end = item.get("end")
            segments.append(
                TranscriptSegment(
                    text=seg_text,
                    start_ms=int(float(start) * 1000) if start is not None else None,
                    end_ms=int(float(end) * 1000) if end is not None else None,
                )
            )
        if not segments:
            segments = [TranscriptSegment(text=text)]

        return TranscriptionResult(
            text=text,
            language=_normalize_language(payload.get("language") or language_hint),
            segments=segments,
            provider="groq",
            model=model,
            status="complete",
        )


def groq_key_diagnostics() -> dict:
    key = groq_api_key()
    source = "unset"
    if sanitize_secret(os.environ.get("GROQ_API_KEY")):
        source = "GROQ_API_KEY (.env / os.environ)"
    elif sanitize_secret(os.environ.get("groq_api_key")):
        source = "groq_api_key (.env / os.environ)"
    elif key:
        source = "Settings.groq_api_key (.env)"
    return {
        "provider": "groq",
        "model": groq_whisper_model(),
        "key_loaded": bool(key),
        "key_length": len(key),
        "key_source": source,
    }
