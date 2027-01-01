import { useState, type ReactNode } from "react";
import { NavLink } from "react-router-dom";
import type { SessionInfo } from "../lib/api/types";

const GROUPS = [
  {
    label: "Workspace",
    items: [
      ["/overview", "Overview"],
      ["/import", "Ingest Feedback"],
      ["/feedback", "Feedback & Sentiment"],
      ["/pipeline", "Pipeline Trace"],
      ["/privacy", "PII Vault & Privacy"],
    ],
  },
  {
    label: "Insights",
    items: [
      ["/themes", "Themes"],
      ["/observations", "Observations"],
      ["/highlights", "Highlights"],
      ["/curation", "Curation"],
    ],
  },
  {
    label: "Products & 13.5",
    items: [
      ["/products", "Products & Catalog"],
      ["/returns", "Returns & QA Tasks"],
      ["/competitors", "Competitor Benchmark"],
    ],
  },
  {
    label: "Data & Config",
    items: [
      ["/sources", "Sources"],
      ["/taxonomy", "Taxonomy"],
      ["/settings", "Settings"],
    ],
  },
];

export function AppShell({
  session,
  onLogout,
  children,
}: {
  session: SessionInfo;
  onLogout: () => void;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="app-shell">
      <aside className={`sidebar ${open ? "open" : ""}`}>
        <div className="brand">Sentiment Intelligence</div>
        {GROUPS.map((group) => (
          <div className="nav-group" key={group.label}>
            <div className="nav-label">{group.label}</div>
            {group.items.map(([to, label]) => (
              <NavLink
                key={to}
                to={to}
                className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
                onClick={() => setOpen(false)}
              >
                {label}
              </NavLink>
            ))}
          </div>
        ))}
      </aside>
      <div className="workspace">
        <header className="topbar">
          <button className="btn-secondary menu-btn" type="button" onClick={() => setOpen((value) => !value)}>
            Menu
          </button>
          <div>
            <strong>{session.workspace_name || "Workspace"}</strong>
            <div className="small muted">{session.project_name || "Project"} · Modules 13 &amp; 14</div>
          </div>
          <div className="spacer" />
          <div className="small">{session.email || "Signed in"}</div>
          <button className="btn-secondary" type="button" onClick={onLogout}>
            Log out
          </button>
        </header>
        {children}
      </div>
    </div>
  );
}
