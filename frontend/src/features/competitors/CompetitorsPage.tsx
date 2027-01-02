import { useMemo, useState, type FormEvent } from "react";
import { BrandChip, DatasetChip, SentimentChip, ThemeChip } from "../../components/ui/Chips";
import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type { FeedbackItem, ProductCategory } from "../../lib/api/types";
import { formatCount } from "../../lib/format";

type Overview = {
  competitor_count: number;
  dataset_count: number;
  review_count: number;
  sentiment_split: Record<string, number>;
  sentiment_percentages: Record<string, number | null>;
  competitors: { competitor_name: string; review_count: number; dataset_count: number }[];
};

type Dataset = {
  id: string;
  name: string;
  competitor_name: string | null;
  source_platform: string | null;
  channel: string | null;
  category_name: string | null;
  record_count: number;
  import_status: string;
  collected_at: string | null;
};

type Compare = {
  n_owned: number;
  n_competitor: number;
  small_sample_notes?: string[];
  fairness_notes?: string[];
  theme_comparison?: { theme_id: string; owned_count: number; competitor_count: number; owned_pct: number | null; competitor_pct: number | null }[];
  owned: {
    feedback_count: number;
    sentiment_split?: Record<string, number>;
    sentiment_percentages?: Record<string, number | null>;
    theme_distribution?: Record<string, number>;
  };
  competitor: {
    feedback_count: number;
    sentiment_split?: Record<string, number>;
    sentiment_percentages?: Record<string, number | null>;
    theme_distribution?: Record<string, number>;
  };
  competitors_by_name?: {
    competitor_name: string;
    n_competitor: number;
    sentiment_split: Record<string, number>;
    theme_distribution: Record<string, number>;
  }[];
};

type Analytics = {
  n_competitor: number;
  sentiment_split: Record<string, number>;
  sentiment_percentages: Record<string, number | null>;
  theme_distribution: Record<string, number>;
  by_category: Record<string, number>;
  by_channel: Record<string, number>;
  trend: { date: string; review_count: number }[];
  marketplace_rating_average: number | null;
  marketplace_rating_note: string;
  small_sample_notes: string[];
};

const TABS = ["overview", "manage", "import", "analytics", "benchmark"] as const;

function pctLabel(value: number | null | undefined) {
  return value == null ? "—" : `${value}%`;
}

