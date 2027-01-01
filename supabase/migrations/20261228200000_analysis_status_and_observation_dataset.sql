-- Real 14.1/14.3 item statuses: pending, tagged, review, failed.
alter table public.feedback_items
  drop constraint if exists feedback_items_analysis_status_chk;

alter table public.feedback_items
  add constraint feedback_items_analysis_status_chk
  check (analysis_status in ('pending', 'queued', 'complete', 'skipped', 'tagged', 'review', 'failed'));

drop index if exists public.feedback_items_analysis_pending_idx;

create index if not exists feedback_items_analysis_pending_idx
  on public.feedback_items (workspace_id, project_id, analysis_status)
  where analysis_status in ('pending', 'queued', 'review', 'failed');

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

alter table public.signal_labels
  drop constraint if exists signal_labels_intent_chk;

alter table public.signal_labels
  add constraint signal_labels_intent_chk
  check (stated_intent in (
    'refund_request', 'bug_report', 'billing_issue', 'delivery_delay',
    'feature_request', 'praise', 'unknown', 'other'
  ));

alter table public.routing_rules
  drop constraint if exists routing_rules_intent_chk;

alter table public.routing_rules
  add constraint routing_rules_intent_chk
  check (intent in (
    'refund_request', 'bug_report', 'billing_issue', 'delivery_delay',
    'feature_request', 'praise', 'unknown', 'other'
  ));
