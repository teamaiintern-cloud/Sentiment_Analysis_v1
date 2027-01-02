"""Canonical ingestion pipeline for Direct Text, CSV, and JSON inputs (Module 13.1)."""

from __future__ import annotations

import csv
import io
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import pandas as pd
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.features.deduplication.service import (
    find_existing_content_duplicate,
    normalize_content_hash,
    resolve_external_id,
    upsert_feedback_item,
)
from app.features.ingestion.fts import upsert_feedback_fts, upsert_translation_fts
from app.features.ingestion.storage import LocalFileMeta, delete_local_file
from app.features.pii_redaction.engine import (
    is_spam_or_irrelevant,
    load_tenant_rules,
    redact_metadata,
    redact_text,
)
from app.features.catalog.resolver import parse_explicit_skus, resolve_products_on_ingest
from app.features.pii_redaction.vault import store_token, vault_enabled
from app.features.catalog.service import build_sku_lookup, normalize_sku
from app.features.translation.service import translate_redacted_text
from app.models import (
    FeedbackFtsDocument,
    FeedbackItem,
    FeedbackProductLink,
    FeedbackSource,
    FeedbackTranslation,
    ImportErrorRow,
    ObservationMember,
    PiiVaultEncrypted,
    RedactionAudit,
)
from app.models.schemas import CanonicalFeedbackRow

logger = logging.getLogger(__name__)

FIELD_ALIASES = {
    "text": [
        "review_text",
        "reviewtext",
        "review_body",
        "review_content",
        "customer_review",
        "feedback_text",
        "comment_text",
        "text",
        "comment",
        "comments",
        "review",
        "body",
        "message",
        "feedback",
        "content",
        "description",
        "opinion",
        "remarks",
    ],
    "external_id": ["external_id", "id", "ticket_id", "review_id", "record_id", "source_review_id"],
    "timestamp": ["timestamp", "observed_at", "created_at", "date", "time", "review_date"],
    "channel": ["channel", "source_channel", "medium"],
    "product_sku": ["product_sku", "sku", "product_id", "item_sku"],
    "product_skus": ["product_skus", "skus", "sku_list"],
    "product_name": ["product_name", "item_name", "product_title", "product", "item", "title", "competitor_product_name"],
    "brand": ["brand", "company_name", "company"],
    "category_name": ["category", "category_name", "product_category", "department", "dept"],
    "competitor_name": ["competitor_name", "competitor", "rival_brand"],
    "dataset_type": ["dataset_type"],
    "record_type": ["record_type"],
    "region": ["region", "country", "locale"],
    "app_version": ["app_version", "version", "app"],
    "agent_tier": ["agent_tier", "agent", "agent_level"],
    "customer_tier": ["customer_tier", "tier", "customer_level"],
    "lang": ["lang", "language", "language_code"],
}

SKU_LIKE_RE = re.compile(r"^[A-Z0-9]+(?:[-_][A-Z0-9]+)+$", re.IGNORECASE)


def normalize_field_key(name: Any) -> str:
    raw = str(name or "").strip().lstrip("\ufeff")
    camel = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", raw)
    return re.sub(r"[^a-z0-9]+", "", camel.lower())


def _looks_like_sku(value: Any) -> bool:
    text = str(value or "").strip()
    if not text or " " in text:
        return False
    return bool(SKU_LIKE_RE.match(text))


def _normalized_row(row: dict[str, Any]) -> dict[str, Any]:
    lookup: dict[str, Any] = {}
    for key, value in row.items():
        normalized = normalize_field_key(key)
        if normalized and normalized not in lookup:
            lookup[normalized] = value
    return lookup


