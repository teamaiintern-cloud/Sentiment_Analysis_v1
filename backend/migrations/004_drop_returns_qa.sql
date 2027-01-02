-- Drop Returns & QA tables after the feature was removed.
-- Products, feedback, and competitor isolation tables are left unchanged.

alter table if exists public.product_returns drop constraint if exists product_returns_eligible_cohort_id_fkey;
alter table if exists public.product_returns drop constraint if exists product_returns_cohort_id_fkey;

drop table if exists public.product_returns cascade;
drop table if exists public.qa_tasks cascade;
drop table if exists public.product_order_cohorts cascade;
drop table if exists public.eligible_order_cohorts cascade;
