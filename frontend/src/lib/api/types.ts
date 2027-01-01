export type SessionInfo = {
  user_id: string;
  email: string | null;
  workspace_id: string;
  project_id: string;
  workspace_name: string | null;
  project_name: string | null;
  full_access?: boolean;
};

export type AspectLabel = {
  id: string;
  feedback_id: string;
  theme_id: string;
  polarity: string;
  quote_text: string | null;
  sku_id?: string | null;
  product_ref?: string | null;
  tier?: string;
  confidence?: number | null;
  model_ver?: string;
  overridden?: boolean;
  override_reviewer_id?: string;
  override_at?: string | null;
  override_reason?: string | null;
  ai_polarity?: string;
  ai_theme_id?: string;
};

export type SignalData = {
  id?: string;
  feedback_id?: string;
  stated_intent: string;
  inferred_tone: string;
  suggested_queue: string | null;
  entities_json: { text: string; label?: string }[];
  intent_conf?: number | null;
  model_ver?: string;
  overridden?: boolean;
  override_reason?: string;
  override_reviewer_id?: string;
  override_at?: string | null;
  override_fields?: string[];
};

export type ProductLink = {
  id: string;
  sku_id: string | null;
  sku_code: string | null;
  product_name?: string | null;
  brand?: string | null;
  category_id?: string | null;
  category_name?: string | null;
  raw_product_mention?: string | null;
  match_source: string;
  confidence: number;
};

export type PipelineTrace = {
  final_status: string;
  analysis_tier: "LOCAL" | "LLM_API" | string;
  execution_mode: string;
  analyzed_by: string;
  overall_confidence?: number | null;
  local_precheck_confidence?: number | null;
  tau_threshold: number;
  was_escalated: boolean;
  escalation_reasons: string[];
  offering_type?: string | null;
  inferred_defect_code?: string | null;
  llm_error?: string | null;
  local_nlp?: {
    confidence: number;
    clauses: string[];
    tentative_overall_sentiment: string;
    tentative_aspects: { theme_id: string; polarity: string; quote: string; confidence?: number; product_ref?: string | null }[];
    tentative_intent: string;
    tentative_intent_confidence: number;
    tentative_tone: string;
    tentative_entities: { text: string; label?: string }[];
    execution_time_ms: number;
  } | null;
  llm_api?: {
    attempted: boolean;
    succeeded: boolean;
    provider: string | null;
    model: string | null;
    confidence?: number;
    overall_sentiment?: string;
    aspects?: { theme_id: string; polarity: string; quote: string; confidence?: number; product_ref?: string | null }[];
    intent?: string;
    tone?: string;
    entities?: { text: string; label?: string }[];
    latency_ms?: number;
    prompt_tokens?: number | null;
    completion_tokens?: number | null;
    error?: string | null;
  } | null;
  total_latency_ms?: number;
};

export type FeedbackItem = {
  id: string;
  external_id: string;
  source_id?: string;
  source_name?: string | null;
  detected_language?: string | null;
  lang: string | null;
  original_text?: string;
  redacted_original: string;
  translated_text?: string | null;
  english_text: string | null;
  is_translated?: boolean;
  was_translated?: boolean;
  translation_status: string | null;
  analysis_status: string;
  overall_sentiment?: string | null;
  overall_confidence?: number | null;
  analysis_tier?: string | null;
  pipeline_trace?: PipelineTrace | null;
  dataset_type: string;
  offering_type?: "physical_product" | "service" | "mixed" | "general_brand" | string;
  record_type?: "feedback" | "return" | string;
  competitor_name?: string | null;
  product_sku?: string | null;
  product_name?: string | null;
  brand?: string | null;
  category_id?: string | null;
  category_name?: string | null;
  product_links?: ProductLink[];
  observed_at?: string | null;
  created_at?: string | null;
  metadata?: Record<string, unknown>;
  labels?: AspectLabel[];
  signals?: SignalData | null;
};

export type SourceRow = {
  id: string;
  type: string;
  status: string;
  display_name: string | null;
  dataset_type?: string;
  file_name?: string | null;
  file_size?: number | null;
  file_path?: string | null;
  row_counts?: Record<string, number>;
  last_sync_at: string | null;
  revoked_at: string | null;
  created_at?: string | null;
};

export type ImportErrorRow = {
  id?: string;
  row_number: number | null;
  external_id: string | null;
  error_code: string;
  error_reason: string;
};

export type ThemeDriver = {
  phrase: string;
  unique_count: number;
  polarity: string;
};

export type ThemeCohortKpis = {
  association_only: boolean;
  owned_feedback_volume: number;
  theme_unique_count: number | null;
  owned_return_linked_count: number;
  eligible_orders: number | null;
  positive_share: number | null;
  negative_share: number | null;
  return_association_rate: number | null;
  dataset_type: string;
};

export type ThemeMetric = {
  theme_id: string;
  name: string;
  unique_count: number | null;
  sentiment_split: { positive: number; negative: number; neutral: number; mixed: number } | null;
  period_delta: { unique_count_delta: number | null; prior_unique_count: number | null } | null;
  status: string;
  window_start: string;
  window_end: string;
  positive_drivers?: ThemeDriver[] | null;
  negative_drivers?: ThemeDriver[] | null;
  cohort_kpis?: ThemeCohortKpis | null;
  observations?: ObservationRow[];
  quotes?: { feedback_id: string; quote_text: string; polarity: string; redacted_text: string; quote_start?: number | null; quote_end?: number | null }[];
};

