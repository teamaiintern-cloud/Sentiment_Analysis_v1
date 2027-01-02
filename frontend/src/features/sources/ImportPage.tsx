import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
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
  TierChip,
  UnmappedChip,
} from "../../components/ui/Chips";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type { ImportErrorRow, PipelineTrace, ProductCategory, ProductLink } from "../../lib/api/types";

type ImportItemOut = {
  id: string;
  external_id: string;
  detected_language: string | null;
  lang: string | null;
  original_text: string;
  redacted_original: string;
  translated_text: string | null;
  english_text: string | null;
  is_translated: boolean;
  was_translated: boolean;
  translation_status: string | null;
  analysis_status?: string;
  overall_sentiment?: string;
  analysis_tier?: string;
  dataset_type?: string;
  offering_type?: string;
  competitor_name?: string | null;
  product_sku?: string | null;
  product_name?: string | null;
  brand?: string | null;
  category_name?: string | null;
  product_links?: ProductLink[];
  is_duplicate_content?: boolean;
  duplicate_of_id?: string | null;
  was_updated?: boolean;
  pipeline_trace?: PipelineTrace | null;
};

type ImportResult = {
  source_id: string;
  accepted: number;
  rejected: number;
  updated?: number;
  duplicate_content_flagged?: number;
  file_metadata?: {
    file_name: string | null;
    file_size: number | null;
    file_path: string | null;
    stored_locally: boolean;
  } | null;
  errors: ImportErrorRow[];
  items: ImportItemOut[];
};

