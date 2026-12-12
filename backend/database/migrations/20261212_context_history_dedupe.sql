-- 2026-12-12: context history, duplicate protection and entity lookup index.
-- Safe to run more than once. Run after the 20260831 phase 3 / phase 4 migrations.

-- 1. Version history for the rolling "前情提要" (life context).
--    Each row stores the previous encrypted value before it is overwritten, so a bad
--    AI update can be rolled back. Text is encrypted by the backend (Fernet).
create table if not exists public.user_context_history (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  life_context text not null,
  source text not null default 'unknown',
  created_at timestamptz not null default now()
);

create index if not exists user_context_history_user_created_idx
  on public.user_context_history (user_id, created_at desc);

alter table public.user_context_history enable row level security;
drop policy if exists "user_context_history_select_own" on public.user_context_history;
create policy "user_context_history_select_own" on public.user_context_history
  for select using (auth.uid() = user_id);

-- 2. Duplicate protection for imported events.
--    content_hash is an HMAC of the event's source quote (computed by the backend with a
--    key derived from ENCRYPTION_KEY), so it reveals nothing about the text.
alter table public.memories add column if not exists content_hash text;
create unique index if not exists memories_user_date_content_hash_uidx
  on public.memories (user_id, diary_date, content_hash);

-- 3. Every person lookup filters by (user_id, name).
create index if not exists entities_user_name_idx on public.entities (user_id, name);
