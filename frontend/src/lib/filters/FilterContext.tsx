import { createContext, useContext, useMemo, useState, type ReactNode } from "react";
import type { FeedbackItem, Filters, HighlightRow, ObservationRow } from "../api/types";
import { inDateRange } from "../format";

const EMPTY: Filters = {
  q: "",
  from: "",
  to: "",
  source: "",
  dataset: "owned",
  offering_type: "",
  brand: "",
  theme: "",
  sentiment: "",
  lang: "",
  tier: "",
  status: "",
  category: "",
  sku: "",
};

type FilterContextValue = {
  filters: Filters;
  setFilter: (key: keyof Filters, value: string) => void;
  reset: () => void;
};

const FilterContext = createContext<FilterContextValue | null>(null);

export function FilterProvider({ children }: { children: ReactNode }) {
  const [filters, setFilters] = useState<Filters>(EMPTY);
  const value = useMemo(
    () => ({
      filters,
      setFilter: (key: keyof Filters, next: string) => setFilters((current) => ({ ...current, [key]: next })),
      reset: () => setFilters(EMPTY),
    }),
    [filters],
  );
  return <FilterContext.Provider value={value}>{children}</FilterContext.Provider>;
}

export function useFilters() {
  const ctx = useContext(FilterContext);
  if (!ctx) throw new Error("FilterProvider missing");
  return ctx;
}

export function itemSentiment(item: FeedbackItem) {
  if (item.overall_sentiment) return item.overall_sentiment;
  const polarities = new Set((item.labels || []).map((label) => label.polarity));
  if (polarities.has("negative") && polarities.has("positive")) return "mixed";
  if (polarities.has("negative")) return "negative";
  if (polarities.has("positive")) return "positive";
  if (polarities.has("mixed")) return "mixed";
  if (polarities.size) return "neutral";
  return "neutral";
}

export function matchesItem(item: FeedbackItem, filters: Filters) {
  if (filters.dataset && filters.dataset !== "all" && item.dataset_type !== filters.dataset) return false;
  if (filters.offering_type && (item.offering_type || "general_brand") !== filters.offering_type) return false;
  if (filters.source && item.source_id !== filters.source) return false;
  if (filters.lang && (item.lang || "") !== filters.lang) return false;
  if (filters.tier && (item.analysis_tier || "") !== filters.tier) return false;
  if (filters.status && item.analysis_status !== filters.status) return false;
  if (filters.theme && !(item.labels || []).some((label) => label.theme_id === filters.theme)) return false;
  if (filters.sentiment && itemSentiment(item) !== filters.sentiment) return false;

  const links = item.product_links || [];
  if (filters.category) {
    const matchCat =
      (item.category_name || "") === filters.category ||
      links.some((l) => (l.category_name || "") === filters.category);
    if (!matchCat) return false;
  }
  if (filters.sku) {
    const matchSku =
      (item.product_sku || "") === filters.sku ||
      links.some((l) => (l.sku_code || "") === filters.sku);
    if (!matchSku) return false;
  }
  if (filters.brand) {
    const matchBrand =
      (item.brand || "") === filters.brand ||
      links.some((l) => (l.brand || "") === filters.brand);
    if (!matchBrand) return false;
  }

  if (!inDateRange(item.observed_at || item.created_at, filters.from, filters.to)) return false;
  if (filters.q) {
    const linkHay = links
      .map((l) => `${l.sku_code || ""} ${l.product_name || ""} ${l.brand || ""} ${l.category_name || ""} ${l.raw_product_mention || ""}`)
      .join(" ");
    const hay = `${item.redacted_original} ${item.english_text || ""} ${item.product_sku || ""} ${item.product_name || ""} ${item.brand || ""} ${item.category_name || ""} ${item.competitor_name || ""} ${linkHay}`.toLowerCase();
    if (!hay.includes(filters.q.toLowerCase())) return false;
  }
  return true;
}

export function matchesObservation(row: ObservationRow, filters: Filters) {
  if (filters.theme && row.theme_id !== filters.theme) return false;
  if (filters.q && !row.title.toLowerCase().includes(filters.q.toLowerCase())) return false;
  return true;
}

export function matchesHighlight(row: HighlightRow, filters: Filters) {
  if (filters.theme && row.theme_id !== filters.theme) return false;
  if (filters.q && !row.title.toLowerCase().includes(filters.q.toLowerCase())) return false;
  return true;
}
