import { useState, type FormEvent } from "react";
import { BrandChip, CategoryChip, SeverityChip, SkuChip } from "../../components/ui/Chips";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type { ImportErrorRow, ProductOrderCohort, QaTask } from "../../lib/api/types";
import { formatCount, formatDate, formatRate } from "../../lib/format";

type ReturnRow = {
  id: string;
  sku: string;
  order_id?: string | null;
  variant: string | null;
  size: string | null;
  defect_code: string | null;
  defect_source?: string | null;
  returned_at: string | null;
  comment_redacted: string | null;
};

type Summary = {
  return_rate: number | null;
  return_rate_pct?: number | null;
  return_rate_status: string;
  return_rate_note?: string | null;
  n: number;
  returned_orders: number;
  eligible_orders: number | null;
  by_sku?: {
    sku: string;
    product_name: string | null;
    brand?: string | null;
    category_name: string;
    returned_orders: number;
    eligible_orders: number | null;
    n: number;
    return_rate: number | null;
    return_rate_status: string;
    return_rate_note?: string | null;
  }[];
  by_brand?: {
    brand: string;
    returned_orders: number;
    eligible_orders: number | null;
    n: number;
    return_rate: number | null;
    return_rate_status: string;
  }[];
  by_category?: {
    category_name: string;
    returned_orders: number;
    eligible_orders: number | null;
    n: number;
    return_rate: number | null;
    return_rate_status: string;
  }[];
  by_variant_defect?: {
    sku: string;
    product_name: string | null;
    brand: string | null;
    variant: string | null;
    size: string | null;
    defect_code: string;
    return_count: number;
    inferred_count: number;
  }[];
};

const DEFECT_CODES = [
  "broken_zipper",
  "stitching_defect",
  "runs_small",
  "runs_large",
  "material_quality",
  "damaged_in_transit",
  "wrong_item",
  "missing_parts",
  "defective_hardware",
  "other",
];

