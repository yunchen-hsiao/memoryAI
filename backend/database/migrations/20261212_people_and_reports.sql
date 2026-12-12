-- 2026-12-12 (2): people management + one-click reports. Safe to run more than once.

-- Aliases (also in migration_aliases.sql; repeated here so this file is self-contained).
alter table public.entities add column if not exists aliases text[] default '{}';

-- When true, automatic profile rebuilds keep the user's own description/relationship.
alter table public.entities add column if not exists profile_locked boolean not null default false;

-- Keywords the user marked as "not a person" (places, projects, …); never profiled again.
create table if not exists public.person_exclusions (
  user_id uuid not null references auth.users(id) on delete cascade,
  name text not null,
  created_at timestamptz not null default now(),
  primary key (user_id, name)
);
alter table public.person_exclusions enable row level security;
drop policy if exists "person_exclusions_select_own" on public.person_exclusions;
create policy "person_exclusions_select_own" on public.person_exclusions
  for select using (auth.uid() = user_id);

-- Saved reports. title, content and sources are encrypted by the backend.
create table if not exists public.memory_reports (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  kind text not null,
  title text not null,
  content text not null,
  sources text not null,
  params jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);
create index if not exists memory_reports_user_created_idx
  on public.memory_reports (user_id, created_at desc);
alter table public.memory_reports enable row level security;
drop policy if exists "memory_reports_select_own" on public.memory_reports;
create policy "memory_reports_select_own" on public.memory_reports
  for select using (auth.uid() = user_id);
