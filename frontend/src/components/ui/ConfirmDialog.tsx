export function ConfirmDialog({
  title,
  body,
  confirmLabel = "Confirm",
  danger = false,
  onCancel,
  onConfirm,
}: {
  title: string;
  body: string;
  confirmLabel?: string;
  danger?: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  return (
    <div className="drawer-backdrop" onClick={onCancel}>
      <div className="card confirm-card" onClick={(event) => event.stopPropagation()} role="dialog" aria-modal="true">
        <h2>{title}</h2>
        <p>{body}</p>
        <div className="pager">
          <button className="btn-secondary" type="button" onClick={onCancel}>
            Cancel
          </button>
          <button className={danger ? "btn-danger" : "btn"} type="button" onClick={onConfirm}>
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
