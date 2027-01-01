import { useMemo, useState } from "react";
import { FeedbackDrawer } from "../../components/feedback/FeedbackDrawer";
import { FilterBar } from "../../components/filters/FilterBar";
import {
  BrandChip,
  CategoryChip,
  DatasetChip,
  LangChip,
  OfferingChip,
  ProductChip,
  SentimentChip,
  SkuChip,
  StatusChip,
  ThemeChip,
  TierChip,
  UnmappedChip,
} from "../../components/ui/Chips";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States";
import { useApi } from "../../lib/api/hooks";
import type { Completeness, FeedbackItem, SourceRow, ThemeMetric } from "../../lib/api/types";
import { itemSentiment, matchesItem, useFilters } from "../../lib/filters/FilterContext";
import { formatCount, formatDate } from "../../lib/format";

const PAGE_SIZE = 25;

export function FeedbackPage() {
  const { filters } = useFilters();
  const items = useApi<{ items: FeedbackItem[] }>("/v1/feedback/items");
  const completeness = useApi<Completeness>("/v1/sentiment/pipeline/completeness");
  const sources = useApi<{ sources: SourceRow[] }>("/v1/feedback/sources");
  const themes = useApi<{ themes: ThemeMetric[] }>("/v1/sentiment/themes");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [page, setPage] = useState(0);

  const allItems = items.data?.items || [];
  const filteredItems = useMemo(
    () => allItems.filter((item) => matchesItem(item, filters)),
    [allItems, filters],
  );
  const pageItems = filteredItems.slice(page * PAGE_SIZE, page * PAGE_SIZE + PAGE_SIZE);
  const selected = useMemo(
    () => (selectedId ? allItems.find((row) => row.id === selectedId) || null : null),
    [allItems, selectedId],
  );

  const categories = useMemo(() => {
    const vals = new Set<string>();
    for (const i of allItems) {
      if (i.category_name) vals.add(i.category_name);
      for (const l of i.product_links || []) {
        if (l.category_name) vals.add(l.category_name);
      }
    }
    return [...vals].sort();
  }, [allItems]);

  const skus = useMemo(() => {
    const vals = new Set<string>();
    for (const i of allItems) {
      if (i.product_sku) vals.add(i.product_sku);
      for (const l of i.product_links || []) {
        if (l.sku_code) vals.add(l.sku_code);
      }
    }
    return [...vals].sort();
  }, [allItems]);

  const brands = useMemo(() => {
    const vals = new Set<string>();
    for (const i of allItems) {
      if (i.brand) vals.add(i.brand);
      for (const l of i.product_links || []) {
        if (l.brand) vals.add(l.brand);
      }
    }
    return [...vals].sort();
  }, [allItems]);

  const loading = [items, completeness, sources, themes].some((row) => row.loading);
  const error = [items, completeness, sources, themes].find((row) => row.error)?.error;
  if (loading) return <div className="page"><LoadingState /></div>;
  if (error) return <div className="page"><ErrorState message={error} /></div>;

  const stats = completeness.data;

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Feedback &amp; Sentiment Analysis</h1>
          <p className="muted">
            Click any feedback item to inspect ABSA labels with per-product attribution, evidence quotes,
            multi-SKU &amp; brand resolution, unmapped product mentions, Local-vs-LLM Pipeline Trace, and human overrides.
          </p>
        </div>
      </div>

      <div className="grid cols-4">
        <div className="card">
          <div className="muted">Total / Completed</div>
          <div className="metric">
            {formatCount(stats?.completed_count)} / {formatCount(stats?.total_items)}
          </div>
          <div className="small muted">Failed: {stats?.failed_count ?? 0}</div>
        </div>
        <div className="card">
          <div className="muted">Analyzed Locally (spaCy + VADER)</div>
          <div className="metric">{formatCount(stats?.analyzed_locally_count)}</div>
          <div className="small muted">{stats?.local_percentage ?? 0}% of completed</div>
        </div>
        <div className="card">
          <div className="muted">Escalated to LLM API (Gemini)</div>
          <div className="metric">{formatCount(stats?.analyzed_by_llm_count)}</div>
          <div className="small muted">{stats?.llm_percentage ?? 0}% of completed</div>
        </div>
        <div className="card">
          <div className="muted">Confidence Gate (τ)</div>
          <div className="metric">{stats?.tau ?? 0.8}</div>
          <div className="small muted">Overrides: {stats?.human_overridden_count ?? 0}</div>
        </div>
      </div>

      <FilterBar
        sources={sources.data?.sources || []}
        themes={themes.data?.themes || []}
        langs={[...new Set(allItems.map((item) => item.lang).filter(Boolean))] as string[]}
        categories={categories}
        skus={skus}
        brands={brands}
      />

      <div className="card table-wrap">
        <table>
          <thead>
            <tr>
              <th>Feedback (Redacted / Translated &amp; Resolved Products)</th>
              <th>Lang</th>
              <th>Overall</th>
              <th>Aspects</th>
              <th>Tier</th>
              <th>Status</th>
              <th>Date</th>
            </tr>
          </thead>
          <tbody>
            {pageItems.map((item) => {
              const links = item.product_links || [];
              return (
                <tr key={item.id} onClick={() => setSelectedId(item.id)} style={{ cursor: "pointer" }}>
                  <td>
                    <div>{item.redacted_original}</div>
                    {item.was_translated && item.translated_text ? (
                      <div className="small muted" style={{ marginTop: 4 }}>
                        <strong>EN:</strong> {item.translated_text}
                      </div>
                    ) : null}
                    <div className="pill-row" style={{ marginTop: 6 }}>
                      {item.dataset_type === "competitor" ? (
                        <DatasetChip value={item.dataset_type} competitorName={item.competitor_name} />
                      ) : null}
                      {item.record_type === "return" ? <span className="chip review">Return</span> : null}
                      <OfferingChip value={item.offering_type} />
                      {links.length ? (
                        links.map((lnk) =>
                          lnk.sku_id ? (
                            <span className="pill-row" key={lnk.id}>
                              <SkuChip sku={lnk.sku_code} />
                              <BrandChip name={lnk.brand} />
                              <CategoryChip name={lnk.category_name} />
                            </span>
                          ) : (
                            <UnmappedChip key={lnk.id} mention={lnk.raw_product_mention} />
                          ),
                        )
                      ) : (item.product_sku || item.product_name || item.category_name) ? (
                        <>
                          <SkuChip sku={item.product_sku} />
                          <BrandChip name={item.brand} />
                          <ProductChip name={item.product_name} />
                          <CategoryChip name={item.category_name} />
                        </>
                      ) : null}
                    </div>
                  </td>
                  <td>
                    <LangChip lang={item.detected_language || item.lang} translated={item.was_translated} />
                  </td>
                  <td>
                    <SentimentChip value={itemSentiment(item)} />
                  </td>
                  <td>
                    <div className="pill-row">
                      {(item.labels || []).map((label) => (
                        <ThemeChip
                          key={label.id}
                          value={`${label.theme_id}: ${label.polarity}${label.product_ref ? ` [${label.product_ref}]` : ""}`}
                        />
                      ))}
                    </div>
                  </td>
                  <td>
                    <TierChip value={item.analysis_tier} />
                    {item.pipeline_trace?.llm_error ? (
                      <div style={{ marginTop: 4 }}>
                        <span className="chip warn-badge">Fallback</span>
                      </div>
                    ) : null}
                  </td>
                  <td>
                    <StatusChip value={item.analysis_status} />
                  </td>
                  <td>{formatDate(item.observed_at || item.created_at)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {!filteredItems.length ? (
          <EmptyState title="No feedback matches these filters" next="Ingest text, CSV, or JSON feedback to see sentiment analysis results." />
        ) : null}
        <div className="pager" style={{ marginTop: 10 }}>
          <button className="btn-secondary" type="button" disabled={page === 0} onClick={() => setPage(page - 1)}>
            Previous
          </button>
          <span>{filteredItems.length} items</span>
          <button
            className="btn-secondary"
            type="button"
            disabled={(page + 1) * PAGE_SIZE >= filteredItems.length}
            onClick={() => setPage(page + 1)}
          >
            Next
          </button>
        </div>
      </div>

      {selected ? (
        <FeedbackDrawer
          item={selected}
          onClose={() => setSelectedId(null)}
          onChanged={() => {
            items.reload();
            completeness.reload();
          }}
        />
      ) : null}
    </div>
  );
}
