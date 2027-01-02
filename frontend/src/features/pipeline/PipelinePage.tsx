import { useState } from "react";
import { SentimentChip, StatusChip, TierChip } from "../../components/ui/Chips";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type { Completeness, FeedbackItem, LlmHealth, PipelineTrace } from "../../lib/api/types";
import { formatCount } from "../../lib/format";

type JobDetail = {
  feedback_id: string;
  original_text?: string;
  text: string;
  analysis_status: string;
  overall_sentiment?: string;
  analysis_tier?: string;
  pipeline_trace?: PipelineTrace | null;
  job: { status: string; tier: string | null; confidence: number | null; flags: string[]; error_reason: string | null } | null;
  labels: { id: string; theme_id: string; polarity: string; quote_text: string | null; tier?: string }[];
};

export function PipelinePage() {
  const completeness = useApi<Completeness>("/v1/sentiment/pipeline/completeness");
  const threshold = useApi<{ tau: number }>("/v1/sentiment/pipeline/threshold");
  const items = useApi<{ items: FeedbackItem[] }>("/v1/feedback/items?dataset_type=owned");
  const [tau, setTau] = useState("");
  const [job, setJob] = useState<JobDetail | null>(null);
  const [llmHealth, setLlmHealth] = useState<LlmHealth | null>(null);
  const [checkingLlm, setCheckingLlm] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const owned = (items.data?.items || []).filter((item) => item.dataset_type === "owned");

  async function run(path: string, method = "POST") {
    setError("");
    setBusy(true);
    try {
      await api(path, { method });
      completeness.reload();
      items.reload();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function checkLlmHealth() {
    setCheckingLlm(true);
    setError("");
    try {
      setLlmHealth(await api<LlmHealth>("/v1/health/llm"));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setCheckingLlm(false);
    }
  }

  if (completeness.loading || threshold.loading || items.loading) return <div className="page"><LoadingState /></div>;
  if (completeness.error || threshold.error || items.error) {
    return <div className="page"><ErrorState message={completeness.error || threshold.error || items.error} /></div>;
  }

  const stats = completeness.data;

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Hybrid Sentiment Pipeline &amp; Execution Trace</h1>
          <p className="muted">
            Tier 1 Local NLP (spaCy + VADER + scikit-learn) runs first; complex or low-confidence items escalate to Gemini LLM API.
            Every item completes cleanly as COMPLETED.
          </p>
        </div>
        <button className="btn-secondary" type="button" disabled={checkingLlm} onClick={checkLlmHealth}>
          {checkingLlm ? "Pinging Gemini…" : "Check Gemini LLM Health"}
        </button>
      </div>

      {llmHealth ? (
        <div className="card trace-box">
          <div className="pill-row">
            <strong>Gemini LLM Healthcheck (<code>/v1/health/llm</code>):</strong>
            <span className={`chip ${llmHealth.status === "ok" ? "tagged" : "warn-badge"}`}>
              {llmHealth.status.toUpperCase()}
            </span>
            <span className="small muted">
              Model: <code>{llmHealth.model}</code> · Key: <code>{llmHealth.key_prefix_masked || "missing"}</code> · Latency:{" "}
              {llmHealth.latency_ms ?? 0} ms
            </span>
          </div>
          {llmHealth.error_detail ? (
            <p className="small error-text" style={{ margin: "6px 0 0" }}>{llmHealth.error_detail}</p>
          ) : null}
        </div>
      ) : null}

      <div className="grid cols-4">
        <div className="card">
          <div className="muted">Completed / Total</div>
          <div className="metric">{formatCount(stats?.completed_count)} / {formatCount(stats?.total_items)}</div>
          <div className="small ok-text">{stats?.reconciled ? "100% Reconciled" : "Reconciling…"}</div>
        </div>
        <div className="card">
          <div className="muted">Analyzed Locally</div>
          <div className="metric">{formatCount(stats?.analyzed_locally_count)}</div>
          <div className="small muted">{stats?.local_percentage ?? 0}% ($0 API cost)</div>
        </div>
        <div className="card">
          <div className="muted">Analyzed by LLM API</div>
          <div className="metric">{formatCount(stats?.analyzed_by_llm_count)}</div>
          <div className="small muted">{stats?.llm_percentage ?? 0}% (escalated)</div>
        </div>
        <div className="card">
          <div className="muted">Failed / Pending</div>
          <div className="metric">{formatCount((stats?.failed_count || 0) + (stats?.pending_count || 0))}</div>
          <div className="small muted">Stuck review: {stats?.review_required ?? 0}</div>
        </div>
      </div>

      <div className="card">
        <div className="pager" style={{ flexWrap: "wrap" }}>
          <span><strong>Confidence Gate τ:</strong> {threshold.data?.tau ?? stats?.tau}</span>
          <input
            style={{ maxWidth: 140 }}
            value={tau}
            onChange={(e) => setTau(e.target.value)}
            placeholder="0.0 - 1.0"
          />
          <button
            className="btn-secondary"
            type="button"
            disabled={!tau.trim()}
            onClick={async () => {
              setError("");
              try {
                await api("/v1/sentiment/pipeline/threshold", {
                  method: "PUT",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ tau: Number(tau) }),
                });
                setTau("");
                threshold.reload();
                completeness.reload();
              } catch (err) {
                setError((err as Error).message);
              }
            }}
          >
            Update τ
          </button>
          <button className="btn" type="button" disabled={busy} onClick={() => run("/v1/sentiment/pipeline/run")}>
            {busy ? "Running…" : "Re-run Hybrid Pipeline"}
          </button>
          <button className="btn-secondary" type="button" disabled={busy} onClick={() => run("/v1/sentiment/pipeline/retry-failed")}>
            Retry Pending/Failed
          </button>
        </div>
      </div>

      {error ? <ErrorState message={error} /> : null}

      <div className="card table-wrap">
        <table>
          <thead>
            <tr>
              <th>Feedback</th>
              <th>Overall</th>
              <th>Finalized By</th>
              <th>Escalation Triggers</th>
              <th>Status</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {owned.map((item) => (
              <tr key={item.id}>
                <td>{item.translated_text || item.redacted_original}</td>
                <td><SentimentChip value={item.overall_sentiment} /></td>
                <td>
                  <div className="pill-row">
                    <TierChip value={item.analysis_tier} />
                    {item.pipeline_trace?.llm_error ? <span className="chip warn-badge">Fallback</span> : null}
                  </div>
                </td>
                <td>
                  {(item.pipeline_trace?.escalation_reasons || []).length ? (
                    <div className="pill-row">
                      {item.pipeline_trace!.escalation_reasons.map((flag) => (
                        <span className="chip review" key={flag}>{flag}</span>
                      ))}
                    </div>
                  ) : (
                    <span className="small muted">None (local pass)</span>
                  )}
                </td>
                <td><StatusChip value={item.analysis_status} /></td>
                <td>
                  <button
                    className="btn-secondary"
                    type="button"
                    onClick={async () => setJob(await api<JobDetail>(`/v1/sentiment/pipeline/jobs/${item.id}`))}
                  >
                    Inspect Trace
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!owned.length ? <EmptyState title="No owned feedback yet" next="Ingest feedback to inspect Local vs. LLM execution traces." /> : null}
      </div>

      {job ? (
        <div className="card trace-box">
          <div className="page-header">
            <h2>Execution Trace Detail</h2>
            <TierChip value={job.pipeline_trace?.analysis_tier || job.analysis_tier} />
          </div>
          <div className="quote">{job.text}</div>
          {job.pipeline_trace ? (
            <div className="grid cols-2">
              <div className="trace-sub">
                <h3>Local NLP Precheck</h3>
                <p className="small">Local Precheck C: <strong>{job.pipeline_trace.local_precheck_confidence ?? job.pipeline_trace.local_nlp?.confidence}</strong></p>
                <p className="small">Execution Time: <strong>{job.pipeline_trace.local_nlp?.execution_time_ms} ms</strong></p>
                <p className="small">Clauses: {(job.pipeline_trace.local_nlp?.clauses || []).join(" | ")}</p>
                <p className="small">
                  Tentative Aspects:{" "}
                  {(job.pipeline_trace.local_nlp?.tentative_aspects || [])
                    .map((a) => `${a.theme_id}:${a.polarity}`)
                    .join(", ") || "none"}
                </p>
                <div className="pill-row" style={{ marginTop: 6 }}>
                  {(job.pipeline_trace.escalation_reasons || []).length ? (
                    job.pipeline_trace.escalation_reasons.map((flag) => (
                      <span className="chip review" key={flag}>{flag}</span>
                    ))
                  ) : (
                    <span className="small ok-text">No escalation triggers (finalized locally)</span>
                  )}
                </div>
              </div>
              <div className="trace-sub">
                <h3>LLM API Resolution</h3>
                {job.pipeline_trace.llm_api ? (
                  <>
                    <p className="small">
                      Provider / Model:{" "}
                      <code>{job.pipeline_trace.llm_api.provider || "gemini"} / {job.pipeline_trace.llm_api.model || "gemini-2.5-flash"}</code>
                    </p>
                    <p className="small">Latency: <strong>{job.pipeline_trace.llm_api.latency_ms} ms</strong></p>
                    {job.pipeline_trace.llm_api.succeeded ? (
                      <>
                        <p className="small">
                          Final Intent: <code>{job.pipeline_trace.llm_api.intent}</code> · Tone: <code>{job.pipeline_trace.llm_api.tone}</code>
                        </p>
                        <p className="small">
                          LLM Aspects:{" "}
                          {(job.pipeline_trace.llm_api.aspects || [])
                            .map((a) => `${a.theme_id}:${a.polarity} ("${a.quote}")`)
                            .join("; ")}
                        </p>
                      </>
                    ) : (
                      <div style={{ marginTop: 6 }}>
                        <span className="chip warn-badge">LLM Error — Local Fallback Used</span>
                        <p className="small error-text" style={{ margin: "6px 0 0" }}>{job.pipeline_trace.llm_api.error}</p>
                      </div>
                    )}
                  </>
                ) : (
                  <p className="small ok-text">Not called — handled 100% locally at $0 API cost.</p>
                )}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
