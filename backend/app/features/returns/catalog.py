"""Module 13.5 Multi-Brand Product Categories, SKU Catalog, Aliases, Unmapped Links & Rollups."""

from __future__ import annotations

import re
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    AspectLabel,
    EligibleOrderCohort,
    FeedbackItem,
    FeedbackProductLink,
    ProductCatalogSku,
    ProductCategory,
    ProductOrderCohort,
    ProductReturn,
)

# Seeded default categories across BOTH physical products and services
DEFAULT_CATEGORIES: list[tuple[str, str, str]] = [
    ("Outerwear & Jackets", "physical_product", "Coats, jackets, hoodies, winterwear"),
    ("Footwear", "physical_product", "Shoes, sneakers, boots, sandals"),
    ("Electronics & Audio", "physical_product", "Headphones, earbuds, laptops, phones, chargers, speakers"),
    ("Apparel", "physical_product", "Shirts, pants, jeans, dresses, knitwear"),
    ("Accessories", "physical_product", "Bags, backpacks, belts, watches, hats"),
    ("Home & Living", "physical_product", "Home goods, kitchen, mugs, bedding, decor"),
    ("Uncategorized", "physical_product", "Products not yet assigned to a specific category"),
    ("Delivery & Logistics", "service", "Shipping speed, courier handling, tracking, delivery accuracy"),
    ("Customer Support", "service", "Support agents, response time, issue resolution"),
    ("Billing & Refunds", "service", "Invoicing, payments, charges, refund processing"),
    ("Store & App Experience", "service", "Website, mobile app, checkout, login, navigation"),
]

_CATEGORY_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("Outerwear & Jackets", ("jacket", "jkt", "coat", "parka", "hoodie", "outerwear", "blazer", "windbreaker", "puffer")),
    ("Footwear", ("shoe", "shoes", "sneaker", "sneakers", "snk", "boot", "boots", "sandal", "loafer", "heel", "footwear", "slipper")),
    (
        "Electronics & Audio",
        ("headphone", "headphones", "hdp", "earbud", "earbuds", "audio", "speaker", "spk", "laptop", "phone", "tablet", "charger", "cable", "battery", "camera", "keyboard", "mouse", "elec", "tech"),
    ),
    ("Apparel", ("shirt", "tshirt", "t-shirt", "jeans", "pants", "trouser", "dress", "sweater", "apparel", "skirt", "polo")),
    ("Accessories", ("bag", "backpack", "bpk", "wallet", "belt", "watch", "hat", "cap", "sunglass", "scarf", "accessory", "acc-")),
    ("Home & Living", ("mug", "lamp", "pillow", "blanket", "chair", "table", "kitchen", "home", "bottle", "decor", "thermal")),
]


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    return slug or "uncategorized"


