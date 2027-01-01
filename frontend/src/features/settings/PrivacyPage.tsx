import { useState } from "react";
import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type { VaultEntry } from "../../lib/api/types";
import { formatDate } from "../../lib/format";

type Rule = { id: string; name: string; entity_type: string; pattern: string; enabled: boolean };
type Preview = { redacted_text: string; entities: { entity_type: string; placeholder: string }[]; verified: boolean };

export function PrivacyPage() {
  const vault = useApi<{ vault_enabled: boolean; total: number; entries: VaultEntry[] }>("/v1/privacy/vault");
  const patterns = useApi<{ rules: Rule[] }>("/v1/privacy/patterns");

  const [revealed, setRevealed] = useState<Record<string, string>>({});
  const [pendingDeleteToken, setPendingDeleteToken] = useState<VaultEntry | null>(null);
  const [pendingDeleteFeedback, setPendingDeleteFeedback] = useState<string | null>(null);

  const [text, setText] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [name, setName] = useState("");
  const [entityType, setEntityType] = useState("ORDER_ID");
  const [pattern, setPattern] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  async function toggleReveal(entry: VaultEntry) {
    setError("");
    if (revealed[entry.token_id] !== undefined) {
      setRevealed((cur) => {
        const next = { ...cur };
        delete next[entry.token_id];
        return next;
      });
      return;
    }
    try {
      const payload = await api<{ original_value: string; value: string }>("/v1/privacy/vault/reveal", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token_id: entry.token_id }),
      });
      setRevealed((cur) => ({ ...cur, [entry.token_id]: payload.original_value ?? payload.value }));
      setMessage(`Decrypted ${entry.placeholder} (logged in redaction_audit).`);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function confirmDeleteSingle() {
    if (!pendingDeleteToken) return;
    setError("");
    setMessage("");
    try {
      await api(`/v1/privacy/vault/${pendingDeleteToken.token_id}`, { method: "DELETE" });
      setRevealed((cur) => {
        const next = { ...cur };
        delete next[pendingDeleteToken.token_id];
        return next;
      });
      setMessage(`Permanently deleted vault key ${pendingDeleteToken.placeholder}. Redacted feedback text remains safe.`);
      setPendingDeleteToken(null);
      vault.reload();
    } catch (err) {
      setError((err as Error).message);
      setPendingDeleteToken(null);
    }
  }

  async function confirmDeleteAllForFeedback() {
    if (!pendingDeleteFeedback) return;
    setError("");
    setMessage("");
    try {
      const res = await api<{ deleted_count: number }>(`/v1/privacy/vault/feedback/${pendingDeleteFeedback}`, {
        method: "DELETE",
      });
      setMessage(`Permanently deleted ${res.deleted_count} vault key(s) for feedback item. Redacted feedback text remains safe.`);
      setPendingDeleteFeedback(null);
      vault.reload();
    } catch (err) {
      setError((err as Error).message);
      setPendingDeleteFeedback(null);
    }
  }

  if (vault.loading || patterns.loading) return <div className="page"><LoadingState /></div>;
  if (vault.error || patterns.error) return <div className="page"><ErrorState message={vault.error || patterns.error} /></div>;

  const entries = vault.data?.entries || [];

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>PII Vault &amp; Privacy</h1>
          <p className="muted">
            Inspect encrypted PII vault keys linked to redacted feedback, reveal original values on demand,
            or permanently purge vault mappings while keeping redacted analytics text safe.
          </p>
        </div>
      </div>

      {error ? <ErrorState message={error} /> : null}
      {message ? <p className="ok-text">{message}</p> : null}

      {/* PII Vault Table */}
      <div className="card table-wrap">
        <div className="page-header">
          <div>
            <h2>PII Vault ({entries.length} stored keys)</h2>
            <p className="small muted">
              AES-256-GCM encrypted in Supabase. Values stay masked until you click Reveal.
            </p>
          </div>
          <button className="btn-secondary" type="button" onClick={() => vault.reload()}>
            Refresh Vault
          </button>
        </div>
        {entries.length ? (
          <table>
            <thead>
              <tr>
                <th>Placeholder</th>
                <th>Entity Type</th>
                <th>Original Value</th>
                <th>Redacted Feedback Snippet</th>
                <th>Created</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {entries.map((entry) => {
                const isShown = revealed[entry.token_id] !== undefined;
                return (
                  <tr key={entry.token_id}>
                    <td><code>{entry.placeholder}</code></td>
                    <td><span className="chip">{entry.entity_type}</span></td>
                    <td>
                      {isShown ? (
                        <strong className="pii-revealed">{revealed[entry.token_id]}</strong>
                      ) : (
                        <span className="muted">•••••••• (encrypted)</span>
                      )}
                    </td>
                    <td className="small">{entry.redacted_snippet || entry.feedback_id}</td>
                    <td className="small">{formatDate(entry.created_at)}</td>
                    <td>
                      <div className="pager">
                        <button
                          className="btn-secondary"
                          type="button"
                          onClick={() => toggleReveal(entry)}
                        >
                          {isShown ? "Hide" : "Reveal"}
                        </button>
                        <button
                          className="btn-danger"
                          type="button"
                          onClick={() => setPendingDeleteToken(entry)}
                        >
                          Delete Key
                        </button>
                        <button
                          className="btn-danger"
                          type="button"
                          title="Delete all vault keys for this feedback item"
                          onClick={() => setPendingDeleteFeedback(entry.feedback_id)}
                        >
                          Purge Feedback Keys
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        ) : (
          <EmptyState
            title="PII Vault is empty"
            next="When ingested feedback contains PII (names, emails, phones, cards, order IDs), encrypted vault keys appear here."
          />
        )}
      </div>

      {/* Live Redact Preview */}
      <div className="card">
        <h2>Live Redaction Preview</h2>
        <p className="small muted">
          Test the tuned Presidio + spaCy + regex engine live. Real PII is redacted; cities, brands, and products stay intact.
        </p>
        <div className="field">
          <label>Sample text</label>
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="e.g. Shipping to Karachi from Ali (0300-5551234) on Amazon, order INV_2026_00841"
          />
        </div>
        <button
          className="btn"
          type="button"
          disabled={!text.trim()}
          onClick={async () => {
            setError("");
            try {
              setPreview(
                await api<Preview>("/v1/privacy/redact-preview", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ text }),
                }),
              );
            } catch (err) {
              setError((err as Error).message);
            }
          }}
        >
          Test Redaction
        </button>
        {preview ? (
          <div style={{ marginTop: 10 }}>
            <div className="quote">{preview.redacted_text}</div>
            <p className="small">
              Double-scan check: <strong>{preview.verified ? "Verified Clean" : "Quarantined"}</strong>
            </p>
            <div className="pager" style={{ flexWrap: "wrap" }}>
              {(preview.entities || []).map((entity, index) => (
                <span className="chip" key={`${entity.placeholder}-${index}`}>
                  {entity.entity_type}: {entity.placeholder}
                </span>
              ))}
              {!(preview.entities || []).length ? <span className="small muted">No PII detected.</span> : null}
            </div>
          </div>
        ) : null}
      </div>

      {/* Custom Tenant Regex Patterns */}
      <div className="card">
        <h2>Custom PII Regex Patterns</h2>
        {(patterns.data?.rules || []).length ? (
          <table style={{ marginBottom: 12 }}>
            <thead>
              <tr><th>Name</th><th>Type</th><th>Regex</th><th>Status</th><th></th></tr>
            </thead>
            <tbody>
              {(patterns.data?.rules || []).map((rule) => (
                <tr key={rule.id}>
                  <td>{rule.name}</td>
                  <td>{rule.entity_type}</td>
                  <td><code>{rule.pattern}</code></td>
                  <td>{rule.enabled ? "enabled" : "disabled"}</td>
                  <td>
                    <button
                      className="btn-danger"
                      type="button"
                      onClick={async () => {
                        await api(`/v1/privacy/patterns/${rule.id}`, { method: "DELETE" });
                        patterns.reload();
                      }}
                    >
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="small muted">No custom patterns yet. Built-in Presidio + spaCy + regex detectors always run.</p>
        )}
        <div className="grid cols-3">
          <div className="field">
            <label>Name</label>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="custom-order-id" />
          </div>
          <div className="field">
            <label>Entity type</label>
            <select value={entityType} onChange={(e) => setEntityType(e.target.value)}>
              {["ORDER_ID", "ACCOUNT_ID", "PERSON", "EMAIL", "PHONE", "CARD", "IBAN", "CNIC", "SSN", "IP", "CUSTOM"].map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>Regex Pattern</label>
            <input value={pattern} onChange={(e) => setPattern(e.target.value)} placeholder="\\bZX-\\d{6}\\b" />
          </div>
        </div>
        <button
          className="btn"
          type="button"
          disabled={!name.trim() || !pattern.trim()}
          onClick={async () => {
            setError("");
            try {
              await api("/v1/privacy/patterns", {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  rules: [{ name, entity_type: entityType, pattern, enabled: true, project_scoped: true }],
                }),
              });
              setName("");
              setPattern("");
              setMessage("Custom PII pattern saved.");
              patterns.reload();
            } catch (err) {
              setError((err as Error).message);
            }
          }}
        >
          Save Pattern
        </button>
      </div>

      {pendingDeleteToken ? (
        <ConfirmDialog
          title="Delete PII Vault Key"
          body={`Permanently delete vault key ${pendingDeleteToken.placeholder} (${pendingDeleteToken.entity_type})? The redacted placeholder stays safely in the feedback text, but the original value can never be recovered.`}
          confirmLabel="Delete Permanently"
          danger
          onCancel={() => setPendingDeleteToken(null)}
          onConfirm={confirmDeleteSingle}
        />
      ) : null}

      {pendingDeleteFeedback ? (
        <ConfirmDialog
          title="Purge All Vault Keys for Feedback"
          body="Permanently delete ALL vault mappings linked to this feedback item? The redacted feedback text remains intact."
          confirmLabel="Purge All Keys"
          danger
          onCancel={() => setPendingDeleteFeedback(null)}
          onConfirm={confirmDeleteAllForFeedback}
        />
      ) : null}
    </div>
  );
}
