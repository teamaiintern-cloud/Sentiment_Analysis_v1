"""Gemini transcriber. Audio is sent to Gemini; saved text must be redacted by the service."""

from __future__ import annotations

from app.providers.base import Transcriber, TranscriptSegment, TranscriptionResult
from app.providers.gemini.client import GeminiClient, gemini_model_name


class GeminiTranscriber(Transcriber):
    def __init__(self, client: GeminiClient | None = None) -> None:
        self.client = client or GeminiClient()

    def transcribe(
        self,
        audio_bytes: bytes,
        mime_type: str,
        language_hint: str | None = None,
    ) -> TranscriptionResult:
        from google.genai import types

        hint = language_hint or "unknown"
        prompt = (
            "Transcribe this audio. Return a clean transcript only, with no summary and no commentary.\n"
            "Return JSON only with this shape: "
            "{\"text\": \"...\", \"language\": \"en\", \"segments\": "
            "[{\"start_ms\": 0, \"end_ms\": 1000, \"text\": \"...\"}]}.\n"
            "If segment timestamps are unavailable, return one segment covering the full transcript.\n"
            f"Language hint: {hint}."
        )
        payload = self.client.generate_json(
            [
                prompt,
                types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
            ]
        )
        text = str(payload.get("text") or "").strip()
        if not text:
            raise RuntimeError("Gemini transcription returned empty text")
        language = payload.get("language")
        language = str(language).strip().lower() if language else None
        segments: list[TranscriptSegment] = []
        raw_segments = payload.get("segments") or []
        if isinstance(raw_segments, list):
            for item in raw_segments:
                if not isinstance(item, dict):
                    continue
                seg_text = str(item.get("text") or "").strip()
                if not seg_text:
                    continue
                start_ms = item.get("start_ms")
                end_ms = item.get("end_ms")
                segments.append(
                    TranscriptSegment(
                        text=seg_text,
                        start_ms=int(start_ms) if start_ms is not None else None,
                        end_ms=int(end_ms) if end_ms is not None else None,
                    )
                )
        if not segments:
            segments = [TranscriptSegment(text=text)]
        model = self.client.model or gemini_model_name()
        return TranscriptionResult(
            text=text,
            language=language,
            segments=segments,
            provider="gemini",
            model=model,
            status="complete",
        )
