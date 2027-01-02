-- Module 14.5: observation unique counts and atomic curation RPCs.
-- Idempotent. Does not drop observation tables or raw feedback.

alter table public.observations
  add column if not exists unique_count integer not null default 0;

update public.observations o
set unique_count = coalesce((
  select count(distinct m.feedback_id)
  from public.observation_members m
  where m.obs_id = o.obs_id
    and m.excluded = false
), 0);

create or replace function public.observation_unique_count(p_obs_id uuid)
returns integer
language sql
stable
as $$
  select coalesce(count(distinct feedback_id), 0)::integer
  from public.observation_members
  where obs_id = p_obs_id
    and excluded = false;
$$;

create or replace function public.observation_refresh_count(p_obs_id uuid)
returns integer
language plpgsql
as $$
declare
  v_count integer;
begin
  v_count := public.observation_unique_count(p_obs_id);
  update public.observations
  set unique_count = v_count,
      updated_at = now()
  where obs_id = p_obs_id;
  return v_count;
end;
$$;

create or replace function public.observation_snapshot(p_obs_id uuid)
returns jsonb
language sql
stable
as $$
  select jsonb_build_object(
    'observation', jsonb_build_object(
      'obs_id', o.obs_id,
      'theme_id', o.theme_id,
      'title', o.title,
      'status', o.status,
      'lookback_days', o.lookback_days,
      'tfidf_centroid', o.tfidf_centroid,
      'taxonomy_ver', o.taxonomy_ver,
      'dataset_type', o.dataset_type,
      'unique_count', o.unique_count
    ),
    'members', coalesce((
      select jsonb_agg(
        jsonb_build_object(
          'feedback_id', m.feedback_id,
          'quote_text', m.quote_text,
          'aspect_label_id', m.aspect_label_id,
          'excluded', m.excluded
        )
        order by m.created_at, m.feedback_id
      )
      from public.observation_members m
      where m.obs_id = o.obs_id
    ), '[]'::jsonb)
  )
  from public.observations o
  where o.obs_id = p_obs_id;
$$;

create or replace function public.observation_resolve_id(
  p_workspace_id uuid,
  p_project_id uuid,
  p_obs_id uuid
)
returns uuid
language plpgsql
stable
as $$
declare
  v_current uuid := p_obs_id;
  v_next uuid;
  v_seen uuid[] := array[]::uuid[];
begin
  while v_current is not null and not (v_current = any (v_seen)) loop
    v_seen := v_seen || v_current;
    select a.new_obs_id
      into v_next
    from public.observation_aliases a
    where a.old_obs_id = v_current
      and a.workspace_id = p_workspace_id
      and a.project_id = p_project_id;
    if v_next is null then
      exit;
    end if;
    v_current := v_next;
    v_next := null;
  end loop;

  if not exists (
    select 1
    from public.observations o
    where o.obs_id = v_current
      and o.workspace_id = p_workspace_id
      and o.project_id = p_project_id
  ) then
    raise exception 'Observation not found' using errcode = 'P0002';
  end if;
  return v_current;
end;
$$;

create or replace function public.observation_restore_snapshot(
  p_workspace_id uuid,
  p_project_id uuid,
  p_snapshot jsonb
)
returns uuid
language plpgsql
as $$
declare
  v_obs jsonb := p_snapshot -> 'observation';
  v_obs_id uuid;
  v_member jsonb;
  v_feedback_id uuid;
  v_wanted uuid[] := array[]::uuid[];
