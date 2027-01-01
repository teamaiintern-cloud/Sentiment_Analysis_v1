import type { SourceRow, ThemeMetric } from "../../lib/api/types";
import { useFilters } from "../../lib/filters/FilterContext";

export function FilterBar({
  sources,
  themes,
  langs = [],
  categories = [],
  skus = [],
  brands = [],
}: {
  sources: SourceRow[];
  themes: ThemeMetric[];
  langs?: string[];
  categories?: string[];
  skus?: string[];
  brands?: string[];
}) {
  const { filters, setFilter, reset } = useFilters();
  return (
    <div className="card">
      <div className="filter-bar">
        <input
          placeholder="Search redacted text, SKU, brand, product, or category"
          value={filters.q}
          onChange={(e) => setFilter("q", e.target.value)}
        />
        <input type="date" value={filters.from} onChange={(e) => setFilter("from", e.target.value)} />
        <input type="date" value={filters.to} onChange={(e) => setFilter("to", e.target.value)} />
        <select value={filters.source} onChange={(e) => setFilter("source", e.target.value)}>
          <option value="">All sources</option>
          {sources.map((source) => (
            <option key={source.id} value={source.id}>
              {source.display_name || source.type}
            </option>
          ))}
        </select>
        <select value={filters.dataset} onChange={(e) => setFilter("dataset", e.target.value)}>
          <option value="owned">Owned</option>
          <option value="competitor">Competitor</option>
          <option value="all">All datasets</option>
        </select>
        <select value={filters.offering_type} onChange={(e) => setFilter("offering_type", e.target.value)}>
          <option value="">All offering types</option>
          <option value="physical_product">Physical Product</option>
          <option value="service">Service</option>
          <option value="mixed">Mixed (Product + Service)</option>
          <option value="general_brand">General Brand</option>
        </select>
        <select value={filters.theme} onChange={(e) => setFilter("theme", e.target.value)}>
          <option value="">All themes</option>
          {themes.map((theme) => (
            <option key={theme.theme_id} value={theme.theme_id}>
              {theme.name}
            </option>
          ))}
        </select>
        <select value={filters.sentiment} onChange={(e) => setFilter("sentiment", e.target.value)}>
          <option value="">All sentiment</option>
          {["positive", "negative", "neutral", "mixed"].map((item) => (
            <option key={item}>{item}</option>
          ))}
        </select>
      </div>
      <div className="pager" style={{ marginTop: 10, flexWrap: "wrap" }}>
        {brands.length ? (
          <select value={filters.brand} onChange={(e) => setFilter("brand", e.target.value)} style={{ maxWidth: 190 }}>
            <option value="">All brands</option>
            {brands.map((brand) => (
              <option key={brand} value={brand}>
                {brand}
              </option>
            ))}
          </select>
        ) : null}
        {categories.length ? (
          <select value={filters.category} onChange={(e) => setFilter("category", e.target.value)} style={{ maxWidth: 200 }}>
            <option value="">All categories</option>
            {categories.map((cat) => (
              <option key={cat} value={cat}>
                {cat}
              </option>
            ))}
          </select>
        ) : null}
        {skus.length ? (
          <select value={filters.sku} onChange={(e) => setFilter("sku", e.target.value)} style={{ maxWidth: 180 }}>
            <option value="">All product SKUs</option>
            {skus.map((sku) => (
              <option key={sku} value={sku}>
                {sku}
              </option>
            ))}
          </select>
        ) : null}
        <select value={filters.tier} onChange={(e) => setFilter("tier", e.target.value)} style={{ maxWidth: 180 }}>
          <option value="">All tiers (Local / LLM)</option>
          <option value="LOCAL">LOCAL</option>
          <option value="LLM_API">LLM API</option>
        </select>
        <select value={filters.lang} onChange={(e) => setFilter("lang", e.target.value)} style={{ maxWidth: 150 }}>
          <option value="">All languages</option>
          {langs.map((lang) => (
            <option key={lang} value={lang}>
              {lang}
            </option>
          ))}
        </select>
        <select value={filters.status} onChange={(e) => setFilter("status", e.target.value)} style={{ maxWidth: 160 }}>
          <option value="">All statuses</option>
          {["COMPLETED", "FAILED", "pending"].map((item) => (
            <option key={item}>{item}</option>
          ))}
        </select>
        <button className="btn-secondary" type="button" onClick={reset}>
          Reset filters
        </button>
      </div>
    </div>
  );
}
