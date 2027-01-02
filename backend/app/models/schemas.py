"""Shared Pydantic v2 schemas for Modules 13 & 14."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

POLARITIES = {"positive", "negative", "neutral", "mixed", "uncertain"}
OVERALL_SENTIMENTS = {"positive", "negative", "neutral", "mixed"}
INTENTS = {
    "refund_request",
    "delivery_issue",
    "delivery_delay",
    "product_defect",
    "bug_report",
    "billing_issue",
    "feature_request",
    "praise",
    "general_inquiry",
    "unknown",
    "other",
}
TONES = {
    "frustrated",
    "frustration",
    "satisfied",
    "satisfaction",
    "urgent",
    "urgency",
    "angry",
    "confused",
    "confusion",
    "neutral",
    "unknown",
}
ALLOWED_ENTITY_TYPES = {
    "PERSON",
    "EMAIL",
    "PHONE",
    "CARD",
    "IBAN",
    "ORDER_ID",
    "ACCOUNT_ID",
    "CNIC",
    "SSN",
    "IP",
    "ADDRESS",
    "LOCATION",
    "HANDLE",
    "CUSTOM",
}


class CanonicalFeedbackRow(BaseModel):
    external_id: str = Field(min_length=1)
    text: str
    timestamp: datetime | None = None
    channel: str | None = None
    product_sku: str | None = None
    product_skus: list[str] = Field(default_factory=list)
    product_name: str | None = None
    brand: str | None = None
    category_name: str | None = None
    competitor_name: str | None = None
    dataset_type: str | None = None
    record_type: str | None = None
    region: str | None = None
    app_version: str | None = None
    agent_tier: str | None = None
    customer_tier: str | None = None
    lang: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)

    @field_validator("text")
    @classmethod
    def text_must_be_string(cls, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("text must be a string")
        return value

    @field_validator("lang")
    @classmethod
    def lang_normalize(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return value.strip().lower()[:16]


class RedactPreviewRequest(BaseModel):
    text: str = Field(min_length=1)


class PiiRuleIn(BaseModel):
    id: UUID | None = None
    name: str = Field(min_length=1)
    entity_type: str
    pattern: str = Field(min_length=1)
    enabled: bool = True
    project_scoped: bool = True


class PiiRulesPutRequest(BaseModel):
    rules: list[PiiRuleIn]


class VaultRevealRequest(BaseModel):
    token_id: UUID


class DeleteSubjectRequest(BaseModel):
    feedback_id: UUID | None = None
    token_id: UUID | None = None


class TranslateRequest(BaseModel):
    text: str = Field(min_length=1)


class ThemeIn(BaseModel):
    theme_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    sub_aspects: list[str] = Field(default_factory=list)
    synonyms: list[str] = Field(default_factory=list)
    exclusions: list[str] = Field(default_factory=list)


class TaxonomyCreateRequest(BaseModel):
    themes: list[ThemeIn] | None = None
    synonyms_json: dict[str, list[str]] | None = None
    regex_split_rules: list[str] | None = None
    exclusions_json: dict[str, list[str]] | None = None
    activate: bool = False


class ClassifyBatchRequest(BaseModel):
    feedback_ids: list[UUID] | None = None
    include_competitor: bool = False


class LabelOverrideRequest(BaseModel):
    theme_id: str | None = None
    polarity: str | None = None
    quote_text: str | None = None
    reason: str = Field(default="reviewer correction", min_length=1)

    @field_validator("polarity")
    @classmethod
    def polarity_known(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if value not in POLARITIES:
            raise ValueError("Unsupported polarity")
        return value


class SignalPatchRequest(BaseModel):
    stated_intent: str | None = None
    inferred_tone: str | None = None
    entities_json: list[dict[str, Any]] | None = None
    reason: str = Field(default="reviewer correction", min_length=1)

    @field_validator("stated_intent")
    @classmethod
    def intent_known(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if value not in INTENTS:
            raise ValueError("Unsupported intent")
        return value

    @field_validator("inferred_tone")
    @classmethod
    def tone_known(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if value not in TONES:
            raise ValueError("Unsupported tone")
        return value


class RoutingRuleIn(BaseModel):
    intent: str
    queue: str = Field(min_length=1)
    active: bool = True

    @field_validator("intent")
    @classmethod
    def intent_known(cls, value: str) -> str:
        if value not in INTENTS:
            raise ValueError("Unsupported intent")
        return value


class ThresholdUpdate(BaseModel):
    tau: float = Field(ge=0.0, le=1.0)


class RebuildRequest(BaseModel):
    theme_id: str | None = None
    lookback_days: int | None = Field(default=None, ge=1, le=365)
    algorithm: str | None = None


class RenameObservationRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1)
    lookback_days: int | None = Field(default=None, ge=1, le=365)
    reason: str = Field(default="observation update", min_length=1)


class LinkObservationRequest(BaseModel):
    feedback_id: UUID
    quote_text: str | None = None
    reason: str = Field(default="observation link", min_length=1)


class MergeObservationsRequest(BaseModel):
    source_id: UUID
    target_id: UUID
    reason: str = Field(default="observation merge", min_length=1)


class ExcludeSnippetRequest(BaseModel):
    feedback_id: UUID
    reason: str = Field(default="snippet excluded", min_length=1)


class LookbackRequest(BaseModel):
    lookback_days: int = Field(ge=1, le=365)
    reason: str = Field(default="lookback updated", min_length=1)


class RollbackRequest(BaseModel):
    reason: str = Field(default="rollback", min_length=1)
