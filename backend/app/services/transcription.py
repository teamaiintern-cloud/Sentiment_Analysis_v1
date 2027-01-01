"""Voice upload pipeline: transcribe, redact, translate, then persist safe text only."""

from __future__ import annotations

import io
import logging
import wave
from uuid import UUID, uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import FeedbackSource, VoiceRecording, VoiceTranscript
from app.providers.base import Transcriber, TranscriptionResult
from app.providers.registry import get_transcriber
from app.services.fts import upsert_transcript_fts
from app.services.pii_redaction import load_tenant_rules, redact_text
from app.services.translation import translate_redacted_text

logger = logging.getLogger(__name__)

ALLOWED_MIME = {
    "audio/wav",
    "audio/x-wav",
    "audio/mpeg",
    "audio/mp4",
    "audio/ogg",
    "audio/webm",
}
EXT_MIME = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".mpeg": "audio/mpeg",
    ".mp4": "audio/mp4",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".webm": "audio/webm",
}


def normalize_mime(filename: str | None, content_type: str | None) -> str:
    mime = (content_type or "").split(";")[0].strip().lower()
    if mime in ALLOWED_MIME:
        return "audio/wav" if mime == "audio/x-wav" else mime
    name = (filename or "").lower()
    for ext, mapped in EXT_MIME.items():
        if name.endswith(ext):
            return mapped
    raise ValueError("Unsupported audio type")


def estimate_duration_ms(audio_bytes: bytes, mime_type: str) -> int:
    if mime_type in {"audio/wav", "audio/x-wav"}:
        try:
            with wave.open(io.BytesIO(audio_bytes), "rb") as handle:
                frames = handle.getnframes()
                rate = handle.getframerate() or 1
                return max(1, int(frames / rate * 1000))
        except Exception:
            pass
    return max(1, min(len(audio_bytes), 60_000))


def upload_voice_object(object_key: str, audio_bytes: bytes, mime_type: str) -> None:
    settings = get_settings()
    secret = settings.supabase_secret_key
    if not secret:
        raise RuntimeError("Missing env var SUPABASE_SECRET_KEY")
    url = settings.supabase_url.rstrip("/") + f"/storage/v1/object/voice-recordings/{object_key}"
    headers = {
        "Authorization": f"Bearer {secret}",
        "apikey": secret,
        "Content-Type": mime_type,
        "x-upsert": "true",
    }
    response = httpx.post(url, content=audio_bytes, headers=headers, timeout=60)
    if response.status_code >= 300:
        raise RuntimeError("Voice recording storage upload failed")


def _failed_result(provider: str, model: str) -> TranscriptionResult:
    return TranscriptionResult(
        text="",
        language=None,
        segments=[],
        provider=provider,
        model=model,
        status="FAILED",
    )


