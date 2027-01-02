import { useMemo, useState } from "react";
import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type { ObservationRow } from "../../lib/api/types";
import { formatDate } from "../../lib/format";

type ConfirmKind = "merge" | "exclude" | "restore" | "rollback" | null;

export function CurationPage() {
  const list = useApi<{ observations: ObservationRow[] }>("/v1/observations");
  const [detail, setDetail] = useState<ObservationRow | null>(null);
  const [title, setTitle] = useState("");
  const [lookback, setLookback] = useState("30");
  const [targetId, setTargetId] = useState("");
  const [reason, setReason] = useState("workspace curation");
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");
  const [confirm, setConfirm] = useState<ConfirmKind>(null);
  const [snippetId, setSnippetId] = useState("");
  const [rollbackId, setRollbackId] = useState("");
  const [busy, setBusy] = useState(false);

  const previewCount = useMemo(() => {
    if (!detail || !targetId) return null;
    const target = (list.data?.observations || []).find((row) => row.id === targetId);
    if (!target) return null;
    const ids = new Set(
      [...(detail.members || []), ...(target.members || [])]
        .filter((member) => !member.excluded)
        .map((member) => member.feedback_id),
    );
    return ids.size;
  }, [detail, targetId, list.data]);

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
    setBusy(true);
    try {
      await api(path, {
        method,
        headers: body ? { "Content-Type": "application/json" } : undefined,
        body: body ? JSON.stringify(body) : undefined,
      });
      list.reload();
      if (detail) await open(detail.aliased && detail.requested_id ? detail.requested_id : detail.id);
      setConfirm(null);
      setMsg(success);
    } catch (err) {
      setError((err as Error).message);
      setConfirm(null);
    } finally {
      setBusy(false);
    }
  }

  if (list.loading) return <div className="page"><LoadingState /></div>;
  if (list.error) return <div className="page"><ErrorState message={list.error} /></div>;
  const rows = list.data?.observations || [];
  const hints = (detail?.merge_hints || []).filter((hint) => hint.similarity > 0).slice(0, 5);

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Curation</h1>
          <p className="muted">Rename, change lookback, review merge hints, exclude or restore snippets, and roll back revisions. Any signed-in user can curate.</p>
        </div>
      </div>
      {error ? <ErrorState message={error} /> : null}
      {msg ? <p className="ok-text">{msg}</p> : null}
      <div className="grid cols-2">
        {rows.map((row) => (
          <button className="card" key={row.id} type="button" onClick={() => open(row.id)} style={{ textAlign: "left" }}>
            <h3>{row.title}</h3>
            <p>{row.theme_id} · {row.unique_count} unique · {row.lookback_days} day lookback</p>
          </button>
        ))}
      </div>
      {!rows.length ? <EmptyState title="No observations to curate" next="Rebuild observations from classified feedback." /> : null}
      {detail ? (
        <div className="card">
          <h2>{detail.title}</h2>
          <p>{detail.unique_count} unique comments · lookback {detail.lookback_days} days{detail.aliased ? " · redirected from a merged observation" : ""}</p>
          {(detail.evidence || []).map((item) => (
            <div className="quote" key={`quote-${item.feedback_id}`}>{item.quote_text || item.redacted_text}</div>
          ))}
          {(detail.members || []).map((member) => (
            <div key={member.feedback_id} style={{ marginBottom: 10 }}>
              <div className="quote">{member.quote_text || "No quote"}</div>
              <p className="small muted">{member.excluded ? "Excluded from this observation" : "Included"}</p>
              {!member.excluded ? (
                <button className="btn-danger" type="button" disabled={busy} onClick={() => { setSnippetId(member.feedback_id); setConfirm("exclude"); }}>
                  Exclude snippet
                </button>
              ) : (
                <button className="btn-secondary" type="button" disabled={busy} onClick={() => { setSnippetId(member.feedback_id); setConfirm("restore"); }}>
                  Restore snippet
                </button>
              )}
            </div>
          ))}

          <div className="field"><label>Title</label><input value={title} onChange={(e) => setTitle(e.target.value)} /></div>
          <div className="field"><label>Lookback days</label><input type="number" min={1} max={365} value={lookback} onChange={(e) => setLookback(e.target.value)} /></div>
          <div className="field"><label>Reason</label><input value={reason} onChange={(e) => setReason(e.target.value)} /></div>
          <button
            className="btn"
            type="button"
            disabled={busy || !title.trim()}
            onClick={() => act(`/v1/observations/${detail.id}`, "PATCH", { title, lookback_days: Number(lookback), reason }, "Observation updated.")}
          >
            Save name and lookback
          </button>

          <h3 style={{ marginTop: 16 }}>Duplicate merge suggestions</h3>
          <p className="small muted">Suggestions use TF-IDF centroid similarity. A merge happens only after you confirm it.</p>
          {hints.length ? hints.map((hint) => (
            <p key={hint.observation_id}>
              {hint.title} · similarity {hint.similarity}{" "}
              <button className="btn-secondary" type="button" onClick={() => { setTargetId(hint.observation_id); setConfirm("merge"); }}>
                Review merge
              </button>
            </p>
          )) : <p className="muted">No similar observations in this theme.</p>}

          <div className="field" style={{ marginTop: 14 }}>
            <label>Merge into</label>
            <select value={targetId} onChange={(e) => setTargetId(e.target.value)}>
              <option value="">Select target</option>
              {rows.filter((row) => row.id !== detail.id).map((row) => (
                <option key={row.id} value={row.id}>{row.title}</option>
              ))}
            </select>
          </div>
          {previewCount != null ? <p>Merge preview unique count after dedupe: {previewCount}</p> : null}
          <button className="btn-secondary" type="button" disabled={!targetId || busy} onClick={() => setConfirm("merge")}>Merge</button>

          <h3 style={{ marginTop: 16 }}>Revision history</h3>
          {(detail.revisions || []).map((revision) => (
            <p key={revision.id}>
              {revision.action} · {revision.reason} · {formatDate(revision.created_at)}{" "}
              <button className="btn-secondary" type="button" onClick={() => { setRollbackId(revision.id); setConfirm("rollback"); }}>
                Rollback
              </button>
            </p>
          ))}
          {!detail.revisions?.length ? <p className="muted">No revisions yet.</p> : null}
        </div>
      ) : null}
      {confirm === "merge" && detail ? (
        <ConfirmDialog title="Merge observations" body="Merge these observations? Shared comments will be counted once." confirmLabel="Merge" onCancel={() => setConfirm(null)} onConfirm={() => act("/v1/observations/merge", "POST", { source_id: detail.id, target_id: targetId, reason }, "Observations merged.")} />
      ) : null}
      {confirm === "exclude" && detail ? (
        <ConfirmDialog title="Exclude snippet" body="Exclude this snippet from the observation? The original feedback stays stored." confirmLabel="Exclude" danger onCancel={() => setConfirm(null)} onConfirm={() => act(`/v1/observations/${detail.id}/exclude-snippet`, "POST", { feedback_id: snippetId, reason }, "Snippet excluded.")} />
      ) : null}
      {confirm === "restore" && detail ? (
        <ConfirmDialog title="Restore snippet" body="Restore this snippet to the observation count?" confirmLabel="Restore" onCancel={() => setConfirm(null)} onConfirm={() => act(`/v1/observations/${detail.id}/restore-snippet`, "POST", { feedback_id: snippetId, reason }, "Snippet restored.")} />
      ) : null}
      {confirm === "rollback" && detail ? (
        <ConfirmDialog title="Rollback revision" body="Restore the observation to this revision? A new audit entry will be recorded." confirmLabel="Rollback" danger onCancel={() => setConfirm(null)} onConfirm={() => act(`/v1/observations/${detail.id}/rollback/${rollbackId}`, "POST", { reason }, "Revision restored.")} />
      ) : null}
    </div>
  );
}
