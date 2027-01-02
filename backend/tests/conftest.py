import base64
import os
from pathlib import Path
from uuid import uuid4

import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import select, text

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")
os.environ.setdefault("PII_VAULT_KEY", base64.urlsafe_b64encode(os.urandom(32)).decode("ascii"))
os.environ.setdefault("TRANSLATION_PROVIDER", "gemini")
os.environ.setdefault("LLM_PROVIDER", "gemini")
os.environ.setdefault("TRANSCRIPTION_PROVIDER", "groq")
os.environ.setdefault("GEMINI_MODEL", "gemini-3.5-flash-lite")

from app.core.auth import SessionContext, get_session
from app.core.config import BACKEND_ROOT
from app.core.db import get_session_factory
from app.features.pii_redaction.engine import PLACEHOLDER_RE
from app.features.sentiment.local_nlp import classify_text_local, compute_overall_sentiment, score_polarity
from app.main import app
from app.models import FeedbackSource, Project, TaxonomyVersion, User, VoiceRecording, Workspace
from app.providers.base import ClassificationLLMResult, TranscriptSegment, TranscriptionResult, TranslationResult
from app.providers.gemini.classifier import GeminiClassifier
from app.providers.gemini.transcriber import GeminiTranscriber
from app.providers.gemini.translator import GeminiTranslator
from app.providers.groq.transcriber import GroqTranscriber
from app.providers.openai.transcriber import OpenAITranscriber

os.environ["TRANSCRIPTION_PROVIDER"] = "groq"


@pytest.fixture(scope="session")
def db_factory():
    return get_session_factory()


@pytest.fixture(autouse=True)
def mock_gemini_providers(monkeypatch, request):
    if request.node.get_closest_marker("live_gemini"):
        return

    def fake_translate(self, text, source_lang, target_lang="en"):
        placeholders = PLACEHOLDER_RE.findall(text)
        qzxq = [f"QZXQ{i}QZXQ" for i in range(text.count("QZXQ")) if f"QZXQ{i}QZXQ" in text]
        kept = " ".join(placeholders or qzxq)
        english = f"Fast delivery, but the zipper broke. {kept}".strip()
        return TranslationResult(
            translated_text=english,
            source_lang=source_lang,
            target_lang=target_lang,
            provider="gemini",
            model="gemini-3.5-flash-lite",
            engine_ver="gemini-3.5-flash-lite",
        )

    def fake_classify(self, text, taxonomy_themes, allowed_intents, allowed_tones):
        lowered = text.lower()
        taxonomy = TaxonomyVersion(
            workspace_id=uuid4(),
            project_id=uuid4(),
            version=1,
            themes_json=taxonomy_themes or [],
            synonyms_json={
                theme.get("theme_id"): theme.get("synonyms") or []
                for theme in (taxonomy_themes or [])
            },
            regex_split_rules=["but", "however", "although", "yet", "except", "lekin", "magar"],
            exclusions_json={},
            active=True,
        )
        classical, _clauses = classify_text_local(text, taxonomy)
        aspects = [
            {"theme_id": row["theme_id"], "polarity": row["polarity"], "quote": row["quote_text"]}
            for row in classical
            if row.get("quote_text")
        ]
        if not aspects:
            quote = text.strip()
            theme_ids = [t.get("theme_id") for t in (taxonomy_themes or []) if t.get("theme_id")]
            theme_id = "other" if "other" in theme_ids else (theme_ids[0] if theme_ids else "other")
            pol, _ = score_polarity(text)
            aspects = [{"theme_id": theme_id, "polarity": pol if pol != "uncertain" else "neutral", "quote": quote}]
        overall, _ = compute_overall_sentiment(aspects, text)
        if "refund" in lowered:
            intent = "refund_request"
            tone = "frustrated"
        elif "late" in lowered or "delay" in lowered:
            intent = "delivery_issue"
            tone = "frustrated"
        elif "broke" in lowered or "failed" in lowered or "zip" in lowered:
            intent = "product_defect"
            tone = "frustrated"
        elif "great" in lowered or "love" in lowered or "fast" in lowered:
            intent = "praise"
            tone = "satisfied"
        else:
            intent = "general_inquiry"
            tone = "neutral"
        entities = []
        for word, etype in [("jacket", "PRODUCT"), ("headphones", "PRODUCT"), ("zipper", "FEATURE"), ("zip", "FEATURE")]:
            if word in lowered:
                entities.append({"text": word, "type": etype})
        return ClassificationLLMResult(
            overall_sentiment=overall,
            aspects=aspects,
            intent=intent,
            tone=tone,
            entities=entities,
            confidence=0.92,
            provider="gemini",
            model="mock-gemini-3.5-flash-lite",
            prompt_tokens=120,
            completion_tokens=64,
        )

    def fake_transcribe(self, audio_bytes, mime_type, language_hint=None):
        text = "Ali called 0300-5551234 about the jacket. Fast delivery, but the zipper broke."
        return TranscriptionResult(
            text=text,
            language="en",
            segments=[
                TranscriptSegment(text="Ali called 0300-5551234 about the jacket.", start_ms=0, end_ms=1800),
                TranscriptSegment(text="Fast delivery, but the zipper broke.", start_ms=1800, end_ms=4200),
            ],
            provider="groq",
            model="whisper-large-v3",
            status="complete",
        )

    monkeypatch.setattr(GeminiTranslator, "translate", fake_translate)
    monkeypatch.setattr(GeminiClassifier, "classify_feedback", fake_classify)
    monkeypatch.setattr(GeminiClassifier, "is_configured", lambda self: True)
    monkeypatch.setattr(GroqTranscriber, "transcribe", fake_transcribe)
    monkeypatch.setattr(OpenAITranscriber, "transcribe", fake_transcribe)
    monkeypatch.setattr(GeminiTranscriber, "transcribe", fake_transcribe)