begin
  if v_obs is null or v_obs ->> 'obs_id' is null then
    raise exception 'Revision snapshot is missing observation data' using errcode = '22023';
  end if;
  v_obs_id := (v_obs ->> 'obs_id')::uuid;

  update public.observations
  set title = coalesce(v_obs ->> 'title', title),
      status = coalesce(v_obs ->> 'status', status),
      lookback_days = coalesce((v_obs ->> 'lookback_days')::integer, lookback_days),
      tfidf_centroid = case
        when v_obs ? 'tfidf_centroid' then v_obs -> 'tfidf_centroid'
        else tfidf_centroid
      end,
      updated_at = now()
  where obs_id = v_obs_id
    and workspace_id = p_workspace_id
    and project_id = p_project_id;

  if not found then
    raise exception 'Observation not found for rollback' using errcode = 'P0002';
  end if;

  for v_member in
    select value from jsonb_array_elements(coalesce(p_snapshot -> 'members', '[]'::jsonb))
  loop
    v_feedback_id := (v_member ->> 'feedback_id')::uuid;
    v_wanted := v_wanted || v_feedback_id;
    insert into public.observation_members (
      workspace_id, project_id, obs_id, feedback_id, quote_text, aspect_label_id, excluded
    ) values (
      p_workspace_id,
      p_project_id,
      v_obs_id,
      v_feedback_id,
      v_member ->> 'quote_text',
      nullif(v_member ->> 'aspect_label_id', '')::uuid,
      coalesce((v_member ->> 'excluded')::boolean, false)
    )
    on conflict (obs_id, feedback_id) do update
      set quote_text = excluded.quote_text,
          aspect_label_id = excluded.aspect_label_id,
          excluded = excluded.excluded,
          updated_at = now();
  end loop;

  delete from public.observation_members
  where obs_id = v_obs_id
    and workspace_id = p_workspace_id
    and project_id = p_project_id
    and not (feedback_id = any (v_wanted));

  perform public.observation_refresh_count(v_obs_id);
  return v_obs_id;
end;
$$;

create or replace function public.observation_merge(
  p_workspace_id uuid,
  p_project_id uuid,
  p_source_id uuid,
  p_target_id uuid,
  p_actor_id uuid,
  p_reason text
)
returns jsonb
language plpgsql
as $$
declare
  v_source_id uuid;
  v_target_id uuid;
  v_first uuid;
  v_second uuid;
  v_source public.observations%rowtype;
  v_target public.observations%rowtype;
  v_before jsonb;
  v_after jsonb;
  v_member public.observation_members%rowtype;
  v_count integer;
  v_rev_id uuid;
begin
  v_source_id := public.observation_resolve_id(p_workspace_id, p_project_id, p_source_id);
  v_target_id := public.observation_resolve_id(p_workspace_id, p_project_id, p_target_id);
  if v_source_id = v_target_id then
    raise exception 'Cannot merge an observation into itself' using errcode = '22023';
  end if;

  if v_source_id < v_target_id then
    v_first := v_source_id;
    v_second := v_target_id;
  else
    v_first := v_target_id;
    v_second := v_source_id;
  end if;

  perform 1 from public.observations where obs_id = v_first for update;
  perform 1 from public.observations where obs_id = v_second for update;

  select * into v_source from public.observations where obs_id = v_source_id;
  select * into v_target from public.observations where obs_id = v_target_id;
  if v_source.theme_id <> v_target.theme_id then
    raise exception 'Observations must share a theme' using errcode = '22023';
  end if;
  if coalesce(v_source.dataset_type, 'owned') <> coalesce(v_target.dataset_type, 'owned') then
    raise exception 'Owned and competitor observations cannot be merged' using errcode = '22023';
  end if;

  v_before := jsonb_build_object(
    'source', public.observation_snapshot(v_source_id),
    'target', public.observation_snapshot(v_target_id)
  );

  for v_member in
    select * from public.observation_members where obs_id = v_source_id
  loop
    insert into public.observation_members (
      workspace_id, project_id, obs_id, feedback_id, quote_text, aspect_label_id, excluded
    ) values (
      p_workspace_id, p_project_id, v_target_id, v_member.feedback_id,
      v_member.quote_text, v_member.aspect_label_id, v_member.excluded
    )
    on conflict (obs_id, feedback_id) do update
      set excluded = public.observation_members.excluded and excluded.excluded,
          quote_text = coalesce(public.observation_members.quote_text, excluded.quote_text),
          aspect_label_id = coalesce(public.observation_members.aspect_label_id, excluded.aspect_label_id),
          updated_at = now();
  end loop;

  update public.observations
  set status = 'merged',
      updated_at = now()
  where obs_id = v_source_id;

  insert into public.observation_aliases (workspace_id, project_id, old_obs_id, new_obs_id)
  values (p_workspace_id, p_project_id, v_source_id, v_target_id)
  on conflict (old_obs_id) do update
    set new_obs_id = excluded.new_obs_id,
        workspace_id = excluded.workspace_id,
        project_id = excluded.project_id,
        updated_at = now();

  v_count := public.observation_refresh_count(v_target_id);
  perform public.observation_refresh_count(v_source_id);

  v_after := jsonb_build_object(
    'source', public.observation_snapshot(v_source_id),
    'target', public.observation_snapshot(v_target_id)
  );

  insert into public.observation_revisions (
    workspace_id, project_id, obs_id, action, before_json, after_json, actor_id, reason
  ) values (
    p_workspace_id, p_project_id, v_target_id, 'merge', v_before, v_after, p_actor_id, coalesce(nullif(p_reason, ''), 'observation merge')
  )
  returning id into v_rev_id;

  return jsonb_build_object(
    'id', v_target_id,
    'merged_from', v_source_id,
    'unique_count', v_count,
    'revision_id', v_rev_id
  );
