import { useState, type FormEvent } from "react";
import { StatusChip } from "../../components/ui/Chips";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api, ApiError } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type { SessionInfo } from "../../lib/api/types";
import { can } from "../../lib/rbac/permissions";

type Recording = {
  id: string;
  status: string;
  transcript_status: string;
  redacted_transcript: string | null;
  english_text: string | null;
  segments: { seg_idx: number; status: string; redacted_text: string | null; english_text: string | null }[];
};

export function VoicePage({ session }: { session: SessionInfo }) {
  const recordings = useApi<{ recordings: Recording[] }>("/v1/voice/recordings");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const file = (form.elements.namedItem("file") as HTMLInputElement).files?.[0];
    if (!file) return;
    const body = new FormData();
    body.append("file", file);
    body.append("consent_granted", (form.elements.namedItem("consent") as HTMLInputElement).checked ? "true" : "false");
    body.append("permission_granted", (form.elements.namedItem("permission") as HTMLInputElement).checked ? "true" : "false");
    setBusy(true);
    setError("");
    try {
      await api("/v1/voice/recordings", { method: "POST", body });
      recordings.reload();
    } catch (err) {
      setError(err instanceof ApiError && err.status === 403 ? "Your role cannot upload voice." : (err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (recordings.loading) return <div className="page"><LoadingState /></div>;
  if (recordings.error) return <div className="page"><ErrorState message={recordings.error} /></div>;
  const rows = recordings.data?.recordings || [];

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Voice</h1>
          <p className="muted">Uploads require consent and permission. Transcripts are shown redacted.</p>
        </div>
      </div>
      {can(session, "can_edit") ? (
        <form className="card" onSubmit={upload}>
          <div className="field">
            <label htmlFor="audio">Audio file</label>
            <input id="audio" name="file" type="file" accept="audio/*" required />
          </div>
          <label><input name="consent" type="checkbox" /> Consent granted</label>
          <label><input name="permission" type="checkbox" /> Permission granted</label>
          <div style={{ marginTop: 10 }}>
            <button className="btn" type="submit" disabled={busy}>Upload recording</button>
          </div>
        </form>
      ) : (
        <p className="muted">View-only role. Voice upload is hidden.</p>
      )}
      {error ? <ErrorState message={error} /> : null}
      {rows.map((row) => (
        <div className="card" key={row.id}>
          <h2>Recording</h2>
          <StatusChip value={row.transcript_status} />
          {row.transcript_status === "FAILED" ? <p className="error-text">FAILED</p> : null}
          {row.redacted_transcript ? <div className="quote">{row.redacted_transcript}</div> : <p className="muted">No redacted transcript yet.</p>}
          {row.english_text ? <div className="quote">{row.english_text}</div> : null}
          {(row.segments || []).map((segment) => (
            <div key={segment.seg_idx}>
              <StatusChip value={segment.status} />
              {segment.status === "FAILED" ? <p className="error-text">FAILED</p> : null}
              {segment.redacted_text ? <div className="quote">{segment.redacted_text}</div> : null}
              {segment.english_text ? <div className="quote">{segment.english_text}</div> : null}
            </div>
          ))}
        </div>
      ))}
      {!rows.length ? <EmptyState title="No recordings yet" next="Upload a permitted audio file to create a transcript." /> : null}
    </div>
  );
}
