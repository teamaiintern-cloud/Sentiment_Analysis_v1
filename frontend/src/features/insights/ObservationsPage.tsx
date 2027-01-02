import { useMemo, useState } from "react";
import { FilterBar } from "../../components/filters/FilterBar";
import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type { ObservationRow, SourceRow, ThemeMetric } from "../../lib/api/types";
import { matchesObservation, useFilters } from "../../lib/filters/FilterContext";

export function ObservationsPage() {
  const { filters } = useFilters();
  const observations = useApi<{ observations: ObservationRow[] }>("/v1/observations");
  const sources = useApi<{ sources: SourceRow[] }>("/v1/feedback/sources");
  const themes = useApi<{ themes: ThemeMetric[] }>("/v1/sentiment/themes");
  const [detail, setDetail] = useState<ObservationRow | null>(null);
  const [title, setTitle] = useState("");
  const [lookback, setLookback] = useState("30");
  const [reason, setReason] = useState("observation review");
  const [targetId, setTargetId] = useState("");
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");
  const [confirm, setConfirm] = useState<"merge" | "exclude" | "restore" | "rollback" | null>(null);
  const [excludeId, setExcludeId] = useState("");
  const [rollbackId, setRollbackId] = useState("");
  const rows = useMemo(
    () => [...(observations.data?.observations || [])].filter((row) => matchesObservation(row, filters)).sort((a, b) => b.unique_count - a.unique_count),
    [observations.data, filters],
  );

  async function open(id: string) {
    setError("");
    try {
      const payload = await api<ObservationRow>(`/v1/observations/${id}`);
      setDetail(payload);
      setTitle(payload.title);
      setLookback(String(payload.lookback_days || 30));
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function act(path: string, method: string, body?: unknown, success = "Saved.") {
    setError("");
    setMsg("");
    try {
      await api(path, {
        method,
        headers: body ? { "Content-Type": "application/json" } : undefined,
        body: body ? JSON.stringify(body) : undefined,
      });
      observations.reload();
      if (detail) await open(detail.id);
      setConfirm(null);
      setMsg(success);
    } catch (err) {
      setError((err as Error).message);
      setConfirm(null);
    }
  }

  if (observations.loading || sources.loading || themes.loading) return <div className="page"><LoadingState /></div>;
  if (observations.error) return <div className="page"><ErrorState message={observations.error} /></div>;

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Observations</h1>
          <p className="muted">Ranked by unique comments. Open a card to inspect redacted quotes and curate.</p>
        </div>
        <button
          className="btn"
          type="button"
          onClick={async () => {
            await api("/v1/sentiment/observations/rebuild", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
            observations.reload();
          }}
        >
          Rebuild observations
        </button>
      </div>
      <FilterBar sources={sources.data?.sources || []} themes={themes.data?.themes || []} />
      {error ? <ErrorState message={error} /> : null}
      {msg ? <p className="ok-text">{msg}</p> : null}
      <div className="grid cols-2">
        {rows.map((row) => (
          <button className="card" key={row.id} type="button" onClick={() => open(row.id)} style={{ textAlign: "left" }}>
            <h3>{row.title}</h3>
            <p>{row.theme_id} · {row.unique_count} unique</p>
          </button>
        ))}
      </div>
      {!rows.length ? <EmptyState title="No observations yet" next="Classify feedback, then rebuild observations." /> : null}
      {detail ? (
        <div className="card">
          <h2>{detail.title}</h2>
          <p>{detail.unique_count} unique comments · {detail.theme_id} · lookback {detail.lookback_days} days</p>
          {(detail.evidence || []).map((item) => (
            <div className="quote" key={item.feedback_id}>{item.quote_text || item.redacted_text}</div>
          ))}
          {(detail.members || []).map((member) => (
            <div key={member.feedback_id}>
              <p className="small muted">Member {member.feedback_id}{member.excluded ? " · excluded" : ""}</p>
              {!member.excluded ? (
                <button className="btn-danger" type="button" onClick={() => { setExcludeId(member.feedback_id); setConfirm("exclude"); }}>Exclude snippet</button>
              ) : (
                <button className="btn-secondary" type="button" onClick={() => { setExcludeId(member.feedback_id); setConfirm("restore"); }}>Restore snippet</button>
              )}
            </div>
          ))}
          <div className="field" style={{ marginTop: 12 }}><label>Rename</label><input value={title} onChange={(e) => setTitle(e.target.value)} /></div>
          <div className="field"><label>Lookback days</label><input type="number" min={1} max={365} value={lookback} onChange={(e) => setLookback(e.target.value)} /></div>
          <div className="field"><label>Reason</label><input value={reason} onChange={(e) => setReason(e.target.value)} /></div>
          <button className="btn" type="button" onClick={() => act(`/v1/observations/${detail.id}`, "PATCH", { title, lookback_days: Number(lookback), reason }, "Observation updated.")}>Save name and lookback</button>

          {(detail.merge_hints || []).filter((hint) => hint.similarity > 0).slice(0, 5).map((hint) => (
            <p key={hint.observation_id}>
              Merge hint: {hint.title} · {hint.similarity}{" "}
              <button className="btn-secondary" type="button" onClick={() => { setTargetId(hint.observation_id); setConfirm("merge"); }}>Review merge</button>
            </p>
          ))}

          <div className="field" style={{ marginTop: 12 }}>
            <label>Merge into</label>
            <select value={targetId} onChange={(e) => setTargetId(e.target.value)}>
              <option value="">Select target</option>
              {rows.filter((row) => row.id !== detail.id).map((row) => <option key={row.id} value={row.id}>{row.title}</option>)}
            </select>
          </div>
          <button className="btn-secondary" type="button" disabled={!targetId} onClick={() => setConfirm("merge")}>Merge</button>

          {(detail.revisions || []).map((revision) => (
            <p key={revision.id}>
              {revision.action} · {revision.reason}{" "}
              <button className="btn-secondary" type="button" onClick={() => { setRollbackId(revision.id); setConfirm("rollback"); }}>Rollback</button>
            </p>
          ))}
        </div>
      ) : null}
      {confirm === "merge" && detail ? (
        <ConfirmDialog title="Merge observations" body="Merge these observations? Shared comments will be counted once." confirmLabel="Merge" onCancel={() => setConfirm(null)} onConfirm={() => act("/v1/observations/merge", "POST", { source_id: detail.id, target_id: targetId, reason }, "Observations merged.")} />
      ) : null}
      {confirm === "exclude" && detail ? (
        <ConfirmDialog title="Exclude snippet" body="Exclude this snippet from the observation?" confirmLabel="Exclude" danger onCancel={() => setConfirm(null)} onConfirm={() => act(`/v1/observations/${detail.id}/exclude-snippet`, "POST", { feedback_id: excludeId, reason }, "Snippet excluded.")} />
      ) : null}
      {confirm === "restore" && detail ? (
        <ConfirmDialog title="Restore snippet" body="Restore this snippet to the observation?" confirmLabel="Restore" onCancel={() => setConfirm(null)} onConfirm={() => act(`/v1/observations/${detail.id}/restore-snippet`, "POST", { feedback_id: excludeId, reason }, "Snippet restored.")} />
      ) : null}
      {confirm === "rollback" && detail ? (
        <ConfirmDialog title="Rollback revision" body="Restore this observation revision?" confirmLabel="Rollback" danger onCancel={() => setConfirm(null)} onConfirm={() => act(`/v1/observations/${detail.id}/rollback/${rollbackId}`, "POST", { reason }, "Revision restored.")} />
      ) : null}
    </div>
  );
}
