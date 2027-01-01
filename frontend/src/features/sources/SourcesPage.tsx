import { useState } from "react";
import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type { SourceRow } from "../../lib/api/types";
import { formatDate } from "../../lib/format";

type SourceItem = {
  id: string;
  external_id: string;
  lang: string | null;
  status: string;
  analysis_status: string;
  overall_sentiment?: string | null;
  analysis_tier?: string | null;
  dataset_type: string;
  redacted_original: string;
  translated_text: string | null;
  was_translated?: boolean;
};

type SourceDetail = SourceRow & {
  item_count: number;
  items: SourceItem[];
  errors: { id: string; row_number: number | null; external_id: string | null; error_code: string; error_reason: string }[];
};

export function SourcesPage() {
  const sources = useApi<{ sources: SourceRow[] }>("/v1/feedback/sources");
  const [pending, setPending] = useState<SourceRow | null>(null);
  const [detail, setDetail] = useState<SourceDetail | null>(null);
  const [error, setError] = useState("");

  async function revoke() {
    if (!pending) return;
    setError("");
    try {
      await api(`/v1/feedback/sources/${pending.id}`, { method: "DELETE" });
      setPending(null);
      if (detail?.id === pending.id) setDetail(null);
      sources.reload();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function openSource(source: SourceRow) {
    setError("");
    try {
      setDetail(await api<SourceDetail>(`/v1/feedback/sources/${source.id}`));
    } catch (err) {
      setError((err as Error).message);
    }
  }

  if (sources.loading) return <div className="page"><LoadingState /></div>;
  if (sources.error) return <div className="page"><ErrorState message={sources.error} /></div>;
  const rows = sources.data?.sources || [];

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Sources &amp; Local File Imports</h1>
          <p className="muted">
            Click any source row to inspect its redacted records and row errors. Uploaded CSV/JSON files live locally on disk.
          </p>
        </div>
      </div>
      {error ? <ErrorState message={error} /> : null}
      <div className="card table-wrap">
        <table>
          <thead>
            <tr>
              <th>Name</th>
              <th>Type</th>
              <th>Local File</th>
              <th>Rows</th>
              <th>Status</th>
              <th>Created</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((source) => (
              <tr key={source.id} onClick={() => openSource(source)} style={{ cursor: "pointer" }}>
                <td>{source.display_name || source.type}</td>
                <td>{source.type}</td>
                <td className="small">
                  {source.file_path ? (
                    <>
                      <code>{source.file_name}</code> ({source.file_size ?? 0} B)
                    </>
                  ) : (
                    "—"
                  )}
                </td>
                <td className="small">
                  {source.row_counts && Object.keys(source.row_counts).length
                    ? `${source.row_counts.accepted ?? 0} ok / ${source.row_counts.rejected ?? 0} err`
                    : "—"}
                </td>
                <td>{source.status}</td>
                <td className="small">{formatDate(source.created_at || source.last_sync_at)}</td>
                <td>
                  {source.status !== "revoked" ? (
                    <button
                      className="btn-danger"
                      type="button"
                      onClick={(event) => {
                        event.stopPropagation();
                        setPending(source);
                      }}
                    >
                      Delete / Revoke
                    </button>
                  ) : (
                    <span className="small muted">Revoked</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!rows.length ? <EmptyState title="No sources yet" next="Ingest text, CSV, or JSON feedback to create a source." /> : null}
      </div>

      {pending ? (
        <ConfirmDialog
          title="Revoke Source"
          body={`Revoke ${pending.display_name || pending.type}? Its comments will be hidden from search and analytics will refresh cleanly.`}
          confirmLabel="Revoke Source"
          danger
          onCancel={() => setPending(null)}
          onConfirm={revoke}
        />
      ) : null}

      {detail ? (
        <div className="modal-backdrop" onClick={() => setDetail(null)}>
          <div className="card source-popup" onClick={(event) => event.stopPropagation()} role="dialog" aria-modal="true">
            <div className="page-header">
              <h2>{detail.display_name || detail.type}</h2>
              <button className="btn-secondary" type="button" onClick={() => setDetail(null)}>Close</button>
            </div>
            <p className="small muted">
              Source ID: <code>{detail.id}</code> · {detail.type} · {detail.status} · {detail.item_count} records
            </p>
            {detail.file_path ? (
              <p className="small">Local File Path: <code>{detail.file_path}</code> ({detail.file_size} bytes)</p>
            ) : null}
            <h3>Imported Records (Redacted)</h3>
            {detail.items.map((item) => (
              <div className="card" key={item.id} style={{ marginBottom: 8 }}>
                <p className="small muted">
                  {item.external_id} · {item.lang || "unknown"} · {item.analysis_status} · {item.analysis_tier || "—"}
                </p>
                <div className="quote">{item.redacted_original}</div>
                {item.was_translated && item.translated_text ? (
                  <div className="quote quote-translated">{item.translated_text}</div>
                ) : null}
              </div>
            ))}
            {detail.errors.length ? (
              <>
                <h3>Import Errors</h3>
                {detail.errors.map((row) => (
                  <p className="small" key={row.id}>
                    Row {row.row_number ?? "—"} · {row.error_code}: {row.error_reason}
                  </p>
                ))}
              </>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
