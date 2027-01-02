"""OpenAI Whisper speech-to-text. Audio is sent to the API; saved text must be redacted."""

from __future__ import annotations

import os

import httpx

from app.core.config import get_settings, sanitize_secret
from app.features.translation.language import normalize_language_code
from app.providers.base import Transcriber, TranscriptSegment, TranscriptionResult

WHISPER_URL = "https://api.openai.com/v1/audio/transcriptions"
DEFAULT_WHISPER_MODEL = "whisper-1"
MAX_AUDIO_BYTES = 25 * 1024 * 1024

MIME_EXT = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/mpeg": "mp3",
    "audio/mp4": "m4a",
    "audio/ogg": "ogg",
    "audio/webm": "webm",
}


class MissingOpenAIKey(RuntimeError):
    """Raised when OPENAI_API_KEY is missing for Whisper transcription."""


def openai_api_key() -> str:
    env_key = sanitize_secret(os.environ.get("OPENAI_API_KEY"))
    if env_key:
        return env_key
    return sanitize_secret(get_settings().openai_api_key)


def whisper_model_name() -> str:
    env_model = sanitize_secret(os.environ.get("WHISPER_MODEL"))
    if env_model:
        return env_model
    settings_model = sanitize_secret(getattr(get_settings(), "whisper_model", None))
    return settings_model or DEFAULT_WHISPER_MODEL


def _normalize_language(raw: str | None) -> str | None:
    return normalize_language_code(raw)


class OpenAITranscriber(Transcriber):
    def transcribe(
        self,
        audio_bytes: bytes,
        mime_type: str,
        language_hint: str | None = None,
    ) -> TranscriptionResult:
        api_key = openai_api_key()
        if not api_key:
            raise MissingOpenAIKey("OpenAI transcriber is not configured: missing env var OPENAI_API_KEY")
        if not audio_bytes:
            raise RuntimeError("Audio file is empty")
        if len(audio_bytes) > MAX_AUDIO_BYTES:
            raise RuntimeError("Audio file exceeds the 25 MB Whisper upload limit")

        model = whisper_model_name()
        ext = MIME_EXT.get((mime_type or "").split(";")[0].strip().lower(), "wav")
        filename = f"recording.{ext}"
        data = {
            "model": model,
            "response_format": "verbose_json",
            "timestamp_granularities[]": "segment",
        }
        hint = (language_hint or "").strip().lower()
        if hint and hint not in {"unknown", "auto"}:
            data["language"] = hint.split("-")[0]

        try:
            response = httpx.post(
                WHISPER_URL,
                headers={"Authorization": f"Bearer {api_key}"},
                data=data,
                files={"file": (filename, audio_bytes, mime_type or "application/octet-stream")},
                timeout=120,
            )
        except httpx.HTTPError as exc:
            raise RuntimeError(f"OpenAI Whisper request failed: {exc.__class__.__name__}") from exc

        if response.status_code >= 400:
            detail = ""
            try:
                payload = response.json()
                detail = str((payload.get("error") or {}).get("message") or payload)[:240]
            except Exception:
                detail = (response.text or "")[:240]
            raise RuntimeError(f"OpenAI Whisper returned HTTP {response.status_code}: {detail}")

        payload = response.json()
        text = str(payload.get("text") or "").strip()
        if not text:
            raise RuntimeError("OpenAI Whisper returned empty text")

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
            provider="openai",
            model=model,
            status="complete",
        )


def whisper_key_diagnostics() -> dict:
    key = openai_api_key()
    return {
        "provider": "openai",
        "model": whisper_model_name(),
        "key_loaded": bool(key),
        "key_length": len(key),
        "key_source": "OPENAI_API_KEY (.env / os.environ)" if key else "unset",
    }