export function CompetitorsPage() {
  const [tab, setTab] = useState<(typeof TABS)[number]>("overview");
  const [filterComp, setFilterComp] = useState("");
  const [filterCategory, setFilterCategory] = useState("");
  const [filterChannel, setFilterChannel] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [competitorName, setCompetitorName] = useState("");
  const [datasetName, setDatasetName] = useState("");
  const [platform, setPlatform] = useState("");
  const [channel, setChannel] = useState("");
  const [categoryName, setCategoryName] = useState("");
  const [mapText, setMapText] = useState("");
  const [mapId, setMapId] = useState("");
  const [mapProduct, setMapProduct] = useState("");
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");
  const [pendingDelete, setPendingDelete] = useState<string | null>(null);
  const [result, setResult] = useState<{ accepted: number; rejected: number; duplicates?: number; preview?: { row_number: number; external_id?: string; status?: string }[] } | null>(null);

  const compareUrl = useMemo(() => {
    const params = new URLSearchParams();
    if (filterComp.trim()) params.set("competitor_name", filterComp.trim());
    if (filterCategory.trim()) params.set("category_name", filterCategory.trim());
    if (filterChannel.trim()) params.set("channel", filterChannel.trim());
    if (startDate) params.set("start_date", startDate);
    if (endDate) params.set("end_date", endDate);
    const qs = params.toString();
    return qs ? `/v1/feedback/competitors/compare?${qs}` : "/v1/feedback/competitors/compare";
  }, [filterComp, filterCategory, filterChannel, startDate, endDate]);

  const analyticsUrl = filterComp.trim()
    ? `/v1/feedback/competitors/${encodeURIComponent(filterComp.trim())}/analytics`
    : null;

  const overview = useApi<Overview>("/v1/feedback/competitors");
  const datasets = useApi<{ datasets: Dataset[] }>("/v1/feedback/competitors/datasets");
  const compare = useApi<Compare>(compareUrl);
  const analytics = useApi<Analytics>(analyticsUrl);
  const items = useApi<{ items: FeedbackItem[] }>("/v1/feedback/items?dataset_type=competitor");
  const categories = useApi<{ categories: ProductCategory[] }>("/v1/catalog/categories");

  function reloadAll() {
    overview.reload();
    datasets.reload();
    compare.reload();
    items.reload();
    if (analyticsUrl) analytics.reload();
  }

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const file = (event.currentTarget.elements.namedItem("file") as HTMLInputElement).files?.[0];
    if (!file) return;
    if (!competitorName.trim()) {
      setError("Competitor brand is required.");
      return;
    }
    const body = new FormData();
    body.append("file", file);
    body.append("name", datasetName.trim() || competitorName.trim());
    body.append("competitor_name", competitorName.trim());
    if (platform.trim()) body.append("source_platform", platform.trim());
    if (channel.trim()) body.append("channel", channel.trim());
    if (categoryName.trim()) body.append("category_name", categoryName.trim());
    const preview = (event.currentTarget.elements.namedItem("preview") as HTMLInputElement | null)?.checked;
    if (preview) body.append("dry_run", "true");
    const mapping: Record<string, string> = {};
    if (mapText.trim()) mapping.text = mapText.trim();
    if (mapId.trim()) mapping.external_id = mapId.trim();
    if (mapProduct.trim()) mapping.product_name = mapProduct.trim();
    if (Object.keys(mapping).length) body.append("column_map", JSON.stringify(mapping));
    setError("");
    setMsg("");
    try {
      const imported = await api<{ accepted: number; rejected: number; duplicates?: number; preview?: { row_number: number; external_id?: string; status?: string }[] }>("/v1/feedback/competitors/import", { method: "POST", body });
      setResult(imported);
      setMsg(preview ? "Preview complete. No competitor reviews were saved." : "Competitor import finished. These reviews stay separate from customer records.");
      if (!preview) reloadAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function removeDataset(id: string) {
    setError("");
    try {
      await api(`/v1/feedback/competitors/datasets/${id}`, { method: "DELETE" });
      setMsg("Dataset deleted.");
      setPendingDelete(null);
      reloadAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  if (overview.loading || compare.loading) return <div className="page"><LoadingState /></div>;
  if (overview.error || compare.error) return <div className="page"><ErrorState message={overview.error || compare.error} /></div>;

  const owned = compare.data?.owned;
  const comp = compare.data?.competitor;
  const competitorItems = items.data?.items || [];

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Competitor intelligence</h1>
          <p className="muted">
            Import permitted public competitor reviews, analyze them with the same sentiment pipeline, and compare them with your own feedback. Competitor reviews stay separate from customer records.
          </p>
        </div>
      </div>

      <div className="tabs" style={{ marginBottom: 16 }}>
        {TABS.map((name) => (
          <button key={name} className={`tab ${tab === name ? "active" : ""}`} type="button" onClick={() => setTab(name)}>
            {name[0].toUpperCase() + name.slice(1)}
          </button>
        ))}
      </div>

      {error ? <ErrorState message={error} /> : null}
      {msg ? <p className="ok-text">{msg}</p> : null}

      {tab === "overview" ? (
        <>
          <div className="grid cols-4">
            <div className="card"><div className="muted">Competitors</div><div className="metric">{formatCount(overview.data?.competitor_count)}</div></div>
            <div className="card"><div className="muted">Datasets</div><div className="metric">{formatCount(overview.data?.dataset_count)}</div></div>
            <div className="card"><div className="muted">Competitor reviews</div><div className="metric">{formatCount(overview.data?.review_count)}</div></div>
            <div className="card"><div className="muted">Positive</div><div className="metric">{pctLabel(overview.data?.sentiment_percentages?.positive)}</div></div>
          </div>
          <div className="card table-wrap">
            <h2>Competitors</h2>
            <table>
              <thead><tr><th>Competitor</th><th>Reviews</th><th>Datasets</th></tr></thead>
              <tbody>
                {(overview.data?.competitors || []).map((row) => (
                  <tr key={row.competitor_name}>
                    <td><BrandChip name={row.competitor_name} /></td>
                    <td>{row.review_count}</td>
                    <td>{row.dataset_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!overview.data?.competitors.length ? <EmptyState title="No competitors yet" next="Import permitted public competitor reviews." /> : null}
          </div>
        </>
      ) : null}

      {tab === "manage" ? (
        <div className="card table-wrap">
          <h2>Datasets</h2>
          <table>
            <thead><tr><th>Dataset</th><th>Competitor</th><th>Source</th><th>Channel</th><th>Records</th><th>Status</th><th></th></tr></thead>
            <tbody>
              {(datasets.data?.datasets || []).map((row) => (
                <tr key={row.id}>
                  <td>{row.name}</td>
                  <td>{row.competitor_name}</td>
                  <td>{row.source_platform || "—"}</td>
                  <td>{row.channel || "—"}</td>
                  <td>{row.record_count}</td>
                  <td>{row.import_status}</td>
                  <td><button className="btn-danger" type="button" onClick={() => setPendingDelete(row.id)}>Delete</button></td>
                </tr>
              ))}
            </tbody>
          </table>
          {!datasets.data?.datasets.length ? <EmptyState title="No datasets" next="Each import keeps its own source and date provenance." /> : null}
        </div>
      ) : null}

      {tab === "import" ? (
        <form className="card split-competitor" onSubmit={upload}>
          <h2>Import public competitor reviews</h2>
          <p className="small muted">Use only public reviews or social comments you are allowed to keep. Public visibility alone is not treated as permission.</p>
          <div className="grid cols-2">
            <div className="field">
              <label>Competitor brand</label>
              <input value={competitorName} onChange={(e) => setCompetitorName(e.target.value)} placeholder="RivalWear" required />
            </div>
            <div className="field">
              <label>Dataset name</label>
              <input value={datasetName} onChange={(e) => setDatasetName(e.target.value)} placeholder="Amazon December 2026" />
            </div>
            <div className="field">
              <label>Source platform</label>
              <input value={platform} onChange={(e) => setPlatform(e.target.value)} placeholder="amazon" />
            </div>
            <div className="field">
              <label>Channel</label>
              <input value={channel} onChange={(e) => setChannel(e.target.value)} placeholder="web" />
            </div>
            <div className="field">
              <label>Category</label>
              <input value={categoryName} onChange={(e) => setCategoryName(e.target.value)} placeholder="Outerwear & Jackets" />
            </div>
            <div className="field">
              <label>CSV or JSON file</label>
              <input name="file" type="file" accept=".csv,.json" required />
            </div>
            <div className="field">
              <label>Review text column</label>
              <input value={mapText} onChange={(e) => setMapText(e.target.value)} placeholder="review_text" />
            </div>
            <div className="field">
              <label>Review ID column</label>
              <input value={mapId} onChange={(e) => setMapId(e.target.value)} placeholder="source_review_id" />
            </div>
            <div className="field">
              <label>Product name column</label>
              <input value={mapProduct} onChange={(e) => setMapProduct(e.target.value)} placeholder="competitor_product_name" />
            </div>
          </div>
          <label className="small"><input name="preview" type="checkbox" /> Preview only</label>
          <div style={{ marginTop: 12 }}>
            <button className="btn" type="submit">Import competitor reviews</button>
          </div>
          {result ? <p className="ok-text">Accepted {result.accepted}. Rejected {result.rejected}. Duplicates {result.duplicates ?? 0}.</p> : null}
          {result?.preview?.length ? (
            <div className="table-wrap" style={{ marginTop: 12 }}>
              <table>
                <thead><tr><th>Row</th><th>Review ID</th><th>Status</th></tr></thead>
                <tbody>
                  {result.preview.map((row) => (
                    <tr key={row.row_number}><td>{row.row_number}</td><td>{row.external_id || "—"}</td><td>{row.status}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </form>
      ) : null}

      {tab === "analytics" ? (
        <>
          <div className="card">
            <div className="filter-bar">
              <select value={filterComp} onChange={(e) => setFilterComp(e.target.value)}>
                <option value="">Select competitor</option>
                {(overview.data?.competitors || []).map((row) => (
                  <option key={row.competitor_name} value={row.competitor_name}>{row.competitor_name}</option>
                ))}
              </select>
            </div>
          </div>
          {!filterComp ? <EmptyState title="Choose a competitor" next="Analytics load from imported competitor reviews." /> : null}
          {analytics.loading ? <LoadingState /> : null}
          {analytics.data ? (
            <>
              <div className="grid cols-4">
                <div className="card"><div className="muted">Reviews</div><div className="metric">{analytics.data.n_competitor}</div></div>
                <div className="card"><div className="muted">Positive</div><div className="metric">{pctLabel(analytics.data.sentiment_percentages.positive)}</div></div>
                <div className="card"><div className="muted">Negative</div><div className="metric">{pctLabel(analytics.data.sentiment_percentages.negative)}</div></div>
                <div className="card"><div className="muted">Marketplace rating</div><div className="metric">{analytics.data.marketplace_rating_average ?? "—"}</div></div>
              </div>
              <p className="small muted">{analytics.data.marketplace_rating_note}</p>
              {(analytics.data.small_sample_notes || []).map((note) => <p key={note} className="small muted">{note}</p>)}
              <div className="card">
                <h2>Themes</h2>
                <div className="pill-row">
                  {Object.entries(analytics.data.theme_distribution || {}).map(([k, v]) => <ThemeChip key={k} value={`${k}: ${v}`} />)}
                </div>
              </div>
              <div className="grid cols-2">
                <div className="card table-wrap">
                  <h2>Categories</h2>
                  <table><tbody>{Object.entries(analytics.data.by_category || {}).map(([k, v]) => <tr key={k}><td>{k}</td><td>{v}</td></tr>)}</tbody></table>
                </div>
                <div className="card table-wrap">
                  <h2>Channels</h2>
                  <table><tbody>{Object.entries(analytics.data.by_channel || {}).map(([k, v]) => <tr key={k}><td>{k}</td><td>{v}</td></tr>)}</tbody></table>
                </div>
              </div>
              <div className="card table-wrap">
                <h2>Reviews over time</h2>
                <table>
                  <thead><tr><th>Date</th><th>Reviews</th></tr></thead>
                  <tbody>{(analytics.data.trend || []).map((row) => <tr key={row.date}><td>{row.date}</td><td>{row.review_count}</td></tr>)}</tbody>
                </table>
              </div>
            </>
          ) : null}
        </>
      ) : null}

      {tab === "benchmark" ? (
        <>
          <div className="card">
            <h2>Compare the same source and dates</h2>
            <div className="filter-bar">
              <select value={filterComp} onChange={(e) => setFilterComp(e.target.value)}>
                <option value="">All competitor brands</option>
                {(overview.data?.competitors || []).map((row) => (
                  <option key={row.competitor_name} value={row.competitor_name}>{row.competitor_name}</option>
                ))}
              </select>
              <select value={filterCategory} onChange={(e) => setFilterCategory(e.target.value)}>
                <option value="">All categories</option>
                {(categories.data?.categories || []).map((c) => (
                  <option key={c.id} value={c.name}>{c.name}</option>
                ))}
              </select>
              <input placeholder="Source or channel" value={filterChannel} onChange={(e) => setFilterChannel(e.target.value)} />
              <input type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
              <input type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} />
            </div>
          </div>
          {(compare.data?.small_sample_notes || []).map((note) => <p key={note} className="small muted">{note}</p>)}
          {(compare.data?.fairness_notes || []).map((note) => <p key={note} className="small muted">{note}</p>)}
          <div className="grid cols-2">
            <div className="card split-owned">
              <h2>Your reviews (n_owned={formatCount(compare.data?.n_owned)})</h2>
              <div className="pill-row" style={{ marginBottom: 8 }}>
                {Object.entries(owned?.sentiment_percentages || {}).map(([k, v]) => (
                  <SentimentChip key={k} value={`${k}: ${pctLabel(v)}`} />
                ))}
              </div>
            </div>
            <div className="card split-competitor">
              <h2>Competitor reviews (n_competitor={formatCount(compare.data?.n_competitor)})</h2>
              <div className="pill-row" style={{ marginBottom: 8 }}>
                {Object.entries(comp?.sentiment_percentages || {}).map(([k, v]) => (
                  <SentimentChip key={k} value={`${k}: ${pctLabel(v)}`} />
                ))}
              </div>
            </div>
          </div>
          <div className="card table-wrap">
            <h2>Theme comparison</h2>
            <table>
              <thead><tr><th>Theme</th><th>Owned</th><th>Competitor</th></tr></thead>
              <tbody>
                {(compare.data?.theme_comparison || []).map((row) => (
                  <tr key={row.theme_id}>
                    <td>{row.theme_id}</td>
                    <td>{row.owned_count} ({pctLabel(row.owned_pct)})</td>
                    <td>{row.competitor_count} ({pctLabel(row.competitor_pct)})</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {(compare.data?.competitors_by_name || []).length ? (
            <div className="card table-wrap split-competitor">
              <h2>By competitor brand</h2>
              <table>
                <thead><tr><th>Competitor</th><th>Reviews</th><th>Sentiment</th></tr></thead>
                <tbody>
                  {(compare.data?.competitors_by_name || []).map((row) => (
                    <tr key={row.competitor_name}>
                      <td><BrandChip name={row.competitor_name} /></td>
                      <td>{row.n_competitor}</td>
                      <td className="small">+{row.sentiment_split.positive ?? 0} / -{row.sentiment_split.negative ?? 0}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
          <div className="card split-competitor">
            <h2>Competitor comments ({competitorItems.length})</h2>
            {competitorItems.map((item) => (
              <div key={item.id} style={{ marginBottom: 8 }}>
                <div className="pill-row">
                  <DatasetChip value="competitor" competitorName={item.competitor_name} />
                  <SentimentChip value={item.overall_sentiment} />
                </div>
                <div className="quote">{item.translated_text || item.redacted_original}</div>
              </div>
            ))}
            {!competitorItems.length ? <EmptyState title="No competitor comments" next="Import a competitor CSV or JSON file." /> : null}
          </div>
        </>
      ) : null}
      {pendingDelete ? (
        <ConfirmDialog
          title="Delete competitor dataset"
          body="Delete this competitor dataset and its imported reviews? Owned customer records stay unchanged."
          confirmLabel="Delete"
          danger
          onCancel={() => setPendingDelete(null)}
          onConfirm={() => removeDataset(pendingDelete)}
        />
      ) : null}
    </div>
  );
}