end;
$$;

create or replace function public.observation_exclude_snippet(
  p_workspace_id uuid,
  p_project_id uuid,
  p_obs_id uuid,
  p_feedback_id uuid,
  p_actor_id uuid,
  p_reason text,
  p_excluded boolean default true
)
returns jsonb
language plpgsql
as $$
declare
  v_obs_id uuid;
  v_before jsonb;
  v_after jsonb;
  v_count integer;
  v_rev_id uuid;
  v_action text;
begin
  v_obs_id := public.observation_resolve_id(p_workspace_id, p_project_id, p_obs_id);
  perform 1 from public.observations where obs_id = v_obs_id for update;

  if not exists (
    select 1
    from public.observation_members
    where obs_id = v_obs_id
      and feedback_id = p_feedback_id
      and workspace_id = p_workspace_id
      and project_id = p_project_id
  ) then
    raise exception 'Snippet membership not found' using errcode = 'P0002';
  end if;

  v_before := public.observation_snapshot(v_obs_id);
  update public.observation_members
  set excluded = p_excluded,
      updated_at = now()
  where obs_id = v_obs_id
    and feedback_id = p_feedback_id;

  v_count := public.observation_refresh_count(v_obs_id);
  v_after := public.observation_snapshot(v_obs_id);
  v_action := case when p_excluded then 'exclude' else 'restore' end;

  insert into public.observation_revisions (
    workspace_id, project_id, obs_id, action, before_json, after_json, actor_id, reason
  ) values (
    p_workspace_id, p_project_id, v_obs_id, v_action, v_before, v_after, p_actor_id,
    coalesce(nullif(p_reason, ''), case when p_excluded then 'snippet excluded' else 'snippet restored' end)
  )
  returning id into v_rev_id;

  return jsonb_build_object(
    'id', v_obs_id,
    'feedback_id', p_feedback_id,
    'excluded', p_excluded,
    'unique_count', v_count,
    'revision_id', v_rev_id,
    'raw_feedback_present', exists (select 1 from public.feedback_items where id = p_feedback_id)
  );
end;
$$;

create or replace function public.observation_patch(
  p_workspace_id uuid,
  p_project_id uuid,
  p_obs_id uuid,
  p_actor_id uuid,
  p_reason text,
  p_title text default null,
  p_lookback_days integer default null
)
returns jsonb
language plpgsql
as $$
declare
  v_obs_id uuid;
  v_before jsonb;
  v_after jsonb;
  v_action text;
  v_rev_id uuid;
  v_count integer;
begin
  v_obs_id := public.observation_resolve_id(p_workspace_id, p_project_id, p_obs_id);
  perform 1 from public.observations where obs_id = v_obs_id for update;

  if p_title is null and p_lookback_days is null then
    raise exception 'PATCH requires a title or lookback_days' using errcode = '22023';
  end if;
  if p_lookback_days is not null and (p_lookback_days < 1 or p_lookback_days > 365) then
    raise exception 'lookback_days must be between 1 and 365' using errcode = '22023';
  end if;

  v_before := public.observation_snapshot(v_obs_id);
  update public.observations
  set title = coalesce(nullif(p_title, ''), title),
      lookback_days = coalesce(p_lookback_days, lookback_days),
      updated_at = now()
  where obs_id = v_obs_id;

  v_count := public.observation_refresh_count(v_obs_id);
  v_after := public.observation_snapshot(v_obs_id);
  if p_title is not null and p_lookback_days is not null then
    v_action := 'update';
  elsif p_lookback_days is not null then
    v_action := 'lookback';
  else
    v_action := 'rename';
  end if;

  insert into public.observation_revisions (
    workspace_id, project_id, obs_id, action, before_json, after_json, actor_id, reason
  ) values (
    p_workspace_id, p_project_id, v_obs_id, v_action, v_before, v_after, p_actor_id,
    coalesce(nullif(p_reason, ''), 'observation update')
  )
  returning id into v_rev_id;

  return jsonb_build_object(
    'id', v_obs_id,
    'unique_count', v_count,
    'revision_id', v_rev_id,
    'action', v_action
  );
