import { Link } from "react-router-dom";
import type { SessionInfo } from "../../lib/api/types";

export function SettingsPage({ session }: { session: SessionInfo }) {
  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Settings</h1>
          <p className="muted">Authenticated workspace context. All logged-in users have full workspace access.</p>
        </div>
      </div>
      <div className="card">
        <p><strong>User:</strong> {session.email || session.user_id}</p>
        <p><strong>Workspace:</strong> {session.workspace_name || session.workspace_id}</p>
        <p><strong>Project:</strong> {session.project_name || session.project_id}</p>
      </div>
      <div className="card">
        <p><Link to="/taxonomy">Taxonomy</Link></p>
        <p><Link to="/privacy">PII Vault & Redaction</Link></p>
        <p><Link to="/sources">Sources & Local Imports</Link></p>
        <p><Link to="/pipeline">Sentiment Pipeline Trace</Link></p>
      </div>
    </div>
  );
}
