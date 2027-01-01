import { useState } from "react";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";

type ThemeDef = { theme_id: string; name: string; synonyms?: string[]; sub_aspects?: string[]; exclusions?: string[] };
type Taxonomy = { version: number; active: boolean; themes: ThemeDef[]; synonyms_json: Record<string, string[]> };

export function TaxonomyPage() {
  const list = useApi<{ taxonomies: Taxonomy[] }>("/v1/sentiment/taxonomies");
  const active = useApi<Taxonomy>("/v1/sentiment/taxonomies/active");
  const [themeId, setThemeId] = useState("");
  const [name, setName] = useState("");
  const [synonym, setSynonym] = useState("");
  const [error, setError] = useState("");

  async function createVersion(themes: ThemeDef[], synonyms: Record<string, string[]>) {
    setError("");
    try {
      await api("/v1/sentiment/taxonomies", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ themes, synonyms_json: synonyms, activate: false }),
      });
      list.reload();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  if (list.loading || active.loading) return <div className="page"><LoadingState /></div>;
  if (list.error || active.error) return <div className="page"><ErrorState message={list.error || active.error} /></div>;
  const current = active.data;

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Taxonomy</h1>
          <p className="muted">Active version {current?.version ?? "—"}. Writes create a new version.</p>
        </div>
      </div>
      {error ? <ErrorState message={error} /> : null}
      <div className="card table-wrap">
        <table>
          <thead><tr><th>Theme</th><th>Name</th><th>Synonyms</th></tr></thead>
          <tbody>
            {(current?.themes || []).map((theme) => (
              <tr key={theme.theme_id}>
                <td>{theme.theme_id}</td>
                <td>{theme.name}</td>
                <td>{(theme.synonyms || current?.synonyms_json?.[theme.theme_id] || []).join(", ") || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!current?.themes?.length ? <EmptyState title="No active themes" next="Create the first taxonomy version below." /> : null}
      </div>
      <div className="card">
        <h2>Add theme or synonym</h2>
        <div className="field"><label>Theme id</label><input value={themeId} onChange={(e) => setThemeId(e.target.value)} /></div>
        <div className="field"><label>Name</label><input value={name} onChange={(e) => setName(e.target.value)} /></div>
        <div className="field"><label>Synonym</label><input value={synonym} onChange={(e) => setSynonym(e.target.value)} /></div>
        <button
          className="btn"
          type="button"
          onClick={() => {
            if (!current) return;
            const themes = current.themes.map((theme) => ({ ...theme, synonyms: [...(theme.synonyms || [])] }));
            const synonyms = { ...(current.synonyms_json || {}) };
            const existing = themes.find((theme) => theme.theme_id === themeId);
            if (existing) {
              existing.synonyms = [...(existing.synonyms || []), synonym].filter(Boolean);
              synonyms[themeId] = existing.synonyms;
            } else if (themeId && name) {
              themes.push({ theme_id: themeId, name, synonyms: synonym ? [synonym] : [], sub_aspects: [], exclusions: [] });
              synonyms[themeId] = synonym ? [synonym] : [];
            }
            createVersion(themes, synonyms);
          }}
        >
          Create new version
        </button>
      </div>
      <div className="card">
        <h2>Versions</h2>
        {(list.data?.taxonomies || []).map((row) => (
          <p key={row.version}>
            Version {row.version} {row.active ? "· active" : ""}{" "}
            {!row.active ? (
              <button
                className="btn-secondary"
                type="button"
                onClick={async () => {
                  await api(`/v1/sentiment/taxonomies/${row.version}/activate`, { method: "POST" });
                  list.reload();
                  active.reload();
                }}
              >
                Activate
              </button>
            ) : null}
          </p>
        ))}
      </div>
    </div>
  );
}
