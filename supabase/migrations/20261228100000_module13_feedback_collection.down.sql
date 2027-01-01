-- Reverse Module 13 objects. Does not drop reused public.projects or public.users.
-- Does not drop production crawler data.

begin;

drop policy if exists voice_recordings_storage_select on storage.objects;
drop policy if exists voice_recordings_storage_insert on storage.objects;
drop policy if exists voice_recordings_storage_update on storage.objects;
drop policy if exists voice_recordings_storage_delete on storage.objects;

delete from storage.objects where bucket_id = 'voice-recordings';
delete from storage.buckets where id = 'voice-recordings';

drop table if exists public.feedback_fts_documents cascade;
drop table if exists public.competitor_datasets cascade;
drop table if exists public.product_returns cascade;
drop table if exists public.eligible_order_cohorts cascade;
drop table if exists public.product_catalog_skus cascade;
drop table if exists public.pii_vault_encrypted cascade;
drop table if exists public.redaction_audit cascade;
drop table if exists public.pii_rules cascade;
drop table if exists public.voice_transcripts cascade;
drop table if exists public.voice_recordings cascade;
drop table if exists public.translation_glossary_terms cascade;
drop table if exists public.feedback_translation_cache cascade;
drop table if exists public.feedback_translations cascade;
drop table if exists public.import_errors cascade;
drop table if exists public.feedback_items cascade;
drop table if exists public.feedback_sources cascade;

drop function if exists module13_private.purge_expired_vault_rows();
drop function if exists module13_private.handle_source_revoke_or_delete();
drop function if exists module13_private.sync_transcript_fts();
drop function if exists module13_private.sync_translation_fts();
drop function if exists module13_private.sync_feedback_item_fts();
drop function if exists module13_private.source_is_searchable(uuid);
drop function if exists module13_private.has_project_access(uuid, uuid);
drop function if exists module13_private.has_workspace_access(uuid);
drop function if exists module13_private.has_competitor_access();
drop function if exists module13_private.is_privileged_compliance();
drop function if exists module13_private.jwt_roles();
drop function if exists module13_private.jwt_project_id();
drop function if exists module13_private.jwt_workspace_id();
drop function if exists module13_private.jwt_app_metadata();
drop function if exists module13_private.set_updated_at();

drop schema if exists module13_private;

alter table public.projects drop column if exists workspace_id;
drop table if exists public.workspaces cascade;

commit;
