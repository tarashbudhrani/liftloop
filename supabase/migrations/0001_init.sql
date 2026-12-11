-- LiftLoop Phase 1: companies + memberships + Row Level Security.
--
-- Run this once in the Supabase dashboard: SQL Editor -> New query ->
-- paste this whole file -> Run. Safe to re-run (idempotent guards).
--
-- Model: one platform, many client companies. A user only ever sees
-- companies they hold a membership in. Roles:
--   growth_leader   owns the company workspace; can invite
--   admin           platform operator; can invite anywhere
--   analyst         read + propose (Gate 1 side)
--   client_approver approves spend-risking tests (Gate 2 side)
-- Invites: backend calls Supabase Auth Admin invite (real email) and
-- inserts a membership row with status='invited' + invited_email. On
-- first login the backend links user_id and flips status='active'.

create extension if not exists pgcrypto;

create table if not exists public.companies (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  slug text not null unique,
  -- Which real dataset backs this company (loaded in Phase 2; names only
  -- for now, no Kaggle data is stored by this migration).
  dataset_source text,
  created_at timestamptz not null default now()
);

create table if not exists public.memberships (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references public.companies (id) on delete cascade,
  -- Null until the invited person first signs in and is linked.
  user_id uuid references auth.users (id) on delete cascade,
  invited_email text not null,
  role text not null check (role in ('growth_leader', 'analyst', 'client_approver', 'admin')),
  status text not null default 'invited' check (status in ('invited', 'active')),
  invited_by uuid references auth.users (id),
  created_at timestamptz not null default now(),
  unique (company_id, invited_email)
);

create index if not exists memberships_user_idx on public.memberships (user_id);
create index if not exists memberships_company_idx on public.memberships (company_id);

-- The three Phase 1 companies. Dataset loading is Phase 2.
insert into public.companies (name, slug, dataset_source) values
  ('Favorita', 'favorita', 'kaggle_favorita'),
  ('Walmart', 'walmart', 'kaggle_m5_walmart'),
  ('Rossmann', 'rossmann', 'kaggle_rossmann')
on conflict (slug) do nothing;

-- ---------------------------------------------------------------- RLS
alter table public.companies enable row level security;
alter table public.memberships enable row level security;

-- Helper: is the caller an active member of this company?
create or replace function public.is_company_member(cid uuid)
returns boolean
language sql
security definer
set search_path = public
stable
as $$
  select exists (
    select 1 from public.memberships m
    where m.company_id = cid
      and m.user_id = auth.uid()
      and m.status = 'active'
  );
$$;

-- Helper: can the caller invite into this company?
create or replace function public.can_invite(cid uuid)
returns boolean
language sql
security definer
set search_path = public
stable
as $$
  select exists (
    select 1 from public.memberships m
    where m.company_id = cid
      and m.user_id = auth.uid()
      and m.status = 'active'
      and m.role in ('growth_leader', 'admin')
  );
$$;

drop policy if exists companies_select_member on public.companies;
create policy companies_select_member on public.companies
  for select to authenticated
  using (public.is_company_member(id));

drop policy if exists memberships_select_member on public.memberships;
create policy memberships_select_member on public.memberships
  for select to authenticated
  using (public.is_company_member(company_id) or user_id = auth.uid());

drop policy if exists memberships_insert_inviter on public.memberships;
create policy memberships_insert_inviter on public.memberships
  for insert to authenticated
  with check (public.can_invite(company_id));

drop policy if exists memberships_update_inviter on public.memberships;
create policy memberships_update_inviter on public.memberships
  for update to authenticated
  using (public.can_invite(company_id))
  with check (public.can_invite(company_id));

-- No delete policies: membership removal is an operator action via the
-- service role (backend), never direct from the browser. The backend's
-- service-role key bypasses RLS by design and enforces role checks in
-- code before every write (see backend/app/auth.py).
