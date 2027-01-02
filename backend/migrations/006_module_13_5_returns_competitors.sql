-- Module 13.5: normalized returns, QA inspections, and competitor provenance.
-- Idempotent. Does not drop catalog, feedback, or competitor_datasets.

create table if not exists public.product_returns (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  external_return_id text not null,
  order_id text,
  return_date timestamptz,
  return_status text not null default 'received',
  source text not null default 'csv',
  source_metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint product_returns_status_chk check (return_status in ('received', 'inspecting', 'closed', 'cancelled')),
  constraint product_returns_idempotent_uidx unique (workspace_id, project_id, source, external_return_id)
);

create table if not exists public.product_return_items (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  return_id uuid not null references public.product_returns (id) on delete cascade,
  sku_id uuid references public.product_catalog_skus (id) on delete set null,
  sku_code text,
  external_item_id text,
  quantity integer not null default 1,
  variant text,
  size text,
  customer_reason text,
  return_reason_code text,
  reason_category text,
  defect_code text,
  qa_confirmed_defect_code text,
  item_status text not null default 'received',
  feedback_id uuid references public.feedback_items (id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint product_return_items_qty_chk check (quantity > 0),
  constraint product_return_items_status_chk check (item_status in ('received', 'unmapped', 'inspecting', 'closed'))
);

create unique index if not exists product_return_items_ext_uidx
  on public.product_return_items (workspace_id, project_id, return_id, external_item_id)
  where external_item_id is not null;

create table if not exists public.qa_inspections (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  return_item_id uuid not null references public.product_return_items (id) on delete cascade,
  inspection_status text not null default 'pending',
  inspected_at timestamptz,
  qa_result text,
  confirmed_defect_code text,
  qa_notes text,
  disposition text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint qa_inspections_status_chk check (inspection_status in ('pending', 'in_progress', 'completed')),
  constraint qa_inspections_result_chk check (
    qa_result is null or qa_result in ('defect_confirmed', 'no_defect_found', 'unable_to_verify', 'needs_further_inspection')
  ),
  constraint qa_inspections_disposition_chk check (
    disposition is null or disposition in ('repair', 'replacement', 'refund', 'restock', 'scrap', 'return_to_customer', 'other')
  )
);

create unique index if not exists qa_inspections_open_uidx
  on public.qa_inspections (return_item_id)
  where inspection_status in ('pending', 'in_progress');

create table if not exists public.qa_inspection_events (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  inspection_id uuid not null references public.qa_inspections (id) on delete cascade,
  actor_id uuid,
  action text not null,
  before_json jsonb not null default '{}'::jsonb,
  after_json jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create table if not exists public.return_import_errors (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  import_batch_id uuid not null,
  row_number integer,
  external_return_id text,
  error_code text not null,
  error_reason text not null,
  created_at timestamptz not null default now()
);

alter table public.competitor_datasets add column if not exists competitor_name text;
alter table public.competitor_datasets add column if not exists source_platform text;
alter table public.competitor_datasets add column if not exists channel text;
alter table public.competitor_datasets add column if not exists category_name text;
alter table public.competitor_datasets add column if not exists collected_at timestamptz;
alter table public.competitor_datasets add column if not exists review_date_start timestamptz;
alter table public.competitor_datasets add column if not exists review_date_end timestamptz;
alter table public.competitor_datasets add column if not exists record_count integer not null default 0;
alter table public.competitor_datasets add column if not exists import_status text not null default 'imported';
alter table public.competitor_datasets add column if not exists source_metadata jsonb not null default '{}'::jsonb;

create table if not exists public.competitor_products (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  competitor_name text not null,
  product_name text not null,
  category_name text,
  source_product_id text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint competitor_products_uidx unique (workspace_id, project_id, competitor_name, product_name)
);

create index if not exists product_returns_tenant_idx on public.product_returns (workspace_id, project_id, return_date);
create index if not exists product_return_items_return_idx on public.product_return_items (return_id);
create index if not exists product_return_items_sku_idx on public.product_return_items (sku_id);
create index if not exists qa_inspections_item_idx on public.qa_inspections (return_item_id);
create index if not exists competitor_products_tenant_idx on public.competitor_products (workspace_id, project_id, competitor_name);

update public.feedback_items
set competitor_name = null
where dataset_type = 'owned' and competitor_name is not null;

update public.feedback_items
set competitor_name = coalesce(nullif(btrim(competitor_name), ''), nullif(btrim(metadata_json->>'competitor_name'), ''), 'unknown-competitor')
where dataset_type = 'competitor'
  and (competitor_name is null or length(btrim(competitor_name)) = 0);

alter table public.feedback_product_links drop constraint if exists feedback_product_links_source_chk;
alter table public.feedback_product_links
  add constraint feedback_product_links_source_chk
  check (match_source in ('explicit_input', 'csv_column', 'local_entity_ruler', 'llm_extracted', 'manual_override', 'competitor_product'));

alter table public.feedback_items drop constraint if exists feedback_items_competitor_name_chk;
alter table public.feedback_items
  add constraint feedback_items_competitor_name_chk
  check (
    (dataset_type = 'owned' and competitor_name is null)
    or (dataset_type = 'competitor' and competitor_name is not null and length(btrim(competitor_name)) > 0)
    or dataset_type not in ('owned', 'competitor')
  );

alter table public.product_returns enable row level security;
alter table public.product_return_items enable row level security;
alter table public.qa_inspections enable row level security;
alter table public.qa_inspection_events enable row level security;
alter table public.return_import_errors enable row level security;
alter table public.competitor_products enable row level security;

drop policy if exists product_returns_select on public.product_returns;
drop policy if exists product_returns_insert on public.product_returns;
drop policy if exists product_returns_update on public.product_returns;
drop policy if exists product_returns_delete on public.product_returns;
create policy product_returns_select on public.product_returns for select to authenticated using (module13_private.has_project_access(workspace_id, project_id));
create policy product_returns_insert on public.product_returns for insert to authenticated with check (module13_private.has_project_access(workspace_id, project_id));
create policy product_returns_update on public.product_returns for update to authenticated using (module13_private.has_project_access(workspace_id, project_id)) with check (module13_private.has_project_access(workspace_id, project_id));
create policy product_returns_delete on public.product_returns for delete to authenticated using (module13_private.has_project_access(workspace_id, project_id));

drop policy if exists product_return_items_select on public.product_return_items;
drop policy if exists product_return_items_insert on public.product_return_items;
drop policy if exists product_return_items_update on public.product_return_items;
drop policy if exists product_return_items_delete on public.product_return_items;
create policy product_return_items_select on public.product_return_items for select to authenticated using (module13_private.has_project_access(workspace_id, project_id));
create policy product_return_items_insert on public.product_return_items for insert to authenticated with check (module13_private.has_project_access(workspace_id, project_id));
create policy product_return_items_update on public.product_return_items for update to authenticated using (module13_private.has_project_access(workspace_id, project_id)) with check (module13_private.has_project_access(workspace_id, project_id));
create policy product_return_items_delete on public.product_return_items for delete to authenticated using (module13_private.has_project_access(workspace_id, project_id));

drop policy if exists qa_inspections_select on public.qa_inspections;
drop policy if exists qa_inspections_insert on public.qa_inspections;
drop policy if exists qa_inspections_update on public.qa_inspections;
drop policy if exists qa_inspections_delete on public.qa_inspections;
create policy qa_inspections_select on public.qa_inspections for select to authenticated using (module13_private.has_project_access(workspace_id, project_id));
create policy qa_inspections_insert on public.qa_inspections for insert to authenticated with check (module13_private.has_project_access(workspace_id, project_id));
create policy qa_inspections_update on public.qa_inspections for update to authenticated using (module13_private.has_project_access(workspace_id, project_id)) with check (module13_private.has_project_access(workspace_id, project_id));
create policy qa_inspections_delete on public.qa_inspections for delete to authenticated using (module13_private.has_project_access(workspace_id, project_id));

drop policy if exists qa_inspection_events_select on public.qa_inspection_events;
drop policy if exists qa_inspection_events_insert on public.qa_inspection_events;
drop policy if exists qa_inspection_events_update on public.qa_inspection_events;
drop policy if exists qa_inspection_events_delete on public.qa_inspection_events;
create policy qa_inspection_events_select on public.qa_inspection_events for select to authenticated using (module13_private.has_project_access(workspace_id, project_id));
create policy qa_inspection_events_insert on public.qa_inspection_events for insert to authenticated with check (module13_private.has_project_access(workspace_id, project_id));
create policy qa_inspection_events_update on public.qa_inspection_events for update to authenticated using (module13_private.has_project_access(workspace_id, project_id)) with check (module13_private.has_project_access(workspace_id, project_id));
create policy qa_inspection_events_delete on public.qa_inspection_events for delete to authenticated using (module13_private.has_project_access(workspace_id, project_id));

drop policy if exists return_import_errors_select on public.return_import_errors;
drop policy if exists return_import_errors_insert on public.return_import_errors;
drop policy if exists return_import_errors_update on public.return_import_errors;
drop policy if exists return_import_errors_delete on public.return_import_errors;
create policy return_import_errors_select on public.return_import_errors for select to authenticated using (module13_private.has_project_access(workspace_id, project_id));
create policy return_import_errors_insert on public.return_import_errors for insert to authenticated with check (module13_private.has_project_access(workspace_id, project_id));
create policy return_import_errors_update on public.return_import_errors for update to authenticated using (module13_private.has_project_access(workspace_id, project_id)) with check (module13_private.has_project_access(workspace_id, project_id));
create policy return_import_errors_delete on public.return_import_errors for delete to authenticated using (module13_private.has_project_access(workspace_id, project_id));

drop policy if exists competitor_products_select on public.competitor_products;
drop policy if exists competitor_products_insert on public.competitor_products;
drop policy if exists competitor_products_update on public.competitor_products;
drop policy if exists competitor_products_delete on public.competitor_products;
create policy competitor_products_select on public.competitor_products for select to authenticated using (module13_private.has_project_access(workspace_id, project_id));
create policy competitor_products_insert on public.competitor_products for insert to authenticated with check (module13_private.has_project_access(workspace_id, project_id));
create policy competitor_products_update on public.competitor_products for update to authenticated using (module13_private.has_project_access(workspace_id, project_id)) with check (module13_private.has_project_access(workspace_id, project_id));
create policy competitor_products_delete on public.competitor_products for delete to authenticated using (module13_private.has_project_access(workspace_id, project_id));

grant select, insert, update, delete on table public.product_returns to authenticated, service_role;
grant select, insert, update, delete on table public.product_return_items to authenticated, service_role;
grant select, insert, update, delete on table public.qa_inspections to authenticated, service_role;
grant select, insert, update, delete on table public.qa_inspection_events to authenticated, service_role;
grant select, insert, update, delete on table public.return_import_errors to authenticated, service_role;
grant select, insert, update, delete on table public.competitor_products to authenticated, service_role;
