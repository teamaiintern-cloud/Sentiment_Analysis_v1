import { useState, type FormEvent } from "react";
import { SentimentChip, StatusChip } from "../../components/ui/Chips";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api, ApiError } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";

type Recording = {
  id: string;
  status: string;
  transcript_status: string;
  redacted_transcript: string | null;
  english_text: string | null;
  overall_sentiment?: string | null;
  analysis_status?: string | null;
  feedback_id?: string | null;
  provider?: string | null;
  model?: string | null;
  segments: { seg_idx: number; status: string; redacted_text: string | null; english_text: string | null }[];
};

function translatedEnglish(original: string | null, english: string | null) {
  const source = (original || "").trim();
  const translated = (english || "").trim();
  if (!translated || translated === source) return null;
  return translated;
}

export function VoicePage() {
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
    setBusy(true);
    setError("");
    try {
      await api<Recording>("/v1/voice/recordings", { method: "POST", body });
      recordings.reload();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : (err as Error).message);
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
        </div>
      </div>
      <form className="card" onSubmit={upload}>
        <div className="field">
          <label htmlFor="audio">Audio file</label>
          <input id="audio" name="file" type="file" accept="audio/*,.wav,.mp3,.m4a,.ogg,.webm" required />
        </div>
        <div style={{ marginTop: 10 }}>
          <button className="btn" type="submit" disabled={busy}>{busy ? "Transcribing…" : "Upload recording"}</button>
        </div>
      </form>
      {error ? <ErrorState message={error} /> : null}
      {rows.map((row) => {
        const english = translatedEnglish(row.redacted_transcript, row.english_text);
        const failedSegments = (row.segments || []).filter((segment) => segment.status === "FAILED");
        return (
          <div className="card" key={row.id}>
            <h2>Recording</h2>
            <StatusChip value={row.transcript_status} />
            {row.overall_sentiment ? <SentimentChip value={row.overall_sentiment} /> : null}
            {row.transcript_status === "FAILED" ? <p className="error-text">FAILED</p> : null}
            {row.redacted_transcript ? <div className="quote">{row.redacted_transcript}</div> : <p className="muted">No redacted transcript yet.</p>}
            {english ? <div className="quote quote-translated">{english}</div> : null}
            {failedSegments.map((segment) => (
              <div key={segment.seg_idx}>
                <StatusChip value={segment.status} />
                <p className="error-text">FAILED</p>
              </div>
            ))}
          </div>
        );
      })}
      {!rows.length ? <EmptyState title="No recordings yet" next="Upload a permitted audio file to create a transcript." /> : null}
    </div>
  );
}