end;
$$;

create or replace function public.observation_rollback(
  p_workspace_id uuid,
  p_project_id uuid,
  p_obs_id uuid,
  p_rev_id uuid,
  p_actor_id uuid,
  p_reason text
)
returns jsonb
language plpgsql
as $$
declare
  v_obs_id uuid;
  v_revision public.observation_revisions%rowtype;
  v_before_now jsonb;
  v_after jsonb;
  v_source_id uuid;
  v_target_id uuid;
  v_rev_id uuid;
  v_count integer;
begin
  v_obs_id := public.observation_resolve_id(p_workspace_id, p_project_id, p_obs_id);
  perform 1 from public.observations where obs_id = v_obs_id for update;

  select * into v_revision
  from public.observation_revisions
  where id = p_rev_id
    and workspace_id = p_workspace_id
    and project_id = p_project_id;
  if not found then
    raise exception 'Revision not found' using errcode = 'P0002';
  end if;

  v_before_now := public.observation_snapshot(v_obs_id);

  if v_revision.action = 'merge' and (v_revision.before_json ? 'target') then
    v_target_id := public.observation_restore_snapshot(p_workspace_id, p_project_id, v_revision.before_json -> 'target');
    v_source_id := public.observation_restore_snapshot(p_workspace_id, p_project_id, v_revision.before_json -> 'source');
    delete from public.observation_aliases
    where old_obs_id = v_source_id
      and workspace_id = p_workspace_id
      and project_id = p_project_id;
    perform 1 from public.observations where obs_id = v_source_id for update;
    v_obs_id := v_target_id;
  else
    perform public.observation_restore_snapshot(
      p_workspace_id,
      p_project_id,
      case
        when v_revision.before_json ? 'observation' then v_revision.before_json
        else v_before_now
      end
    );
  end if;

  v_count := public.observation_refresh_count(v_obs_id);
  v_after := public.observation_snapshot(v_obs_id);

  insert into public.observation_revisions (
    workspace_id, project_id, obs_id, action, before_json, after_json, actor_id, reason
  ) values (
    p_workspace_id, p_project_id, v_obs_id, 'rollback', v_before_now, v_after, p_actor_id,
    coalesce(nullif(p_reason, ''), 'rollback')
  )
  returning id into v_rev_id;

  return jsonb_build_object(
    'id', v_obs_id,
    'unique_count', v_count,
    'revision_id', v_rev_id,
    'rolled_back_revision_id', p_rev_id
  );
end;
$$;

grant execute on function public.observation_unique_count(uuid) to authenticated, service_role;
grant execute on function public.observation_refresh_count(uuid) to authenticated, service_role;
grant execute on function public.observation_snapshot(uuid) to authenticated, service_role;
grant execute on function public.observation_resolve_id(uuid, uuid, uuid) to authenticated, service_role;
grant execute on function public.observation_restore_snapshot(uuid, uuid, jsonb) to authenticated, service_role;
grant execute on function public.observation_merge(uuid, uuid, uuid, uuid, uuid, text) to authenticated, service_role;
grant execute on function public.observation_exclude_snippet(uuid, uuid, uuid, uuid, uuid, text, boolean) to authenticated, service_role;
grant execute on function public.observation_patch(uuid, uuid, uuid, uuid, text, text, integer) to authenticated, service_role;
grant execute on function public.observation_rollback(uuid, uuid, uuid, uuid, uuid, text) to authenticated, service_role;