def parse_csv_bytes(payload: bytes) -> list[Any]:
    if not payload or not payload.strip():
        raise ValueError("CSV file is empty")
    decoded_text: str | None = None
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            decoded_text = payload.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if decoded_text is None:
        raise ValueError("Malformed CSV file: unable to decode text encoding")
    sep = ","
    try:
        dialect = csv.Sniffer().sniff(decoded_text[:4096], delimiters=",;\t|")
        if dialect.delimiter:
            sep = dialect.delimiter
    except csv.Error:
        sep = ","
    try:
        frame = pd.read_csv(
            io.StringIO(decoded_text),
            dtype=str,
            keep_default_na=True,
            skip_blank_lines=True,
            sep=sep,
        )
    except Exception as exc:
        raise ValueError(f"Malformed CSV file: {exc}") from exc
    frame.columns = [str(col).lstrip("\ufeff").strip() for col in frame.columns]
    records = frame.to_dict(orient="records")
    return [
        {k: (None if pd.isna(v) else v) for k, v in rec.items()}
        for rec in records
    ]


def parse_json_payload(payload: Any) -> list[Any]:
    if isinstance(payload, (bytes, str)):
        if isinstance(payload, bytes):
            raw_text = None
            for enc in ("utf-8-sig", "cp1252", "latin-1"):
                try:
                    raw_text = payload.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            raw_text = raw_text or ""
        else:
            raw_text = payload.lstrip("\ufeff")
        if not raw_text.strip():
            raise ValueError("JSON payload is empty")
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            # Support newline-delimited JSON (.jsonl / .ndjson) as clean fallback
            lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
            if len(lines) >= 2 and all(ln.startswith("{") for ln in lines):
                try:
                    return [json.loads(ln) for ln in lines]
                except json.JSONDecodeError:
                    pass
            raise ValueError(f"Malformed JSON file: {exc.msg} at line {exc.lineno}") from exc
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("items", "records", "data", "feedback", "reviews", "rows"):
            if isinstance(payload.get(key), list):
                return payload[key]
        payload_keys = {normalize_field_key(key) for key in payload}
        text_keys = {normalize_field_key(alias) for alias in FIELD_ALIASES["text"]}
        if payload_keys & text_keys:
            return [payload]
    raise ValueError('JSON must be an array of objects, NDJSON lines, or {"items": [...]}')


def _pick(row: dict[str, Any], canonical: str, column_map: dict[str, str] | None) -> Any:
    lookup = _normalized_row(row)
    if column_map and canonical in column_map:
        wanted = column_map[canonical]
        if wanted in row and row[wanted] not in (None, ""):
            return row[wanted]
        value = lookup.get(normalize_field_key(wanted))
        return None if value in (None, "") else value
    for alias in FIELD_ALIASES[canonical]:
        value = lookup.get(normalize_field_key(alias))
        if value not in (None, ""):
            return value
    return None


def map_row(row: dict[str, Any], column_map: dict[str, str] | None) -> dict[str, Any]:
    mapped = {field: _pick(row, field, column_map) for field in FIELD_ALIASES}
    for field in (
        "external_id",
        "channel",
        "product_sku",
        "product_name",
        "brand",
        "category_name",
        "competitor_name",
        "dataset_type",
        "record_type",
        "region",
        "app_version",
        "agent_tier",
        "customer_tier",
        "lang",
    ):
        if mapped.get(field) is not None:
            mapped[field] = str(mapped[field]).strip()
    if not mapped.get("product_sku") and _looks_like_sku(mapped.get("product_name")):
        mapped["product_sku"] = mapped["product_name"]
    # Files that only provide a category still need a product label for review analysis.
    if not mapped.get("product_name") and mapped.get("category_name"):
        mapped["product_name"] = mapped["category_name"]
    raw_skus = mapped.get("product_skus")
    mapped["product_skus"] = parse_explicit_skus(None, raw_skus)
    extras = {}
    known = {normalize_field_key(alias) for aliases in FIELD_ALIASES.values() for alias in aliases}
    if column_map:
        known.update(normalize_field_key(v) for v in (column_map or {}).values())
    for key, value in row.items():
        if normalize_field_key(key) not in known:
            extras[str(key)] = None if value is None else (value if isinstance(value, (str, int, float, bool)) else str(value))
    mapped["extra"] = extras
    return mapped


