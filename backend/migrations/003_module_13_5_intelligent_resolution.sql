-- =============================================================================
-- Module 13.5 Intelligent Resolution Architecture (Idempotent / Additive)
-- Three-Axis Record Model, Multi-Brand Aliases, Many-to-Many Product Links,
-- Aspect-Level Product Attribution, Order Cohorts, Return Dedup & QA Severity
-- =============================================================================

-- 1. Three-Axis Classification + Competitor Brand on feedback_items
alter table public.feedback_items add column if not exists offering_type text not null default 'general_brand';
alter table public.feedback_items add column if not exists record_type text not null default 'feedback';
alter table public.feedback_items add column if not exists competitor_name text;

alter table public.feedback_items drop constraint if exists feedback_items_offering_type_chk;
alter table public.feedback_items
  add constraint feedback_items_offering_type_chk
  check (offering_type in ('physical_product', 'service', 'mixed', 'general_brand'));

alter table public.feedback_items drop constraint if exists feedback_items_record_type_chk;
alter table public.feedback_items
  add constraint feedback_items_record_type_chk
  check (record_type in ('feedback', 'return'));

create index if not exists feedback_items_offering_type_idx
  on public.feedback_items (workspace_id, project_id, offering_type);
create index if not exists feedback_items_competitor_idx
  on public.feedback_items (workspace_id, project_id, dataset_type, competitor_name);

-- 2. Physical vs Service offering_type on product_categories
alter table public.product_categories add column if not exists offering_type text not null default 'physical_product';
alter table public.product_categories drop constraint if exists product_categories_offering_type_chk;
alter table public.product_categories
  add constraint product_categories_offering_type_chk
  check (offering_type in ('physical_product', 'service'));

-- 3. Multi-brand company_name + aliases JSONB on product_catalog_skus
alter table public.product_catalog_skus add column if not exists company_name text;
alter table public.product_catalog_skus add column if not exists aliases jsonb not null default '[]'::jsonb;

update public.product_catalog_skus
set company_name = brand
where company_name is null and brand is not null;

-- 4. Many-to-Many feedback_product_links (multi-product + unmapped mention resolution)
create table if not exists public.feedback_product_links (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  feedback_id uuid not null references public.feedback_items (id) on delete cascade,
  sku_id uuid references public.product_catalog_skus (id) on delete set null,
  raw_product_mention text,
  sku_code text,
  match_source text not null default 'explicit_input',
  confidence numeric(5,4) not null default 1.0,
  created_at timestamptz not null default now(),
  constraint feedback_product_links_source_chk
    check (match_source in ('explicit_input', 'csv_column', 'local_entity_ruler', 'llm_extracted', 'manual_override')),
  constraint feedback_product_links_conf_chk
    check (confidence >= 0 and confidence <= 1)
);

create unique index if not exists feedback_product_links_fb_sku_uidx
  on public.feedback_product_links (feedback_id, sku_id)
  where sku_id is not null;

create index if not exists feedback_product_links_tenant_fb_idx
  on public.feedback_product_links (workspace_id, project_id, feedback_id);
create index if not exists feedback_product_links_tenant_sku_idx
  on public.feedback_product_links (workspace_id, project_id, sku_id);

-- Backfill existing single-SKU feedback_items into feedback_product_links safely
insert into public.feedback_product_links (
  workspace_id, project_id, feedback_id, sku_id, sku_code, match_source, confidence
)
select
  fi.workspace_id,
  fi.project_id,
  fi.id,
  fi.catalog_sku_id,
  fi.product_sku,
  'explicit_input',
  1.0
from public.feedback_items fi
where fi.catalog_sku_id is not null
  and not exists (
    select 1 from public.feedback_product_links fpl
    where fpl.feedback_id = fi.id and fpl.sku_id = fi.catalog_sku_id
  );

-- 5. Product-Level Aspect Attribution on aspect_labels
alter table public.aspect_labels add column if not exists sku_id uuid references public.product_catalog_skus (id) on delete set null;
alter table public.aspect_labels add column if not exists product_ref text;

create index if not exists aspect_labels_sku_idx
  on public.aspect_labels (workspace_id, project_id, sku_id);

-- 6. Deterministic Product Order Cohorts table (aligned window denominators)
create table if not exists public.product_order_cohorts (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  sku_id uuid not null references public.product_catalog_skus (id) on delete cascade,
  cohort_start date not null,
  cohort_end date not null,
  channel text not null default 'all',
  eligible_orders integer not null check (eligible_orders >= 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint product_order_cohorts_uidx
    unique (workspace_id, project_id, sku_id, cohort_start, cohort_end, channel)
);

create index if not exists product_order_cohorts_tenant_sku_idx
  on public.product_order_cohorts (workspace_id, project_id, sku_id);

-- 7. Upgrade product_returns with defect_source, cohort_id & idempotent (order_id, catalog_sku_id) dedup
alter table public.product_returns add column if not exists defect_source text not null default 'explicit';
alter table public.product_returns add column if not exists cohort_id uuid references public.product_order_cohorts (id) on delete set null;

alter table public.product_returns drop constraint if exists product_returns_defect_source_chk;
alter table public.product_returns
  add constraint product_returns_defect_source_chk
  check (defect_source in ('explicit', 'inferred_nlp'));

create unique index if not exists product_returns_order_sku_uidx
  on public.product_returns (workspace_id, project_id, order_id, catalog_sku_id)
  where order_id is not null and catalog_sku_id is not null;

-- 8. Upgrade qa_tasks with severity, linked_return_ids, linked_feedback_ids, return_rate_pct, resolved_at
alter table public.qa_tasks add column if not exists severity text not null default 'medium';
alter table public.qa_tasks add column if not exists linked_return_ids jsonb not null default '[]'::jsonb;
alter table public.qa_tasks add column if not exists linked_feedback_ids jsonb not null default '[]'::jsonb;
alter table public.qa_tasks add column if not exists return_rate_pct numeric(6,2);
alter table public.qa_tasks add column if not exists resolved_at timestamptz;

alter table public.qa_tasks drop constraint if exists qa_tasks_severity_chk;
alter table public.qa_tasks
  add constraint qa_tasks_severity_chk
  check (severity in ('low', 'medium', 'high', 'critical'));

-- 9. Open Workspace RLS for new tables (zero RBAC restrictions)
do $$
declare
  t text;
begin
  foreach t in array array['feedback_product_links', 'product_order_cohorts']
  loop
    execute format('alter table public.%I enable row level security', t);
    execute format('drop policy if exists %I on public.%I', t || '_select', t);
    execute format('drop policy if exists %I on public.%I', t || '_insert', t);
    execute format('drop policy if exists %I on public.%I', t || '_update', t);
    execute format('drop policy if exists %I on public.%I', t || '_delete', t);
    execute format(
      'create policy %I on public.%I for select to authenticated using (module13_private.has_project_access(workspace_id, project_id))',
      t || '_select', t
    );
    execute format(
      'create policy %I on public.%I for insert to authenticated with check (module13_private.has_project_access(workspace_id, project_id))',
      t || '_insert', t
    );
    execute format(
      'create policy %I on public.%I for update to authenticated using (module13_private.has_project_access(workspace_id, project_id)) with check (module13_private.has_project_access(workspace_id, project_id))',
      t || '_update', t
    );
    execute format(
      'create policy %I on public.%I for delete to authenticated using (module13_private.has_project_access(workspace_id, project_id))',
      t || '_delete', t
    );
    execute format('grant select, insert, update, delete on table public.%I to authenticated, service_role', t);
  end loop;
end $$;
