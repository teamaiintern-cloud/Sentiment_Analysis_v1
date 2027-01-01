import { Link } from "react-router-dom";
import { Bars } from "../../components/charts/Bars";
import { FilterBar } from "../../components/filters/FilterBar";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { useApi } from "../../lib/api/hooks";
import type { Completeness, FeedbackItem, HighlightRow, ObservationRow, SourceRow, ThemeMetric } from "../../lib/api/types";
import { matchesItem, useFilters } from "../../lib/filters/FilterContext";
import { formatCount, formatDate, formatRate } from "../../lib/format";

export function OverviewPage() {
  const { filters } = useFilters();
  const items = useApi<{ items: FeedbackItem[] }>("/v1/feedback/items");
  const completeness = useApi<Completeness>("/v1/sentiment/pipeline/completeness");
  const themes = useApi<{ themes: ThemeMetric[] }>("/v1/sentiment/themes");
  const observations = useApi<{ observations: ObservationRow[] }>("/v1/sentiment/observations");
  const highlights = useApi<{ highlights: HighlightRow[] }>("/v1/sentiment/highlights");
  const returns = useApi<{ return_rate: number | null; return_rate_status: string; n: number; returned_orders: number }>(
    "/v1/feedback/returns/summary",
  );
  const sources = useApi<{ sources: SourceRow[] }>("/v1/feedback/sources");

  const loading = [items, completeness, themes, observations, highlights, returns, sources].some((row) => row.loading);
  const error = [items, completeness, themes, observations, highlights, returns, sources].find((row) => row.error)?.error;
  if (loading) return <div className="page"><LoadingState /></div>;
  if (error) return <div className="page"><ErrorState message={error} /></div>;

  const owned = (items.data?.items || []).filter((item) => matchesItem(item, { ...filters, dataset: "owned" }));
  const langs = [...new Set((items.data?.items || []).map((item) => item.lang).filter(Boolean))] as string[];
  const volume = Object.entries(
    owned.reduce<Record<string, number>>((acc, item) => {
      const day = (item.observed_at || item.created_at || "").slice(0, 10) || "Unknown";
      acc[day] = (acc[day] || 0) + 1;
      return acc;
    }, {}),
  )
    .sort(([a], [b]) => a.localeCompare(b))
    .slice(-14)
    .map(([label, value]) => ({ label, value }));
  const negativeThemes = [...(themes.data?.themes || [])]
    .filter((theme) => (theme.sentiment_split?.negative || 0) > 0)
    .sort((a, b) => (b.sentiment_split?.negative || 0) - (a.sentiment_split?.negative || 0))
    .slice(0, 6);
  const topObservations = [...(observations.data?.observations || [])]
    .sort((a, b) => b.unique_count - a.unique_count)
    .slice(0, 5);

  const c = completeness.data;

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Overview</h1>
          <p className="muted">Live workspace totals across Modules 13 and 14.</p>
        </div>
      </div>
      <div className="grid cols-4">
        <div className="card">
          <div className="muted">Total / Completed</div>
          <div className="metric">{formatCount(c?.completed_count ?? owned.length)} / {formatCount(c?.total_items ?? owned.length)}</div>
          <div className="small muted">Failed: {formatCount(c?.failed_count ?? 0)}</div>
        </div>
        <div className="card">
          <div className="muted">Local NLP</div>
          <div className="metric">{formatCount(c?.analyzed_locally_count ?? 0)}</div>
          <div className="small muted">{c ? `${c.local_percentage}%` : "0%"}</div>
        </div>
        <div className="card">
          <div className="muted">LLM API</div>
          <div className="metric">{formatCount(c?.analyzed_by_llm_count ?? 0)}</div>
          <div className="small muted">{c ? `${c.llm_percentage}%` : "0%"}</div>
        </div>
        <div className="card">
          <div className="muted">Return rate</div>
          <div className="metric">{formatRate(returns.data?.return_rate, returns.data?.return_rate_status)}</div>
          <div className="small muted">n={returns.data?.n ?? 0}</div>
        </div>
      </div>
      <FilterBar sources={sources.data?.sources || []} themes={themes.data?.themes || []} langs={langs} />
      {!owned.length ? <EmptyState title="No owned feedback yet" next="Import feedback to see themes." /> : null}
      <div className="card">
        <h2>Owned volume over time</h2>
        <Bars rows={volume} />
      </div>
      <div className="grid cols-2">
        <div className="card">
          <h2>Top negative themes</h2>
          <Bars rows={negativeThemes.map((theme) => ({ label: theme.name, value: theme.sentiment_split?.negative || 0 }))} />
        </div>
        <div className="card">
          <h2>Top observations</h2>
          {topObservations.length ? topObservations.map((row) => (
            <p key={row.id}><Link to="/observations">{row.title}</Link> · {row.unique_count} unique</p>
          )) : <EmptyState title="No observations yet" next="Rebuild observations after classifying feedback." />}
        </div>
      </div>
      <div className="grid cols-2">
        <div className="card">
          <h2>Latest highlights</h2>
          {(highlights.data?.highlights || []).slice(0, 4).map((row) => (
            <p key={row.id}>{row.title}</p>
          ))}
          {!highlights.data?.highlights?.length ? <EmptyState title="No highlights yet" next="Classify feedback and rebuild observations." /> : null}
        </div>
        <div className="card">
          <h2>Recent imports</h2>
          {(sources.data?.sources || []).slice(0, 5).map((source) => (
            <p key={source.id}>
              {source.display_name || source.type} · {source.dataset_type || "owned"} · {source.status}
              {source.file_name ? ` · ${source.file_name}` : ""} · {formatDate(source.last_sync_at || source.created_at)}
            </p>
          ))}
          {!sources.data?.sources?.length ? <EmptyState title="No imports yet" next="Import text, CSV, or JSON to start collecting feedback." /> : null}
        </div>
      </div>
    </div>
  );
}
