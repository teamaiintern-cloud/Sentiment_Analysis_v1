"""Versioned tenant taxonomy and routing rules for Module 14.1 / 14.2."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import RoutingRule, TaxonomyVersion

DEFAULT_SPLIT_RULES = ["but", "however", "although", "yet", "except", "though", "whereas", "lekin", "magar"]

DEFAULT_THEMES = [
    {
        "theme_id": "delivery",
        "name": "Delivery",
        "sub_aspects": ["speed", "courier", "lateness", "shipping"],
        "synonyms": [
            "delivery", "delivered", "courier", "shipping", "shipped",
            "arrived", "late", "delay", "delayed", "fast delivery", "on time",
        ],
        "exclusions": [],
    },
    {
        "theme_id": "product_quality",
        "name": "Product Quality",
        "sub_aspects": ["defect", "durability", "zipper", "material"],
        "synonyms": [
            "zip", "zipper", "broke", "broken", "quality", "defect", "defective",
            "failed", "faulty", "jacket", "headphones", "shoes", "sneakers", "boots",
            "shirt", "laptop", "phone", "speaker", "mug", "backpack", "earbuds",
            "product", "material", "stitching", "fabric", "durable", "cheap", "strap",
            "sound", "audio", "clarity", "bass", "battery", "warm", "sturdy", "build",
            "purchase", "recommend", "experience", "happy", "terrible", "amazing",
            "awful", "overall",
        ],
        "exclusions": [],
    },
    {
        "theme_id": "sizing_fit",
        "name": "Sizing / Fit",
        "sub_aspects": ["size", "fit", "comfort"],
        "synonyms": ["size", "sizing", "fit", "fits", "tight", "loose", "small", "large", "comfortable", "comfort", "uncomfortable"],
        "exclusions": [],
    },
    {
        "theme_id": "pricing",
        "name": "Pricing",
        "sub_aspects": ["price", "value"],
        "synonyms": ["price", "pricing", "expensive", "affordable", "overpriced", "cost", "value"],
        "exclusions": [],
    },
    {
        "theme_id": "billing_refund",
        "name": "Billing / Refund",
        "sub_aspects": ["refund", "charge", "invoice"],
        "synonyms": ["refund", "billing", "charged", "overcharged", "invoice", "payment", "money back"],
        "exclusions": [],
    },
    {
        "theme_id": "customer_support",
        "name": "Customer Support",
        "sub_aspects": ["response", "help", "agent"],
        "synonyms": ["support", "agent", "service", "helpdesk", "representative", "customer care", "staff"],
        "exclusions": [],
    },
    {
        "theme_id": "packaging",
        "name": "Packaging",
        "sub_aspects": ["box", "damage", "parcel"],
        "synonyms": ["packaging", "package", "box", "wrapped", "parcel", "damaged box"],
        "exclusions": [],
    },
    {
        "theme_id": "website_app",
        "name": "Website / App",
        "sub_aspects": ["checkout", "app", "login"],
        "synonyms": ["website", "app", "checkout", "login", "site", "crash", "crashed", "bug", "cart"],
        "exclusions": [],
    },
    {
        "theme_id": "other",
        "name": "Other",
        "sub_aspects": [],
        "synonyms": [],
        "exclusions": [],
    },
]

DEFAULT_ROUTING = {
    "refund_request": "billing_queue",
    "billing_issue": "billing_queue",
    "delivery_issue": "logistics_queue",
    "delivery_delay": "logistics_queue",
    "product_defect": "product_queue",
    "bug_report": "product_queue",
    "feature_request": "product_queue",
    "praise": "cx_queue",
    "general_inquiry": "support_queue",
    "unknown": "support_queue",
    "other": "support_queue",
}


def serialize_taxonomy(row: TaxonomyVersion) -> dict:
    return {
        "id": str(row.id),
        "version": row.version,
        "themes": row.themes_json,
        "synonyms_json": row.synonyms_json,
        "regex_split_rules": row.regex_split_rules,
        "exclusions_json": row.exclusions_json,
        "active": row.active,
        "effective_at": row.effective_at.isoformat() if row.effective_at else None,
    }


def _synonyms_from_themes(themes: list[dict]) -> dict:
    return {theme["theme_id"]: list(theme.get("synonyms") or []) for theme in themes}


def _exclusions_from_themes(themes: list[dict]) -> dict:
    return {theme["theme_id"]: list(theme.get("exclusions") or []) for theme in themes}


def ensure_default_routing(db: Session, workspace_id: UUID, project_id: UUID) -> None:
    rows = {
        row.intent: row
        for row in db.scalars(
            select(RoutingRule).where(
                RoutingRule.workspace_id == workspace_id,
                RoutingRule.project_id == project_id,
            )
        )
    }
    for intent, queue in DEFAULT_ROUTING.items():
        if intent not in rows:
            db.add(
                RoutingRule(
                    workspace_id=workspace_id,
                    project_id=project_id,
                    intent=intent,
                    queue=queue,
                    active=True,
                )
            )


def ensure_default_taxonomy(db: Session, workspace_id: UUID, project_id: UUID) -> TaxonomyVersion:
    active = db.scalar(
        select(TaxonomyVersion).where(
            TaxonomyVersion.workspace_id == workspace_id,
            TaxonomyVersion.project_id == project_id,
            TaxonomyVersion.active.is_(True),
        )
    )
    if active:
        ensure_default_routing(db, workspace_id, project_id)
        return active
    latest = db.scalar(
        select(func.max(TaxonomyVersion.version)).where(
            TaxonomyVersion.workspace_id == workspace_id,
            TaxonomyVersion.project_id == project_id,
        )
    )
    row = TaxonomyVersion(
        workspace_id=workspace_id,
        project_id=project_id,
        version=(latest or 0) + 1,
        themes_json=DEFAULT_THEMES,
        synonyms_json=_synonyms_from_themes(DEFAULT_THEMES),
        regex_split_rules=DEFAULT_SPLIT_RULES,
        exclusions_json=_exclusions_from_themes(DEFAULT_THEMES),
        active=True,
        effective_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.flush()
    ensure_default_routing(db, workspace_id, project_id)
    return row


def list_taxonomies(db: Session, workspace_id: UUID, project_id: UUID) -> list[dict]:
    ensure_default_taxonomy(db, workspace_id, project_id)
    rows = list(
        db.scalars(
            select(TaxonomyVersion)
            .where(
                TaxonomyVersion.workspace_id == workspace_id,
                TaxonomyVersion.project_id == project_id,
            )
            .order_by(TaxonomyVersion.version.desc())
        )
    )
    return [serialize_taxonomy(row) for row in rows]


def _merge_default_theme_terms(row: TaxonomyVersion) -> None:
    defaults = {theme["theme_id"]: theme for theme in DEFAULT_THEMES}
    themes = []
    changed = False
    for theme in row.themes_json or []:
        current = dict(theme)
        default = defaults.get(current.get("theme_id"))
        if default:
            synonyms = list(current.get("synonyms") or [])
            for term in default.get("synonyms") or []:
                if term not in synonyms:
                    synonyms.append(term)
                    changed = True
            current["synonyms"] = synonyms
        themes.append(current)
    if changed:
        row.themes_json = themes
        row.synonyms_json = _synonyms_from_themes(themes)


def get_active_taxonomy(db: Session, workspace_id: UUID, project_id: UUID) -> TaxonomyVersion:
    row = ensure_default_taxonomy(db, workspace_id, project_id)
    _merge_default_theme_terms(row)
    db.flush()
    return row


def create_taxonomy_version(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    themes: list[dict] | None,
    synonyms_json: dict | None,
    regex_split_rules: list[str] | None,
    exclusions_json: dict | None,
    activate: bool,
) -> TaxonomyVersion:
    current = ensure_default_taxonomy(db, workspace_id, project_id)
    latest = db.scalar(
        select(func.max(TaxonomyVersion.version)).where(
            TaxonomyVersion.workspace_id == workspace_id,
            TaxonomyVersion.project_id == project_id,
        )
    )
    theme_rows = themes or current.themes_json
    row = TaxonomyVersion(
        workspace_id=workspace_id,
        project_id=project_id,
        version=(latest or 0) + 1,
        themes_json=theme_rows,
        synonyms_json=synonyms_json or _synonyms_from_themes(theme_rows),
        regex_split_rules=regex_split_rules or current.regex_split_rules or DEFAULT_SPLIT_RULES,
        exclusions_json=exclusions_json or _exclusions_from_themes(theme_rows),
        active=False,
        effective_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.flush()
    if activate:
        activate_taxonomy(db, workspace_id, project_id, row.version)
        db.refresh(row)
    return row


def activate_taxonomy(db: Session, workspace_id: UUID, project_id: UUID, version: int) -> TaxonomyVersion:
    rows = list(
        db.scalars(
            select(TaxonomyVersion).where(
                TaxonomyVersion.workspace_id == workspace_id,
                TaxonomyVersion.project_id == project_id,
            )
        )
    )
    target = next((row for row in rows if row.version == version), None)
    if target is None:
        raise KeyError("taxonomy version not found")
    for row in rows:
        if row.active and row.version != version:
            row.active = False
    db.flush()
    target.active = True
    target.effective_at = datetime.now(timezone.utc)
    db.flush()
    return target
