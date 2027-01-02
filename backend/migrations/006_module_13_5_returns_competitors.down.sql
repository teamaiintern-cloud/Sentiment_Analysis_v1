-- Rollback for 006_module_13_5_returns_competitors.sql

alter table if exists public.feedback_items drop constraint if exists feedback_items_competitor_name_chk;

alter table if exists public.feedback_product_links drop constraint if exists feedback_product_links_source_chk;
alter table if exists public.feedback_product_links
  add constraint feedback_product_links_source_chk
  check (match_source in ('explicit_input', 'csv_column', 'local_entity_ruler', 'llm_extracted', 'manual_override'));

drop table if exists public.qa_inspection_events cascade;
drop table if exists public.qa_inspections cascade;
drop table if exists public.product_return_items cascade;
drop table if exists public.product_returns cascade;
drop table if exists public.return_import_errors cascade;
drop table if exists public.competitor_products cascade;

alter table if exists public.competitor_datasets drop column if exists competitor_name;
alter table if exists public.competitor_datasets drop column if exists source_platform;
alter table if exists public.competitor_datasets drop column if exists channel;
alter table if exists public.competitor_datasets drop column if exists category_name;
alter table if exists public.competitor_datasets drop column if exists collected_at;
alter table if exists public.competitor_datasets drop column if exists review_date_start;
alter table if exists public.competitor_datasets drop column if exists review_date_end;
alter table if exists public.competitor_datasets drop column if exists record_count;
alter table if exists public.competitor_datasets drop column if exists import_status;
alter table if exists public.competitor_datasets drop column if exists source_metadata;