def process_voice_upload(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    audio_bytes: bytes,
    filename: str | None,
    content_type: str | None,
    consent_granted: bool,
    permission_granted: bool,
    language_hint: str | None = None,
    transcriber: Transcriber | None = None,
    store_audio: bool = True,
    actor_id: UUID | None = None,
) -> dict:
    if not consent_granted or not permission_granted:
        raise PermissionError("Consent and permission are required")
    if not audio_bytes:
        raise ValueError("Audio file is empty")
    mime_type = normalize_mime(filename, content_type)
    duration_ms = estimate_duration_ms(audio_bytes, mime_type)
    recording_id = uuid4()
    object_key = f"{workspace_id}/{recording_id}"
    recording = VoiceRecording(
        id=recording_id,
        workspace_id=workspace_id,
        project_id=project_id,
        consent_granted=consent_granted,
        permission_granted=permission_granted,
        consent_evidence_ref="ui-consent",
        object_key=object_key,
        mime_type=mime_type,
        byte_size=len(audio_bytes),
        duration_ms=duration_ms,
        ingestion_mode="live_stt",
        status="pending",
    )
    db.add(recording)
    db.flush()

    if store_audio:
        upload_voice_object(object_key, audio_bytes, mime_type)

    engine_name = "gemini"
    model_name = "unknown"
    try:
        active = transcriber or get_transcriber()
        result = active.transcribe(audio_bytes, mime_type, language_hint)
        engine_name = result.provider
        model_name = result.model
        if result.status == "FAILED" or not (result.text or "").strip():
            raise RuntimeError("transcription failed")
    except Exception:
        logger.info("voice transcription failed recording_id=%s", recording_id)
        recording.status = "failed"
        db.add(
            VoiceTranscript(
                workspace_id=workspace_id,
                project_id=project_id,
                recording_id=recording_id,
                seg_idx=0,
                spaces_key=object_key,
                engine=engine_name if engine_name in {"gemini", "openai", "gpt", "vosk", "imported"} else "gemini",
                redacted_text=None,
                status="FAILED",
                provider=engine_name,
                model=model_name,
            )
        )
        db.flush()
        return serialize_recording(db, recording)

    rules = load_tenant_rules(db, workspace_id, project_id)
    segments = result.segments or []
    if not segments:
        from app.providers.base import TranscriptSegment

        segments = [TranscriptSegment(text=result.text)]

    any_failed = False
    serialized_segments = []
    for index, segment in enumerate(segments):
        redaction = redact_text(segment.text, tenant_rules=rules, vault_originals=False)
        if not redaction.verified or redaction.uncertain or not redaction.redacted_text.strip():
            any_failed = True
            db.add(
                VoiceTranscript(
                    workspace_id=workspace_id,
                    project_id=project_id,
                    recording_id=recording_id,
                    seg_idx=index,
                    spaces_key=object_key,
                    engine=result.provider if result.provider in {"gemini", "openai", "gpt"} else "gemini",
                    start_ms=segment.start_ms,
                    end_ms=segment.end_ms,
                    redacted_text=None,
                    status="FAILED",
                    provider=result.provider,
                    model=result.model,
                )
            )
            serialized_segments.append(
                {
                    "seg_idx": index,
                    "status": "FAILED",
                    "redacted_text": None,
                    "english_text": None,
                }
            )
            continue
        translation = translate_redacted_text(
            db,
            workspace_id=workspace_id,
            project_id=project_id,
            redacted_text=redaction.redacted_text,
            tenant_rules=rules,
            source_lang=result.language,
        )
        row = VoiceTranscript(
            workspace_id=workspace_id,
            project_id=project_id,
            recording_id=recording_id,
            seg_idx=index,
            spaces_key=object_key,
            engine=result.provider if result.provider in {"gemini", "openai", "gpt"} else "gemini",
            start_ms=segment.start_ms,
            end_ms=segment.end_ms,
            redacted_text=redaction.redacted_text,
            status="complete",
            provider=result.provider,
            model=result.model,
            english_text=translation.english_text,
            source_lang=translation.source_lang,
        )
        db.add(row)
        db.flush()
        upsert_transcript_fts(
            db,
            workspace_id=workspace_id,
            project_id=project_id,
            source_id=recording.source_id,
            recording_id=recording_id,
            seg_idx=index,
            redacted_text=redaction.redacted_text,
            lang=translation.source_lang,
        )
        serialized_segments.append(
            {
                "seg_idx": index,
                "status": "complete",
                "redacted_text": redaction.redacted_text,
                "english_text": translation.english_text,
                "source_lang": translation.source_lang,
                "provider": result.provider,
                "model": result.model,
            }
        )

    recording.status = "failed" if any_failed and not any(item["status"] == "complete" for item in serialized_segments) else "accepted"
    db.flush()
    payload = serialize_recording(db, recording)
    payload["segments"] = serialized_segments
    redacted = payload.get("redacted_transcript")
    if recording.status == "accepted" and redacted:
        from app.services.analysis import analyze_items
        from app.services.ingestion import get_or_create_source, ingest_canonical_records

        source = db.scalar(
            select(FeedbackSource).where(
                FeedbackSource.workspace_id == workspace_id,
                FeedbackSource.project_id == project_id,
                FeedbackSource.display_name == "voice-transcripts",
                FeedbackSource.status == "active",
            )
        )
        if source is None:
            source = get_or_create_source(
                db,
                workspace_id=workspace_id,
                project_id=project_id,
                source_type="internal",
                source_id=None,
                display_name="voice-transcripts",
                dataset_type="owned",
            )
        ingested = ingest_canonical_records(
            db,
            workspace_id=workspace_id,
            project_id=project_id,
            actor_id=actor_id,
            source=source,
            rows=[{"external_id": f"voice-{recording_id}", "text": redacted, "channel": "voice"}],
            dataset_type="owned",
        )
        item_ids = [UUID(str(row["id"])) for row in ingested.get("items") or []]
        if item_ids:
            analyze_items(db, workspace_id, project_id, item_ids)
            payload["feedback_id"] = str(item_ids[0])
    return payload


def serialize_recording(db: Session, recording: VoiceRecording) -> dict:
    rows = list(
        db.scalars(
            select(VoiceTranscript)
            .where(
                VoiceTranscript.workspace_id == recording.workspace_id,
                VoiceTranscript.recording_id == recording.id,
            )
            .order_by(VoiceTranscript.seg_idx)
        )
    )
    complete = [row for row in rows if row.status != "FAILED"]
    failed = [row for row in rows if row.status == "FAILED"]
    status = "FAILED" if failed and not complete else ("complete" if complete else recording.status)
    redacted = " ".join(row.redacted_text for row in complete if row.redacted_text)
    english = " ".join(row.english_text for row in complete if row.english_text)
    first = rows[0] if rows else None
    return {
        "id": str(recording.id),
        "status": recording.status,
        "transcript_status": status,
        "mime_type": recording.mime_type,
        "byte_size": recording.byte_size,
        "duration_ms": recording.duration_ms,
        "redacted_transcript": redacted or None,
        "english_text": english or None,
        "provider": first.provider if first else None,
        "model": first.model if first else None,
        "source_lang": first.source_lang if first else None,
        "segments": [
            {
                "seg_idx": row.seg_idx,
                "status": row.status,
                "redacted_text": row.redacted_text,
                "english_text": row.english_text,
                "provider": row.provider,
                "model": row.model,
            }
            for row in rows
        ],
    }


def list_recordings(db: Session, workspace_id: UUID, project_id: UUID) -> list[dict]:
    rows = list(
        db.scalars(
            select(VoiceRecording)
            .where(
                VoiceRecording.workspace_id == workspace_id,
                VoiceRecording.project_id == project_id,
            )
            .order_by(VoiceRecording.created_at.desc())
        )
    )
    return [serialize_recording(db, row) for row in rows]
