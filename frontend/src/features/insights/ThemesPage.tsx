import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Bars } from "../../components/charts/Bars";
import { FilterBar } from "../../components/filters/FilterBar";
import { SentimentChip } from "../../components/ui/Chips";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type { SourceRow, ThemeMetric } from "../../lib/api/types";
import { useFilters } from "../../lib/filters/FilterContext";
import { formatCount } from "../../lib/format";

export function ThemesPage() {
  const { setFilter } = useFilters();
  const navigate = useNavigate();
  const themes = useApi<{ themes: ThemeMetric[] }>("/v1/sentiment/themes");
  const sources = useApi<{ sources: SourceRow[] }>("/v1/feedback/sources");
  const [detail, setDetail] = useState<ThemeMetric | null>(null);

  if (themes.loading || sources.loading) return <div className="page"><LoadingState /></div>;
  if (themes.error) return <div className="page"><ErrorState message={themes.error} /></div>;
  const rows = themes.data?.themes || [];

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Themes</h1>
          <p className="muted">Unique comment counts, sentiment split, and period comparison.</p>
        </div>
      </div>
      <FilterBar sources={sources.data?.sources || []} themes={rows} />
      <div className="card">
        <Bars rows={rows.filter((theme) => theme.unique_count != null).map((theme) => ({ label: theme.name, value: theme.unique_count || 0 }))} />
      </div>
      <div className="card table-wrap">
        <table>
          <thead>
            <tr><th>Theme</th><th>Unique</th><th>Split</th><th>Delta</th></tr>
          </thead>
          <tbody>
            {rows.map((theme) => (
              <tr key={theme.theme_id}>
                <td>
                  <button className="btn-secondary" type="button" onClick={async () => setDetail(await api<ThemeMetric>(`/v1/sentiment/themes/${theme.theme_id}`))}>
                    {theme.name}
                  </button>
                </td>
                <td>{formatCount(theme.unique_count)}</td>
                <td>
                  <SentimentChip value="positive" /> {theme.sentiment_split?.positive ?? "—"}
                  <SentimentChip value="negative" /> {theme.sentiment_split?.negative ?? "—"}
                  <SentimentChip value="neutral" /> {theme.sentiment_split?.neutral ?? "—"}
                </td>
                <td>{theme.period_delta?.unique_count_delta ?? "Unavailable"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!rows.length ? <EmptyState title="No themes yet" next="Import feedback to see themes." /> : null}
      {detail ? (
        <div className="card">
          <h2>{detail.name}</h2>
          <p>Unique {formatCount(detail.unique_count)} · prior {detail.period_delta?.prior_unique_count ?? "Unavailable"}</p>
          {detail.cohort_kpis ? (
            <p className="muted">
              Owned volume {detail.cohort_kpis.owned_feedback_volume}
              {" · "}return-linked {detail.cohort_kpis.owned_return_linked_count}
              {detail.cohort_kpis.negative_share == null ? "" : ` · negative share ${detail.cohort_kpis.negative_share}%`}
            </p>
          ) : null}
          {(detail.negative_drivers || []).length ? (
            <p>Negative drivers: {(detail.negative_drivers || []).map((row) => `${row.phrase} (${row.unique_count})`).join("; ")}</p>
          ) : null}
          {(detail.positive_drivers || []).length ? (
            <p>Positive drivers: {(detail.positive_drivers || []).map((row) => `${row.phrase} (${row.unique_count})`).join("; ")}</p>
          ) : null}
          <button className="btn" type="button" onClick={() => { setFilter("theme", detail.theme_id); navigate("/feedback"); }}>
            Filter feedback to this theme
          </button>
          {(detail.observations || []).map((obs) => <p key={obs.id}>{obs.title} · {obs.unique_count}</p>)}
          {(detail.quotes || []).map((quote) => <div className="quote" key={`${quote.feedback_id}-${quote.quote_text}`}>{quote.quote_text}</div>)}
        </div>
      ) : null}
    </div>
  );
}
