export function SentimentChip({ value }: { value?: string | null }) {
  if (!value) return null;
  return <span className={`chip ${value.toLowerCase()}`}>{value}</span>;
}

export function StatusChip({ value }: { value?: string | null }) {
  if (!value) return null;
  const normalized = value.toLowerCase();
  const kind =
    normalized.includes("fail") ? "failed" :
    normalized.includes("review") ? "review" :
    normalized.includes("pending") ? "pending" :
    normalized.includes("tag") || normalized.includes("complete") ? "tagged" :
    "";
  return <span className={`chip ${kind}`}>{value}</span>;
}

export function TierChip({ value }: { value?: string | null }) {
  if (!value) return null;
  const upper = value.toUpperCase();
  const isLlm = upper.includes("LLM");
  return (
    <span className={`chip ${isLlm ? "tier-llm" : "tier-local"}`}>
      {isLlm ? "LLM API" : "LOCAL"}
    </span>
  );
}

export function LangChip({ lang, translated }: { lang?: string | null; translated?: boolean }) {
  if (!lang) return null;
  return (
    <span className={`chip ${translated ? "lang-translated" : "lang-en"}`}>
      {lang}{translated ? " → en" : ""}
    </span>
  );
}

export function ThemeChip({ value }: { value: string }) {
  return <span className="chip">{value}</span>;
}

export function SkuChip({ sku }: { sku?: string | null }) {
  if (!sku) return null;
  return <span className="chip sku-badge">SKU: {sku}</span>;
}

export function ProductChip({ name }: { name?: string | null }) {
  if (!name) return null;
  return <span className="chip prod-badge">{name}</span>;
}

export function CategoryChip({ name }: { name?: string | null }) {
  if (!name) return null;
  return <span className="chip cat-badge">{name}</span>;
}

export function BrandChip({ name }: { name?: string | null }) {
  if (!name) return null;
  return <span className="chip brand-badge">{name}</span>;
}

export function OfferingChip({ value }: { value?: string | null }) {
  if (!value) return null;
  const labels: Record<string, string> = {
    physical_product: "Physical Product",
    service: "Service",
    mixed: "Mixed (Product + Service)",
    general_brand: "General Brand",
  };
  const label = labels[value] || value;
  return <span className={`chip offering-${value}`}>{label}</span>;
}

export function DatasetChip({ value, competitorName }: { value?: string | null; competitorName?: string | null }) {
  if (!value) return null;
  const isComp = value === "competitor";
  return (
    <span className={`chip ${isComp ? "dataset-competitor" : "dataset-owned"}`}>
      {isComp ? `Competitor${competitorName ? `: ${competitorName}` : ""}` : "Owned"}
    </span>
  );
}

export function UnmappedChip({ mention }: { mention?: string | null }) {
  if (!mention) return null;
  return <span className="chip unmapped-badge">Unmapped: {mention}</span>;
}

export function SeverityChip({ value }: { value?: string | null }) {
  if (!value) return null;
  const cls = value === "critical" || value === "high" ? "negative" : value === "medium" ? "review" : "neutral";
  return <span className={`chip ${cls}`}>{value}</span>;
}
