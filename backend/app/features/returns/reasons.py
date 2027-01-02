"""Standard return-reason codes. Customer wording is never overwritten."""

from __future__ import annotations

import re

from app.features.catalog.resolver import infer_defect_code

REASON_CATEGORIES: dict[str, tuple[str, ...]] = {
    "defect": ("broken_zipper", "stitching_defect", "defective_hardware", "manufacturing_defect"),
    "fit": ("runs_small", "runs_large", "poor_fit", "uncomfortable_fit"),
    "damage": ("damaged_in_transit", "damaged_product", "damaged_packaging"),
    "wrong_item": ("wrong_product", "wrong_variant", "wrong_size"),
    "quality": ("poor_material_quality", "poor_durability"),
    "other": ("other", "unknown"),
}

CODE_TO_CATEGORY = {code: category for category, codes in REASON_CATEGORIES.items() for code in codes}

REASON_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("broken_zipper", (r"\bzip(?:per)?\b.*\b(broke|broken|stuck|failed|jammed|snapped)\b", r"\bbroken\s+zip(?:per)?\b")),
    ("stitching_defect", (r"\bstitch", r"\bseam\b", r"\bloose\s+thread")),
    ("defective_hardware", (r"\bhardware\b", r"\bbuckle\b", r"\bsnap\b", r"\bbutton\s+(broke|broken)")),
    ("manufacturing_defect", (r"\bmanufactur", r"\bfactory\s+defect", r"\bdefective\b")),
    ("runs_small", (r"\bruns?\s+(too\s+)?small\b", r"\btoo\s+(small|tight)\b")),
    ("runs_large", (r"\bruns?\s+(too\s+)?large\b", r"\btoo\s+(large|big|loose|baggy)\b")),
    ("uncomfortable_fit", (r"\buncomfortable\b", r"\bhurts?\b", r"\bpinch")),
    ("poor_fit", (r"\bpoor\s+fit\b", r"\bdoesn'?t\s+fit\b", r"\bdidn'?t\s+fit\b", r"\bfit\s+issue")),
    ("damaged_in_transit", (r"\bin\s+transit\b", r"\bshipping\s+damage", r"\barrived\s+damaged\b", r"\bcrushed\b")),
    ("damaged_packaging", (r"\bpackag", r"\bbox\s+(torn|crushed|damaged)")),
    ("damaged_product", (r"\bdamaged\b", r"\bbroken\s+on\s+arrival\b")),
    ("wrong_size", (r"\bwrong\s+size\b",)),
    ("wrong_variant", (r"\bwrong\s+(color|colour|variant|style)\b",)),
    ("wrong_product", (r"\bwrong\s+(item|product|order)\b", r"\bsent\s+(the\s+)?wrong\b")),
    ("poor_material_quality", (r"\bcheap\b", r"\bpoor\s+(material|quality)\b", r"\bbad\s+fabric\b")),
    ("poor_durability", (r"\bfell\s+apart\b", r"\bwore\s+out\b", r"\bdurab")),
]


def normalize_reason_code(raw: str | None) -> str | None:
    if not raw:
        return None
    token = re.sub(r"[^a-z0-9]+", "_", str(raw).strip().lower()).strip("_")
    if token in CODE_TO_CATEGORY:
        return token
    return None


def classify_return_reason(customer_reason: str | None, explicit_code: str | None = None) -> dict[str, str | None]:
    """Return normalized reason, category, and inferred defect without changing the original text."""
    original = (customer_reason or "").strip() or None
    code = normalize_reason_code(explicit_code) or normalize_reason_code(original)
    if code is None and original:
        lowered = original.lower()
        for candidate, patterns in REASON_RULES:
            if any(re.search(pat, lowered) for pat in patterns):
                code = candidate
                break
    if code is None:
        code = "unknown" if not original else "other"
    category = CODE_TO_CATEGORY.get(code, "other")
    inferred = None
    if category in {"defect", "damage", "fit", "quality"}:
        inferred = infer_defect_code(original) or (code if code in {
            "broken_zipper",
            "stitching_defect",
            "defective_hardware",
            "runs_small",
            "runs_large",
            "damaged_in_transit",
        } else None)
        if inferred == "material_quality":
            inferred = "poor_material_quality"
        if inferred == "wrong_item":
            inferred = None
    return {
        "customer_reason": original,
        "return_reason_code": code,
        "reason_category": category,
        "defect_code": inferred,
    }
