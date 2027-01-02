import { useMemo, useState, type FormEvent } from "react";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type { ProductCatalogSku } from "../../lib/api/types";
import { formatCount, formatDay } from "../../lib/format";

type ReturnItem = {
  id: string;
  return_id: string;
  sku_id: string | null;
  sku_code: string | null;
  product_name: string | null;
  brand: string | null;
  category_name: string | null;
  variant: string | null;
  size: string | null;
  quantity: number;
  customer_reason: string | null;
  return_reason_code: string | null;
  reason_category: string | null;
  defect_code: string | null;
  qa_confirmed_defect_code: string | null;
  item_status: string;
  feedback_id: string | null;
  linked_feedback: { id: string; text: string | null; overall_sentiment: string | null } | null;
  inspection: Inspection | null;
};

type Inspection = {
  id: string;
  return_item_id: string;
  inspection_status: string;
  qa_result: string | null;
  confirmed_defect_code: string | null;
  qa_notes: string | null;
  disposition: string | null;
  history?: { action: string; created_at: string | null }[];
  item?: ReturnItem | null;
};

type ReturnRow = {
  id: string;
  external_return_id: string;
  order_id: string | null;
  return_date: string | null;
  return_status: string;
  source: string;
  items: ReturnItem[];
};

type Analytics = {
  total_returns: number;
  total_returned_units: number;
  most_common_return_reason: string | null;
  qa_confirmed_defects: number;
  pending_inspections: number;
  return_reasons: Record<string, number>;
  by_sku: Record<string, number>;
  by_category: Record<string, number>;
  by_brand: Record<string, number>;
  reported_defects: Record<string, number>;
  qa_confirmed_defect_breakdown: Record<string, number>;
  qa_status: Record<string, number>;
  dispositions: Record<string, number>;
  trend: { date: string; return_count: number }[];
  return_rate_note: string;
};

const TABS = ["overview", "list", "import", "unmapped", "qa", "analytics"] as const;

