"""OpenAI transcriber stub. Not implemented in this task."""

from __future__ import annotations

import os

from app.providers.base import Transcriber, TranscriptionResult


class OpenAITranscriber(Transcriber):
    def transcribe(
        self,
        audio_bytes: bytes,
        mime_type: str,
        language_hint: str | None = None,
    ) -> TranscriptionResult:
        if not (os.environ.get("OPENAI_API_KEY") or "").strip():
            raise RuntimeError("OpenAI transcriber is not configured: missing env var OPENAI_API_KEY")
        raise RuntimeError("OpenAI transcriber is not configured")