def _fast_cleanup_tenant(db, workspace_id, project_id, user_id):
    # Remove any locally saved upload files created during this test
    paths = list(
        db.scalars(
            select(FeedbackSource.file_path).where(
                FeedbackSource.workspace_id == workspace_id,
                FeedbackSource.file_path.is_not(None),
            )
        ).all()
    )
    paths.extend(
        db.scalars(
            select(VoiceRecording.object_key).where(
                VoiceRecording.workspace_id == workspace_id,
                VoiceRecording.object_key.is_not(None),
            )
        ).all()
    )
    for p in paths:
        try:
            fp = Path(p)
            if not fp.is_absolute():
                fp = BACKEND_ROOT / fp
            if fp.exists() and fp.is_file():
                fp.unlink()
        except Exception:
            pass

    # Single parameterized server-side cleanup avoids 30+ sequential WAN round trips
    db.execute(
        text(
            "SELECT set_config('app.cleanup_wid', :wid, true), "
            "set_config('app.cleanup_pid', :pid, true), "
            "set_config('app.cleanup_uid', :uid, true)"
        ),
        {"wid": str(workspace_id), "pid": str(project_id), "uid": str(user_id)},
    )
    db.execute(
        text(
            """
            DO $$
            DECLARE
                w uuid := current_setting('app.cleanup_wid')::uuid;
                p uuid := current_setting('app.cleanup_pid')::uuid;
                u uuid := current_setting('app.cleanup_uid')::uuid;
            BEGIN
                DELETE FROM observation_revisions WHERE workspace_id = w;
                DELETE FROM observation_aliases WHERE workspace_id = w;
                DELETE FROM highlights WHERE workspace_id = w;
                DELETE FROM observation_members WHERE workspace_id = w;
                DELETE FROM observations WHERE workspace_id = w;
                DELETE FROM themes WHERE workspace_id = w;
                DELETE FROM pii_vault_encrypted WHERE workspace_id = w;
                DELETE FROM redaction_audit WHERE workspace_id = w;
                DELETE FROM label_overrides WHERE workspace_id = w;
                DELETE FROM model_routing_telemetry WHERE workspace_id = w;
                DELETE FROM classification_jobs WHERE workspace_id = w;
                DELETE FROM tenant_threshold_configs WHERE workspace_id = w;
                DELETE FROM aspect_labels WHERE workspace_id = w;
                DELETE FROM signal_labels WHERE workspace_id = w;
                DELETE FROM feedback_product_links WHERE workspace_id = w;
                DELETE FROM qa_inspection_events WHERE workspace_id = w;
                DELETE FROM qa_inspections WHERE workspace_id = w;
                DELETE FROM product_return_items WHERE workspace_id = w;
                DELETE FROM product_returns WHERE workspace_id = w;
                DELETE FROM return_import_errors WHERE workspace_id = w;
                DELETE FROM competitor_products WHERE workspace_id = w;
                DELETE FROM competitor_datasets WHERE workspace_id = w;
                DELETE FROM routing_suggestions WHERE workspace_id = w;
                DELETE FROM routing_rules WHERE workspace_id = w;
                DELETE FROM taxonomy_versions WHERE workspace_id = w;
                DELETE FROM feedback_fts_documents WHERE workspace_id = w;
                DELETE FROM feedback_translations WHERE workspace_id = w;
                DELETE FROM feedback_translation_cache WHERE workspace_id = w;
                DELETE FROM translation_glossary_terms WHERE workspace_id = w;
                DELETE FROM import_errors WHERE workspace_id = w;
                DELETE FROM feedback_items WHERE workspace_id = w;
                DELETE FROM voice_transcripts WHERE workspace_id = w;
                DELETE FROM voice_recordings WHERE workspace_id = w;
                DELETE FROM product_catalog_skus WHERE workspace_id = w;
                DELETE FROM product_categories WHERE workspace_id = w;
                DELETE FROM pii_rules WHERE workspace_id = w;
                DELETE FROM feedback_sources WHERE workspace_id = w;
                DELETE FROM projects WHERE id = p;
                DELETE FROM workspaces WHERE id = w;
                DELETE FROM users WHERE id = u;
            END $$;
            """
        )
    )
    db.commit()


@pytest.fixture
def tenant(db_factory):
    db = db_factory()
    user_id = uuid4()
    workspace_id = uuid4()
    project_id = uuid4()
    db.add(User(id=user_id, email=f"m13-{user_id}@example.invalid"))
    db.flush()
    db.add(Workspace(id=workspace_id, name=f"m13-test-{workspace_id}", owner_id=user_id))
    db.flush()
    db.add(Project(id=project_id, owner_id=user_id, name=f"m13-test-{project_id}", workspace_id=workspace_id))
    db.commit()
    db.close()

    data = {
        "user_id": user_id,
        "workspace_id": workspace_id,
        "project_id": project_id,
    }
    yield data

    db_clean = db_factory()
    try:
        _fast_cleanup_tenant(db_clean, workspace_id, project_id, user_id)
    finally:
        db_clean.close()


@pytest.fixture
def client(tenant):
    def _override():
        return SessionContext(
            user_id=tenant["user_id"],
            workspace_id=tenant["workspace_id"],
            project_id=tenant["project_id"],
            email="tester@example.invalid",
        )

    app.dependency_overrides[get_session] = _override
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def db(db_factory):
    session = db_factory()
    try:
        yield session
    finally:
        session.close()