export function ImportPage() {
  const history = useApi<{ errors: ImportErrorRow[] }>("/v1/feedback/import-errors");
  const catList = useApi<{ categories: ProductCategory[] }>("/v1/catalog/categories");
  const [tab, setTab] = useState<"text" | "csv" | "json">("text");

  // Direct Text state
  const [text, setText] = useState("");
  const [datasetType, setDatasetType] = useState<"owned" | "competitor">("owned");
  const [competitorName, setCompetitorName] = useState("");
  const [channel, setChannel] = useState("web");
  const [skusInput, setSkusInput] = useState("");
  const [productName, setProductName] = useState("");
  const [brand, setBrand] = useState("");
  const [categoryName, setCategoryName] = useState("");
  const [region, setRegion] = useState("");

  // CSV / JSON state
  const [sourceId, setSourceId] = useState("");
  const [fileDataset, setFileDataset] = useState<"owned" | "competitor">("owned");
  const [fileCompetitor, setFileCompetitor] = useState("");
  const [jsonText, setJsonText] = useState("");

  const [result, setResult] = useState<ImportResult | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submitDirectText(event: FormEvent) {
    event.preventDefault();
    if (!text.trim()) return;
    setBusy(true);
    setError("");
    try {
      const payload: Record<string, unknown> = {
        text: text.trim(),
        dataset_type: datasetType,
      };
      if (datasetType === "competitor" && competitorName.trim()) {
        payload.competitor_name = competitorName.trim();
      }
      if (channel.trim()) payload.channel = channel.trim();
      const parsedSkus = skusInput
        .split(/[,;]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      if (parsedSkus.length === 1) {
        payload.product_sku = parsedSkus[0];
      } else if (parsedSkus.length > 1) {
        payload.product_skus = parsedSkus;
      }
      if (productName.trim()) payload.product_name = productName.trim();
      if (brand.trim()) payload.brand = brand.trim();
      if (categoryName.trim()) payload.category_name = categoryName.trim();
      if (region.trim()) payload.region = region.trim();

      const res = await api<ImportResult>("/v1/feedback/imports", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      setResult(res);
      setText("");
      history.reload();
      catList.reload();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function submitFile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const file = (form.elements.namedItem("file") as HTMLInputElement)?.files?.[0];
    if (!file) return;
    setBusy(true);
    setError("");
    try {
      const body = new FormData();
      body.append("file", file);
      body.append("dataset_type", fileDataset);
      if (fileDataset === "competitor" && fileCompetitor.trim()) {
        body.append("competitor_name", fileCompetitor.trim());
      }
      if (sourceId.trim()) body.append("source_id", sourceId.trim());
      const res = await api<ImportResult>("/v1/feedback/imports", { method: "POST", body });
      setResult(res);
      history.reload();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function submitJsonPaste() {
    if (!jsonText.trim()) return;
    setBusy(true);
    setError("");
    try {
      const parsed = JSON.parse(jsonText);
      const bodyPayload = Array.isArray(parsed)
        ? {
            dataset_type: fileDataset,
            ...(fileDataset === "competitor" && fileCompetitor.trim()
              ? { competitor_name: fileCompetitor.trim() }
              : {}),
            items: parsed,
          }
        : parsed;
      const res = await api<ImportResult>("/v1/feedback/imports", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(bodyPayload),
      });
      setResult(res);
      history.reload();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (history.loading) return <div className="page"><LoadingState /></div>;
  if (history.error) return <div className="page"><ErrorState message={history.error} /></div>;

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Ingest Feedback</h1>
          <p className="muted">
            Submit random text or upload CSV / JSON files. Supports single or comma-separated multi-SKU inputs,
            automatic catalog alias matching (zero-cost local EntityRuler), service vs. product classification,
            and hard Owned / Competitor dataset isolation. Raw uploaded files save locally on disk.
          </p>
        </div>
      </div>

      <div className="tabs">
        <button className={`tab ${tab === "text" ? "active" : ""}`} type="button" onClick={() => setTab("text")}>
          1. Type Text
        </button>
        <button className={`tab ${tab === "csv" ? "active" : ""}`} type="button" onClick={() => setTab("csv")}>
          2. Upload CSV
        </button>
        <button className={`tab ${tab === "json" ? "active" : ""}`} type="button" onClick={() => setTab("json")}>
          3. Upload JSON
        </button>
      </div>

      {tab === "text" ? (
        <form className="card" onSubmit={submitDirectText}>
          <h2>Direct Text Input</h2>
          <div className="field">
            <label htmlFor="direct-text">Customer feedback text</label>
            <textarea
              id="direct-text"
              placeholder="e.g. The Aero Jacket zipper broke on day one, but the Trail Sneakers are super comfortable and delivery was fast."
              value={text}
              onChange={(e) => setText(e.target.value)}
              required
            />
          </div>
          <div className="grid cols-3">
            <div className="field">
              <label htmlFor="dataset-select">Dataset</label>
              <select
                id="dataset-select"
                value={datasetType}
                onChange={(e) => setDatasetType(e.target.value as "owned" | "competitor")}
              >
                <option value="owned">Owned</option>
                <option value="competitor">Competitor (Isolated)</option>
              </select>
            </div>
            {datasetType === "competitor" ? (
              <div className="field">
                <label htmlFor="competitor-name">Competitor Name</label>
                <input
                  id="competitor-name"
                  value={competitorName}
                  onChange={(e) => setCompetitorName(e.target.value)}
                  placeholder="e.g. RivalWear"
                />
              </div>
            ) : (
              <div className="field">
                <label htmlFor="brand">Brand / Company (optional)</label>
                <input
                  id="brand"
                  value={brand}
                  onChange={(e) => setBrand(e.target.value)}
                  placeholder="e.g. NorthPeak Apparel"
                />
              </div>
            )}
            <div className="field">
              <label htmlFor="sku">Product SKU(s) (optional, comma-separated)</label>
              <input
                id="sku"
                value={skusInput}
                onChange={(e) => setSkusInput(e.target.value)}
                placeholder="e.g. SKU-NP-JKT01, SKU-NP-SNK02"
              />
            </div>
          </div>
          <div className="grid cols-3">
            <div className="field">
              <label htmlFor="product-name">Product Name (optional)</label>
              <input
                id="product-name"
                value={productName}
                onChange={(e) => setProductName(e.target.value)}
                placeholder="e.g. Aero Winter Jacket"
              />
            </div>
            <div className="field">
              <label htmlFor="category">Category (optional — auto-inferred if blank)</label>
              <input
                id="category"
                list="category-options"
                value={categoryName}
                onChange={(e) => setCategoryName(e.target.value)}
                placeholder="Select or type category"
              />
              <datalist id="category-options">
                {(catList.data?.categories || []).map((c) => (
                  <option key={c.id} value={c.name} />
                ))}
              </datalist>
            </div>
            <div className="field">
              <label htmlFor="channel">Channel / Region (optional)</label>
              <div className="grid cols-2">
                <input id="channel" value={channel} onChange={(e) => setChannel(e.target.value)} placeholder="web / app" />
                <input id="region" value={region} onChange={(e) => setRegion(e.target.value)} placeholder="US / PK" />
              </div>
            </div>
          </div>
          <button className="btn" type="submit" disabled={busy || !text.trim()}>
            {busy ? "Analyzing…" : "Submit & Analyze"}
          </button>
        </form>
      ) : null}

      {tab === "csv" ? (
        <form className="card" onSubmit={submitFile}>
          <h2>Upload CSV File</h2>
          <p className="small muted">
            Review text is detected from columns such as <code>text</code>, <code>review</code>, <code>ReviewText</code>,{" "}
            <code>comment</code>, or <code>feedback</code>. Product/category columns such as <code>Category</code>,{" "}
            <code>product_name</code>, <code>product_sku</code>, <code>brand</code>, and <code>channel</code> are mapped automatically.
          </p>
          <div className="grid cols-2">
            <div className="field">
              <label htmlFor="csv-dataset">Dataset</label>
              <select
                id="csv-dataset"
                value={fileDataset}
                onChange={(e) => setFileDataset(e.target.value as "owned" | "competitor")}
              >
                <option value="owned">Owned</option>
                <option value="competitor">Competitor (Isolated)</option>
              </select>
            </div>
            {fileDataset === "competitor" ? (
              <div className="field">
                <label htmlFor="csv-comp">Competitor Name</label>
                <input
                  id="csv-comp"
                  value={fileCompetitor}
                  onChange={(e) => setFileCompetitor(e.target.value)}
                  placeholder="e.g. RivalWear"
                />
              </div>
            ) : (
              <div className="field">
                <label htmlFor="csv-source">Existing Source ID (optional — upsert by external_id)</label>
                <input
                  id="csv-source"
                  value={sourceId}
                  onChange={(e) => setSourceId(e.target.value)}
                  placeholder="Leave blank for new source"
                />
              </div>
            )}
          </div>
          <div className="field">
            <label htmlFor="csv-file">CSV File (.csv)</label>
            <input id="csv-file" name="file" type="file" accept=".csv,text/csv" required />
          </div>
          <button className="btn" type="submit" disabled={busy}>
            {busy ? "Uploading & Analyzing…" : "Upload CSV"}
          </button>
        </form>
      ) : null}

      {tab === "json" ? (
        <div className="grid cols-2">
          <form className="card" onSubmit={submitFile}>
            <h2>Upload JSON File</h2>
            <p className="small muted">
              Upload a <code>.json</code> file containing an array of objects or <code>{"{\"items\": [...]}"}</code>.
              Supports <code>product_skus</code> arrays for multi-product reviews.
            </p>
            <div className="field">
              <label htmlFor="json-dataset">Dataset</label>
              <select
                id="json-dataset"
                value={fileDataset}
                onChange={(e) => setFileDataset(e.target.value as "owned" | "competitor")}
              >
                <option value="owned">Owned</option>
                <option value="competitor">Competitor (Isolated)</option>
              </select>
            </div>
            {fileDataset === "competitor" ? (
              <div className="field">
                <label htmlFor="json-comp">Competitor Name</label>
                <input
                  id="json-comp"
                  value={fileCompetitor}
                  onChange={(e) => setFileCompetitor(e.target.value)}
                  placeholder="e.g. AudioMax"
                />
              </div>
            ) : null}
            <div className="field">
              <label htmlFor="json-file">JSON File (.json)</label>
              <input id="json-file" name="file" type="file" accept=".json,application/json" required />
            </div>
            <div className="field">
              <label htmlFor="json-source">Existing Source ID (optional)</label>
              <input
                id="json-source"
                value={sourceId}
                onChange={(e) => setSourceId(e.target.value)}
                placeholder="Leave blank for new source"
              />
            </div>
            <button className="btn" type="submit" disabled={busy}>
              {busy ? "Uploading & Analyzing…" : "Upload JSON File"}
            </button>
          </form>
          <div className="card">
            <h2>Or Paste JSON Records</h2>
            <div className="field">
              <label htmlFor="json-paste">JSON Array</label>
              <textarea
                id="json-paste"
                value={jsonText}
                onChange={(e) => setJsonText(e.target.value)}
                placeholder={
                  '[{"external_id": "rev-1", "product_skus": ["SKU-VS-HDP01", "SKU-VS-SPK02"], "brand": "VoltSound Tech", "category": "Electronics & Audio", "text": "Great sound quality on both devices!"}]'
                }
              />
            </div>
            <button className="btn-secondary" type="button" disabled={busy || !jsonText.trim()} onClick={submitJsonPaste}>
              {busy ? "Importing…" : "Import JSON Body"}
            </button>
          </div>
        </div>
      ) : null}

      {error ? <ErrorState message={error} /> : null}

      {result ? (
        <div className="card">
          <div className="page-header">
            <div>
              <h2>Import Summary</h2>
              <p className="small muted">
                Source ID: <code>{result.source_id}</code> · Accepted: <strong>{result.accepted}</strong> · Updated:{" "}
                <strong>{result.updated ?? 0}</strong> · Rejected: <strong>{result.rejected}</strong>
              </p>
            </div>
            <div className="pager">
              <Link className="btn-secondary" to="/products">
                Products Rollup →
              </Link>
              <Link className="btn-secondary" to="/feedback">
                View in Feedback &amp; Sentiment →
              </Link>
            </div>
          </div>

          {result.file_metadata?.stored_locally ? (
            <div className="trace-box" style={{ marginBottom: 12 }}>
              <strong>Local File Storage Verified:</strong> {result.file_metadata.file_name} (
              {result.file_metadata.file_size} bytes) saved at <code>{result.file_metadata.file_path}</code>
            </div>
          ) : null}

          {(result.items || []).map((item) => {
            const links = item.product_links || [];
            return (
              <div className="card" key={item.id} style={{ marginTop: 10 }}>
                <div className="pill-row">
                  <StatusChip value={item.analysis_status || "COMPLETED"} />
                  <SentimentChip value={item.overall_sentiment} />
                  <TierChip value={item.analysis_tier} />
                  <DatasetChip value={item.dataset_type} competitorName={item.competitor_name} />
                  <OfferingChip value={item.offering_type} />
                  <LangChip lang={item.detected_language || item.lang} translated={item.was_translated} />
                  {item.was_updated ? <span className="chip">Updated existing external_id</span> : null}
                  {item.is_duplicate_content ? (
                    <span className="chip review">Note: Identical text already exists (accepted transparently)</span>
                  ) : null}
                </div>
                {links.length ? (
                  <div className="pill-row" style={{ marginTop: 6 }}>
                    {links.map((lnk) =>
                      lnk.sku_id ? (
                        <span className="pill-row" key={lnk.id}>
                          <SkuChip sku={lnk.sku_code} />
                          <BrandChip name={lnk.brand} />
                          <CategoryChip name={lnk.category_name} />
                        </span>
                      ) : (
                        <UnmappedChip key={lnk.id} mention={lnk.raw_product_mention} />
                      ),
                    )}
                  </div>
                ) : (item.product_sku || item.product_name || item.category_name) ? (
                  <div className="pill-row" style={{ marginTop: 6 }}>
                    <SkuChip sku={item.product_sku} />
                    <BrandChip name={item.brand} />
                    <ProductChip name={item.product_name} />
                    <CategoryChip name={item.category_name} />
                  </div>
                ) : null}
                <div className="quote">
                  <strong>Original (Redacted):</strong> {item.redacted_original}
                </div>
                {item.was_translated && item.translated_text ? (
                  <div className="quote quote-translated">
                    <strong>Translated (English):</strong> {item.translated_text}
                  </div>
                ) : (
                  <p className="small muted">English detected — translation skipped.</p>
                )}
              </div>
            );
          })}

          {(result.errors || []).length ? (
            <div style={{ marginTop: 12 }}>
              <h3>Quarantined Rows ({result.errors.length})</h3>
              <table>
                <thead>
                  <tr><th>Row</th><th>External ID</th><th>Code</th><th>Reason</th></tr>
                </thead>
                <tbody>
                  {result.errors.map((row, index) => (
                    <tr key={`${row.row_number}-${index}`}>
                      <td>{row.row_number ?? "—"}</td>
                      <td>{row.external_id || "—"}</td>
                      <td>{row.error_code}</td>
                      <td>{row.error_reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="card table-wrap">
        <h2>Recent Import Errors</h2>
        {(history.data?.errors || []).length ? (
          <table>
            <thead>
              <tr><th>Row</th><th>External ID</th><th>Code</th><th>Reason</th></tr>
            </thead>
            <tbody>
              {history.data?.errors.slice(0, 50).map((row) => (
                <tr key={row.id || `${row.row_number}-${row.error_reason}`}>
                  <td>{row.row_number ?? "—"}</td>
                  <td>{row.external_id || "—"}</td>
                  <td>{row.error_code}</td>
                  <td>{row.error_reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <EmptyState title="No import errors" next="Malformed, empty, or spam rows quarantined during CSV/JSON upload will appear here." />
        )}
      </div>
    </div>
  );
}
