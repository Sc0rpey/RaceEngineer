-- Race Engineer online leaderboard - run this ONCE in Supabase:
-- Supabase dashboard > SQL Editor > New query > paste everything > Run.
--
-- What it does:
--  * best_laps: everyone's best lap per track + layout + car (incl. the telemetry trace)
--  * drivers:   which RaceRoom name belongs to which app install (first come, first served,
--               so nobody can post laps under your name)
--  * Anyone with the app can READ the leaderboard. Nobody can write to the tables directly;
--    laps only come in through submit_best_lap(), which checks the app's private secret.

create extension if not exists pgcrypto with schema extensions;

create table if not exists public.drivers (
  name        text primary key,
  owner_hash  text not null,
  created_at  timestamptz not null default now()
);

create table if not exists public.best_laps (
  id           bigint generated always as identity primary key,
  owner_hash   text not null,
  driver       text not null,
  track        text not null,
  layout       text not null,
  car_id       integer not null,
  car          text,
  lap_time     double precision not null,
  trace        jsonb not null,
  app_version  text,
  updated_at   timestamptz not null default now(),
  unique (owner_hash, track, layout, car_id)
);
create index if not exists best_laps_track_idx on public.best_laps (track, layout, lap_time);

alter table public.drivers   enable row level security;
alter table public.best_laps enable row level security;

-- read-only for the app, and the secret hashes are never readable
revoke all on public.drivers   from anon, authenticated;
revoke all on public.best_laps from anon, authenticated;
grant select (name, created_at) on public.drivers to anon, authenticated;
grant select (id, driver, track, layout, car_id, car, lap_time, trace, app_version, updated_at)
  on public.best_laps to anon, authenticated;

drop policy if exists "read drivers" on public.drivers;
drop policy if exists "read laps" on public.best_laps;
create policy "read drivers" on public.drivers   for select using (true);
create policy "read laps"    on public.best_laps for select using (true);

-- submit (or improve) your best lap
create or replace function public.submit_best_lap(
  p_secret text, p_driver text, p_track text, p_layout text, p_car_id integer, p_car text,
  p_lap_time double precision, p_trace jsonb, p_app_version text default null)
returns text
language plpgsql security definer
set search_path = public, extensions
as $$
declare
  h text;
  owner text;
  nm text := trim(coalesce(p_driver, ''));
begin
  if length(coalesce(p_secret, '')) < 32 then raise exception 'bad secret'; end if;
  if length(nm) < 2 or length(nm) > 40 then raise exception 'bad driver name'; end if;
  if p_lap_time is null or p_lap_time < 20 or p_lap_time > 1800 then raise exception 'bad lap time'; end if;
  if length(coalesce(p_track, '')) not between 1 and 80 or length(coalesce(p_layout, '')) not between 1 and 80
     or length(coalesce(p_car, '')) > 80 then raise exception 'bad track/car'; end if;
  if pg_column_size(p_trace) > 400000 then raise exception 'trace too big'; end if;

  h := encode(extensions.digest(p_secret, 'sha256'), 'hex');
  insert into drivers (name, owner_hash) values (nm, h) on conflict (name) do nothing;
  select d.owner_hash into owner from drivers d where d.name = nm;
  if owner is distinct from h then return 'name_taken'; end if;

  insert into best_laps (owner_hash, driver, track, layout, car_id, car, lap_time, trace, app_version)
  values (h, nm, p_track, p_layout, p_car_id, p_car, p_lap_time, p_trace, p_app_version)
  on conflict (owner_hash, track, layout, car_id) do update
    set lap_time = excluded.lap_time, trace = excluded.trace, driver = excluded.driver,
        car = excluded.car, app_version = excluded.app_version, updated_at = now()
    where excluded.lap_time < best_laps.lap_time;
  return 'ok';
end $$;

-- leave the leaderboard: removes all your laps and frees your name
create or replace function public.remove_my_laps(p_secret text)
returns text
language plpgsql security definer
set search_path = public, extensions
as $$
declare h text;
begin
  if length(coalesce(p_secret, '')) < 32 then raise exception 'bad secret'; end if;
  h := encode(extensions.digest(p_secret, 'sha256'), 'hex');
  delete from best_laps where owner_hash = h;
  delete from drivers where owner_hash = h;
  return 'ok';
end $$;

revoke all on function public.submit_best_lap(text, text, text, text, integer, text, double precision, jsonb, text) from public;
revoke all on function public.remove_my_laps(text) from public;
grant execute on function public.submit_best_lap(text, text, text, text, integer, text, double precision, jsonb, text) to anon, authenticated;
grant execute on function public.remove_my_laps(text) to anon, authenticated;
