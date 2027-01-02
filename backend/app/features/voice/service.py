"""Voice upload pipeline: Whisper STT, PII redaction, translation, then sentiment analysis."""

from __future__ import annotations

import io
import logging
import wave
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.features.ingestion.service import get_or_create_source, ingest_canonical_records
from app.features.ingestion.storage import save_upload_file
from app.features.pii_redaction.engine import load_tenant_rules, redact_text
from app.features.sentiment.pipeline import analyze_items
from app.features.translation.language import normalize_language_code
from app.features.translation.service import translate_redacted_text
from app.models import FeedbackSource, VoiceRecording, VoiceTranscript
from app.providers.base import Transcriber, TranscriptSegment, TranscriptionResult
from app.providers.groq.transcriber import MAX_AUDIO_BYTES, MissingGroqKey
from app.providers.openai.transcriber import MissingOpenAIKey
from app.providers.registry import get_transcriber, transcription_provider_name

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
ENGINE_NAMES = {"gemini", "openai", "groq", "gpt", "vosk", "imported"}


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


def _engine_name(raw: str | None) -> str:
    value = (raw or "groq").strip().lower()
    return value if value in ENGINE_NAMES else "groq"


def _distinct_english(redacted: str | None, english: str | None) -> str | None:
    translated = (english or "").strip()
    if not translated:
        return None
    if translated == (redacted or "").strip():
        return None
    return translated


def _mark_failed(
    db: Session,
    recording: VoiceRecording,
    *,
    engine_name: str,
    model_name: str,
    file_path: str | None,
) -> dict:
    recording.status = "failed"
    db.add(
        VoiceTranscript(
            workspace_id=recording.workspace_id,
            project_id=recording.project_id,
            recording_id=recording.id,
            seg_idx=0,
            spaces_key=file_path,
            engine=_engine_name(engine_name),
            redacted_text=None,
            status="FAILED",
            provider=engine_name,
            model=model_name,
        )
    )
    db.flush()
    return serialize_recording(db, recording)


