-- =============================================================================
-- Module 13.5 Upgrade: Product Categories, Product Catalog SKUs,
-- Direct Feedback SKU Linkage, and QA Follow-Up Tasks (Idempotent / Additive)
-- =============================================================================

-- 1. Product Categories hierarchy
create table if not exists public.product_categories (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  name text not null,
  slug text not null,
  description text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint product_categories_tenant_slug_uidx unique (workspace_id, project_id, slug)
);

create index if not exists product_categories_tenant_idx
  on public.product_categories (workspace_id, project_id);

-- 2. Upgrade product_catalog_skus with product_name, category_id, category_name, brand
alter table public.product_catalog_skus add column if not exists product_name text;
alter table public.product_catalog_skus add column if not exists category_id uuid references public.product_categories (id) on delete set null;
alter table public.product_catalog_skus add column if not exists category_name text;
alter table public.product_catalog_skus add column if not exists brand text;

create index if not exists product_catalog_skus_tenant_sku_idx
  on public.product_catalog_skus (workspace_id, project_id, sku);
create index if not exists product_catalog_skus_category_idx
  on public.product_catalog_skus (category_id);

-- 3. Persist normalized product_sku and catalog_sku_id directly on feedback_items
alter table public.feedback_items add column if not exists product_sku text;
alter table public.feedback_items add column if not exists catalog_sku_id uuid references public.product_catalog_skus (id) on delete set null;

create index if not exists feedback_items_product_sku_idx
  on public.feedback_items (workspace_id, project_id, product_sku);
create index if not exists feedback_items_catalog_sku_idx
  on public.feedback_items (catalog_sku_id);

-- Backfill existing feedback_items.product_sku from metadata_json where present
update public.feedback_items
set product_sku = upper(btrim(metadata_json->>'product_sku'))
where product_sku is null
  and metadata_json ? 'product_sku'
  and length(btrim(coalesce(metadata_json->>'product_sku', ''))) > 0;

-- 4. QA Follow-Up Tasks linked to SKU, defect_code, and redacted evidence quotes
create table if not exists public.qa_tasks (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  sku text not null,
  catalog_sku_id uuid references public.product_catalog_skus (id) on delete set null,
  defect_code text,
  title text not null,
  description text,
  status text not null default 'open',
  evidence_feedback_ids uuid[] not null default '{}'::uuid[],
  evidence_quotes jsonb not null default '[]'::jsonb,
  created_by uuid references public.users (id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint qa_tasks_status_chk check (status in ('open', 'in_progress', 'resolved'))
);

create index if not exists qa_tasks_tenant_sku_idx
  on public.qa_tasks (workspace_id, project_id, sku);

-- 5. RLS (tenant project membership only, zero RBAC restrictions)
do $$
declare
  t text;
begin
  foreach t in array array['product_categories', 'qa_tasks']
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
