import { useState, type FormEvent } from "react";
import {
  BrandChip,
  CategoryChip,
  OfferingChip,
  SentimentChip,
  SkuChip,
  StatusChip,
  ThemeChip,
  TierChip,
  UnmappedChip,
} from "../../components/ui/Chips";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { api } from "../../lib/api/client";
import { useApi } from "../../lib/api/hooks";
import type {
  ProductCatalogSku,
  ProductCategory,
  RollupCategory,
  RollupSku,
  UnmappedMention,
} from "../../lib/api/types";
import { formatCount, formatDate, formatRate } from "../../lib/format";

export function ProductsPage() {
  const rollup = useApi<{
    by_offering_type?: Record<string, number>;
    categories: RollupCategory[];
    unmapped_mentions?: UnmappedMention[];
    unassigned_feedback_count: number;
    total_skus: number;
  }>("/v1/catalog/rollup?dataset_type=owned");
  const categories = useApi<{ categories: ProductCategory[] }>("/v1/catalog/categories");
  const skus = useApi<{ skus: ProductCatalogSku[] }>("/v1/catalog/skus");

  const [tab, setTab] = useState<"rollup" | "catalog">("rollup");
  const [expandedCat, setExpandedCat] = useState<string | null>(null);
  const [selectedSku, setSelectedSku] = useState<RollupSku | null>(null);

  // Create Category form
  const [catName, setCatName] = useState("");
  const [catOffering, setCatOffering] = useState<"physical_product" | "service">("physical_product");
  const [catDesc, setCatDesc] = useState("");

  // Upsert SKU form
  const [skuCode, setSkuCode] = useState("");
  const [skuName, setSkuName] = useState("");
  const [skuCatId, setSkuCatId] = useState("");
  const [skuBrand, setSkuBrand] = useState("");
  const [skuAliases, setSkuAliases] = useState("");
  const [skuVariant, setSkuVariant] = useState("");
  const [skuSize, setSkuSize] = useState("");

  // Inline quick-map state for unmapped mentions
  const [mappingLinkId, setMappingLinkId] = useState<string | null>(null);
  const [mapExistingSkuId, setMapExistingSkuId] = useState("");
  const [mapNewSku, setMapNewSku] = useState("");
  const [mapBrand, setMapBrand] = useState("");
  const [mapCatName, setMapCatName] = useState("");

  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");

  function reloadAll() {
    rollup.reload();
    categories.reload();
    skus.reload();
  }

  async function addCategory(event: FormEvent) {
    event.preventDefault();
    if (!catName.trim()) return;
    setError("");
    setMsg("");
    try {
      await api("/v1/catalog/categories", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: catName.trim(),
          offering_type: catOffering,
          description: catDesc.trim() || null,
        }),
      });
      setCatName("");
      setCatDesc("");
      setMsg("Category saved.");
      reloadAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function addSku(event: FormEvent) {
    event.preventDefault();
    if (!skuCode.trim()) return;
    setError("");
    setMsg("");
    try {
      await api("/v1/catalog/skus", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          sku: skuCode.trim(),
          product_name: skuName.trim() || null,
          category_id: skuCatId || null,
          brand: skuBrand.trim() || null,
          company_name: skuBrand.trim() || null,
          aliases: skuAliases
            .split(/[,;]+/)
            .map((a) => a.trim())
            .filter(Boolean),
          variant: skuVariant.trim() || null,
          size: skuSize.trim() || null,
        }),
      });
      setSkuCode("");
      setSkuName("");
      setSkuBrand("");
      setSkuAliases("");
      setSkuVariant("");
      setSkuSize("");
      setMsg("Product SKU saved and local catalog alias matcher refreshed.");
      reloadAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function reassignCategory(skuId: string, newCatId: string) {
    setError("");
    setMsg("");
    try {
      await api(`/v1/catalog/skus/${skuId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ category_id: newCatId }),
      });
      setMsg("SKU category updated — all linked feedback items now reflect the new category.");
      reloadAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function removeSku(skuId: string, code: string) {
    setError("");
    setMsg("");
    try {
      await api(`/v1/catalog/skus/${skuId}`, { method: "DELETE" });
      setMsg(`Deleted SKU ${code}.`);
      reloadAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function mapUnmapped(linkId: string) {
    if (!mapExistingSkuId && !mapNewSku.trim()) return;
    setError("");
    setMsg("");
    try {
      const body: Record<string, unknown> = { add_as_alias: true };
      if (mapExistingSkuId) {
        body.sku_id = mapExistingSkuId;
      } else {
        body.new_sku = mapNewSku.trim();
        if (mapBrand.trim()) body.brand = mapBrand.trim();
        if (mapCatName.trim()) body.category_name = mapCatName.trim();
      }
      await api(`/v1/catalog/links/${linkId}/map`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      setMappingLinkId(null);
      setMapExistingSkuId("");
      setMapNewSku("");
      setMapBrand("");
      setMapCatName("");
      setMsg("Unmapped mention mapped to SKU and saved as a catalog alias.");
      reloadAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  if (rollup.loading || categories.loading || skus.loading) {
    return <div className="page"><LoadingState /></div>;
  }
  if (rollup.error || categories.error || skus.error) {
    return <div className="page"><ErrorState message={rollup.error || categories.error || skus.error} /></div>;
  }

  const rollupCats = rollup.data?.categories || [];
  const catOptions = categories.data?.categories || [];
  const skuRows = skus.data?.skus || [];
  const unmapped = rollup.data?.unmapped_mentions || [];
  const offeringCounts = rollup.data?.by_offering_type || {};

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Multi-Brand Product Catalog &amp; Category Rollup (Module 13.5)</h1>
          <p className="muted">
            Organize owned feedback by Offering Type → Category → Brand / Company → SKU → Linked Feedbacks.
            Multi-product reviews attribute each aspect clause to its own SKU without cross-polluting sentiment.
          </p>
        </div>
      </div>

      <div className="grid cols-4">
        <div className="card">
          <div className="muted">Physical Product Reviews</div>
          <div className="metric">{formatCount(offeringCounts.physical_product ?? 0)}</div>
          <div className="small muted">Mixed (Product+Service): {offeringCounts.mixed ?? 0}</div>
        </div>
        <div className="card">
          <div className="muted">Pure Service Reviews</div>
          <div className="metric">{formatCount(offeringCounts.service ?? 0)}</div>
          <div className="small muted">General Brand: {offeringCounts.general_brand ?? 0}</div>
        </div>
        <div className="card">
          <div className="muted">Registered SKUs / Categories</div>
          <div className="metric">
            {formatCount(rollup.data?.total_skus ?? skuRows.length)} / {formatCount(catOptions.length)}
          </div>
        </div>
        <div className="card">
          <div className="muted">Unmapped Mentions</div>
          <div className="metric">{formatCount(unmapped.length)}</div>
          <div className="small muted">Unassigned feedbacks: {rollup.data?.unassigned_feedback_count ?? 0}</div>
        </div>
      </div>

      <div className="tabs">
        <button className={`tab ${tab === "rollup" ? "active" : ""}`} type="button" onClick={() => setTab("rollup")}>
          1. Category → Brand → SKU Rollup
        </button>
        <button className={`tab ${tab === "catalog" ? "active" : ""}`} type="button" onClick={() => setTab("catalog")}>
          2. Manage Categories, SKUs &amp; Aliases
        </button>
      </div>

      {error ? <ErrorState message={error} /> : null}
      {msg ? <p className="ok-text">{msg}</p> : null}

      {tab === "rollup" ? (
        <>
          {unmapped.length ? (
            <div className="card trace-box">
              <h2>Unmapped Product Mentions ({unmapped.length})</h2>
              <p className="small muted">
                These products were mentioned in customer text but did not match an existing catalog SKU. Map them in one click.
              </p>
              {unmapped.map((m) => (
                <div className="card" key={m.link_id} style={{ marginTop: 8 }}>
                  <div className="page-header" style={{ marginBottom: 4 }}>
                    <div className="pill-row">
                      <UnmappedChip mention={m.raw_product_mention} />
                      <SentimentChip value={m.overall_sentiment} />
                      <span className="small muted">via <code>{m.match_source}</code></span>
                    </div>
                    <button
                      className="btn-secondary"
                      type="button"
                      onClick={() => setMappingLinkId(mappingLinkId === m.link_id ? null : m.link_id)}
                    >
                      {mappingLinkId === m.link_id ? "Cancel" : "Map to SKU"}
                    </button>
                  </div>
                  <div className="quote">{m.redacted_original}</div>
                  {mappingLinkId === m.link_id ? (
                    <div style={{ marginTop: 8 }}>
                      <div className="grid cols-4">
                        <div className="field">
                          <label>Existing SKU</label>
                          <select
                            value={mapExistingSkuId}
                            onChange={(e) => {
                              setMapExistingSkuId(e.target.value);
                              if (e.target.value) setMapNewSku("");
                            }}
                          >
                            <option value="">— Create new SKU —</option>
                            {skuRows.map((s) => (
                              <option key={s.id} value={s.id}>
                                {s.sku} ({s.product_name || s.category_name})
                              </option>
                            ))}
                          </select>
                        </div>
                        {!mapExistingSkuId ? (
                          <>
                            <div className="field">
                              <label>New SKU Code</label>
                              <input value={mapNewSku} onChange={(e) => setMapNewSku(e.target.value)} placeholder="e.g. SKU-NP-BPK03" />
                            </div>
                            <div className="field">
                              <label>Brand / Company</label>
                              <input value={mapBrand} onChange={(e) => setMapBrand(e.target.value)} placeholder="e.g. NorthPeak Apparel" />
                            </div>
                            <div className="field">
                              <label>Category</label>
                              <select value={mapCatName} onChange={(e) => setMapCatName(e.target.value)}>
                                <option value="">Auto-infer</option>
                                {catOptions
                                  .filter((c) => c.offering_type !== "service")
                                  .map((c) => (
                                    <option key={c.id} value={c.name}>{c.name}</option>
                                  ))}
                              </select>
                            </div>
                          </>
                        ) : null}
                      </div>
                      <button
                        className="btn"
                        type="button"
                        disabled={!mapExistingSkuId && !mapNewSku.trim()}
                        onClick={() => mapUnmapped(m.link_id)}
                      >
                        Confirm SKU Mapping
                      </button>
                    </div>
                  ) : null}
                </div>
              ))}
            </div>
          ) : null}

          {rollupCats.filter((c) => c.sku_count > 0 || c.feedback_count > 0).length ? (
            rollupCats
              .filter((c) => c.sku_count > 0 || c.feedback_count > 0)
              .map((cat) => {
                const isOpen = expandedCat === null || expandedCat === cat.category_name;
                const brandGroups = cat.brands && cat.brands.length
                  ? cat.brands
                  : [{ brand: "All Brands", sku_count: cat.sku_count, feedback_count: cat.feedback_count, sentiment_split: cat.sentiment_split, skus: cat.skus }];
                return (
                  <div className="card" key={cat.category_name}>
                    <div className="page-header" style={{ marginBottom: 8 }}>
                      <div>
                        <div className="pill-row">
                          <h2 style={{ margin: 0 }}>{cat.category_name}</h2>
                          <OfferingChip value={cat.offering_type || "physical_product"} />
                          <span className="chip">{cat.sku_count} SKUs</span>
                          <span className="chip">{cat.feedback_count} feedbacks</span>
                          <span className="chip">
                            Return rate: {formatRate(cat.return_rate, cat.return_rate_status)}
                          </span>
                        </div>
                        <div className="pill-row" style={{ marginTop: 6 }}>
                          <SentimentChip value={`positive: ${cat.sentiment_split.positive}`} />
                          <SentimentChip value={`negative: ${cat.sentiment_split.negative}`} />
                          <SentimentChip value={`mixed: ${cat.sentiment_split.mixed}`} />
                          <SentimentChip value={`neutral: ${cat.sentiment_split.neutral}`} />
                          {cat.top_aspects.map((a) => (
                            <ThemeChip key={a.theme_id} value={`${a.theme_id} (${a.count})`} />
                          ))}
                        </div>
                      </div>
                      <button
                        className="btn-secondary"
                        type="button"
                        onClick={() => setExpandedCat(expandedCat === cat.category_name ? "" : cat.category_name)}
                      >
                        {isOpen ? "Collapse" : "Expand Brands & SKUs"}
                      </button>
                    </div>

                    {isOpen && brandGroups.length ? (
                      brandGroups.map((bg) => (
                        <div key={bg.brand} style={{ marginTop: 10 }}>
                          <div className="pill-row" style={{ marginBottom: 6 }}>
                            <BrandChip name={bg.brand} />
                            <span className="small muted">
                              {bg.sku_count} SKUs · {bg.feedback_count} feedback links · +{bg.sentiment_split.positive} / -{bg.sentiment_split.negative}
                            </span>
                          </div>
                          <div className="table-wrap">
                            <table>
                              <thead>
                                <tr>
                                  <th>SKU</th>
                                  <th>Product &amp; Aliases</th>
                                  <th>Feedbacks</th>
                                  <th>Per-SKU Sentiment</th>
                                  <th>Top Aspects / Defects</th>
                                  <th>Return Rate</th>
                                  <th></th>
                                </tr>
                              </thead>
                              <tbody>
                                {bg.skus.map((s) => (
                                  <tr key={s.sku}>
                                    <td><SkuChip sku={s.sku} /></td>
                                    <td>
                                      <div><strong>{s.product_name || "—"}</strong></div>
                                      {s.variant || s.size ? (
                                        <div className="small muted">{[s.variant, s.size].filter(Boolean).join(" / ")}</div>
                                      ) : null}
                                      {(s.aliases || []).length ? (
                                        <div className="small muted">aliases: {(s.aliases || []).join(", ")}</div>
                                      ) : null}
                                    </td>
                                    <td><strong>{s.feedback_count}</strong></td>
                                    <td className="small">
                                      +{s.sentiment_split.positive} / -{s.sentiment_split.negative} / ~{s.sentiment_split.mixed} / {s.sentiment_split.neutral}
                                    </td>
                                    <td>
                                      <div className="pill-row">
                                        {s.top_aspects.map((a) => (
                                          <ThemeChip key={a.theme_id} value={`${a.theme_id} (${a.count})`} />
                                        ))}
                                        {s.defect_tags.map((d) => (
                                          <span className="chip negative" key={d.defect_code}>
                                            defect: {d.defect_code} ({d.count})
                                          </span>
                                        ))}
                                      </div>
                                    </td>
                                    <td>
                                      {formatRate(s.return_rate, s.return_rate_status)}
                                      {s.eligible_orders != null ? (
                                        <div className="small muted">
                                          {s.returned_orders}/{s.eligible_orders}
                                        </div>
                                      ) : null}
                                    </td>
                                    <td>
                                      <button className="btn-secondary" type="button" onClick={() => setSelectedSku(s)}>
                                        View Feedbacks ({s.feedback_count})
                                      </button>
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      ))
                    ) : null}
                  </div>
                );
              })
          ) : (
            <EmptyState
              title="No SKU-linked feedback yet"
              next="Submit feedback on the Ingest page or register products with aliases in Manage Catalog."
            />
          )}

          {selectedSku ? (
            <div className="card trace-box">
              <div className="page-header">
                <div className="pill-row">
                  <h2 style={{ margin: 0 }}>Linked Feedbacks</h2>
                  <SkuChip sku={selectedSku.sku} />
                  {selectedSku.brand ? <BrandChip name={selectedSku.brand} /> : null}
                  {selectedSku.product_name ? <span className="chip prod-badge">{selectedSku.product_name}</span> : null}
                  <CategoryChip name={selectedSku.category_name} />
                </div>
                <button className="btn-secondary" type="button" onClick={() => setSelectedSku(null)}>
                  Close
                </button>
              </div>
              {selectedSku.feedbacks.length ? (
                selectedSku.feedbacks.map((fb) => (
                  <div className="card" key={fb.id} style={{ marginTop: 8 }}>
                    <div className="pill-row">
                      <StatusChip value={fb.analysis_status} />
                      <span className="small muted">SKU sentiment:</span>
                      <SentimentChip value={fb.sku_sentiment || fb.overall_sentiment} />
                      {fb.sku_sentiment && fb.sku_sentiment !== fb.overall_sentiment ? (
                        <span className="small muted">(review overall: {fb.overall_sentiment})</span>
                      ) : null}
                      {fb.match_source ? <span className="chip">via {fb.match_source}</span> : null}
                      <TierChip value={fb.analysis_tier} />
                      <span className="small muted">{formatDate(fb.created_at)}</span>
                    </div>
                    <div className="quote">{fb.redacted_original}</div>
                  </div>
                ))
              ) : (
                <p className="small muted">No feedbacks linked to {selectedSku.sku} yet.</p>
              )}
            </div>
          ) : null}
        </>
      ) : (
        <>
          <div className="grid cols-2">
            <form className="card" onSubmit={addCategory}>
              <h2>Create Category (Physical or Service)</h2>
              <div className="grid cols-2">
                <div className="field">
                  <label>Category Name</label>
                  <input value={catName} onChange={(e) => setCatName(e.target.value)} placeholder="e.g. Outerwear & Jackets" required />
                </div>
                <div className="field">
                  <label>Offering Type</label>
                  <select
                    value={catOffering}
                    onChange={(e) => setCatOffering(e.target.value as "physical_product" | "service")}
                  >
                    <option value="physical_product">Physical Product</option>
                    <option value="service">Service</option>
                  </select>
                </div>
              </div>
              <div className="field">
                <label>Description (optional)</label>
                <input value={catDesc} onChange={(e) => setCatDesc(e.target.value)} placeholder="Winter jackets, coats, parkas" />
              </div>
              <button className="btn" type="submit">Save Category</button>
            </form>

            <form className="card" onSubmit={addSku}>
              <h2>Register / Update Multi-Brand SKU</h2>
              <div className="grid cols-2">
                <div className="field">
                  <label>SKU Code</label>
                  <input value={skuCode} onChange={(e) => setSkuCode(e.target.value)} placeholder="e.g. SKU-NP-JKT01" required />
                </div>
                <div className="field">
                  <label>Product Name</label>
                  <input value={skuName} onChange={(e) => setSkuName(e.target.value)} placeholder="e.g. Aero Winter Jacket" />
                </div>
              </div>
              <div className="grid cols-2">
                <div className="field">
                  <label>Brand / Company</label>
                  <input value={skuBrand} onChange={(e) => setSkuBrand(e.target.value)} placeholder="e.g. NorthPeak Apparel" />
                </div>
                <div className="field">
                  <label>Category</label>
                  <select value={skuCatId} onChange={(e) => setSkuCatId(e.target.value)}>
                    <option value="">Auto-infer from name/SKU</option>
                    {catOptions.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name} ({c.offering_type === "service" ? "Service" : "Product"})
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="field">
                <label>Search Aliases (comma-separated — matched automatically in raw text)</label>
                <input
                  value={skuAliases}
                  onChange={(e) => setSkuAliases(e.target.value)}
                  placeholder="e.g. aero jacket, winter jacket, puffer"
                />
              </div>
              <div className="grid cols-2">
                <div className="field">
                  <label>Variant (optional)</label>
                  <input value={skuVariant} onChange={(e) => setSkuVariant(e.target.value)} placeholder="Navy / Pro" />
                </div>
                <div className="field">
                  <label>Size (optional)</label>
                  <input value={skuSize} onChange={(e) => setSkuSize(e.target.value)} placeholder="M / L / 42" />
                </div>
              </div>
              <button className="btn" type="submit">Save Product SKU</button>
            </form>
          </div>

          <div className="card table-wrap">
            <h2>Registered Product SKUs (Reassign Category Live)</h2>
            <table>
              <thead>
                <tr>
                  <th>SKU</th>
                  <th>Product Name</th>
                  <th>Brand / Company</th>
                  <th>Aliases</th>
                  <th>Variant / Size</th>
                  <th>Assigned Category</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {skuRows.map((row) => (
                  <tr key={row.id}>
                    <td><SkuChip sku={row.sku} /></td>
                    <td>{row.product_name || "—"}</td>
                    <td><BrandChip name={row.brand || row.company_name} /></td>
                    <td className="small muted">{(row.aliases || []).join(", ") || "—"}</td>
                    <td>{[row.variant, row.size].filter(Boolean).join(" / ") || "—"}</td>
                    <td>
                      <select
                        value={row.category_id || ""}
                        onChange={(e) => e.target.value && reassignCategory(row.id, e.target.value)}
                      >
                        {catOptions.map((c) => (
                          <option key={c.id} value={c.id}>{c.name}</option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <button className="btn-danger" type="button" onClick={() => removeSku(row.id, row.sku)}>
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!skuRows.length ? <EmptyState title="No SKUs registered yet" next="Add a SKU above or ingest feedback with a product_sku." /> : null}
          </div>
        </>
      )}
    </div>
  );
}
