-- Rollback for 004_drop_returns_qa.sql
-- Recreates the dropped Returns & QA tables. Existing return/QA rows are not restored.

create table if not exists public.eligible_order_cohorts (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null,
  project_id uuid not null,
  sku text,
  variant text,
  size text,
  cohort_label text,
  window_start timestamptz,
  window_end timestamptz,
  eligible_orders integer,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.product_order_cohorts (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null,
  project_id uuid not null,
  sku_id uuid not null,
  cohort_start date not null,
  cohort_end date not null,
  channel text not null default 'all',
  eligible_orders integer not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint product_order_cohorts_uidx unique (workspace_id, project_id, sku_id, cohort_start, cohort_end, channel)
);

create table if not exists public.qa_tasks (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null,
  project_id uuid not null,
  sku text not null,
  catalog_sku_id uuid,
  defect_code text,
  title text not null,
  description text,
  severity text not null default 'medium',
  status text not null default 'open',
  return_rate_pct numeric(6,2),
  evidence_feedback_ids uuid[] not null default '{}',
  evidence_quotes jsonb not null default '[]'::jsonb,
  linked_return_ids jsonb not null default '[]'::jsonb,
  linked_feedback_ids jsonb not null default '[]'::jsonb,
  created_by uuid,
  resolved_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.product_returns (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null,
  project_id uuid not null,
  catalog_sku_id uuid,
  sku text,
  variant text,
  size text,
  defect_code text,
  defect_source text not null default 'explicit',
  order_id text,
  returned_at timestamptz,
  eligible_cohort_id uuid references public.eligible_order_cohorts (id) on delete set null,
  cohort_id uuid references public.product_order_cohorts (id) on delete set null,
  qa_task_id uuid,
  dataset_type text not null default 'owned',
  feedback_id uuid,
  comment_redacted text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint product_returns_dataset_type_chk check (dataset_type = 'owned')
);
