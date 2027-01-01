-- Keep competitor observations isolated from owned 14.4 clusters.
alter table public.observations
  add column if not exists dataset_type text not null default 'owned';

alter table public.observations
  drop constraint if exists observations_dataset_type_chk;

alter table public.observations
  add constraint observations_dataset_type_chk
  check (dataset_type in ('owned', 'competitor'));

create index if not exists observations_project_dataset_idx
  on public.observations (project_id, dataset_type, status);