export function ReturnsPage() {
  const [tab, setTab] = useState<(typeof TABS)[number]>("overview");
  const [q, setQ] = useState("");
  const [sku, setSku] = useState("");
  const [reason, setReason] = useState("");
  const [brand, setBrand] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [category, setCategory] = useState("");
  const [qaStatus, setQaStatus] = useState("");
  const [defectType, setDefectType] = useState("");
  const [page, setPage] = useState(1);
  const [mapReturnId, setMapReturnId] = useState("");
  const [mapSkuCol, setMapSkuCol] = useState("");
  const [mapReasonCol, setMapReasonCol] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");
  const [importResult, setImportResult] = useState<Record<string, unknown> | null>(null);

  const listUrl = useMemo(() => {
    const params = new URLSearchParams();
    if (q.trim()) params.set("q", q.trim());
    if (sku.trim()) params.set("sku", sku.trim());
    if (reason.trim()) params.set("reason", reason.trim());
    if (brand.trim()) params.set("brand", brand.trim());
    if (category.trim()) params.set("category_name", category.trim());
    if (qaStatus.trim()) params.set("qa_status", qaStatus.trim());
    if (defectType.trim()) params.set("defect_type", defectType.trim());
    if (startDate) params.set("start_date", startDate);
    if (endDate) params.set("end_date", endDate);
    params.set("page", String(page));
    params.set("page_size", "25");
    return `/v1/returns?${params.toString()}`;
  }, [q, sku, reason, brand, category, qaStatus, defectType, startDate, endDate, page]);

  const analyticsUrl = useMemo(() => {
    const params = new URLSearchParams();
    if (sku.trim()) params.set("sku", sku.trim());
    if (reason.trim()) params.set("reason", reason.trim());
    if (brand.trim()) params.set("brand", brand.trim());
    if (category.trim()) params.set("category_name", category.trim());
    if (qaStatus.trim()) params.set("qa_status", qaStatus.trim());
    if (defectType.trim()) params.set("defect_type", defectType.trim());
    if (startDate) params.set("start_date", startDate);
    if (endDate) params.set("end_date", endDate);
    const qs = params.toString();
    return qs ? `/v1/returns/analytics?${qs}` : "/v1/returns/analytics";
  }, [sku, reason, brand, category, qaStatus, defectType, startDate, endDate]);

  const analytics = useApi<Analytics>(analyticsUrl);
  const listed = useApi<{ total: number; returns: ReturnRow[] }>(listUrl);
  const unmapped = useApi<{ items: ReturnItem[] }>("/v1/returns/unmapped");
  const inspections = useApi<{ inspections: Inspection[] }>("/v1/returns/inspections");
  const skus = useApi<{ skus: ProductCatalogSku[] }>("/v1/catalog/skus");
  const detail = useApi<ReturnRow>(selectedId ? `/v1/returns/${selectedId}` : null);

  function reloadAll() {
    analytics.reload();
    listed.reload();
    unmapped.reload();
    inspections.reload();
    if (selectedId) detail.reload();
  }

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const file = (form.elements.namedItem("file") as HTMLInputElement).files?.[0];
    if (!file) return;
    const body = new FormData();
    body.append("file", file);
    const preview = (form.elements.namedItem("preview") as HTMLInputElement).checked;
    if (preview) body.append("dry_run", "true");
    const mapping: Record<string, string> = {};
    if (mapReturnId.trim()) mapping.external_return_id = mapReturnId.trim();
    if (mapSkuCol.trim()) mapping.sku = mapSkuCol.trim();
    if (mapReasonCol.trim()) mapping.customer_reason = mapReasonCol.trim();
    if (Object.keys(mapping).length) body.append("column_map", JSON.stringify(mapping));
    setError("");
    setMsg("");
    try {
      const result = await api<Record<string, unknown>>("/v1/returns/import", { method: "POST", body });
      setImportResult(result);
      setMsg(preview ? "Preview complete. No records were saved." : "Import finished.");
      if (!preview) reloadAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function mapSku(itemId: string, skuId: string) {
    setError("");
    try {
      await api(`/v1/returns/unmapped/${itemId}/map`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sku_id: skuId }),
      });
      setMsg("SKU mapped. The item is ready for QA.");
      reloadAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function startInspection(returnId: string, itemId: string) {
    setError("");
    try {
      await api(`/v1/returns/${returnId}/inspections`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ return_item_id: itemId }),
      });
      setMsg("Inspection started.");
      reloadAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function saveInspection(event: FormEvent<HTMLFormElement>, inspectionId: string) {
    event.preventDefault();
    const form = event.currentTarget;
    const payload = {
      inspection_status: (form.elements.namedItem("inspection_status") as HTMLSelectElement).value,
      qa_result: (form.elements.namedItem("qa_result") as HTMLSelectElement).value || null,
      confirmed_defect_code: (form.elements.namedItem("confirmed_defect_code") as HTMLInputElement).value || null,
      disposition: (form.elements.namedItem("disposition") as HTMLSelectElement).value || null,
      qa_notes: (form.elements.namedItem("qa_notes") as HTMLTextAreaElement).value || null,
    };
    setError("");
    try {
      await api(`/v1/returns/inspections/${inspectionId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      setMsg("Inspection saved.");
      reloadAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function linkFeedback(returnId: string, itemId: string, feedbackId: string) {
    setError("");
    try {
      await api(`/v1/returns/${returnId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items: [{ id: itemId, feedback_id: feedbackId || null }] }),
      });
      setMsg("Feedback link updated. The return and the review stay separate records.");
      reloadAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function correctReason(returnId: string, itemId: string, code: string) {
    setError("");
    try {
      await api(`/v1/returns/${returnId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items: [{ id: itemId, return_reason_code: code }] }),
      });
      setMsg("Return reason updated. The original customer wording is unchanged.");
      reloadAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  const loading = analytics.loading || listed.loading;
  if (loading && !analytics.data) return <div className="page"><LoadingState /></div>;
  if (analytics.error) return <div className="page"><ErrorState message={analytics.error} /></div>;

  const a = analytics.data;
  const selected = detail.data;

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Returns and QA</h1>
          <p className="muted">
            Operational return records stay separate from customer reviews. Counts below are return counts, not return rates.
          </p>
        </div>
      </div>

      <div className="tabs" style={{ marginBottom: 16 }}>
        {TABS.map((name) => (
          <button key={name} className={`tab ${tab === name ? "active" : ""}`} type="button" onClick={() => setTab(name)}>
            {name === "qa" ? "QA inspections" : name[0].toUpperCase() + name.slice(1)}
          </button>
        ))}
      </div>

      {error ? <ErrorState message={error} /> : null}
      {msg ? <p className="ok-text">{msg}</p> : null}

      {tab === "overview" ? (
        <>
          <div className="grid cols-4">
            <div className="card"><div className="muted">Total returns</div><div className="metric">{formatCount(a?.total_returns)}</div></div>
            <div className="card"><div className="muted">Returned units</div><div className="metric">{formatCount(a?.total_returned_units)}</div></div>
            <div className="card"><div className="muted">Most common reason</div><div className="metric" style={{ fontSize: 18 }}>{a?.most_common_return_reason || "—"}</div></div>
            <div className="card"><div className="muted">Pending inspections</div><div className="metric">{formatCount(a?.pending_inspections)}</div></div>
          </div>
          <div className="card">
            <h2>QA-confirmed defects</h2>
            <div className="metric">{formatCount(a?.qa_confirmed_defects)}</div>
            <p className="small muted">{a?.return_rate_note}</p>
          </div>
        </>
      ) : null}

      {tab === "list" ? (
        <>
          <div className="card">
            <div className="filter-bar">
              <input placeholder="Search return ID, SKU, reason" value={q} onChange={(e) => setQ(e.target.value)} />
              <input placeholder="SKU" value={sku} onChange={(e) => setSku(e.target.value)} />
              <input placeholder="Brand" value={brand} onChange={(e) => setBrand(e.target.value)} />
              <input placeholder="Reason code" value={reason} onChange={(e) => setReason(e.target.value)} />
              <input placeholder="Category" value={category} onChange={(e) => { setCategory(e.target.value); setPage(1); }} />
              <input placeholder="QA status" value={qaStatus} onChange={(e) => { setQaStatus(e.target.value); setPage(1); }} />
              <input placeholder="Defect type" value={defectType} onChange={(e) => { setDefectType(e.target.value); setPage(1); }} />
              <input type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
              <input type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} />
            </div>
          </div>
          <div className="card table-wrap">
            <table>
              <thead>
                <tr><th>Return ID</th><th>Product</th><th>SKU</th><th>Qty</th><th>Reason</th><th>Date</th><th>Status</th></tr>
              </thead>
              <tbody>
                {(listed.data?.returns || []).flatMap((row) =>
                  row.items.map((item) => (
                    <tr key={item.id}>
                      <td><button className="btn-secondary" type="button" onClick={() => setSelectedId(row.id)}>{row.external_return_id}</button></td>
                      <td>{item.product_name || "Unmapped"}</td>
                      <td>{item.sku_code}</td>
                      <td>{item.quantity}</td>
                      <td>{item.return_reason_code}</td>
                      <td>{formatDay(row.return_date)}</td>
                      <td>{item.item_status}</td>
                    </tr>
                  )),
                )}
              </tbody>
            </table>
            {!listed.data?.returns.length ? <EmptyState title="No returns yet" next="Import a CSV or JSON return file." /> : null}
            <div className="pager" style={{ marginTop: 12 }}>
              <button className="btn-secondary" type="button" disabled={page <= 1} onClick={() => setPage((value) => Math.max(1, value - 1))}>Previous</button>
              <span className="small muted">Page {page} · {listed.data?.total ?? 0} returns</span>
              <button className="btn-secondary" type="button" disabled={(listed.data?.total ?? 0) <= page * 25} onClick={() => setPage((value) => value + 1)}>Next</button>
            </div>
          </div>
          {selected ? (
            <div className="card">
              <h2>Return {selected.external_return_id}</h2>
              <p className="small muted">Order {selected.order_id || "—"} · {selected.return_status} · {selected.source}</p>
              {selected.items.map((item) => (
                <div key={item.id} className="card" style={{ marginTop: 12 }}>
                  <p><strong>{item.product_name || "Unmapped product"}</strong> · {item.sku_code} · qty {item.quantity}</p>
                  <p>Customer reason: {item.customer_reason || "—"}</p>
                  <p>Normalized reason: {item.return_reason_code} ({item.reason_category})</p>
                  <p>Inferred defect: {item.defect_code || "—"} · QA-confirmed defect: {item.qa_confirmed_defect_code || "—"}</p>
                  <div className="grid cols-2">
                    <div className="field">
                      <label>Correct normalized reason</label>
                      <input defaultValue={item.return_reason_code || ""} onBlur={(e) => e.target.value && correctReason(selected.id, item.id, e.target.value)} />
                    </div>
                    <div className="field">
                      <label>Link owned feedback ID</label>
                      <input defaultValue={item.feedback_id || ""} onBlur={(e) => linkFeedback(selected.id, item.id, e.target.value)} />
                    </div>
                  </div>
                  {item.linked_feedback ? <p className="quote">{item.linked_feedback.text}</p> : <p className="small muted">No linked customer feedback.</p>}
                  {item.inspection ? (
                    <p className="small">Inspection: {item.inspection.inspection_status} · {item.inspection.qa_result || "no result yet"} · {item.inspection.disposition || "no disposition"}</p>
                  ) : (
                    <button className="btn" type="button" onClick={() => startInspection(selected.id, item.id)}>Start inspection</button>
                  )}
                </div>
              ))}
            </div>
          ) : null}
        </>
      ) : null}

      {tab === "import" ? (
        <form className="card" onSubmit={upload}>
          <h2>Import returns</h2>
          <p className="small muted">CSV or JSON. Unknown SKUs go to the unmapped queue. Catalog products are not created automatically.</p>
          <div className="field">
            <label>CSV or JSON file</label>
            <input name="file" type="file" accept=".csv,.json" required />
          </div>
          <div className="grid cols-3">
            <div className="field">
              <label>Return ID column</label>
              <input value={mapReturnId} onChange={(e) => setMapReturnId(e.target.value)} placeholder="external_return_id" />
            </div>
            <div className="field">
              <label>SKU column</label>
              <input value={mapSkuCol} onChange={(e) => setMapSkuCol(e.target.value)} placeholder="sku" />
            </div>
            <div className="field">
              <label>Reason column</label>
              <input value={mapReasonCol} onChange={(e) => setMapReasonCol(e.target.value)} placeholder="customer_reason" />
            </div>
          </div>
          <label className="small"><input name="preview" type="checkbox" /> Preview only</label>
          <div style={{ marginTop: 12 }}>
            <button className="btn" type="submit">Import returns</button>
          </div>
          {importResult ? (
            <div style={{ marginTop: 12 }}>
              <p>Accepted {String(importResult.accepted)}. Unmapped {String(importResult.unmapped)}. Duplicates {String(importResult.duplicates)}. Rejected {String(importResult.rejected)}.</p>
              {Array.isArray(importResult.preview) && importResult.preview.length ? (
                <div className="table-wrap">
                  <table>
                    <thead><tr><th>Row</th><th>Return ID</th><th>SKU</th><th>Status</th></tr></thead>
                    <tbody>
                      {(importResult.preview as { row_number: number; external_return_id?: string; sku?: string; status?: string }[]).map((row) => (
                        <tr key={row.row_number}><td>{row.row_number}</td><td>{row.external_return_id}</td><td>{row.sku}</td><td>{row.status}</td></tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}
              {Array.isArray(importResult.errors) && importResult.errors.length ? (
                <ul>
                  {(importResult.errors as { row_number: number; error_reason: string }[]).map((row, idx) => (
                    <li key={idx}>Row {row.row_number}: {row.error_reason}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
        </form>
      ) : null}

      {tab === "unmapped" ? (
        <div className="card table-wrap">
          <h2>Unmapped return SKUs</h2>
          {(unmapped.data?.items || []).map((item) => (
            <div key={item.id} className="grid cols-2" style={{ marginBottom: 12 }}>
              <div>
                <strong>{item.sku_code}</strong>
                <div className="small muted">{item.customer_reason || "No customer reason"}</div>
              </div>
              <select defaultValue="" onChange={(e) => e.target.value && mapSku(item.id, e.target.value)}>
                <option value="">Map to catalog SKU</option>
                {(skus.data?.skus || []).map((row) => (
                  <option key={row.id} value={row.id}>{row.sku} · {row.product_name}</option>
                ))}
              </select>
            </div>
          ))}
          {!unmapped.data?.items.length ? <EmptyState title="No unmapped SKUs" next="Unknown SKUs from return imports appear here." /> : null}
        </div>
      ) : null}

      {tab === "qa" ? (
        <div className="card">
          <h2>QA inspections</h2>
          {(inspections.data?.inspections || []).map((row) => (
            <form key={row.id} className="card" style={{ marginBottom: 12 }} onSubmit={(e) => saveInspection(e, row.id)}>
              <p><strong>{row.item?.sku_code}</strong> · {row.item?.product_name} · {row.inspection_status}</p>
              <p className="small">Customer claim: {row.item?.customer_reason || "—"} · reported {row.item?.return_reason_code}</p>
              {row.inspection_status === "pending" && row.item ? (
                <button className="btn-secondary" type="button" onClick={() => startInspection(row.item!.return_id, row.item!.id)}>Start inspection</button>
              ) : null}
              <div className="grid cols-2">
                <div className="field">
                  <label>Status</label>
                  <select name="inspection_status" defaultValue={row.inspection_status === "pending" ? "in_progress" : row.inspection_status}>
                    <option value="in_progress">in_progress</option>
                    <option value="completed">completed</option>
                  </select>
                </div>
                <div className="field">
                  <label>QA result</label>
                  <select name="qa_result" defaultValue={row.qa_result || ""}>
                    <option value="">Select result</option>
                    <option value="defect_confirmed">defect_confirmed</option>
                    <option value="no_defect_found">no_defect_found</option>
                    <option value="unable_to_verify">unable_to_verify</option>
                    <option value="needs_further_inspection">needs_further_inspection</option>
                  </select>
                </div>
                <div className="field">
                  <label>Confirmed defect</label>
                  <input name="confirmed_defect_code" defaultValue={row.confirmed_defect_code || row.item?.defect_code || ""} />
                </div>
                <div className="field">
                  <label>Disposition</label>
                  <select name="disposition" defaultValue={row.disposition || ""}>
                    <option value="">Select disposition</option>
                    <option value="repair">repair</option>
                    <option value="replacement">replacement</option>
                    <option value="refund">refund</option>
                    <option value="restock">restock</option>
                    <option value="scrap">scrap</option>
                    <option value="return_to_customer">return_to_customer</option>
                    <option value="other">other</option>
                  </select>
                </div>
              </div>
              <div className="field">
                <label>QA notes</label>
                <textarea name="qa_notes" defaultValue={row.qa_notes || ""} />
              </div>
              <button className="btn" type="submit">Save inspection</button>
              {(row.history || []).length ? (
                <p className="small muted">History: {(row.history || []).map((ev) => ev.action).join(" → ")}</p>
              ) : null}
            </form>
          ))}
          {!inspections.data?.inspections.length ? <EmptyState title="No inspections" next="Mapped returns create pending QA inspections." /> : null}
        </div>
      ) : null}

      {tab === "analytics" ? (
        <>
          <div className="card">
            <div className="filter-bar">
              <input placeholder="SKU" value={sku} onChange={(e) => setSku(e.target.value)} />
              <input placeholder="Brand" value={brand} onChange={(e) => setBrand(e.target.value)} />
              <input placeholder="Reason code" value={reason} onChange={(e) => setReason(e.target.value)} />
              <input placeholder="Category" value={category} onChange={(e) => setCategory(e.target.value)} />
              <input placeholder="QA status" value={qaStatus} onChange={(e) => setQaStatus(e.target.value)} />
              <input placeholder="Defect type" value={defectType} onChange={(e) => setDefectType(e.target.value)} />
              <input type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
              <input type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} />
            </div>
            <p className="small muted">{a?.return_rate_note}</p>
          </div>
          <div className="grid cols-2">
            <Breakdown title="Return reasons" data={a?.return_reasons} />
            <Breakdown title="Returned units by SKU" data={a?.by_sku} />
            <Breakdown title="Returned units by category" data={a?.by_category} />
            <Breakdown title="Returned units by brand" data={a?.by_brand} />
            <Breakdown title="Reported defects" data={a?.reported_defects} />
            <Breakdown title="QA-confirmed defects" data={a?.qa_confirmed_defect_breakdown} />
            <Breakdown title="QA status" data={a?.qa_status} />
            <Breakdown title="Dispositions" data={a?.dispositions} />
          </div>
          <div className="card table-wrap">
            <h2>Return counts over time</h2>
            <table>
              <thead><tr><th>Date</th><th>Returns</th></tr></thead>
              <tbody>
                {(a?.trend || []).map((row) => (
                  <tr key={row.date}><td>{row.date}</td><td>{row.return_count}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : null}
    </div>
  );
}

function Breakdown({ title, data }: { title: string; data?: Record<string, number> }) {
  const entries = Object.entries(data || {});
  return (
    <div className="card table-wrap">
      <h2>{title}</h2>
      {entries.length ? (
        <table>
          <tbody>
            {entries.map(([key, value]) => (
              <tr key={key}><td>{key}</td><td>{value}</td></tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="muted">No data for this filter.</p>
      )}
    </div>
  );
}
