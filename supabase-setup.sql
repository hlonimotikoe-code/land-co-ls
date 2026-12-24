-- =====================================================================
-- land.co.ls — Supabase setup
-- Run once in Supabase: SQL Editor → New query → paste all → Run.
-- =====================================================================

-- 1. Profiles (one per account; role = 'user' or 'admin') -------------
create table if not exists public.profiles (
  id uuid primary key references auth.users on delete cascade,
  email text,
  role text not null default 'user' check (role in ('user','admin')),
  created_at timestamptz default now()
);

create or replace function public.handle_new_user()
returns trigger language plpgsql security definer set search_path = public as $$
begin
  insert into public.profiles (id, email) values (new.id, new.email) on conflict do nothing;
  return new;
end $$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created after insert on auth.users
  for each row execute function public.handle_new_user();

create or replace function public.is_admin()
returns boolean language sql stable security definer set search_path = public as $$
  select exists (select 1 from public.profiles where id = auth.uid() and role = 'admin')
$$;

alter table public.profiles enable row level security;
drop policy if exists "read own profile or admin" on public.profiles;
create policy "read own profile or admin" on public.profiles
  for select using (id = auth.uid() or public.is_admin());
-- No update policy: users can never change their own role.

-- 2. Listings ---------------------------------------------------------
create table if not exists public.listings (
  id uuid primary key default gen_random_uuid(),
  owner uuid references auth.users on delete set null default auth.uid(),
  owner_email text default (auth.jwt() ->> 'email'),
  source text not null default 'public' check (source in ('public','development')),
  deal text not null check (deal in ('sale','rent')),
  kind text, title text not null, land_use text, district text, location text,
  size_m2 numeric, price numeric, currency text default 'LSL', sleeps int,
  description text, drawings boolean default false,
  images text[] default '{}',
  status text not null default 'pending' check (status in ('pending','live','on_hold','rejected','sold')),
  free_days int, live_from timestamptz, expires_at timestamptz,
  payment_proof text,
  payment_status text not null default 'none' check (payment_status in ('none','submitted','accepted','declined')),
  admin_note text,
  created_at timestamptz default now()
);
alter table public.listings enable row level security;

drop policy if exists "see live, own, or all if admin" on public.listings;
create policy "see live, own, or all if admin" on public.listings for select
  using ((status = 'live' and (expires_at is null or expires_at > now()))
         or owner = auth.uid() or public.is_admin());

drop policy if exists "members submit pending public listings" on public.listings;
create policy "members submit pending public listings" on public.listings for insert to authenticated
  with check (owner = auth.uid() and source = 'public' and status = 'pending'
              and payment_status = 'none' and expires_at is null and payment_proof is null);

drop policy if exists "admin inserts" on public.listings;
create policy "admin inserts" on public.listings for insert to authenticated with check (public.is_admin());
drop policy if exists "admin updates" on public.listings;
create policy "admin updates" on public.listings for update to authenticated using (public.is_admin()) with check (public.is_admin());
drop policy if exists "admin deletes" on public.listings;
create policy "admin deletes" on public.listings for delete to authenticated using (public.is_admin());

-- Listers attach proof of payment only through this function.
create or replace function public.submit_payment_proof(lid uuid, path text)
returns void language plpgsql security definer set search_path = public as $$
begin
  update public.listings set payment_proof = path, payment_status = 'submitted'
   where id = lid and owner = auth.uid();
end $$;
revoke execute on function public.submit_payment_proof(uuid, text) from public, anon;
grant execute on function public.submit_payment_proof(uuid, text) to authenticated;
-- the sign-up trigger function is not callable through the API
revoke execute on function public.handle_new_user() from public, anon, authenticated;

-- 3. Enquiries (buy, booking, plot, investment) -----------------------
create table if not exists public.enquiries (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz default now(),
  kind text, ref text, ref_title text,
  name text not null, contact text not null, message text,
  check_in date, check_out date,
  handled boolean not null default false
);
alter table public.enquiries enable row level security;
drop policy if exists "anyone can send" on public.enquiries;
create policy "anyone can send" on public.enquiries for insert to anon, authenticated with check (handled = false);
drop policy if exists "admin reads" on public.enquiries;
create policy "admin reads" on public.enquiries for select to authenticated using (public.is_admin());
drop policy if exists "admin updates enquiries" on public.enquiries;
create policy "admin updates enquiries" on public.enquiries for update to authenticated using (public.is_admin());

