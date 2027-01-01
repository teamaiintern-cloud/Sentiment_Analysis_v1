"""Deduplication policy across Direct Text, CSV, and JSON ingestion.

Policy (audited and verified):
1. CSV & JSON imports WITH explicit `external_id`:
   - Deterministic idempotent upsert on `(project_id, source_id, external_id)`.
   - Re-importing an edited CSV/JSON record on the same source updates the existing row
     in-place (zero duplicate rows).
   - Duplicate `external_id` entries inside the same uploaded file are collapsed
     deterministically (last-write-wins) and reported in `within_batch_duplicates`.
2. CSV & JSON imports WITHOUT `external_id`:
   - Generate a unique per-batch key `batch:<batch_id>:row:<n>` so distinct uploads
     never accidentally overwrite unrelated rows on `row:1`.
3. Direct Text submissions:
   - NEVER silently block or drop manual submissions (e.g., two different customers
     saying "Great service" or repeated manual test inputs are both accepted and analyzed).
   - Compute a normalized content SHA-256 hash and transparently flag
     `is_duplicate_content=True` + `duplicate_of_id=<uuid>` in metadata & API output
     when identical redacted text already exists in the project.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import FeedbackItem


def normalize_content_hash(redacted_text: str) -> str:
    normalized = re.sub(r"\s+", " ", (redacted_text or "").strip().lower())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def resolve_external_id(
    raw_external_id: str | None,
    *,
    mode: str,
    batch_id: UUID,
    row_number: int,
) -> tuple[str, bool]:
    """Return `(external_id, has_explicit_external_id)`."""
    if raw_external_id is not None and str(raw_external_id).strip():
        return str(raw_external_id).strip(), True
    if mode == "text":
        return f"text-{uuid4().hex[:12]}", False
    return f"batch:{batch_id.hex[:8]}:row:{row_number}", False


def find_existing_content_duplicate(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    content_hash: str,
    exclude_feedback_id: UUID | None = None,
) -> FeedbackItem | None:
    """Return an existing accepted item with identical normalized redacted content, if any."""
    rows = list(
        db.scalars(
            select(FeedbackItem)
            .where(
                FeedbackItem.workspace_id == workspace_id,
                FeedbackItem.project_id == project_id,
                FeedbackItem.status == "accepted",
            )
            .order_by(FeedbackItem.created_at.asc())
        )
    )
    for row in rows:
        if exclude_feedback_id and row.id == exclude_feedback_id:
            continue
        stored_hash = (row.metadata_json or {}).get("content_hash")
        if stored_hash == content_hash or normalize_content_hash(row.redacted_original) == content_hash:
            return row
    return None


def upsert_feedback_item(db: Session, values: dict) -> tuple[FeedbackItem, bool]:
    """Idempotent upsert on `(project_id, source_id, external_id)`.

    Returns `(item, was_update)`.
    """
    existing = db.scalar(
        select(FeedbackItem).where(
            FeedbackItem.project_id == values["project_id"],
            FeedbackItem.source_id == values["source_id"],
            FeedbackItem.external_id == values["external_id"],
        )
    )
    stmt = insert(FeedbackItem).values(**values)
    stmt = stmt.on_conflict_do_update(
        constraint="feedback_items_source_external_uidx",
        set_={
            "observed_at": stmt.excluded.observed_at,
            "redacted_original": stmt.excluded.redacted_original,
            "lang": stmt.excluded.lang,
            "status": "accepted",
            "metadata_json": stmt.excluded.metadata_json,
            "product_sku": stmt.excluded.product_sku,
            "catalog_sku_id": stmt.excluded.catalog_sku_id,
            "offering_type": stmt.excluded.offering_type,
            "record_type": stmt.excluded.record_type,
            "competitor_name": stmt.excluded.competitor_name,
            "analysis_status": "pending",
            "updated_at": datetime.now(timezone.utc),
        },
    ).returning(FeedbackItem)
    item = db.scalar(stmt)
    db.flush()
    return item, existing is not None