def normalize_sku(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = str(raw).strip().upper()
    return cleaned or None


def normalize_aliases(raw: list[str] | str | None) -> list[str]:
    if raw is None:
        return []
    items: list[str] = []
    if isinstance(raw, str):
        items = [part.strip() for part in re.split(r"[,;]+", raw)]
    elif isinstance(raw, (list, tuple, set)):
        items = [str(part).strip() for part in raw if part is not None]
    out: list[str] = []
    seen: set[str] = set()
    for val in items:
        low = val.lower()
        if low and low not in seen:
            seen.add(low)
            out.append(low)
    return out


def infer_category_name(
    sku: str | None = None,
    product_name: str | None = None,
    text_hint: str | None = None,
) -> str:
    hay = " ".join(part for part in (sku, product_name, text_hint) if part).lower()
    for cat_name, keywords in _CATEGORY_KEYWORDS:
        if any(kw in hay for kw in keywords):
            return cat_name
    return "Uncategorized"


def ensure_default_categories(db: Session, workspace_id: UUID, project_id: UUID) -> dict[str, ProductCategory]:
    existing = list(
        db.scalars(
            select(ProductCategory).where(
                ProductCategory.workspace_id == workspace_id,
                ProductCategory.project_id == project_id,
            )
        )
    )
    by_slug = {row.slug: row for row in existing}
    added = False
    for name, off_type, desc in DEFAULT_CATEGORIES:
        slug = slugify(name)
        if slug not in by_slug:
            row = ProductCategory(
                workspace_id=workspace_id,
                project_id=project_id,
                name=name,
                slug=slug,
                offering_type=off_type,
                description=desc,
            )
            db.add(row)
            by_slug[slug] = row
            added = True
        else:
            if not by_slug[slug].offering_type:
                by_slug[slug].offering_type = off_type
    if added:
        db.flush()
    return by_slug


def get_or_create_category(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    *,
    category_id: UUID | None = None,
    category_name: str | None = None,
    offering_type: str = "physical_product",
    description: str | None = None,
) -> ProductCategory:
    by_slug = ensure_default_categories(db, workspace_id, project_id)
    if category_id is not None:
        found = db.get(ProductCategory, category_id)
        if found and found.workspace_id == workspace_id and found.project_id == project_id:
            return found
    clean_name = (category_name or "").strip()
    if clean_name:
        slug = slugify(clean_name)
        if slug in by_slug:
            return by_slug[slug]
        safe_off = offering_type if offering_type in {"physical_product", "service"} else "physical_product"
        row = ProductCategory(
            workspace_id=workspace_id,
            project_id=project_id,
            name=clean_name,
            slug=slug,
            offering_type=safe_off,
            description=description,
        )
        db.add(row)
        db.flush()
        return row
    return by_slug["uncategorized"]


def resolve_or_register_sku(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    *,
    sku: str | None,
    product_name: str | None = None,
    category_id: UUID | None = None,
    category_name: str | None = None,
    brand: str | None = None,
    company_name: str | None = None,
    aliases: list[str] | str | None = None,
    variant: str | None = None,
    size: str | None = None,
    defect_codes: list[str] | None = None,
    text_hint: str | None = None,
    overwrite_existing: bool = False,
) -> ProductCatalogSku | None:
    norm_sku = normalize_sku(sku)
    if not norm_sku:
        return None

    clean_brand = (brand or company_name or "").strip() or None
    clean_aliases = normalize_aliases(aliases) if aliases is not None else None

    existing = db.scalar(
        select(ProductCatalogSku)
        .where(
            ProductCatalogSku.workspace_id == workspace_id,
            ProductCatalogSku.project_id == project_id,
            func.upper(ProductCatalogSku.sku) == norm_sku,
        )
        .order_by(ProductCatalogSku.created_at.asc())
        .limit(1)
    )

    explicit_cat = category_id is not None or bool((category_name or "").strip())
    if existing is not None:
        if product_name and (overwrite_existing or not existing.product_name):
            existing.product_name = product_name.strip()
        if clean_brand and (overwrite_existing or not existing.brand):
            existing.brand = clean_brand
            existing.company_name = clean_brand
        if clean_aliases is not None:
            if overwrite_existing:
                existing.aliases = clean_aliases
            else:
                merged = normalize_aliases(list(existing.aliases or []) + clean_aliases)
                existing.aliases = merged
        if variant and (overwrite_existing or not existing.variant):
            existing.variant = variant.strip()
        if size and (overwrite_existing or not existing.size):
            existing.size = size.strip()
        if defect_codes is not None and (overwrite_existing or not existing.defect_codes):
            existing.defect_codes = [str(c).strip() for c in defect_codes if str(c).strip()]
        if explicit_cat and (overwrite_existing or not existing.category_id or existing.category_name == "Uncategorized"):
            cat = get_or_create_category(
                db,
                workspace_id,
                project_id,
                category_id=category_id,
                category_name=category_name,
            )
            existing.category_id = cat.id
            existing.category_name = cat.name
        elif not existing.category_id:
            inferred = infer_category_name(norm_sku, existing.product_name or product_name, text_hint)
            cat = get_or_create_category(db, workspace_id, project_id, category_name=inferred)
            existing.category_id = cat.id
            existing.category_name = cat.name
        db.flush()
        return existing

    chosen_cat_name = (category_name or "").strip() or infer_category_name(norm_sku, product_name, text_hint)
    cat = get_or_create_category(
        db,
        workspace_id,
        project_id,
        category_id=category_id,
        category_name=chosen_cat_name,
    )
    row = ProductCatalogSku(
        workspace_id=workspace_id,
        project_id=project_id,
        sku=norm_sku,
        product_name=(product_name or "").strip() or None,
        category_id=cat.id,
        category_name=cat.name,
        brand=clean_brand,
        company_name=clean_brand,
        aliases=clean_aliases or [],
        variant=(variant or "").strip() or None,
        size=(size or "").strip() or None,
        defect_codes=[str(c).strip() for c in (defect_codes or []) if str(c).strip()],
        active=True,
    )
    db.add(row)
    db.flush()
    return row


def list_categories(db: Session, workspace_id: UUID, project_id: UUID) -> list[dict]:
    ensure_default_categories(db, workspace_id, project_id)
    cats = list(
        db.scalars(
            select(ProductCategory)
            .where(
                ProductCategory.workspace_id == workspace_id,
                ProductCategory.project_id == project_id,
            )
            .order_by(ProductCategory.offering_type.asc(), ProductCategory.name.asc())
        )
    )
    skus = list(
        db.scalars(
            select(ProductCatalogSku).where(
                ProductCatalogSku.workspace_id == workspace_id,
                ProductCatalogSku.project_id == project_id,
                ProductCatalogSku.active.is_(True),
            )
        )
    )
    sku_counts: dict[UUID, int] = {}
    for s in skus:
        if s.category_id:
            sku_counts[s.category_id] = sku_counts.get(s.category_id, 0) + 1
    return [
        {
            "id": str(c.id),
            "name": c.name,
            "slug": c.slug,
            "offering_type": c.offering_type or "physical_product",
            "description": c.description,
            "sku_count": sku_counts.get(c.id, 0),
        }
        for c in cats
    ]


def list_catalog_skus(db: Session, workspace_id: UUID, project_id: UUID) -> list[dict]:
    ensure_default_categories(db, workspace_id, project_id)
    cats = {
        c.id: c
        for c in db.scalars(
            select(ProductCategory).where(
                ProductCategory.workspace_id == workspace_id,
                ProductCategory.project_id == project_id,
            )
        )
    }
    skus = list(
        db.scalars(
            select(ProductCatalogSku)
            .where(
                ProductCatalogSku.workspace_id == workspace_id,
                ProductCatalogSku.project_id == project_id,
            )
            .order_by(ProductCatalogSku.sku.asc())
        )
    )
    return [
        {
            "id": str(s.id),
            "sku": s.sku,
            "product_name": s.product_name,
            "category_id": str(s.category_id) if s.category_id else None,
            "category_name": (cats[s.category_id].name if s.category_id in cats else s.category_name) or "Uncategorized",
            "brand": s.brand or s.company_name,
            "company_name": s.company_name or s.brand,
            "aliases": list(s.aliases or []),
            "variant": s.variant,
            "size": s.size,
            "defect_codes": s.defect_codes or [],
            "active": s.active,
        }
        for s in skus
    ]


def build_sku_lookup(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
) -> tuple[dict[UUID, dict], dict[str, dict]]:
    """Build fast in-memory lookup maps by catalog_sku_id and UPPER(sku) -> catalog info."""
    cats = {
        c.id: c
        for c in db.scalars(
            select(ProductCategory).where(
                ProductCategory.workspace_id == workspace_id,
                ProductCategory.project_id == project_id,
            )
        )
    }
    by_id: dict[UUID, dict] = {}
    by_code: dict[str, dict] = {}
    for row in db.scalars(
        select(ProductCatalogSku).where(
            ProductCatalogSku.workspace_id == workspace_id,
            ProductCatalogSku.project_id == project_id,
        )
    ):
        cat_obj = cats.get(row.category_id) if row.category_id else None
        info = {
            "catalog_sku_id": str(row.id),
            "product_sku": row.sku,
            "product_name": row.product_name,
            "category_id": str(row.category_id) if row.category_id else None,
            "category_name": (cat_obj.name if cat_obj else row.category_name) or "Uncategorized",
            "offering_type": (cat_obj.offering_type if cat_obj else "physical_product"),
            "brand": row.brand or row.company_name,
            "company_name": row.company_name or row.brand,
            "aliases": list(row.aliases or []),
        }
        by_id[row.id] = info
        by_code.setdefault(row.sku.upper(), info)
    return by_id, by_code


def map_unmapped_link(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    link_id: UUID,
    sku_id: UUID | None = None,
    new_sku: str | None = None,
    product_name: str | None = None,
    brand: str | None = None,
    category_id: UUID | None = None,
    category_name: str | None = None,
    add_as_alias: bool = True,
) -> dict:
    """One-click map an unmapped raw_product_mention link to an existing or newly created SKU."""
    link = db.get(FeedbackProductLink, link_id)
    if link is None or link.workspace_id != workspace_id or link.project_id != project_id:
        raise KeyError("Product link not found")

    target_sku: ProductCatalogSku | None = None
    if sku_id is not None:
        target_sku = db.get(ProductCatalogSku, sku_id)
        if target_sku is None or target_sku.workspace_id != workspace_id or target_sku.project_id != project_id:
            raise KeyError("Target SKU not found")
    elif new_sku and new_sku.strip():
        target_sku = resolve_or_register_sku(
            db,
            workspace_id,
            project_id,
            sku=new_sku.strip(),
            product_name=product_name or link.raw_product_mention,
            brand=brand,
            category_id=category_id,
            category_name=category_name,
            aliases=[link.raw_product_mention] if (add_as_alias and link.raw_product_mention) else None,
            overwrite_existing=True,
        )
    else:
        raise ValueError("Provide either sku_id or new_sku")

    assert target_sku is not None

    if add_as_alias and link.raw_product_mention:
        merged_aliases = normalize_aliases(list(target_sku.aliases or []) + [link.raw_product_mention])
        target_sku.aliases = merged_aliases

    # Check if feedback already has a link to target_sku (avoid partial unique violation)
    duplicate = db.scalar(
        select(FeedbackProductLink).where(
            FeedbackProductLink.feedback_id == link.feedback_id,
            FeedbackProductLink.sku_id == target_sku.id,
            FeedbackProductLink.id != link.id,
        )
    )
    if duplicate is not None:
        db.delete(link)
        active_link = duplicate
        active_link.match_source = "manual_override"
        active_link.confidence = 1.0
    else:
        link.sku_id = target_sku.id
        link.sku_code = target_sku.sku
        link.match_source = "manual_override"
        link.confidence = 1.0
        active_link = link

    # Sync primary SKU on feedback_items if not yet set & bind unattributed product aspects
    item = db.get(FeedbackItem, active_link.feedback_id)
    if item is not None:
        if item.catalog_sku_id is None:
            item.catalog_sku_id = target_sku.id
            item.product_sku = target_sku.sku
        if item.offering_type == "general_brand":
            item.offering_type = "physical_product"
        elif item.offering_type == "service":
            item.offering_type = "mixed"
        for lbl in db.scalars(
            select(AspectLabel).where(
                AspectLabel.feedback_id == item.id,
                AspectLabel.sku_id.is_(None),
                AspectLabel.theme_id.in_(("product_quality", "sizing_fit", "pricing", "other")),
            )
        ):
            lbl.sku_id = target_sku.id
            lbl.product_ref = target_sku.sku

    db.flush()

    from app.features.catalog.resolver import invalidate_catalog_matcher

    invalidate_catalog_matcher(workspace_id, project_id)

    return {
        "link_id": str(active_link.id),
        "feedback_id": str(active_link.feedback_id),
        "sku_id": str(target_sku.id),
        "sku_code": target_sku.sku,
        "product_name": target_sku.product_name,
        "brand": target_sku.brand or target_sku.company_name,
        "category_name": target_sku.category_name or "Uncategorized",
        "aliases": list(target_sku.aliases or []),
        "match_source": active_link.match_source,
        "confidence": float(active_link.confidence or 1.0),
    }


def _sku_sentiment_for_feedback(item: FeedbackItem, sku_id: UUID | None, item_labels: list[AspectLabel]) -> str:
    """Derive sentiment for a specific SKU on a feedback from THAT SKU's bound aspects (no cross-pollution!)."""
    if sku_id is not None and item_labels:
        bound = [lbl for lbl in item_labels if lbl.sku_id == sku_id]
        if bound:
            pols = {lbl.polarity for lbl in bound if lbl.polarity in {"positive", "negative", "neutral", "mixed"}}
            if "positive" in pols and "negative" in pols:
                return "mixed"
            if "negative" in pols:
                return "negative"
            if "positive" in pols:
                return "positive"
            if "mixed" in pols:
                return "mixed"
            return "neutral"
    return (item.overall_sentiment or "neutral").lower()


def product_category_rollup(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    *,
    dataset_type: str = "owned",
    brand: str | None = None,
) -> dict:
    """Group strictly owned (default) feedback & returns by Offering Type -> Category -> Brand -> SKU -> Feedbacks.

    Uses `feedback_product_links` (M:N) and `aspect_labels.sku_id` so multi-product reviews
    never pollute one product's sentiment with another product's clause!
    """
    ensure_default_categories(db, workspace_id, project_id)
    cats = {
        c.id: c
        for c in db.scalars(
            select(ProductCategory)
            .where(
                ProductCategory.workspace_id == workspace_id,
                ProductCategory.project_id == project_id,
            )
            .order_by(ProductCategory.name.asc())
        )
    }
    skus = list(
        db.scalars(
            select(ProductCatalogSku)
            .where(
                ProductCatalogSku.workspace_id == workspace_id,
                ProductCatalogSku.project_id == project_id,
                ProductCatalogSku.active.is_(True),
            )
            .order_by(ProductCatalogSku.sku.asc())
        )
    )
    by_id, by_code = build_sku_lookup(db, workspace_id, project_id)

    items = list(
        db.scalars(
            select(FeedbackItem)
            .where(
                FeedbackItem.workspace_id == workspace_id,
                FeedbackItem.project_id == project_id,
                FeedbackItem.status == "accepted",
                FeedbackItem.dataset_type == dataset_type,
            )
            .order_by(FeedbackItem.created_at.desc())
        )
    )
    items_by_id = {it.id: it for it in items}
    item_ids = list(items_by_id.keys())

    labels_by_item: dict[UUID, list[AspectLabel]] = {}
    if item_ids:
        for lbl in db.scalars(
            select(AspectLabel).where(
                AspectLabel.workspace_id == workspace_id,
                AspectLabel.feedback_id.in_(item_ids),
            )
        ):
            labels_by_item.setdefault(lbl.feedback_id, []).append(lbl)

    links_rows: list[FeedbackProductLink] = []
    if item_ids:
        links_rows = list(
            db.scalars(
                select(FeedbackProductLink).where(
                    FeedbackProductLink.workspace_id == workspace_id,
                    FeedbackProductLink.feedback_id.in_(item_ids),
                )
            )
        )

    returns = list(
        db.scalars(
            select(ProductReturn).where(
                ProductReturn.workspace_id == workspace_id,
                ProductReturn.project_id == project_id,
                ProductReturn.dataset_type == "owned",
            )
        )
    ) if dataset_type == "owned" else []

    # Merge both product_order_cohorts (new) and eligible_order_cohorts (legacy) denominators cleanly
    new_cohorts = list(
        db.scalars(
            select(ProductOrderCohort).where(
                ProductOrderCohort.workspace_id == workspace_id,
                ProductOrderCohort.project_id == project_id,
            )
        )
    )
    legacy_cohorts = list(
        db.scalars(
            select(EligibleOrderCohort).where(
                EligibleOrderCohort.workspace_id == workspace_id,
                EligibleOrderCohort.project_id == project_id,
            )
        )
    )

    returns_by_sku: dict[str, list[ProductReturn]] = {}
    for r in returns:
        if r.sku:
            returns_by_sku.setdefault(r.sku.upper(), []).append(r)

    eligible_by_sku: dict[str, int] = {}
    has_cohort_sku: set[str] = set()
    for ch in new_cohorts:
        info = by_id.get(ch.sku_id)
        if info:
            code = info["product_sku"].upper()
            has_cohort_sku.add(code)
            eligible_by_sku[code] = eligible_by_sku.get(code, 0) + int(ch.eligible_orders)
    for ch in legacy_cohorts:
        if ch.sku and ch.eligible_orders is not None:
            code = ch.sku.upper()
            has_cohort_sku.add(code)
            eligible_by_sku[code] = eligible_by_sku.get(code, 0) + int(ch.eligible_orders)

    # Offering-type counts across owned dataset
    offering_counts = {"physical_product": 0, "service": 0, "mixed": 0, "general_brand": 0}
    for it in items:
        ot = it.offering_type or "general_brand"
        offering_counts[ot if ot in offering_counts else "general_brand"] += 1

    # Map feedbacks to SKUs using M:N feedback_product_links (plus fallback to legacy product_sku column)
    feedbacks_by_sku: dict[str, list[tuple[FeedbackItem, UUID | None, str]]] = {}
    linked_fb_ids: set[UUID] = set()
    unmapped_mentions: list[dict] = []

    for lnk in links_rows:
        it = items_by_id.get(lnk.feedback_id)
        if it is None:
            continue
        if lnk.sku_id is not None:
            info = by_id.get(lnk.sku_id)
            code = (info["product_sku"] if info else lnk.sku_code or "").upper()
            if code:
                feedbacks_by_sku.setdefault(code, []).append((it, lnk.sku_id, lnk.match_source))
                linked_fb_ids.add(it.id)
        elif lnk.raw_product_mention:
            unmapped_mentions.append(
                {
                    "link_id": str(lnk.id),
                    "feedback_id": str(it.id),
                    "raw_product_mention": lnk.raw_product_mention,
                    "match_source": lnk.match_source,
                    "confidence": float(lnk.confidence or 0),
                    "redacted_original": it.redacted_original,
                    "overall_sentiment": it.overall_sentiment or "neutral",
                }
            )
            linked_fb_ids.add(it.id)

    for it in items:
        if it.id in linked_fb_ids:
            continue
        code = normalize_sku(it.product_sku or (it.metadata_json or {}).get("product_sku"))
        if code:
            feedbacks_by_sku.setdefault(code, []).append((it, it.catalog_sku_id, "explicit_input"))
            linked_fb_ids.add(it.id)

    unassigned_count = sum(1 for it in items if it.id not in linked_fb_ids)

    sku_entries: dict[str, dict] = {}
    for s in skus:
        code = s.sku.upper()
        if code in sku_entries:
            continue
        s_brand = s.brand or s.company_name or "Unassigned Brand"
        if brand and s_brand.lower() != brand.strip().lower():
            continue
        cat_obj = cats.get(s.category_id) if s.category_id else None
        cat_name = (cat_obj.name if cat_obj else s.category_name) or "Uncategorized"
        sku_entries[code] = {
            "id": str(s.id),
            "_uuid": s.id,
            "sku": s.sku,
            "product_name": s.product_name,
            "category_id": str(s.category_id) if s.category_id else None,
            "category_name": cat_name,
            "offering_type": (cat_obj.offering_type if cat_obj else "physical_product"),
            "brand": s.brand or s.company_name,
            "company_name": s.company_name or s.brand,
            "aliases": list(s.aliases or []),
            "variant": s.variant,
            "size": s.size,
            "defect_codes": list(s.defect_codes or []),
        }

    for code in set(feedbacks_by_sku.keys()) | set(returns_by_sku.keys()):
        if code not in sku_entries:
            info = by_code.get(code)
            s_brand = (info["brand"] if info else None) or "Unassigned Brand"
            if brand and s_brand.lower() != brand.strip().lower():
                continue
            sku_entries[code] = {
                "id": info["catalog_sku_id"] if info else None,
                "_uuid": UUID(info["catalog_sku_id"]) if (info and info.get("catalog_sku_id")) else None,
                "sku": code,
                "product_name": info["product_name"] if info else None,
                "category_id": info["category_id"] if info else None,
                "category_name": info["category_name"] if info else "Uncategorized",
                "offering_type": info["offering_type"] if info else "physical_product",
                "brand": info["brand"] if info else None,
                "company_name": info["company_name"] if info else None,
                "aliases": info["aliases"] if info else [],
                "variant": None,
                "size": None,
                "defect_codes": [],
            }

    categories_map: dict[str, dict] = {}
    for cat in cats.values():
        categories_map[cat.name] = {
            "category_id": str(cat.id),
            "category_name": cat.name,
            "offering_type": cat.offering_type or "physical_product",
            "description": cat.description,
            "sku_count": 0,
            "feedback_count": 0,
            "_fb_ids": set(),
            "sentiment_split": {"positive": 0, "negative": 0, "neutral": 0, "mixed": 0},
            "top_aspects": {},
            "defect_tags": {},
            "returned_orders": 0,
            "eligible_orders": 0,
            "_has_cohort": False,
            "skus": [],
            "_brands": {},
        }

    for code, meta in sorted(sku_entries.items()):
        sku_uuid: UUID | None = meta.pop("_uuid")
        sku_tuples = feedbacks_by_sku.get(code, [])
        # Deduplicate feedbacks per SKU cleanly
        seen_fb: set[UUID] = set()
        sku_items_dedup: list[tuple[FeedbackItem, UUID | None, str]] = []
        for it, sid, msrc in sku_tuples:
            if it.id not in seen_fb:
                seen_fb.add(it.id)
                sku_items_dedup.append((it, sid or sku_uuid, msrc))

        sku_returns = returns_by_sku.get(code, [])
        split = {"positive": 0, "negative": 0, "neutral": 0, "mixed": 0}
        aspect_counts: dict[str, int] = {}
        defect_counts: dict[str, int] = {}
        fb_summaries: list[dict] = []

        for it, sid, msrc in sku_items_dedup:
            it_labels = labels_by_item.get(it.id, [])
            pol = _sku_sentiment_for_feedback(it, sid, it_labels)
            if pol not in split:
                pol = "neutral"
            split[pol] += 1
            relevant_labels = [l for l in it_labels if sid is not None and l.sku_id == sid] or it_labels
            for lbl in relevant_labels:
                aspect_counts[lbl.theme_id] = aspect_counts.get(lbl.theme_id, 0) + 1
            fb_summaries.append(
                {
                    "id": str(it.id),
                    "external_id": it.external_id,
                    "redacted_original": it.redacted_original,
                    "overall_sentiment": it.overall_sentiment or "neutral",
                    "sku_sentiment": pol,
                    "offering_type": it.offering_type,
                    "record_type": it.record_type,
                    "match_source": msrc,
                    "analysis_tier": it.analysis_tier,
                    "analysis_status": it.analysis_status,
                    "created_at": it.created_at.isoformat() if it.created_at else None,
                }
            )

        for r in sku_returns:
            if r.defect_code:
                defect_counts[r.defect_code] = defect_counts.get(r.defect_code, 0) + 1

        ret_orders = len({r.order_id or str(r.id) for r in sku_returns})
        elig = eligible_by_sku.get(code, 0)
        has_ch = code in has_cohort_sku and elig > 0
        ret_rate = round(100.0 * ret_orders / elig, 2) if has_ch else None

        sku_payload = {
            **meta,
            "feedback_count": len(sku_items_dedup),
            "sentiment_split": split,
            "top_aspects": [
                {"theme_id": k, "count": v}
                for k, v in sorted(aspect_counts.items(), key=lambda x: x[1], reverse=True)[:5]
            ],
            "defect_tags": [
                {"defect_code": k, "count": v}
                for k, v in sorted(defect_counts.items(), key=lambda x: x[1], reverse=True)
            ],
            "returned_orders": ret_orders,
            "eligible_orders": elig if code in has_cohort_sku else None,
            "return_rate": ret_rate,
            "return_rate_pct": ret_rate,
            "return_rate_status": "ok" if ret_rate is not None else "Unavailable",
            "feedbacks": fb_summaries,
        }

        cat_name = meta["category_name"] or "Uncategorized"
        if cat_name not in categories_map:
            categories_map[cat_name] = {
                "category_id": meta["category_id"],
                "category_name": cat_name,
                "offering_type": meta["offering_type"] or "physical_product",
                "description": None,
                "sku_count": 0,
                "feedback_count": 0,
                "_fb_ids": set(),
                "sentiment_split": {"positive": 0, "negative": 0, "neutral": 0, "mixed": 0},
                "top_aspects": {},
                "defect_tags": {},
                "returned_orders": 0,
                "eligible_orders": 0,
                "_has_cohort": False,
                "skus": [],
                "_brands": {},
            }
        bucket = categories_map[cat_name]
        bucket["skus"].append(sku_payload)
        bucket["sku_count"] += 1
        for it, _, _ in sku_items_dedup:
            bucket["_fb_ids"].add(it.id)
        for k, v in split.items():
            bucket["sentiment_split"][k] += v
        for k, v in aspect_counts.items():
            bucket["top_aspects"][k] = bucket["top_aspects"].get(k, 0) + v
        for k, v in defect_counts.items():
            bucket["defect_tags"][k] = bucket["defect_tags"].get(k, 0) + v
        bucket["returned_orders"] += ret_orders
        if code in has_cohort_sku:
            bucket["_has_cohort"] = True
            bucket["eligible_orders"] += elig

        b_name = meta["brand"] or "Unassigned Brand"
        brand_bucket = bucket["_brands"].setdefault(
            b_name,
            {
                "brand": b_name,
                "sku_count": 0,
                "feedback_count": 0,
                "sentiment_split": {"positive": 0, "negative": 0, "neutral": 0, "mixed": 0},
                "skus": [],
            },
        )
        brand_bucket["skus"].append(sku_payload)
        brand_bucket["sku_count"] += 1
        brand_bucket["feedback_count"] += len(sku_items_dedup)
        for k, v in split.items():
            brand_bucket["sentiment_split"][k] += v

    categories_out = []
    for bucket in categories_map.values():
        has_ch = bucket.pop("_has_cohort")
        fb_ids = bucket.pop("_fb_ids")
        brands_map = bucket.pop("_brands")
        bucket["feedback_count"] = len(fb_ids)
        elig = bucket["eligible_orders"]
        ret_rate = round(100.0 * bucket["returned_orders"] / elig, 2) if (has_ch and elig > 0) else None
        bucket["eligible_orders"] = elig if has_ch else None
        bucket["return_rate"] = ret_rate
        bucket["return_rate_pct"] = ret_rate
        bucket["return_rate_status"] = "ok" if ret_rate is not None else "Unavailable"
        bucket["top_aspects"] = [
            {"theme_id": k, "count": v}
            for k, v in sorted(bucket["top_aspects"].items(), key=lambda x: x[1], reverse=True)[:5]
        ]
        bucket["defect_tags"] = [
            {"defect_code": k, "count": v}
            for k, v in sorted(bucket["defect_tags"].items(), key=lambda x: x[1], reverse=True)
        ]
        bucket["brands"] = sorted(brands_map.values(), key=lambda b: (-b["feedback_count"], b["brand"]))
        categories_out.append(bucket)

    categories_out.sort(key=lambda c: (-c["feedback_count"], -c["sku_count"], c["category_name"]))
    return {
        "dataset_type": dataset_type,
        "by_offering_type": offering_counts,
        "categories": categories_out,
        "unmapped_mentions": unmapped_mentions,
        "unassigned_feedback_count": unassigned_count,
        "total_skus": len(sku_entries),
    }
