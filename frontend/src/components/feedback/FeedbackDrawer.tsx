import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type {
  AspectLabel,
  FeedbackItem,
  PipelineTrace,
  ProductCatalogSku,
  ProductCategory,
  SignalData,
} from "../../lib/api/types";
import { formatDate } from "../../lib/format";
import {
  BrandChip,
  CategoryChip,
  DatasetChip,
  LangChip,
  OfferingChip,
  ProductChip,
  SentimentChip,
  SkuChip,
  StatusChip,
  ThemeChip,
  TierChip,
  UnmappedChip,
} from "../ui/Chips";
import { ErrorState, LoadingState } from "../ui/States";

const INTENTS = [
  "refund_request",
  "delivery_issue",
  "delivery_delay",
  "product_defect",
  "bug_report",
  "billing_issue",
  "feature_request",
  "praise",
  "general_inquiry",
];
const TONES = ["frustrated", "satisfied", "urgent", "angry", "confused", "neutral"];

export function FeedbackDrawer({
  item,
  onClose,
  onChanged,
}: {
  item: FeedbackItem;
  onClose: () => void;
  onChanged: () => void;
}) {
  const skusApi = useApi<{ skus: ProductCatalogSku[] }>("/v1/catalog/skus");
  const catsApi = useApi<{ categories: ProductCategory[] }>("/v1/catalog/categories");

  const [labels, setLabels] = useState<AspectLabel[]>(item.labels || []);
  const [signals, setSignals] = useState<SignalData | null>(item.signals || null);
  const [trace, setTrace] = useState<PipelineTrace | null>(item.pipeline_trace || null);
  const [overall, setOverall] = useState<string>(item.overall_sentiment || "neutral");
  const [overallConf, setOverallConf] = useState<number | null>(item.overall_confidence ?? null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  const [labelId, setLabelId] = useState(item.labels?.[0]?.id || "");
  const [polarity, setPolarity] = useState(item.labels?.[0]?.polarity || "neutral");
  const [themeId, setThemeId] = useState(item.labels?.[0]?.theme_id || "");
  const [reason, setReason] = useState("human override");
  const [intent, setIntent] = useState(item.signals?.stated_intent || "general_inquiry");
  const [tone, setTone] = useState(item.signals?.inferred_tone || "neutral");
  const [entityText, setEntityText] = useState(
    (item.signals?.entities_json || []).map((entity) => entity.text).join(", "),
  );

  // Inline Map-to-SKU state for unmapped mentions
  const [mappingLinkId, setMappingLinkId] = useState<string | null>(null);
  const [mapExistingSkuId, setMapExistingSkuId] = useState("");
  const [mapNewSku, setMapNewSku] = useState("");
  const [mapBrand, setMapBrand] = useState("");
  const [mapCategoryName, setMapCategoryName] = useState("");

  const toastTimerRef = useRef<number | null>(null);
  const mountedIdRef = useRef<string>(item.id);

  const showToast = useCallback((text: string) => {
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    setMessage(text);
    toastTimerRef.current = window.setTimeout(() => {
      setMessage("");
      toastTimerRef.current = null;
    }, 3000);
  }, []);

  useEffect(() => {
    return () => {
      if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    };
  }, []);

  const fetchDetail = useCallback(async (targetId: string, showSpinner: boolean) => {
    if (showSpinner) setLoading(true);
    try {
      const [labelData, signalData] = await Promise.all([
        api<{
          labels: AspectLabel[];
          overall_sentiment?: string;
          overall_confidence?: number | null;
          pipeline_trace?: PipelineTrace | null;
        }>(`/v1/sentiment/items/${targetId}/labels`),
        api<SignalData>(`/v1/sentiment/items/${targetId}/signals`).catch(() => null),
      ]);
      if (mountedIdRef.current !== targetId) return;
      setLabels(labelData.labels || []);
      if (labelData.overall_sentiment) setOverall(labelData.overall_sentiment);
      if (labelData.overall_confidence !== undefined) setOverallConf(labelData.overall_confidence);
      if (labelData.pipeline_trace) setTrace(labelData.pipeline_trace);
      setSignals(signalData);
      if (labelData.labels?.[0]) {
        setLabelId(labelData.labels[0].id);
        setPolarity(labelData.labels[0].polarity);
        setThemeId(labelData.labels[0].theme_id);
      } else {
        setLabelId("");
        setThemeId("");
      }
      if (signalData) {
        setIntent(signalData.stated_intent);
        setTone(signalData.inferred_tone);
        setEntityText((signalData.entities_json || []).map((entity) => entity.text).join(", "));
      }
    } catch (err) {
      if (mountedIdRef.current === targetId) {
        setError((err as Error).message);
      }
    } finally {
      if (mountedIdRef.current === targetId) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    mountedIdRef.current = item.id;
    if (toastTimerRef.current) {
      window.clearTimeout(toastTimerRef.current);
      toastTimerRef.current = null;
    }
    setMessage("");
    setError("");
    setMappingLinkId(null);
    setLabels(item.labels || []);
    setSignals(item.signals || null);
    setTrace(item.pipeline_trace || null);
    setOverall(item.overall_sentiment || "neutral");
    setOverallConf(item.overall_confidence ?? null);
    setLabelId(item.labels?.[0]?.id || "");
    setPolarity(item.labels?.[0]?.polarity || "neutral");
    setThemeId(item.labels?.[0]?.theme_id || "");
    fetchDetail(item.id, !(item.labels && item.labels.length > 0 && item.pipeline_trace));
  }, [item.id, fetchDetail]);

  async function saveOverride() {
    if (!labelId) return;
    setError("");
    setSaving(true);
    try {
      await api(`/v1/sentiment/labels/${labelId}/override`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ polarity, theme_id: themeId || undefined, reason }),
      });
      await fetchDetail(item.id, false);
      onChanged();
      showToast("Aspect label override saved.");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function saveSignals(patch: Record<string, unknown>) {
    setError("");
    setSaving(true);
    try {
      const payload = await api<SignalData>(`/v1/sentiment/items/${item.id}/signals`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...patch, reason }),
      });
      setSignals(payload);
      setIntent(payload.stated_intent);
      setTone(payload.inferred_tone);
      setEntityText((payload.entities_json || []).map((entity) => entity.text).join(", "));
      onChanged();
      showToast("Signal override saved.");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function submitMapLink(linkId: string) {
    if (!mapExistingSkuId && !mapNewSku.trim()) return;
    setError("");
    setSaving(true);
    try {
      const body: Record<string, unknown> = { add_as_alias: true };
      if (mapExistingSkuId) {
        body.sku_id = mapExistingSkuId;
      } else {
        body.new_sku = mapNewSku.trim();
        if (mapBrand.trim()) body.brand = mapBrand.trim();
        if (mapCategoryName.trim()) body.category_name = mapCategoryName.trim();
      }
      await api(`/v1/catalog/links/${linkId}/map`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      setMappingLinkId(null);
      setMapExistingSkuId("");
      setMapNewSku("");
      setMapBrand("");
      setMapCategoryName("");
      skusApi.reload();
      onChanged();
      showToast("Product mention mapped to SKU and added as catalog alias.");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const finalTier = trace?.analysis_tier || item.analysis_tier;
  const displayOverallConf = trace?.overall_confidence ?? overallConf;
  const localPrecheckConf = trace?.local_precheck_confidence ?? trace?.local_nlp?.confidence ?? null;
  const llmError = trace?.llm_error || (trace?.llm_api && !trace.llm_api.succeeded ? trace.llm_api.error : null);
  const links = item.product_links || [];

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer" onClick={(event) => event.stopPropagation()}>
        <div className="page-header">
          <div>
            <h2>Feedback Analysis Detail</h2>
            <p className="small muted">
              ID: <code>{item.external_id}</code> · {formatDate(item.observed_at || item.created_at)}
            </p>
          </div>
          <button className="btn-secondary" type="button" onClick={onClose}>
            Close
          </button>
        </div>

        {loading ? <LoadingState label="Refreshing analysis details…" /> : null}
        {error ? <ErrorState message={error} /> : null}
        {message ? <p className="ok-text" style={{ margin: "6px 0" }}>{message}</p> : null}

        <div className="pill-row" style={{ marginBottom: 10 }}>
          <StatusChip value={item.analysis_status} />
          <SentimentChip value={overall} />
          {displayOverallConf != null ? (
            <span className="small muted">
              overall conf ({finalTier || "LOCAL"}): <strong>{displayOverallConf}</strong>
            </span>
          ) : null}
          <TierChip value={finalTier} />
          <DatasetChip value={item.dataset_type} competitorName={item.competitor_name} />
          <OfferingChip value={item.offering_type} />
          {item.record_type === "return" ? <span className="chip review">Return Record</span> : null}
          <LangChip lang={item.detected_language || item.lang} translated={item.was_translated} />
          {llmError ? <span className="chip warn-badge">LLM Fallback Warning</span> : null}
        </div>

        {/* Resolved Multi-Product Links + One-Click Map to SKU for Unmapped Mentions */}
        {links.length ? (
          <div className="card" style={{ marginBottom: 12 }}>
            <h3 style={{ marginBottom: 6 }}>Linked Products &amp; Mentions ({links.length})</h3>
            {links.map((lnk) => (
              <div key={lnk.id} style={{ marginBottom: 8 }}>
                <div className="pill-row">
                  {lnk.sku_id ? (
                    <>
                      <SkuChip sku={lnk.sku_code} />
                      <ProductChip name={lnk.product_name} />
                      <BrandChip name={lnk.brand} />
                      <CategoryChip name={lnk.category_name} />
                      <span className="small muted">
                        via <code>{lnk.match_source}</code> ({Math.round((lnk.confidence || 0) * 100)}%)
                      </span>
                    </>
                  ) : (
                    <>
                      <UnmappedChip mention={lnk.raw_product_mention} />
                      <button
                        className="btn-secondary"
                        type="button"
                        onClick={() => setMappingLinkId(mappingLinkId === lnk.id ? null : lnk.id)}
                      >
                        {mappingLinkId === lnk.id ? "Cancel" : "Map to SKU"}
                      </button>
                    </>
                  )}
                </div>
                {mappingLinkId === lnk.id ? (
                  <div className="trace-box" style={{ marginTop: 8 }}>
                    <div className="field">
                      <label>Map to Existing SKU</label>
                      <select
                        value={mapExistingSkuId}
                        onChange={(e) => {
                          setMapExistingSkuId(e.target.value);
                          if (e.target.value) setMapNewSku("");
                        }}
                      >
                        <option value="">— Or create a new SKU below —</option>
                        {(skusApi.data?.skus || []).map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.sku} {s.product_name ? `(${s.product_name})` : ""} — {s.category_name}
                          </option>
                        ))}
                      </select>
                    </div>
                    {!mapExistingSkuId ? (
                      <div className="grid cols-3">
                        <div className="field">
                          <label>New SKU Code</label>
                          <input value={mapNewSku} onChange={(e) => setMapNewSku(e.target.value)} placeholder="e.g. SKU-NP-BPK03" />
                        </div>
                        <div className="field">
                          <label>Brand (optional)</label>
                          <input value={mapBrand} onChange={(e) => setMapBrand(e.target.value)} placeholder="e.g. NorthPeak Apparel" />
                        </div>
                        <div className="field">
                          <label>Category</label>
                          <select value={mapCategoryName} onChange={(e) => setMapCategoryName(e.target.value)}>
                            <option value="">Auto-infer</option>
                            {(catsApi.data?.categories || [])
                              .filter((c) => c.offering_type !== "service")
                              .map((c) => (
                                <option key={c.id} value={c.name}>{c.name}</option>
                              ))}
                          </select>
                        </div>
                      </div>
                    ) : null}
                    <button
                      className="btn"
                      type="button"
                      disabled={saving || (!mapExistingSkuId && !mapNewSku.trim())}
                      onClick={() => submitMapLink(lnk.id)}
                    >
                      {saving ? "Mapping…" : "Save SKU Mapping"}
                    </button>
                  </div>
                ) : null}
              </div>
            ))}
          </div>
        ) : (item.product_sku || item.product_name || item.category_name) ? (
          <div className="pill-row" style={{ marginBottom: 12 }}>
            <SkuChip sku={item.product_sku} />
            <ProductChip name={item.product_name} />
            <BrandChip name={item.brand} />
            <CategoryChip name={item.category_name} />
          </div>
        ) : null}

        <h3>Original Text (PII-Redacted)</h3>
        <div className="quote">{item.redacted_original}</div>

        {item.was_translated && item.translated_text ? (
          <>
            <h3>Translated Text (English)</h3>
            <div className="quote quote-translated">{item.translated_text}</div>
          </>
        ) : (
          <p className="small muted">Detected as English (<code>en</code>) by langdetect — translation bypassed.</p>
        )}

        <h3>Aspect-Based Sentiment Labels (ABSA)</h3>
        {labels.map((label) => (
          <div className="card" key={label.id} style={{ marginBottom: 8 }}>
            <div className="pill-row">
              <ThemeChip value={label.theme_id} />
              <SentimentChip value={label.polarity} />
              {label.product_ref ? <SkuChip sku={label.product_ref} /> : null}
              <TierChip value={label.tier} />
              {label.confidence != null ? <span className="small muted">aspect conf: {label.confidence}</span> : null}
              {label.overridden ? <span className="chip review">Human override</span> : null}
            </div>
            <div className="quote" style={{ marginBottom: 4 }}>
              “{label.quote_text || "No quote"}”
            </div>
            {label.overridden ? (
              <p className="small muted" style={{ margin: 0 }}>
                Overridden by {label.override_reviewer_id} · {formatDate(label.override_at)} · original AI: {label.ai_polarity}
              </p>
            ) : null}
          </div>
        ))}

        <div className="grid cols-2" style={{ marginTop: 12 }}>
          <div className="card">
            <h3>Intent &amp; Queue</h3>
            <p><strong>Intent:</strong> {signals?.stated_intent || "general_inquiry"}</p>
            <p><strong>Queue:</strong> {signals?.suggested_queue || "support_queue"}</p>
          </div>
          <div className="card">
            <h3>Tone &amp; Entities</h3>
            <p><strong>Tone:</strong> {signals?.inferred_tone || "neutral"}</p>
            <p>
              <strong>Entities:</strong>{" "}
              {(signals?.entities_json || []).map((e) => `${e.text} (${e.label || "PRODUCT"})`).join(", ") || "None"}
            </p>
          </div>
        </div>

        {/* Crystal-Clear Local vs. LLM Pipeline Execution Trace */}
        <div className="trace-box" style={{ marginTop: 14 }}>
          <div className="page-header" style={{ marginBottom: 8 }}>
            <h3 style={{ margin: 0 }}>Pipeline Execution Trace</h3>
            <TierChip value={finalTier} />
          </div>
          {trace ? (
            <>
              <p className="small" style={{ margin: "4px 0" }}>
                <strong>Finalized By:</strong> {trace.analyzed_by}
              </p>
              <p className="small" style={{ margin: "4px 0" }}>
                <strong>Execution Mode:</strong> <code>{trace.execution_mode}</code> · <strong>Total Latency:</strong>{" "}
                {trace.total_latency_ms ?? "—"} ms · <strong>Threshold τ:</strong> {trace.tau_threshold}
                {trace.inferred_defect_code ? (
                  <> · <strong>Inferred Defect:</strong> <code>{trace.inferred_defect_code}</code></>
                ) : null}
              </p>

              <div className="trace-sub">
                <strong>1. Local NLP Precheck (spaCy + VADER + scikit-learn)</strong>
                {trace.local_nlp ? (
                  <>
                    <p className="small" style={{ margin: "4px 0" }}>
                      Local Precheck C = <strong>{localPrecheckConf}</strong> · Time:{" "}
                      <strong>{trace.local_nlp.execution_time_ms} ms</strong> · Tentative Overall:{" "}
                      <SentimentChip value={trace.local_nlp.tentative_overall_sentiment} />
                    </p>
                    <p className="small" style={{ margin: "4px 0" }}>
                      Clauses: {(trace.local_nlp.clauses || []).map((c) => `"${c}"`).join(" | ") || "—"}
                    </p>
                    <p className="small" style={{ margin: "4px 0" }}>
                      Local Intent: <code>{trace.local_nlp.tentative_intent}</code> ({trace.local_nlp.tentative_intent_confidence}) ·
                      Local Tone: <code>{trace.local_nlp.tentative_tone}</code>
                    </p>
                    {(trace.local_nlp.tentative_aspects || []).length ? (
                      <p className="small" style={{ margin: "4px 0" }}>
                        Local Aspects:{" "}
                        {trace.local_nlp.tentative_aspects
                          .map((a) => `${a.theme_id}=${a.polarity} ("${a.quote}")`)
                          .join("; ")}
                      </p>
                    ) : (
                      <p className="small muted" style={{ margin: "4px 0" }}>Local Aspects: none matched</p>
                    )}
                  </>
                ) : (
                  <p className="small muted">No local trace recorded.</p>
                )}
              </div>

              <div className="trace-sub">
                <strong>2. Escalation Gate Decision</strong>
                {trace.was_escalated ? (
                  <div className="pill-row" style={{ marginTop: 6 }}>
                    <span className="chip tier-llm">Escalated to LLM API</span>
                    {(trace.escalation_reasons || []).map((flag) => (
                      <span className="chip review" key={flag}>{flag}</span>
                    ))}
                  </div>
                ) : (
                  <p className="small ok-text" style={{ margin: "4px 0" }}>
                    Finalized locally — local confidence met τ ({trace.tau_threshold}) with zero escalation triggers.
                  </p>
                )}
              </div>

              {trace.llm_api ? (
                <div className="trace-sub">
                  <strong>3. LLM API Output</strong>
                  <p className="small" style={{ margin: "4px 0" }}>
                    Provider: <code>{trace.llm_api.provider || "gemini"}</code> · Model:{" "}
                    <code>{trace.llm_api.model || "gemini-2.5-flash"}</code> · Latency:{" "}
                    <strong>{trace.llm_api.latency_ms ?? 0} ms</strong>
                    {trace.llm_api.prompt_tokens != null
                      ? ` · Tokens: ${trace.llm_api.prompt_tokens} in / ${trace.llm_api.completion_tokens ?? 0} out`
                      : ""}
                  </p>
                  {trace.llm_api.succeeded ? (
                    <>
                      <p className="small" style={{ margin: "4px 0" }}>
                        Final Overall: <SentimentChip value={trace.llm_api.overall_sentiment} /> · Intent:{" "}
                        <code>{trace.llm_api.intent}</code> · Tone: <code>{trace.llm_api.tone}</code> · LLM Conf:{" "}
                        <strong>{trace.llm_api.confidence}</strong>
                      </p>
                      <p className="small" style={{ margin: "4px 0" }}>
                        LLM Aspects:{" "}
                        {(trace.llm_api.aspects || [])
                          .map((a) => `${a.theme_id}=${a.polarity}${a.product_ref ? `[${a.product_ref}]` : ""} ("${a.quote}")`)
                          .join("; ")}
                      </p>
                    </>
                  ) : (
                    <div style={{ marginTop: 6 }}>
                      <span className="chip warn-badge">LLM Error — Local Fallback Used</span>
                      <p className="small error-text" style={{ margin: "6px 0 0" }}>
                        {trace.llm_api.error}
                      </p>
                    </div>
                  )}
                </div>
              ) : null}
            </>
          ) : (
            <p className="small muted">No pipeline trace available yet.</p>
          )}
        </div>

        {/* Human Overrides */}
        <div className="card" style={{ marginTop: 14 }}>
          <h3>Override Aspect Label</h3>
          {labels.length ? (
            <>
              <div className="grid cols-2">
                <div className="field">
                  <label>Aspect</label>
                  <select
                    value={labelId}
                    onChange={(e) => {
                      const next = labels.find((label) => label.id === e.target.value);
                      setLabelId(e.target.value);
                      if (next) {
                        setPolarity(next.polarity);
                        setThemeId(next.theme_id);
                      }
                    }}
                  >
                    {labels.map((label) => (
                      <option key={label.id} value={label.id}>
                        {label.theme_id} ({label.polarity}){label.product_ref ? ` [${label.product_ref}]` : ""}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label>New Theme</label>
                  <select value={themeId} onChange={(e) => setThemeId(e.target.value)}>
                    {[...new Set(labels.map((label) => label.theme_id).concat(["delivery", "product_quality", "sizing_fit", "pricing", "billing_refund", "customer_support", "packaging", "website_app", "other"]))].map((value) => (
                      <option key={value}>{value}</option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label>New Polarity</label>
                  <select value={polarity} onChange={(e) => setPolarity(e.target.value)}>
                    {["positive", "negative", "neutral", "mixed"].map((p) => (
                      <option key={p}>{p}</option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="field">
                <label>Reason</label>
                <input value={reason} onChange={(e) => setReason(e.target.value)} />
              </div>
              <button className="btn" type="button" disabled={saving} onClick={saveOverride}>
                {saving ? "Saving…" : "Save Label Override"}
              </button>
            </>
          ) : (
            <p className="small muted">No aspect labels to override.</p>
          )}
        </div>

        {signals ? (
          <div className="card" style={{ marginTop: 10 }}>
            <h3>Override Intent, Tone, or Entities</h3>
            <div className="grid cols-2">
              <div className="field">
                <label>Intent</label>
                <select value={intent} onChange={(e) => setIntent(e.target.value)}>
                  {INTENTS.map((value) => <option key={value}>{value}</option>)}
                </select>
                <button
                  className="btn-secondary"
                  type="button"
                  disabled={saving}
                  onClick={() => saveSignals({ stated_intent: intent })}
                >
                  Save Intent
                </button>
              </div>
              <div className="field">
                <label>Tone</label>
                <select value={tone} onChange={(e) => setTone(e.target.value)}>
                  {TONES.map((value) => <option key={value}>{value}</option>)}
                </select>
                <button
                  className="btn-secondary"
                  type="button"
                  disabled={saving}
                  onClick={() => saveSignals({ inferred_tone: tone })}
                >
                  Save Tone
                </button>
              </div>
            </div>
            <div className="field" style={{ marginTop: 8 }}>
              <label>Entities (comma-separated)</label>
              <input value={entityText} onChange={(e) => setEntityText(e.target.value)} />
              <button
                className="btn-secondary"
                type="button"
                disabled={saving}
                onClick={() =>
                  saveSignals({
                    entities_json: entityText
                      .split(",")
                      .map((v) => v.trim())
                      .filter(Boolean)
                      .map((v) => ({ text: v, label: "PRODUCT" })),
                  })
                }
              >
                Save Entities
              </button>
            </div>
          </div>
        ) : null}
      </aside>
    </div>
  );
}
