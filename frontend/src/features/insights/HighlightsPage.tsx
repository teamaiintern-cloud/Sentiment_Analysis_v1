import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { FilterBar } from "../../components/filters/FilterBar";
import { SentimentChip } from "../../components/ui/Chips";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type { EvidenceRow, HighlightRow, ObservationRow, SourceRow, ThemeMetric } from "../../lib/api/types";
import { matchesHighlight, useFilters } from "../../lib/filters/FilterContext";
import { formatDay } from "../../lib/format";

export function HighlightsPage() {
  const { filters } = useFilters();
  const highlights = useApi<{ highlights: HighlightRow[] }>("/v1/sentiment/highlights");
  const sources = useApi<{ sources: SourceRow[] }>("/v1/feedback/sources");
  const themes = useApi<{ themes: ThemeMetric[] }>("/v1/sentiment/themes");
  const [openId, setOpenId] = useState("");
  const [observation, setObservation] = useState<ObservationRow | null>(null);
  const [evidence, setEvidence] = useState<EvidenceRow[]>([]);
  const rows = useMemo(() => (highlights.data?.highlights || []).filter((row) => matchesHighlight(row, filters)), [highlights.data, filters]);

  if (highlights.loading || sources.loading || themes.loading) return <div className="page"><LoadingState /></div>;
  if (highlights.error || sources.error || themes.error) return <div className="page"><ErrorState message={highlights.error || sources.error || themes.error} /></div>;

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Highlights</h1>
          <p className="muted">Association cards only. They do not claim proven causation.</p>
        </div>
      </div>
      <FilterBar sources={sources.data?.sources || []} themes={themes.data?.themes || []} />
      {rows.map((row) => (
        <div className="card" key={row.id}>
          <h2>{row.title}</h2>
          <p>Unique comments: {row.unique_count ?? "Unavailable"} · Window {formatDay(row.window_start)} to {formatDay(row.window_end)}</p>
          <p className="muted">
            Prior window: {row.period_delta?.prior_theme_unique_count ?? "Unavailable"}
            {row.period_delta?.unique_count_delta == null ? "" : ` · delta ${row.period_delta.unique_count_delta}`}
          </p>
          <div>
            {Object.entries(row.sentiment_split || {}).map(([key, value]) => (
              <span key={key}><SentimentChip value={key} /> {value} </span>
            ))}
          </div>
          <button
            className="btn-secondary"
            type="button"
            onClick={async () => {
              setOpenId(row.id);
              setEvidence([]);
              if (row.observation_id) {
                const payload = await api<ObservationRow>(`/v1/observations/${row.observation_id}`);
                setObservation(payload);
              } else {
                setObservation(null);
              }
            }}
          >
            Open observations
          </button>
          {row.observation_id ? <Link to="/observations"> Observations page</Link> : null}
          {openId === row.id ? (
            <>
              <h3>Observations</h3>
              {observation ? (
                <div className="card">
                  <p>{observation.title} · {observation.unique_count} unique · {observation.theme_id}</p>
                  <button
                    className="btn-secondary"
                    type="button"
                    onClick={async () => {
                      const payload = await api<{ evidence: EvidenceRow[] }>(`/v1/sentiment/observations/${observation.id}/evidence`);
                      setEvidence(payload.evidence || []);
                    }}
                  >
                    Open source quotes
                  </button>
                </div>
              ) : (
                <p className="muted">No linked observation is attached to this highlight.</p>
              )}
              {evidence.length ? <h3>Redacted quotes</h3> : null}
              {evidence.map((item) => (
                <div className="quote" key={item.feedback_id}>{item.quote_text || item.redacted_text}</div>
              ))}
            </>
          ) : null}
        </div>
      ))}
      {!rows.length ? <EmptyState title="No highlights yet" next="Import feedback to see themes." /> : null}
    </div>
  );
}
