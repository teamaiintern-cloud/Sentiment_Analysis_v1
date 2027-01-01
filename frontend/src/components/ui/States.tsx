export function LoadingState({ label = "Loading…" }: { label?: string }) {
  return <div className="empty">{label}</div>;
}

export function EmptyState({ title, next }: { title: string; next: string }) {
  return (
    <div className="empty">
      <strong>{title}</strong>
      <p className="muted">{next}</p>
    </div>
  );
}

export function ErrorState({ message }: { message: string }) {
  return (
    <div className="error-box">
      <strong>Could not load this page</strong>
      <p className="error-text">{message}</p>
    </div>
  );
}

export function ForbiddenState({ message = "Your role cannot perform this action." }: { message?: string }) {
  return (
    <div className="forbidden">
      <strong>Permission required</strong>
      <p>{message}</p>
    </div>
  );
}