def get_or_create_source(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    source_type: str,
    source_id: UUID | None,
    display_name: str | None,
    dataset_type: str = "owned",
    file_meta: LocalFileMeta | None = None,
) -> FeedbackSource:
    if source_id:
        source = db.get(FeedbackSource, source_id)
        if source is None or source.workspace_id != workspace_id or source.project_id != project_id:
            raise PermissionError("Source is outside the authenticated tenant")
        if source.revoked_at is not None or source.status == "revoked":
            raise PermissionError("Source is revoked")
        if file_meta:
            source.file_name = file_meta.file_name
            source.file_size = file_meta.file_size
            source.file_path = file_meta.file_path
        return source

    # For CSV/JSON uploads with matching display_name and active status, reuse source ONLY when
    # caller explicitly passes source_id; otherwise create a dedicated source artifact with file metadata.
    source = FeedbackSource(
        workspace_id=workspace_id,
        project_id=project_id,
        type=source_type,
        status="active",
        dataset_type=dataset_type if dataset_type in {"owned", "competitor"} else "owned",
        display_name=display_name or (file_meta.file_name if file_meta else f"{source_type}-upload"),
        file_name=file_meta.file_name if file_meta else None,
        file_size=file_meta.file_size if file_meta else None,
        file_path=file_meta.file_path if file_meta else None,
        row_counts={},
        cursor_state={},
    )
    db.add(source)
    db.flush()
    return source


def write_import_error(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    source_id: UUID,
    batch_id: UUID,
    row_number: int,
    external_id: str | None,
    error_code: str,
    error_reason: str,
    tenant_rules=None,
) -> dict:
    safe_external_id = None
    if external_id:
        safe_external_id = redact_text(str(external_id), tenant_rules=tenant_rules).redacted_text
    safe_reason = redact_text(error_reason, tenant_rules=tenant_rules).redacted_text
    db.add(
        ImportErrorRow(
            workspace_id=workspace_id,
            project_id=project_id,
            source_id=source_id,
            import_batch_id=batch_id,
            row_number=row_number,
            external_id=safe_external_id,
            error_code=error_code,
            error_reason=safe_reason,
        )
    )
    return {
        "row_number": row_number,
        "external_id": safe_external_id,
        "error_code": error_code,
        "error_reason": safe_reason,
    }


def _sync_translation_row(db: Session, item: FeedbackItem, outcome) -> None:
    existing = db.get(
        FeedbackTranslation,
        {"workspace_id": item.workspace_id, "feedback_id": item.id, "target_lang": "en"},
    )
    # STRICT ENGLISH BYPASS: do not write dummy translation rows when text is English / not translated.
    if not outcome.is_translated or not outcome.translated_text:
        if existing:
            db.delete(existing)
        return
    if existing:
        existing.project_id = item.project_id
        existing.source_lang = outcome.source_lang
        existing.lang_conf = round(outcome.lang_conf, 4)
        existing.engine_ver = outcome.engine_ver
        existing.translated_text = outcome.translated_text
        existing.pii_verified = outcome.pii_verified
        return
    db.add(
        FeedbackTranslation(
            workspace_id=item.workspace_id,
            project_id=item.project_id,
            feedback_id=item.id,
            target_lang="en",
            source_lang=outcome.source_lang,
            lang_conf=round(outcome.lang_conf, 4),
            engine_ver=outcome.engine_ver,
            translated_text=outcome.translated_text,
            pii_verified=outcome.pii_verified,
        )
    )


