import { useMemo, useState, type FormEvent } from "react";
import { BrandChip, DatasetChip, SentimentChip, ThemeChip } from "../../components/ui/Chips";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type { FeedbackItem, ObservationRow, ProductCategory } from "../../lib/api/types";
import { formatCount, formatRate } from "../../lib/format";

type Compare = {
  window_start?: string | null;
  window_end?: string | null;
  n_owned: number;
  n_competitor: number;
  small_sample_notes?: string[];
  owned: {
    feedback_count: number;
    n: number;
    return_rate: number | null;
    return_rate_status: string;
    sentiment_split?: Record<string, number>;
    theme_distribution?: Record<string, number>;
  };
  competitor: {
    feedback_count: number;
    return_rate: number | null;
    competitor_return_rate?: number | null;
    return_rate_status: string;
    note: string;
    sentiment_split?: Record<string, number>;
    theme_distribution?: Record<string, number>;
  };
  competitors_by_name?: {
    competitor_name: string;
    n_competitor: number;
    sentiment_split: Record<string, number>;
    theme_distribution: Record<string, number>;
    competitor_return_rate: null;
  }[];
};

export function CompetitorsPage() {
  const [filterComp, setFilterComp] = useState("");
  const [filterCategory, setFilterCategory] = useState("");
  const [filterChannel, setFilterChannel] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");

  const compareUrl = useMemo(() => {
    const params = new URLSearchParams();
    if (filterComp.trim()) params.set("competitor_name", filterComp.trim());
    if (filterCategory.trim()) params.set("category_name", filterCategory.trim());
    if (filterChannel.trim()) params.set("channel", filterChannel.trim());
    if (startDate) params.set("start_date", startDate);
    if (endDate) params.set("end_date", endDate);
    const qs = params.toString();
    return qs ? `/v1/returns/competitors/compare?${qs}` : "/v1/returns/competitors/compare";
  }, [filterComp, filterCategory, filterChannel, startDate, endDate]);

  const compare = useApi<Compare>(compareUrl);
  const items = useApi<{ items: FeedbackItem[] }>("/v1/feedback/items");
  const categories = useApi<{ categories: ProductCategory[] }>("/v1/catalog/categories");
  const observations = useApi<{ observations: ObservationRow[] }>("/v1/observations?dataset_type=competitor");

  const [competitorName, setCompetitorName] = useState("RivalWear");
  const [error, setError] = useState("");
  const [result, setResult] = useState<{ accepted: number; rejected: number } | null>(null);

  const competitorItems = useMemo(
    () => (items.data?.items || []).filter((item) => item.dataset_type === "competitor"),
    [items.data],
  );
  const knownCompetitors = useMemo(
    () => [...new Set(competitorItems.map((i) => i.competitor_name).filter(Boolean) as string[])].sort(),
    [competitorItems],
  );

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const file = (event.currentTarget.elements.namedItem("file") as HTMLInputElement).files?.[0];
    if (!file) return;
    const body = new FormData();
    body.append("file", file);
    body.append("name", competitorName.trim() || "competitor-upload");
    body.append("competitor_name", competitorName.trim() || "competitor-upload");
    setError("");
    try {
      setResult(await api("/v1/feedback/competitors/import", { method: "POST", body }));
      compare.reload();
      items.reload();
      observations.reload();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  if (compare.loading || items.loading) return <div className="page"><LoadingState /></div>;
  if (compare.error || items.error) return <div className="page"><ErrorState message={compare.error || items.error} /></div>;

  const owned = compare.data?.owned;
  const comp = compare.data?.competitor;

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Competitor Benchmark (Strictly Isolated Dataset)</h1>
          <p className="muted">
            Hard discriminator <code>dataset_type = 'competitor'</code>. Competitor reviews never mix into owned totals,
            owned SKU rollups, or owned return rates. Aligned windows always report separate denominators{" "}
            <code>n_owned</code> vs <code>n_competitor</code>.
          </p>
        </div>
      </div>

      {/* Aligned Comparison Filters */}
      <div className="card">
        <h2>Aligned Benchmark Filters</h2>
        <div className="filter-bar">
          <select value={filterComp} onChange={(e) => setFilterComp(e.target.value)}>
            <option value="">All competitor brands</option>
            {knownCompetitors.map((name) => (
              <option key={name} value={name}>{name}</option>
            ))}
          </select>
          <select value={filterCategory} onChange={(e) => setFilterCategory(e.target.value)}>
            <option value="">All categories</option>
            {(categories.data?.categories || []).map((c) => (
              <option key={c.id} value={c.name}>{c.name}</option>
            ))}
          </select>
          <input
            placeholder="Channel (e.g. web, app)"
            value={filterChannel}
            onChange={(e) => setFilterChannel(e.target.value)}
          />
          <div className="grid cols-2">
            <input type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
            <input type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} />
          </div>
        </div>
      </div>

      {(compare.data?.small_sample_notes || []).length ? (
        <div className="trace-box">
          <strong>Sample-Size Transparency Notes:</strong>
          {(compare.data?.small_sample_notes || []).map((note) => (
            <div className="small muted" key={note}>• {note}</div>
          ))}
        </div>
      ) : null}

      <div className="grid cols-2">
        <div className="card split-owned">
          <h2>Owned Dataset (n_owned = {formatCount(compare.data?.n_owned ?? owned?.feedback_count)})</h2>
          <p>
            Return rate: <strong>{formatRate(owned?.return_rate, owned?.return_rate_status)}</strong> · eligible orders n={owned?.n ?? 0}
          </p>
          <div className="pill-row" style={{ marginBottom: 8 }}>
            {Object.entries(owned?.sentiment_split || {}).map(([k, v]) => (
              <SentimentChip key={k} value={`${k}: ${v}`} />
            ))}
          </div>
          <div className="pill-row">
            {Object.entries(owned?.theme_distribution || {}).map(([k, v]) => (
              <ThemeChip key={k} value={`${k}: ${v}`} />
            ))}
          </div>
        </div>

        <div className="card split-competitor">
          <h2>Competitor Dataset (n_competitor = {formatCount(compare.data?.n_competitor ?? comp?.feedback_count)})</h2>
          <p>
            Competitor Return Rate: <strong>Unavailable (Not Measured)</strong>
          </p>
          <p className="small muted">{comp?.note}</p>
          <div className="pill-row" style={{ marginBottom: 8 }}>
            {Object.entries(comp?.sentiment_split || {}).map(([k, v]) => (
              <SentimentChip key={k} value={`${k}: ${v}`} />
            ))}
          </div>
          <div className="pill-row">
            {Object.entries(comp?.theme_distribution || {}).map(([k, v]) => (
              <ThemeChip key={k} value={`${k}: ${v}`} />
            ))}
          </div>
        </div>
      </div>

      {(compare.data?.competitors_by_name || []).length ? (
        <div className="card table-wrap split-competitor">
          <h2>Competitor Breakdown by Rival Brand</h2>
          <table>
            <thead><tr><th>Competitor Brand</th><th>n_competitor</th><th>Sentiment Split</th><th>Top Themes</th><th>Return Rate</th></tr></thead>
            <tbody>
              {(compare.data?.competitors_by_name || []).map((row) => (
                <tr key={row.competitor_name}>
                  <td><BrandChip name={row.competitor_name} /></td>
                  <td><strong>{row.n_competitor}</strong></td>
                  <td className="small">
                    +{row.sentiment_split.positive ?? 0} / -{row.sentiment_split.negative ?? 0} / ~{row.sentiment_split.mixed ?? 0} / {row.sentiment_split.neutral ?? 0}
                  </td>
                  <td>
                    <div className="pill-row">
                      {Object.entries(row.theme_distribution || {}).map(([k, v]) => (
                        <ThemeChip key={k} value={`${k} (${v})`} />
                      ))}
                    </div>
                  </td>
                  <td className="small muted">Not measured</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      <form className="card split-competitor" onSubmit={upload}>
        <h2>Import Competitor Reviews (CSV / JSON)</h2>
        <div className="grid cols-2">
          <div className="field">
            <label>Competitor Brand Name</label>
            <input value={competitorName} onChange={(e) => setCompetitorName(e.target.value)} placeholder="e.g. RivalWear or AudioMax" required />
          </div>
          <div className="field">
            <label>CSV or JSON File (saved locally in backend/storage/uploads/)</label>
            <input name="file" type="file" accept=".csv,.json" required />
          </div>
        </div>
        <button className="btn" type="submit">Import Competitor Reviews</button>
      </form>

      {error ? <ErrorState message={error} /> : null}
      {result ? <p className="ok-text">Accepted {result.accepted}. Rejected {result.rejected}.</p> : null}

      <div className="card split-competitor">
        <h2>Competitor Comments ({competitorItems.length})</h2>
        {competitorItems.map((item) => (
          <div key={item.id} style={{ marginBottom: 8 }}>
            <div className="pill-row">
              <DatasetChip value="competitor" competitorName={item.competitor_name} />
              <SentimentChip value={item.overall_sentiment} />
            </div>
            <div className="quote">{item.translated_text || item.redacted_original}</div>
          </div>
        ))}
        {!competitorItems.length ? <EmptyState title="No competitor comments" next="Import a competitor CSV or JSON file. These rows stay strictly isolated from owned totals." /> : null}
      </div>

      <div className="card split-competitor">
        <h2>Competitor Observations</h2>
        <p className="muted">These clusters stay completely separate from owned observations.</p>
        {(observations.data?.observations || []).map((row) => (
          <p key={row.id}>{row.title} · {row.unique_count} unique · {row.theme_id}</p>
        ))}
        {!(observations.data?.observations || []).length ? <p className="muted">No competitor observations yet.</p> : null}
      </div>
    </div>
  );
}
