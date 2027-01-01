export function formatDate(value?: string | null) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatDay(value?: string | null) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value.slice(0, 10);
  return date.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

export function formatCount(value?: number | null, unavailable = "Unavailable") {
  if (value == null) return unavailable;
  return value.toLocaleString();
}

export function formatRate(value?: number | null, status?: string | null) {
  if (status === "Unavailable" || value == null) return "Unavailable";
  return `${value}%`;
}

export function inDateRange(value: string | null | undefined, from: string, to: string) {
  if (!from && !to) return true;
  if (!value) return false;
  const stamp = new Date(value).getTime();
  if (from && stamp < new Date(from).getTime()) return false;
  if (to && stamp > new Date(`${to}T23:59:59`).getTime()) return false;
  return true;
}