def process_voice_upload(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    audio_bytes: bytes,
    filename: str | None,
    content_type: str | None,
    language_hint: str | None = None,
    transcriber: Transcriber | None = None,
    actor_id: UUID | None = None,
) -> dict:
    if not audio_bytes:
        raise ValueError("Audio file is empty")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise ValueError("Audio file exceeds the 25 MB Groq Whisper upload limit")

    mime_type = normalize_mime(filename, content_type)
    duration_ms = estimate_duration_ms(audio_bytes, mime_type)
    file_meta = save_upload_file(filename, audio_bytes, fallback_ext="wav")
    recording_id = uuid4()
    recording = VoiceRecording(
        id=recording_id,
        workspace_id=workspace_id,
        project_id=project_id,
        consent_granted=True,
        permission_granted=True,
        consent_evidence_ref=None,
        object_key=file_meta.file_path,
        mime_type=mime_type,
        byte_size=len(audio_bytes),
        duration_ms=duration_ms,
        ingestion_mode="live_stt",
        status="pending",
    )
    db.add(recording)
    db.flush()

    engine_name = transcription_provider_name()
    model_name = "whisper-large-v3" if engine_name == "groq" else "whisper-1"
    result: TranscriptionResult | None = None
    try:
        active = transcriber or get_transcriber()
        result = active.transcribe(audio_bytes, mime_type, language_hint)
        engine_name = result.provider
        model_name = result.model
        if result.status == "FAILED" or not (result.text or "").strip():
            raise RuntimeError("transcription failed")
    except (MissingGroqKey, MissingOpenAIKey):
        _mark_failed(
            db,
            recording,
            engine_name=engine_name,
            model_name=model_name,
            file_path=file_meta.file_path,
        )
        raise
    except Exception:
        logger.info("voice transcription failed recording_id=%s", recording_id)
        return _mark_failed(
            db,
            recording,
            engine_name=engine_name,
            model_name=model_name,
            file_path=file_meta.file_path,
        )

    assert result is not None
    rules = load_tenant_rules(db, workspace_id, project_id)
    segments = result.segments or [TranscriptSegment(text=result.text)]
    serialized_segments = []
    any_failed = False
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
                    spaces_key=file_meta.file_path,
                    engine=_engine_name(result.provider),
                    start_ms=segment.start_ms,
                    end_ms=segment.end_ms,
                    redacted_text=None,
                    status="FAILED",
                    provider=result.provider,
                    model=result.model,
                )
            )
            serialized_segments.append(
                {"seg_idx": index, "status": "FAILED", "redacted_text": None, "english_text": None}
            )
            continue
        source_lang = normalize_language_code(result.language)
        translation = translate_redacted_text(
            db,
            workspace_id=workspace_id,
            project_id=project_id,
            redacted_text=redaction.redacted_text,
            tenant_rules=rules,
            source_lang=source_lang,
        )
        english_text = _distinct_english(redaction.redacted_text, translation.english_text)
        db.add(
            VoiceTranscript(
                workspace_id=workspace_id,
                project_id=project_id,
                recording_id=recording_id,
                seg_idx=index,
                spaces_key=file_meta.file_path,
                engine=_engine_name(result.provider),
                start_ms=segment.start_ms,
                end_ms=segment.end_ms,
                redacted_text=redaction.redacted_text,
                status="complete",
                provider=result.provider,
                model=result.model,
                english_text=english_text,
                source_lang=translation.source_lang or source_lang,
            )
        )
        serialized_segments.append(
            {
                "seg_idx": index,
                "status": "complete",
                "redacted_text": redaction.redacted_text,
                "english_text": english_text,
                "start_ms": segment.start_ms,
                "end_ms": segment.end_ms,
                "provider": result.provider,
                "model": result.model,
            }
        )

    recording.status = (
        "failed"
        if any_failed and not any(item["status"] == "complete" for item in serialized_segments)
        else "accepted"
    )
    db.flush()

    payload = serialize_recording(db, recording)
    payload["segments"] = serialized_segments
    redacted = payload.get("redacted_transcript")
    if recording.status == "accepted" and (result.text or "").strip():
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
                file_meta=file_meta,
            )
        recording.source_id = source.id
        ingested = ingest_canonical_records(
            db,
            workspace_id=workspace_id,
            project_id=project_id,
            actor_id=actor_id,
            source=source,
            rows=[
                {
                    "external_id": f"voice-{recording_id}",
                    "text": result.text,
                    "channel": "voice",
                    "lang": normalize_language_code(result.language),
                }
            ],
            dataset_type="owned",
        )
        item_ids = [UUID(str(row["id"])) for row in ingested.get("items") or []]
        if item_ids:
            analysis = analyze_items(db, workspace_id, project_id, item_ids)
            payload["feedback_id"] = str(item_ids[0])
            payload["analysis"] = (analysis.get("items") or [None])[0]
            item = ingested["items"][0]
            payload["redacted_transcript"] = item.get("redacted_original") or redacted
            payload["english_text"] = _distinct_english(
                payload.get("redacted_transcript"),
                item.get("english_text") or item.get("translated_text") or payload.get("english_text"),
            )
            payload["overall_sentiment"] = (payload.get("analysis") or {}).get("overall_sentiment")
            payload["analysis_status"] = (payload.get("analysis") or {}).get("analysis_status")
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
    english = _distinct_english(
        redacted,
        " ".join(row.english_text for row in complete if row.english_text),
    )
    first = rows[0] if rows else None
    return {
        "id": str(recording.id),
        "status": recording.status,
        "transcript_status": status,
        "mime_type": recording.mime_type,
        "byte_size": recording.byte_size,
        "duration_ms": recording.duration_ms,
        "file_path": recording.object_key,
        "redacted_transcript": redacted or None,
        "english_text": english or None,
        "provider": first.provider if first else None,
        "model": first.model if first else None,
        "source_lang": first.source_lang if first else None,
        "feedback_id": None,
        "overall_sentiment": None,
        "analysis_status": None,
        "segments": [
            {
                "seg_idx": row.seg_idx,
                "status": row.status,
                "redacted_text": row.redacted_text,
                "english_text": _distinct_english(row.redacted_text, row.english_text),
                "start_ms": row.start_ms,
                "end_ms": row.end_ms,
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
