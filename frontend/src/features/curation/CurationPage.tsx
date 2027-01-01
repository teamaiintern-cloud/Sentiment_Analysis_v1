import { useMemo, useState } from "react";
import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type { ObservationRow } from "../../lib/api/types";
import { formatDate } from "../../lib/format";

export function CurationPage() {
  const list = useApi<{ observations: ObservationRow[] }>("/v1/observations");
  const [detail, setDetail] = useState<ObservationRow | null>(null);
  const [title, setTitle] = useState("");
  const [targetId, setTargetId] = useState("");
  const [reason, setReason] = useState("workspace curation");
  const [error, setError] = useState("");
  const [confirm, setConfirm] = useState<"merge" | "exclude" | "rollback" | null>(null);
  const [excludeId, setExcludeId] = useState("");
  const [rollbackId, setRollbackId] = useState("");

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
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function act(path: string, method: string, body?: unknown) {
    setError("");
    try {
      await api(path, {
        method,
        headers: body ? { "Content-Type": "application/json" } : undefined,
        body: body ? JSON.stringify(body) : undefined,
      });
      list.reload();
      if (detail) await open(detail.id);
      setConfirm(null);
    } catch (err) {
      setError((err as Error).message);
      setConfirm(null);
    }
  }

  if (list.loading) return <div className="page"><LoadingState /></div>;
  if (list.error) return <div className="page"><ErrorState message={list.error} /></div>;
  const rows = list.data?.observations || [];

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Curation</h1>
          <p className="muted">Rename, merge, exclude snippets, and roll back observation revisions.</p>
        </div>
      </div>
      {error ? <ErrorState message={error} /> : null}
      <div className="grid cols-2">
        {rows.map((row) => (
          <button className="card" key={row.id} type="button" onClick={() => open(row.id)} style={{ textAlign: "left" }}>
            <h3>{row.title}</h3>
            <p>{row.theme_id} · {row.unique_count} unique</p>
          </button>
        ))}
      </div>
      {!rows.length ? <EmptyState title="No observations to curate" next="Rebuild observations from classified feedback." /> : null}
      {detail ? (
        <div className="card">
          <h2>{detail.title}</h2>
          <p>{detail.unique_count} unique comments</p>
          {(detail.members || []).map((member) => (
            <div key={member.feedback_id}>
              <div className="quote">{member.quote_text || "No quote"}</div>
              {!member.excluded ? (
                <button className="btn-danger" type="button" onClick={() => { setExcludeId(member.feedback_id); setConfirm("exclude"); }}>
                  Exclude snippet
                </button>
              ) : null}
            </div>
          ))}
          <div className="field"><label>Title</label><input value={title} onChange={(e) => setTitle(e.target.value)} /></div>
          <div className="field"><label>Reason</label><input value={reason} onChange={(e) => setReason(e.target.value)} /></div>
          <button className="btn" type="button" onClick={() => act(`/v1/observations/${detail.id}`, "PATCH", { title, reason })}>Rename</button>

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
          <button className="btn-secondary" type="button" disabled={!targetId} onClick={() => setConfirm("merge")}>Merge</button>

          <h3 style={{ marginTop: 16 }}>Revision history</h3>
          {(detail.revisions || []).map((revision) => (
            <p key={revision.id}>
              {revision.action} · {revision.reason} · {formatDate(revision.created_at)}{" "}
              <button className="btn-secondary" type="button" onClick={() => { setRollbackId(revision.id); setConfirm("rollback"); }}>
                Rollback
              </button>
            </p>
          ))}
        </div>
      ) : null}
      {confirm === "merge" && detail ? (
        <ConfirmDialog title="Merge observations" body="Merge these observations? Shared comments will be counted once." confirmLabel="Merge" onCancel={() => setConfirm(null)} onConfirm={() => act("/v1/observations/merge", "POST", { source_id: detail.id, target_id: targetId, reason })} />
      ) : null}
      {confirm === "exclude" && detail ? (
        <ConfirmDialog title="Exclude snippet" body="Exclude this snippet from the observation? The original feedback stays stored." confirmLabel="Exclude" danger onCancel={() => setConfirm(null)} onConfirm={() => act(`/v1/observations/${detail.id}/exclude-snippet`, "POST", { feedback_id: excludeId, reason })} />
      ) : null}
      {confirm === "rollback" && detail ? (
        <ConfirmDialog title="Rollback revision" body="Restore the observation to this revision?" confirmLabel="Rollback" danger onCancel={() => setConfirm(null)} onConfirm={() => act(`/v1/observations/${detail.id}/rollback/${rollbackId}`, "POST", { reason })} />
      ) : null}
    </div>
  );
}