def ingest_canonical_records(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    actor_id: UUID | None,
    source: FeedbackSource,
    rows: list[Any],
    column_map: dict[str, str] | None = None,
    dataset_type: str = "owned",
    record_type: str = "feedback",
    competitor_name: str | None = None,
    ingest_mode: str = "file",
) -> dict:
    """Single canonical ingest pipeline for direct text, CSV, and JSON inputs."""
    batch_id = uuid4()
    rules = load_tenant_rules(db, workspace_id, project_id)
    accepted = 0
    updated = 0
    within_batch_duplicates = 0
    duplicate_content_count = 0
    errors: list[dict] = []
    items_out: list[dict] = []
    seen_external_ids: set[str] = set()

    for index, raw in enumerate(rows, start=1):
        if not isinstance(raw, dict):
            errors.append(
                write_import_error(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    source_id=source.id,
                    batch_id=batch_id,
                    row_number=index,
                    external_id=f"row:{index}",
                    error_code="malformed",
                    error_reason=f"Row {index}: record must be a JSON object, got {type(raw).__name__}",
                    tenant_rules=rules,
                )
            )
            continue

        mapped = map_row(raw, column_map)
        ext_id, has_explicit_ext = resolve_external_id(
            mapped.get("external_id"),
            mode=ingest_mode,
            batch_id=batch_id,
            row_number=index,
        )
        mapped["external_id"] = ext_id

        text = mapped.get("text")
        if text is None or (isinstance(text, float) and pd.isna(text)) or (isinstance(text, str) and not text.strip()):
            errors.append(
                write_import_error(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    source_id=source.id,
                    batch_id=batch_id,
                    row_number=index,
                    external_id=ext_id,
                    error_code="empty",
                    error_reason=f"Row {index}: required text/comment field is missing or empty",
                    tenant_rules=rules,
                )
            )
            continue
        if not isinstance(text, str):
            errors.append(
                write_import_error(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    source_id=source.id,
                    batch_id=batch_id,
                    row_number=index,
                    external_id=ext_id,
                    error_code="malformed",
                    error_reason=f"Row {index}: text/comment must be a string",
                    tenant_rules=rules,
                )
            )
            continue

        try:
            ts = mapped.get("timestamp")
            if (isinstance(ts, float) and pd.isna(ts)) or ts == "":
                mapped["timestamp"] = None
            canonical = CanonicalFeedbackRow.model_validate(mapped)
        except ValidationError as exc:
            errors.append(
                write_import_error(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    source_id=source.id,
                    batch_id=batch_id,
                    row_number=index,
                    external_id=ext_id,
                    error_code="malformed",
                    error_reason=f"Row {index}: {exc.errors()[0]['msg']}",
                    tenant_rules=rules,
                )
            )
            continue

        if is_spam_or_irrelevant(canonical.text):
            errors.append(
                write_import_error(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    source_id=source.id,
                    batch_id=batch_id,
                    row_number=index,
                    external_id=ext_id,
                    error_code="spam" if len(canonical.text.strip()) >= 3 else "irrelevant",
                    error_reason=f"Row {index}: record is too short, spam, or irrelevant",
                    tenant_rules=rules,
                )
            )
            continue

        redaction = redact_text(
            canonical.text,
            tenant_rules=rules,
            vault_originals=vault_enabled(),
        )
        if not redaction.verified or redaction.uncertain:
            errors.append(
                write_import_error(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    source_id=source.id,
                    batch_id=batch_id,
                    row_number=index,
                    external_id=ext_id,
                    error_code="pii_uncertain",
                    error_reason=f"Row {index}: PII double-scan verification failed; record quarantined",
                    tenant_rules=rules,
                )
            )
            db.add(
                RedactionAudit(
                    workspace_id=workspace_id,
                    project_id=project_id,
                    actor_id=actor_id,
                    action="quarantine",
                    entity_types=[e["entity_type"] for e in redaction.entities],
                )
            )
            continue

        translation = translate_redacted_text(
            db,
            workspace_id=workspace_id,
            project_id=project_id,
            redacted_text=redaction.redacted_text,
            tenant_rules=rules,
        )

        safe_external_id = redact_text(canonical.external_id, tenant_rules=rules).redacted_text
        if safe_external_id in seen_external_ids:
            within_batch_duplicates += 1
        seen_external_ids.add(safe_external_id)

        content_hash = normalize_content_hash(redaction.redacted_text)
        dup_match = None
        if ingest_mode == "text" or not has_explicit_ext:
            dup_match = find_existing_content_duplicate(
                db,
                workspace_id=workspace_id,
                project_id=project_id,
                content_hash=content_hash,
            )
            if dup_match is not None:
                duplicate_content_count += 1

        explicit_skus = parse_explicit_skus(canonical.product_sku, canonical.product_skus)
        primary_sku = explicit_skus[0] if explicit_skus else None
        row_dataset_type = (
            canonical.dataset_type
            if canonical.dataset_type in {"owned", "competitor"}
            else (dataset_type if dataset_type in {"owned", "competitor"} else "owned")
        )
        row_record_type = (
            canonical.record_type
            if canonical.record_type in {"feedback", "return"}
            else (record_type if record_type in {"feedback", "return"} else "feedback")
        )
        row_competitor_name = (
            (canonical.competitor_name or competitor_name or "").strip() or None
            if row_dataset_type == "competitor"
            else None
        )
        if row_dataset_type == "competitor" and not row_competitor_name:
            errors.append(
                write_import_error(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    source_id=source.id,
                    batch_id=batch_id,
                    row_number=index,
                    external_id=safe_external_id,
                    error_code="missing_competitor_name",
                    error_reason=f"Row {index}: competitor reviews require a competitor_name",
                    tenant_rules=rules,
                )
            )
            continue
        if row_dataset_type == "owned":
            row_competitor_name = None

        metadata = {
            "timestamp": canonical.timestamp.isoformat() if canonical.timestamp else None,
            "channel": canonical.channel,
            "product_sku": primary_sku,
            "product_skus": explicit_skus if explicit_skus else None,
            "product_name": canonical.product_name,
            "brand": canonical.brand,
            "category_name": canonical.category_name,
            "competitor_name": row_competitor_name,
            "region": canonical.region,
            "app_version": canonical.app_version,
            "agent_tier": canonical.agent_tier,
            "customer_tier": canonical.customer_tier,
            **canonical.extra,
        }
        structured_safe_keys = {
            "timestamp",
            "channel",
            "product_sku",
            "product_skus",
            "product_name",
            "brand",
            "category_name",
            "competitor_name",
            "region",
            "app_version",
            "agent_tier",
            "customer_tier",
        }
        raw_meta = {k: v for k, v in metadata.items() if v is not None}
        free_meta = {k: v for k, v in raw_meta.items() if k not in structured_safe_keys}
        metadata = {k: v for k, v in raw_meta.items() if k in structured_safe_keys}
        metadata.update(redact_metadata(free_meta, rules))
        metadata["translation_status"] = translation.status
        metadata["is_translated"] = translation.is_translated
        metadata["was_translated"] = translation.was_translated
        metadata["lang_conf"] = round(translation.lang_conf, 4)
        metadata["content_hash"] = content_hash
        metadata["is_duplicate_content"] = dup_match is not None
        if dup_match is not None:
            metadata["duplicate_of_id"] = str(dup_match.id)

        item, was_update = upsert_feedback_item(
            db,
            {
                "workspace_id": workspace_id,
                "project_id": project_id,
                "source_id": source.id,
                "external_id": safe_external_id,
                "dataset_type": row_dataset_type,
                "offering_type": "physical_product" if explicit_skus else "general_brand",
                "record_type": row_record_type,
                "competitor_name": row_competitor_name,
                "observed_at": canonical.timestamp,
                "redacted_original": redaction.redacted_text,
                "lang": translation.source_lang,
                "status": "accepted",
                "metadata_json": metadata,
                "product_sku": primary_sku,
                "catalog_sku_id": None,
                "analysis_status": "pending",
            },
        )
        # Stages 1 & 2: Resolve explicit multi-SKU(s) + local catalog PhraseMatcher + unmapped mentions
        match_src = "csv_column" if ingest_mode != "text" else "explicit_input"
        if row_dataset_type == "competitor":
            from app.features.competitors.service import associate_competitor_product

            product_links = associate_competitor_product(
                db,
                item=item,
                competitor_name=row_competitor_name or "",
                product_name=canonical.product_name,
                category_name=canonical.category_name,
                source_product_id=canonical.product_sku,
            )
        else:
            product_links = resolve_products_on_ingest(
                db,
                item=item,
                explicit_skus=explicit_skus,
                product_name=canonical.product_name,
                brand=canonical.brand,
                category_name=canonical.category_name,
                match_source=match_src,
            )
        sku_by_id, _ = build_sku_lookup(db, workspace_id, project_id)
        primary_cat_info = sku_by_id.get(item.catalog_sku_id) if item.catalog_sku_id else None
        _sync_translation_row(db, item, translation)
        upsert_feedback_fts(db, item)
        if translation.is_translated and translation.translated_text:
            upsert_translation_fts(db, item, translation.translated_text)
        else:
            db.execute(
                delete(FeedbackFtsDocument).where(
                    FeedbackFtsDocument.feedback_id == item.id,
                    FeedbackFtsDocument.doc_kind == "translation",
                )
            )
        db.add(
            RedactionAudit(
                workspace_id=workspace_id,
                project_id=project_id,
                actor_id=actor_id,
                action="redact",
                feedback_id=item.id,
                entity_types=[e["entity_type"] for e in redaction.entities],
            )
        )

        # Replace vault tokens on update so re-imports never duplicate vault rows
        if was_update:
            db.execute(
                delete(PiiVaultEncrypted).where(
                    PiiVaultEncrypted.workspace_id == workspace_id,
                    PiiVaultEncrypted.feedback_id == item.id,
                )
            )
        vault_token_ids: list[str] = []
        if vault_enabled():
            for token in redaction.vault_tokens:
                tid = store_token(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    feedback_id=item.id,
                    placeholder=token["placeholder"],
                    entity_type=token["entity_type"],
                    plaintext=token["original"],
                    actor_id=actor_id,
                )
                vault_token_ids.append(str(tid))

        if was_update:
            updated += 1
        accepted += 1
        items_out.append(
            {
                "id": str(item.id),
                "external_id": item.external_id,
                "detected_language": item.lang,
                "lang": item.lang,
                "original_text": item.redacted_original,
                "redacted_original": item.redacted_original,
                "translated_text": translation.translated_text,
                "english_text": translation.translated_text,
                "is_translated": translation.is_translated,
                "was_translated": translation.was_translated,
                "translation_status": translation.status,
                "pii_entities": redaction.entities,
                "vault_token_ids": vault_token_ids,
                "was_updated": was_update,
                "is_duplicate_content": dup_match is not None,
                "duplicate_of_id": str(dup_match.id) if dup_match is not None else None,
                "dataset_type": item.dataset_type,
                "offering_type": item.offering_type,
                "record_type": item.record_type,
                "competitor_name": item.competitor_name,
                "product_sku": item.product_sku,
                "product_name": (primary_cat_info["product_name"] if primary_cat_info else None) or canonical.product_name,
                "brand": (primary_cat_info["brand"] if primary_cat_info else None) or canonical.brand,
                "category_id": primary_cat_info["category_id"] if primary_cat_info else None,
                "category_name": (primary_cat_info["category_name"] if primary_cat_info else None) or canonical.category_name,
                "product_links": [
                    {
                        "id": str(lnk.id),
                        "sku_id": str(lnk.sku_id) if lnk.sku_id else None,
                        "sku_code": lnk.sku_code,
                        "product_name": (sku_by_id.get(lnk.sku_id) or {}).get("product_name") if lnk.sku_id else None,
                        "brand": (sku_by_id.get(lnk.sku_id) or {}).get("brand") if lnk.sku_id else None,
                        "category_id": (sku_by_id.get(lnk.sku_id) or {}).get("category_id") if lnk.sku_id else None,
                        "category_name": (sku_by_id.get(lnk.sku_id) or {}).get("category_name") if lnk.sku_id else None,
                        "raw_product_mention": lnk.raw_product_mention,
                        "match_source": lnk.match_source,
                        "confidence": float(lnk.confidence or 0),
                    }
                    for lnk in product_links
                ],
            }
        )

    row_counts = {
        "total_rows": len(rows),
        "accepted": accepted,
        "updated": updated,
        "rejected": len(errors),
        "within_batch_duplicates": within_batch_duplicates,
        "duplicate_content_flagged": duplicate_content_count,
    }
    source.row_counts = row_counts
    db.flush()

    logger.info(
        "ingest batch complete accepted=%s updated=%s rejected=%s",
        accepted,
        updated,
        len(errors),
    )
    return {
        "source_id": source.id,
        "import_batch_id": batch_id,
        "accepted": accepted,
        "rejected": len(errors),
        "updated": updated,
        "within_batch_duplicates": within_batch_duplicates,
        "duplicate_content_flagged": duplicate_content_count,
        "row_counts": row_counts,
        "file_metadata": {
            "file_name": source.file_name,
            "file_size": source.file_size,
            "file_path": source.file_path,
            "stored_locally": bool(source.file_path),
        }
        if source.file_path
        else None,
        "errors": errors,
        "items": items_out,
        "cursor_state": {
            "last_batch_id": str(batch_id),
            **row_counts,
            "kind": source.type,
        },
    }