export function ReturnsPage() {
  const summary = useApi<Summary>("/v1/feedback/returns/summary");
  const returns = useApi<{ returns: ReturnRow[] }>("/v1/feedback/returns");
  const cohorts = useApi<{ cohorts: ProductOrderCohort[] }>("/v1/feedback/returns/cohorts");
  const qaTasks = useApi<{ tasks: QaTask[] }>("/v1/feedback/qa-tasks");

  const [tab, setTab] = useState<"returns" | "cohorts" | "qa">("returns");
  const [result, setResult] = useState<{ accepted: number; updated?: number; rejected: number; errors: ImportErrorRow[] } | null>(null);
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  // Cohort form
  const [cSku, setCSku] = useState("");
  const [cStart, setCStart] = useState(new Date(new Date().getFullYear(), new Date().getMonth(), 1).toISOString().slice(0, 10));
  const [cEnd, setCEnd] = useState(new Date().toISOString().slice(0, 10));
  const [cChannel, setCChannel] = useState("all");
  const [cEligible, setCEligible] = useState("");

  // Manual return form
  const [mSku, setMSku] = useState("");
  const [mCategory, setMCategory] = useState("");
  const [mDefect, setMDefect] = useState("");
  const [mVariant, setMVariant] = useState("");
  const [mSize, setMSize] = useState("");
  const [mOrderId, setMOrderId] = useState("");
  const [mReason, setMReason] = useState("");

  // QA Task form
  const [qaSku, setQaSku] = useState("");
  const [qaDefect, setQaDefect] = useState("broken_zipper");
  const [qaSeverity, setQaSeverity] = useState<"low" | "medium" | "high" | "critical">("high");
  const [qaTitle, setQaTitle] = useState("");
  const [qaDesc, setQaDesc] = useState("");

  function reloadAll() {
    summary.reload();
    returns.reload();
    cohorts.reload();
    qaTasks.reload();
  }

  function openQaFromRollup(sku: string, defectCode: string | null) {
    setQaSku(sku);
    setQaDefect(defectCode && defectCode !== "unspecified" ? defectCode : "other");
    setQaTitle(`Investigate ${defectCode || "returns"} on ${sku}`);
    setTab("qa");
  }

  async function saveCohort(event: FormEvent) {
    event.preventDefault();
    if (!cSku.trim() || !cEligible.trim()) return;
    setBusy(true);
    setError("");
    setMsg("");
    try {
      await api("/v1/feedback/returns/cohorts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          sku: cSku.trim(),
          cohort_start: cStart,
          cohort_end: cEnd,
          channel: cChannel.trim() || "all",
          eligible_orders: Number(cEligible),
        }),
      });
      setCSku("");
      setCEligible("");
      setMsg("Order cohort saved (idempotent upsert).");
      reloadAll();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function uploadCohorts(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const file = (event.currentTarget.elements.namedItem("cohort_file") as HTMLInputElement).files?.[0];
    if (!file) return;
    const body = new FormData();
    body.append("file", file);
    setBusy(true);
    setError("");
    setMsg("");
    try {
      const res = await api<{ accepted: number; rejected: number }>("/v1/feedback/returns/cohorts", { method: "POST", body });
      setMsg(`Imported ${res.accepted} cohorts (${res.rejected} rejected).`);
      reloadAll();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function submitManualReturn(event: FormEvent) {
    event.preventDefault();
    if (!mSku.trim()) return;
    setBusy(true);
    setError("");
    setMsg("");
    try {
      const payload: Record<string, unknown> = {
        sku: mSku.trim(),
        category_name: mCategory.trim() || undefined,
        defect_code: mDefect.trim() || undefined,
        variant: mVariant.trim() || undefined,
        size: mSize.trim() || undefined,
        order_id: mOrderId.trim() || undefined,
        return_reason_text: mReason.trim() || undefined,
        auto_register_sku: true,
      };
      const res = await api<{ accepted: number; updated?: number; rejected: number; errors: ImportErrorRow[] }>("/v1/feedback/returns/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      setResult(res);
      setMReason("");
      setMOrderId("");
      setMsg("Return recorded and analyzed through PII + Translation + Sentiment pipeline.");
      reloadAll();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function uploadReturns(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const file = (form.elements.namedItem("file") as HTMLInputElement).files?.[0];
    const catalog = (form.elements.namedItem("catalog") as HTMLInputElement).files?.[0];
    const cohortFile = (form.elements.namedItem("cohorts") as HTMLInputElement).files?.[0];
    if (!file) return;
    const body = new FormData();
    body.append("file", file);
    if (catalog) body.append("catalog_file", catalog);
    if (cohortFile) body.append("cohorts_file", cohortFile);
    setBusy(true);
    setError("");
    setMsg("");
    try {
      setResult(await api("/v1/feedback/returns/import", { method: "POST", body }));
      reloadAll();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function createQa(event: FormEvent) {
    event.preventDefault();
    if (!qaSku.trim() || !qaTitle.trim()) return;
    setError("");
    setMsg("");
    try {
      await api("/v1/feedback/qa-tasks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          sku: qaSku.trim(),
          defect_code: qaDefect.trim() || null,
          severity: qaSeverity,
          title: qaTitle.trim(),
          description: qaDesc.trim() || null,
        }),
      });
      setQaTitle("");
      setQaDesc("");
      setMsg("QA follow-up task created with auto-attached return rate and redacted evidence.");
      qaTasks.reload();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function patchTask(taskId: string, patch: { status?: string; severity?: string }) {
    setError("");
    try {
      await api(`/v1/feedback/qa-tasks/${taskId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      qaTasks.reload();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  if (summary.loading || returns.loading || cohorts.loading || qaTasks.loading) {
    return <div className="page"><LoadingState /></div>;
  }
  if (summary.error || returns.error || cohorts.error || qaTasks.error) {
    return <div className="page"><ErrorState message={summary.error || returns.error || cohorts.error || qaTasks.error} /></div>;
  }

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Physical Returns, Order Cohorts &amp; QA Tasks (Module 13.5)</h1>
          <p className="muted">
            Deterministic formula: <code>100.0 * distinct_returned_orders / eligible_orders</code>. Shows{" "}
            <strong>Unavailable — add order cohort</strong> (never 0%) when denominator is missing or zero.
            Re-importing the same <code>(order_id, sku)</code> updates idempotently without double-counting.
          </p>
        </div>
      </div>

      <div className="grid cols-4">
        <div className="card">
          <div className="muted">Overall Owned Return Rate</div>
          <div className="metric">{formatRate(summary.data?.return_rate, summary.data?.return_rate_status)}</div>
          {summary.data?.return_rate_note ? <div className="small muted">{summary.data.return_rate_note}</div> : null}
        </div>
        <div className="card">
          <div className="muted">Eligible Orders (n)</div>
          <div className="metric">{formatCount(summary.data?.n)}</div>
        </div>
        <div className="card">
          <div className="muted">Returned Orders</div>
          <div className="metric">{formatCount(summary.data?.returned_orders)}</div>
        </div>
        <div className="card">
          <div className="muted">Open QA Tasks</div>
          <div className="metric">
            {formatCount((qaTasks.data?.tasks || []).filter((t) => t.status !== "resolved").length)}
          </div>
        </div>
      </div>

      <div className="tabs">
        <button className={`tab ${tab === "returns" ? "active" : ""}`} type="button" onClick={() => setTab("returns")}>
          1. Returns &amp; Deterministic Rates
        </button>
        <button className={`tab ${tab === "cohorts" ? "active" : ""}`} type="button" onClick={() => setTab("cohorts")}>
          2. Order Cohorts ({(cohorts.data?.cohorts || []).length})
        </button>
        <button className={`tab ${tab === "qa" ? "active" : ""}`} type="button" onClick={() => setTab("qa")}>
          3. QA Tasks ({(qaTasks.data?.tasks || []).length})
        </button>
      </div>

      {error ? <ErrorState message={error} /> : null}
      {msg ? <p className="ok-text">{msg}</p> : null}

      {tab === "cohorts" ? (
        <>
          <div className="grid cols-2">
            <form className="card" onSubmit={saveCohort}>
              <h2>Add / Update Order Cohort</h2>
              <div className="grid cols-2">
                <div className="field">
                  <label>SKU</label>
                  <input value={cSku} onChange={(e) => setCSku(e.target.value)} placeholder="e.g. SKU-NP-JKT01" required />
                </div>
                <div className="field">
                  <label>Eligible Orders (Denominator)</label>
                  <input type="number" min="0" value={cEligible} onChange={(e) => setCEligible(e.target.value)} placeholder="e.g. 400" required />
                </div>
              </div>
              <div className="grid cols-3">
                <div className="field">
                  <label>Cohort Start</label>
                  <input type="date" value={cStart} onChange={(e) => setCStart(e.target.value)} required />
                </div>
                <div className="field">
                  <label>Cohort End</label>
                  <input type="date" value={cEnd} onChange={(e) => setCEnd(e.target.value)} required />
                </div>
                <div className="field">
                  <label>Channel</label>
                  <input value={cChannel} onChange={(e) => setCChannel(e.target.value)} placeholder="all / web / store" />
                </div>
              </div>
              <button className="btn" type="submit" disabled={busy}>Save Order Cohort</button>
            </form>

            <form className="card" onSubmit={uploadCohorts}>
              <h2>Bulk Upload Cohorts (CSV / JSON)</h2>
              <p className="small muted">
                Columns: <code>sku</code>, <code>cohort_start</code>, <code>cohort_end</code>, <code>eligible_orders</code>, optional <code>channel</code>.
                Raw files save locally in <code>backend/storage/uploads/</code>.
              </p>
              <div className="field">
                <label>Cohorts CSV / JSON</label>
                <input name="cohort_file" type="file" accept=".csv,.json" required />
              </div>
              <button className="btn" type="submit" disabled={busy}>Upload Cohorts</button>
            </form>
          </div>

          <div className="card table-wrap">
            <h2>Registered Order Cohorts</h2>
            <table>
              <thead><tr><th>SKU</th><th>Product</th><th>Window</th><th>Channel</th><th>Eligible Orders</th></tr></thead>
              <tbody>
                {(cohorts.data?.cohorts || []).map((ch) => (
                  <tr key={ch.id}>
                    <td><SkuChip sku={ch.sku} /></td>
                    <td>{ch.product_name || "—"}</td>
                    <td>{ch.cohort_start || "—"} → {ch.cohort_end || "—"}</td>
                    <td>{ch.channel}</td>
                    <td><strong>{formatCount(ch.eligible_orders)}</strong></td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!(cohorts.data?.cohorts || []).length ? (
              <EmptyState title="No order cohorts yet" next="Add eligible order cohorts above to compute deterministic return rates." />
            ) : null}
          </div>
        </>
      ) : null}

      {tab === "returns" ? (
        <>
          <div className="grid cols-2">
            <form className="card" onSubmit={submitManualReturn}>
              <h2>Log Manual Return</h2>
              <div className="grid cols-2">
                <div className="field">
                  <label>SKU</label>
                  <input value={mSku} onChange={(e) => setMSku(e.target.value)} placeholder="e.g. SKU-NP-JKT01" required />
                </div>
                <div className="field">
                  <label>Defect Code (leave blank to infer via NLP)</label>
                  <input list="defect-options" value={mDefect} onChange={(e) => setMDefect(e.target.value)} placeholder="auto-inferred if blank" />
                  <datalist id="defect-options">
                    {DEFECT_CODES.map((c) => <option key={c} value={c} />)}
                  </datalist>
                </div>
              </div>
              <div className="grid cols-3">
                <div className="field">
                  <label>Order ID (for dedup)</label>
                  <input value={mOrderId} onChange={(e) => setMOrderId(e.target.value)} placeholder="ORD-1001" />
                </div>
                <div className="field">
                  <label>Variant</label>
                  <input value={mVariant} onChange={(e) => setMVariant(e.target.value)} placeholder="Navy" />
                </div>
                <div className="field">
                  <label>Size</label>
                  <input value={mSize} onChange={(e) => setMSize(e.target.value)} placeholder="L" />
                </div>
              </div>
              <div className="field">
                <label>Category (optional)</label>
                <input value={mCategory} onChange={(e) => setMCategory(e.target.value)} placeholder="Outerwear & Jackets" />
              </div>
              <div className="field">
                <label>Return Reason Text (PII-redacted &amp; analyzed)</label>
                <textarea value={mReason} onChange={(e) => setMReason(e.target.value)} placeholder="The zipper broke after two days of use." />
              </div>
              <button className="btn" type="submit" disabled={busy}>Record Return</button>
            </form>

            <form className="card" onSubmit={uploadReturns}>
              <h2>Bulk Upload Returns (CSV / JSON)</h2>
              <div className="field"><label>Returns CSV/JSON</label><input name="file" type="file" required /></div>
              <div className="field"><label>Catalog CSV/JSON (optional)</label><input name="catalog" type="file" /></div>
              <div className="field"><label>Cohorts CSV/JSON (optional)</label><input name="cohorts" type="file" /></div>
              <button className="btn" type="submit" disabled={busy}>Import Returns</button>
              {result ? (
                <div style={{ marginTop: 10 }}>
                  <p className="small">
                    Accepted {result.accepted} (updated {result.updated ?? 0}). Rejected {result.rejected}.
                  </p>
                  {(result.errors || []).map((row, index) => (
                    <p className="small error-text" key={`${row.row_number}-${index}`}>{row.error_code}: {row.error_reason}</p>
                  ))}
                </div>
              ) : null}
            </form>
          </div>

          {(summary.data?.by_sku?.length || summary.data?.by_brand?.length || summary.data?.by_category?.length) ? (
            <div className="grid cols-2">
              <div className="card table-wrap">
                <h2>Return Rate by SKU</h2>
                <table>
                  <thead><tr><th>SKU</th><th>Brand / Category</th><th>Returned / Eligible</th><th>Rate</th><th></th></tr></thead>
                  <tbody>
                    {(summary.data?.by_sku || []).map((row) => (
                      <tr key={row.sku}>
                        <td><SkuChip sku={row.sku} /></td>
                        <td>
                          <div className="pill-row">
                            <BrandChip name={row.brand} />
                            <CategoryChip name={row.category_name} />
                          </div>
                        </td>
                        <td>{row.returned_orders} / {row.eligible_orders ?? "—"}</td>
                        <td>
                          <strong>{formatRate(row.return_rate, row.return_rate_status)}</strong>
                          {row.return_rate_note ? <div className="small muted">{row.return_rate_note}</div> : null}
                        </td>
                        <td>
                          <button className="btn-secondary" type="button" onClick={() => openQaFromRollup(row.sku, null)}>
                            Open QA Task
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="card table-wrap">
                <h2>Return Rate by Brand &amp; Category</h2>
                <table>
                  <thead><tr><th>Brand</th><th>Returned / Eligible</th><th>Rate</th></tr></thead>
                  <tbody>
                    {(summary.data?.by_brand || []).map((row) => (
                      <tr key={row.brand}>
                        <td><BrandChip name={row.brand} /></td>
                        <td>{row.returned_orders} / {row.eligible_orders ?? "—"}</td>
                        <td><strong>{formatRate(row.return_rate, row.return_rate_status)}</strong></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <table style={{ marginTop: 12 }}>
                  <thead><tr><th>Category</th><th>Returned / Eligible</th><th>Rate</th></tr></thead>
                  <tbody>
                    {(summary.data?.by_category || []).map((row) => (
                      <tr key={row.category_name}>
                        <td><CategoryChip name={row.category_name} /></td>
                        <td>{row.returned_orders} / {row.eligible_orders ?? "—"}</td>
                        <td><strong>{formatRate(row.return_rate, row.return_rate_status)}</strong></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : null}

          {(summary.data?.by_variant_defect || []).length ? (
            <div className="card table-wrap">
              <h2>Variant / Size / Defect Breakdown</h2>
              <table>
                <thead><tr><th>SKU</th><th>Brand</th><th>Variant / Size</th><th>Defect</th><th>Returns</th><th></th></tr></thead>
                <tbody>
                  {(summary.data?.by_variant_defect || []).map((row, idx) => (
                    <tr key={`${row.sku}-${row.variant}-${row.size}-${row.defect_code}-${idx}`}>
                      <td><SkuChip sku={row.sku} /></td>
                      <td><BrandChip name={row.brand} /></td>
                      <td>{[row.variant, row.size].filter(Boolean).join(" / ") || "—"}</td>
                      <td>
                        <span className="chip negative">{row.defect_code}</span>
                        {row.inferred_count > 0 ? <span className="small muted"> ({row.inferred_count} NLP-inferred)</span> : null}
                      </td>
                      <td><strong>{row.return_count}</strong></td>
                      <td>
                        <button
                          className="btn-secondary"
                          type="button"
                          onClick={() => openQaFromRollup(row.sku, row.defect_code)}
                        >
                          Open QA Task
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}

          <div className="card table-wrap">
            <h2>Owned Return Records</h2>
            <table>
              <thead><tr><th>SKU</th><th>Order ID</th><th>Variant / Size</th><th>Defect</th><th>Returned</th><th>Comment (Redacted)</th></tr></thead>
              <tbody>
                {(returns.data?.returns || []).map((row) => (
                  <tr key={row.id}>
                    <td><SkuChip sku={row.sku} /></td>
                    <td className="small"><code>{row.order_id || "—"}</code></td>
                    <td>{[row.variant, row.size].filter(Boolean).join(" / ") || "—"}</td>
                    <td>
                      {row.defect_code ? <span className="chip negative">{row.defect_code}</span> : "—"}
                      {row.defect_source === "inferred_nlp" ? <div className="small muted">inferred_nlp</div> : null}
                    </td>
                    <td>{formatDate(row.returned_at)}</td>
                    <td>{row.comment_redacted ? <div className="quote">{row.comment_redacted}</div> : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!returns.data?.returns?.length ? <EmptyState title="No returns yet" next="Log a manual return or upload CSV/JSON returns above." /> : null}
          </div>
        </>
      ) : null}

      {tab === "qa" ? (
        <div className="card">
          <h2>QA Follow-Up Tasks</h2>
          <form onSubmit={createQa} style={{ marginBottom: 14 }}>
            <div className="grid cols-4">
              <div className="field">
                <label>SKU</label>
                <input value={qaSku} onChange={(e) => setQaSku(e.target.value)} placeholder="SKU-NP-JKT01" required />
              </div>
              <div className="field">
                <label>Defect Code</label>
                <input list="defect-options-qa" value={qaDefect} onChange={(e) => setQaDefect(e.target.value)} />
                <datalist id="defect-options-qa">
                  {DEFECT_CODES.map((c) => <option key={c} value={c} />)}
                </datalist>
              </div>
              <div className="field">
                <label>Severity</label>
                <select value={qaSeverity} onChange={(e) => setQaSeverity(e.target.value as "low" | "medium" | "high" | "critical")}>
                  <option value="low">low</option>
                  <option value="medium">medium</option>
                  <option value="high">high</option>
                  <option value="critical">critical</option>
                </select>
              </div>
              <div className="field">
                <label>Task Title</label>
                <input value={qaTitle} onChange={(e) => setQaTitle(e.target.value)} placeholder="Inspect batch zipper supplier" required />
              </div>
            </div>
            <div className="field">
              <label>Notes (optional — verified return rate and redacted return/feedback evidence attach automatically)</label>
              <input value={qaDesc} onChange={(e) => setQaDesc(e.target.value)} placeholder="Batch QA inspection notes" />
            </div>
            <button className="btn" type="submit">Open QA Task</button>
          </form>

          {(qaTasks.data?.tasks || []).length ? (
            <div className="table-wrap">
              <table>
                <thead><tr><th>SKU / Defect / Severity</th><th>Task, Verified Rate &amp; Redacted Evidence</th><th>Status</th></tr></thead>
                <tbody>
                  {(qaTasks.data?.tasks || []).map((task) => (
                    <tr key={task.id}>
                      <td>
                        <div className="pill-row">
                          <SkuChip sku={task.sku} />
                          {task.defect_code ? <span className="chip negative">{task.defect_code}</span> : null}
                          <SeverityChip value={task.severity} />
                        </div>
                        {task.return_rate_pct != null ? (
                          <div className="small muted" style={{ marginTop: 4 }}>
                            Return rate: <strong>{task.return_rate_pct}%</strong>
                          </div>
                        ) : null}
                        <div className="small muted">
                          Returns: {(task.linked_return_ids || []).length} · Feedbacks: {(task.linked_feedback_ids || task.evidence_feedback_ids || []).length}
                        </div>
                      </td>
                      <td>
                        <strong>{task.title}</strong>
                        {task.description ? <div className="small muted">{task.description}</div> : null}
                        {(task.evidence_quotes || []).slice(0, 3).map((q, idx) => (
                          <div className="quote small" key={`${q.feedback_id}-${idx}`}>{q.quote}</div>
                        ))}
                        {task.resolved_at ? (
                          <div className="small ok-text">Resolved at {formatDate(task.resolved_at)}</div>
                        ) : null}
                      </td>
                      <td>
                        <select value={task.status} onChange={(e) => patchTask(task.id, { status: e.target.value })}>
                          <option value="open">open</option>
                          <option value="in_progress">in_progress</option>
                          <option value="resolved">resolved</option>
                        </select>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="small muted">No QA follow-up tasks open yet.</p>
          )}
        </div>
      ) : null}
    </div>
  );
}
