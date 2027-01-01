"""Write searchable PostgreSQL FTS documents from redacted or translated text only."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import FeedbackFtsDocument, FeedbackItem


def upsert_feedback_fts(db: Session, item: FeedbackItem) -> None:
    existing = db.scalar(
        select(FeedbackFtsDocument).where(
            FeedbackFtsDocument.feedback_id == item.id,
            FeedbackFtsDocument.doc_kind == "feedback",
        )
    )
    if existing:
        existing.redacted_text = item.redacted_original
        existing.lang = item.lang
        existing.dataset_type = item.dataset_type
        existing.source_id = item.source_id
        return
    db.add(
        FeedbackFtsDocument(
            workspace_id=item.workspace_id,
            project_id=item.project_id,
            source_id=item.source_id,
            feedback_id=item.id,
            dataset_type=item.dataset_type,
            doc_kind="feedback",
            redacted_text=item.redacted_original,
            lang=item.lang,
        )
    )


def upsert_translation_fts(db: Session, item: FeedbackItem, english_text: str) -> None:
    existing = db.scalar(
        select(FeedbackFtsDocument).where(
            FeedbackFtsDocument.feedback_id == item.id,
            FeedbackFtsDocument.doc_kind == "translation",
        )
    )
    if existing:
        existing.redacted_text = english_text
        existing.lang = "en"
        return
    db.add(
        FeedbackFtsDocument(
            workspace_id=item.workspace_id,
            project_id=item.project_id,
            source_id=item.source_id,
            feedback_id=item.id,
            dataset_type=item.dataset_type,
            doc_kind="translation",
            redacted_text=english_text,
            lang="en",
        )
    )