-- 4. Botleng plots (status / price / comments / approved plans) -------
create table if not exists public.plots (
  id text primary key, status text, price numeric, comments text,
  plans text[] default '{}', updated_at timestamptz default now()
);
alter table public.plots enable row level security;
drop policy if exists "public reads plots" on public.plots;
create policy "public reads plots" on public.plots for select using (true);
drop policy if exists "admin writes plots" on public.plots;
create policy "admin writes plots" on public.plots for all to authenticated using (public.is_admin()) with check (public.is_admin());

-- 5. Settings (featured images, default free days) --------------------
create table if not exists public.settings ( key text primary key, value jsonb );
alter table public.settings enable row level security;
drop policy if exists "public reads settings" on public.settings;
create policy "public reads settings" on public.settings for select using (true);
drop policy if exists "admin writes settings" on public.settings;
create policy "admin writes settings" on public.settings for all to authenticated using (public.is_admin()) with check (public.is_admin());
insert into public.settings (key, value) values ('default_free_days', '3'), ('featured_images', '[]') on conflict do nothing;

-- 6. File storage -----------------------------------------------------
insert into storage.buckets (id, name, public) values ('media', 'media', true) on conflict do nothing;
insert into storage.buckets (id, name, public) values ('proofs', 'proofs', false) on conflict do nothing;

drop policy if exists "media public read" on storage.objects;
create policy "media public read" on storage.objects for select using (bucket_id = 'media');
drop policy if exists "media upload own folder or admin" on storage.objects;
create policy "media upload own folder or admin" on storage.objects for insert to authenticated
  with check (bucket_id = 'media' and ((storage.foldername(name))[1] = auth.uid()::text or public.is_admin()));
drop policy if exists "media admin delete" on storage.objects;
create policy "media admin delete" on storage.objects for delete to authenticated
  using (bucket_id = 'media' and public.is_admin());

drop policy if exists "proofs upload own folder" on storage.objects;
create policy "proofs upload own folder" on storage.objects for insert to authenticated
  with check (bucket_id = 'proofs' and (storage.foldername(name))[1] = auth.uid()::text);
drop policy if exists "proofs read own or admin" on storage.objects;
create policy "proofs read own or admin" on storage.objects for select to authenticated
  using (bucket_id = 'proofs' and ((storage.foldername(name))[1] = auth.uid()::text or public.is_admin()));

-- 7. Make yourself admin ----------------------------------------------
-- First create your account through the widget (Create account), confirm
-- the email, then run this line with your email address:
-- update public.profiles set role = 'admin' where email = 'you@example.com';

-- 8. Hardening (applied 24 Dec 2026): the admin check lives in a private schema
--    that the web API can't reach; every access rule uses private.is_admin().
create schema if not exists private;
grant usage on schema private to anon, authenticated;
create or replace function private.is_admin()
returns boolean language sql stable security definer set search_path = public as $$
  select exists (select 1 from public.profiles where id = auth.uid() and role = 'admin')
$$;
grant execute on function private.is_admin() to anon, authenticated;
-- (each policy above was re-created with private.is_admin() in place of public.is_admin())
drop function if exists public.is_admin();

-- ============================================================
-- 9. Table privileges for the web roles (applied 2026-12-24)
--    Newer Supabase projects don't grant these automatically;
--    without them every request returns 401. Row-level security
--    above still decides which rows each person can see or change.
-- ============================================================
revoke truncate, trigger, references on public.listings, public.plots, public.settings, public.enquiries, public.profiles from anon, authenticated;
grant select on public.listings, public.plots, public.settings, public.profiles to anon;
grant insert on public.enquiries to anon;
grant select, insert, update, delete on public.listings to authenticated;
grant select, insert, update, delete on public.plots, public.settings to authenticated;
grant select, insert, update on public.enquiries to authenticated;
grant select on public.profiles to authenticated;
grant usage, select on all sequences in schema public to anon, authenticated;
