import io
import wave

from sqlalchemy import select

from app.models import FeedbackItem, VoiceTranscript
from app.providers.base import TranscriptSegment, TranscriptionResult
from app.providers.groq.transcriber import GroqTranscriber, MissingGroqKey


def _wav_bytes() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b"\x00\x00" * 800)
    return buffer.getvalue()


def test_transcript_is_redacted_before_save(client, db, tenant):
    response = client.post(
        "/v1/voice/recordings",
        data={"consent_granted": "true", "permission_granted": "true"},
        files={"file": ("clip.wav", io.BytesIO(_wav_bytes()), "audio/wav")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transcript_status"] == "complete"
    assert body["redacted_transcript"]
    assert "Ali" not in body["redacted_transcript"]
    assert "0300-5551234" not in body["redacted_transcript"]
    assert "[PERSON_1]" in body["redacted_transcript"]
    assert "[PHONE_1]" in body["redacted_transcript"]
    assert "Ali" not in (body.get("english_text") or "")
    rows = list(
        db.scalars(
            select(VoiceTranscript).where(
                VoiceTranscript.workspace_id == tenant["workspace_id"],
                VoiceTranscript.recording_id == body["id"],
            )
        )
    )
    assert rows
    assert all(row.status != "FAILED" for row in rows)
    assert all(row.redacted_text and "Ali" not in row.redacted_text for row in rows)
    assert all("0300-5551234" not in (row.redacted_text or "") for row in rows)
    item = db.scalar(
        select(FeedbackItem).where(
            FeedbackItem.workspace_id == tenant["workspace_id"],
            FeedbackItem.external_id == f"voice-{body['id']}",
        )
    )
    assert item is not None
    assert item.analysis_status == "COMPLETED"
    labels = client.get(f"/v1/sentiment/items/{item.id}/labels")
    assert labels.status_code == 200, labels.text
    assert labels.json()["labels"]


def test_failed_transcription_stays_failed(client, db, tenant, monkeypatch):
    def boom(self, audio_bytes, mime_type, language_hint=None):
        raise RuntimeError("chunk failed")

    monkeypatch.setattr(GroqTranscriber, "transcribe", boom)
    response = client.post(
        "/v1/voice/recordings",
        data={"consent_granted": "true", "permission_granted": "true"},
        files={"file": ("clip.wav", io.BytesIO(_wav_bytes()), "audio/wav")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transcript_status"] == "FAILED"
    assert body["status"] == "failed"
    assert not body["redacted_transcript"]
    rows = list(
        db.scalars(
            select(VoiceTranscript).where(
                VoiceTranscript.workspace_id == tenant["workspace_id"],
                VoiceTranscript.recording_id == body["id"],
            )
        )
    )
    assert rows
    assert all(row.status == "FAILED" for row in rows)
    assert all(row.redacted_text is None for row in rows)


def test_missing_groq_key_returns_503(client, monkeypatch):
    def missing(self, audio_bytes, mime_type, language_hint=None):
        raise MissingGroqKey("Groq transcriber is not configured: missing env var GROQ_API_KEY")

    monkeypatch.setattr(GroqTranscriber, "transcribe", missing)
    response = client.post(
        "/v1/voice/recordings",
        data={"consent_granted": "true", "permission_granted": "true"},
        files={"file": ("clip.wav", io.BytesIO(_wav_bytes()), "audio/wav")},
    )
    assert response.status_code == 503, response.text
    assert "GROQ_API_KEY" in response.json()["detail"]


def test_voice_upload_requires_consent(client):
    response = client.post(
        "/v1/voice/recordings",
        data={"consent_granted": "false", "permission_granted": "true"},
        files={"file": ("clip.wav", io.BytesIO(_wav_bytes()), "audio/wav")},
    )
    assert response.status_code == 403, response.text