export type ObservationRow = {
  id: string;
  requested_id?: string;
  aliased?: boolean;
  theme_id: string;
  title: string;
  status: string;
  lookback_days: number;
  unique_count: number;
  members?: { feedback_id: string; quote_text: string | null; excluded: boolean }[];
  evidence?: EvidenceRow[];
  merge_hints?: { observation_id: string; title: string; similarity: number }[];
  revisions?: RevisionRow[];
};

export type EvidenceRow = {
  feedback_id: string;
  quote_text: string | null;
  redacted_text: string | null;
  quote_start?: number | null;
  quote_end?: number | null;
  quote_verified?: boolean;
  dataset_type?: string;
};

export type HighlightRow = {
  id: string;
  theme_id: string;
  observation_id: string | null;
  title: string;
  unique_count: number | null;
  sentiment_split: Record<string, number>;
  period_delta: Record<string, number | null>;
  evidence_refs: EvidenceRow[];
  window_start: string | null;
  window_end: string | null;
};

export type RevisionRow = {
  id: string;
  action: string;
  reason: string;
  created_at: string | null;
  actor_id: string;
};

export type Completeness = {
  total_items: number;
  eligible_total: number;
  completed_count: number;
  analyzed_locally_count: number;
  analyzed_by_llm_count: number;
  tagged_local: number;
  tagged_llm: number;
  human_overridden_count: number;
  human_reviewed: number;
  local_percentage: number;
  llm_percentage: number;
  pending_count: number;
  pending: number;
  review_required: number;
  failed_count: number;
  failed: number;
  reconciled?: boolean;
  complete: boolean;
  tau: number;
};

export type VaultEntry = {
  token_id: string;
  feedback_id: string;
  placeholder: string;
  entity_type: string;
  redacted_snippet: string | null;
  expired: boolean;
  expires_at: string | null;
  created_at: string | null;
};

export type ProductCategory = {
  id: string;
  name: string;
  slug: string;
  offering_type: "physical_product" | "service" | string;
  description: string | null;
  sku_count?: number;
};

export type ProductCatalogSku = {
  id: string;
  sku: string;
  product_name: string | null;
  category_id: string | null;
  category_name: string;
  brand: string | null;
  company_name: string | null;
  aliases: string[];
  variant: string | null;
  size: string | null;
  defect_codes: string[];
  active: boolean;
};

export type RollupSku = {
  id: string | null;
  sku: string;
  product_name: string | null;
  category_id: string | null;
  category_name: string;
  offering_type?: string;
  brand: string | null;
  company_name?: string | null;
  aliases?: string[];
  variant: string | null;
  size: string | null;
  feedback_count: number;
  sentiment_split: { positive: number; negative: number; neutral: number; mixed: number };
  top_aspects: { theme_id: string; count: number }[];
  defect_tags: { defect_code: string; count: number }[];
  returned_orders: number;
  eligible_orders: number | null;
  return_rate: number | null;
  return_rate_pct?: number | null;
  return_rate_status: string;
  feedbacks: {
    id: string;
    external_id: string;
    redacted_original: string;
    overall_sentiment: string;
    sku_sentiment?: string;
    offering_type?: string;
    record_type?: string;
    match_source?: string;
    analysis_tier: string | null;
    analysis_status: string;
    created_at: string | null;
  }[];
};

export type RollupBrand = {
  brand: string;
  sku_count: number;
  feedback_count: number;
  sentiment_split: { positive: number; negative: number; neutral: number; mixed: number };
  skus: RollupSku[];
};

export type RollupCategory = {
  category_id: string | null;
  category_name: string;
  offering_type?: string;
  description: string | null;
  sku_count: number;
  feedback_count: number;
  sentiment_split: { positive: number; negative: number; neutral: number; mixed: number };
  top_aspects: { theme_id: string; count: number }[];
  defect_tags: { defect_code: string; count: number }[];
  returned_orders: number;
  eligible_orders: number | null;
  return_rate: number | null;
  return_rate_pct?: number | null;
  return_rate_status: string;
  brands?: RollupBrand[];
  skus: RollupSku[];
};

export type UnmappedMention = {
  link_id: string;
  feedback_id: string;
  raw_product_mention: string;
  match_source: string;
  confidence: number;
  redacted_original: string;
  overall_sentiment: string;
};

export type ProductOrderCohort = {
  id: string;
  sku_id: string | null;
  sku: string | null;
  product_name?: string | null;
  category_name?: string | null;
  cohort_start: string | null;
  cohort_end: string | null;
  channel: string;
  eligible_orders: number | null;
};

export type QaTask = {
  id: string;
  sku: string;
  sku_id?: string | null;
  product_name?: string | null;
  brand?: string | null;
  category_name?: string | null;
  defect_code: string | null;
  title: string;
  description: string | null;
  severity: "low" | "medium" | "high" | "critical";
  status: "open" | "in_progress" | "resolved";
  return_rate_pct?: number | null;
  evidence_feedback_ids: string[];
  linked_feedback_ids?: string[];
  linked_return_ids?: string[];
  evidence_quotes: { feedback_id: string; quote: string }[];
  created_by?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  resolved_at?: string | null;
};

export type LlmHealth = {
  provider: string;
  model: string;
  key_loaded: boolean;
  key_prefix_masked: string | null;
  key_length?: number;
  key_source?: string;
  env_file?: string;
  status: "ok" | "error";
  latency_ms?: number;
  error_detail: string | null;
};

export type Filters = {
  q: string;
  from: string;
  to: string;
  source: string;
  dataset: string;
  offering_type: string;
  brand: string;
  theme: string;
  sentiment: string;
  lang: string;
  tier: string;
  status: string;
  category: string;
  sku: string;
};