def advance_cursor_after_commit(db: Session, source_id: UUID, cursor_state: dict) -> None:
    source = db.get(FeedbackSource, source_id)
    if source is None:
        return
    source.cursor_state = cursor_state
    source.last_sync_at = datetime.now(timezone.utc)
    db.add(source)


def revoke_or_delete_source(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    source_id: UUID,
    hard_delete: bool = False,
) -> dict:
    source = db.get(FeedbackSource, source_id)
    if source is None or source.workspace_id != workspace_id or source.project_id != project_id:
        raise KeyError("source not found")

    items = list(
        db.scalars(
            select(FeedbackItem).where(
                FeedbackItem.source_id == source.id,
                FeedbackItem.workspace_id == workspace_id,
                FeedbackItem.project_id == project_id,
            )
        )
    )
    item_ids = [item.id for item in items]

    # Always remove FTS documents and observation memberships for items of this source
    db.execute(
        delete(FeedbackFtsDocument).where(
            FeedbackFtsDocument.source_id == source.id,
            FeedbackFtsDocument.workspace_id == workspace_id,
        )
    )
    if item_ids:
        db.execute(
            delete(ObservationMember).where(
                ObservationMember.workspace_id == workspace_id,
                ObservationMember.feedback_id.in_(item_ids),
            )
        )

    if hard_delete:
        file_path = source.file_path
        db.delete(source)
        db.flush()
        delete_local_file(file_path)
        from app.features.sentiment.pipeline import refresh_insights

        refresh_insights(db, workspace_id, project_id)
        return {
            "source_id": str(source_id),
            "status": "deleted",
            "revoked_at": datetime.now(timezone.utc).isoformat(),
            "items_affected": len(item_ids),
            "detail": "Source and associated records permanently deleted and insights refreshed.",
        }

    source.status = "revoked"
    source.revoked_at = datetime.now(timezone.utc)
    for item in items:
        item.status = "hidden"
        item.analysis_status = "skipped"
    db.flush()

    from app.features.sentiment.pipeline import refresh_insights

    refresh_insights(db, workspace_id, project_id)
    return {
        "source_id": str(source.id),
        "status": source.status,
        "revoked_at": source.revoked_at.isoformat() if source.revoked_at else None,
        "items_affected": len(item_ids),
        "detail": "Source revoked. Associated feedback hidden from search and analytics refreshed.",
    }
