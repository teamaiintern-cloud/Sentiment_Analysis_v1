-- Idempotent Module 13.3 voice tables for Whisper transcription.
-- Safe to run on databases that already have these tables from earlier schema work.

create table if not exists public.voice_recordings (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  source_id uuid references public.feedback_sources (id) on delete set null,
  consent_granted boolean not null,
  permission_granted boolean not null,
  consent_evidence_ref text,
  object_key text,
  mime_type text,
  byte_size integer,
  duration_ms integer,
  ingestion_mode text not null,
  status text not null default 'pending',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.voice_transcripts (
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  recording_id uuid not null references public.voice_recordings (id) on delete cascade,
  seg_idx integer not null,
  project_id uuid not null references public.projects (id) on delete cascade,
  spaces_key text,
  engine text not null,
  start_ms integer,
  end_ms integer,
  redacted_text text,
  quality numeric(5,4),
  confidence numeric(5,4),
  status text not null default 'pending',
  english_text text,
  provider text,
  model text,
  source_lang text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (workspace_id, recording_id, seg_idx)
);

alter table public.voice_transcripts add column if not exists english_text text;
alter table public.voice_transcripts add column if not exists provider text;
alter table public.voice_transcripts add column if not exists model text;
alter table public.voice_transcripts add column if not exists source_lang text;

create index if not exists voice_recordings_tenant_idx
  on public.voice_recordings (workspace_id, project_id);
create index if not exists voice_transcripts_recording_idx
  on public.voice_transcripts (recording_id, seg_idx);

do $$
declare
  t text;
begin
  foreach t in array array['voice_recordings', 'voice_transcripts']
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
