-- Product Finder Pro v4 - run this ONCE in Supabase > SQL Editor > New query > Run.
-- Safe to run again (it never deletes your data). It also fixes the photo-search function.

-- photo AI needs the pgvector extension (free in Supabase)
create extension if not exists vector;

create table if not exists public.user_telegram_sessions (
  user_id        uuid primary key,
  phone_number   text,
  session_string text,
  status         text not null default 'NONE',
  updated_at     timestamptz not null default now()
);

create table if not exists public.user_channels (
  user_id        uuid   not null,
  channel_id     bigint not null,
  title          text,
  username       text,
  is_group       boolean not null default false,
  enabled        boolean not null default true,
  index_done     boolean not null default false,
  indexed_max_id bigint  not null default 0,
  last_synced_at timestamptz,
  primary key (user_id, channel_id)
);

create table if not exists public.photo_index (
  user_id     uuid   not null,
  channel_id  bigint not null,
  message_id  bigint not null,
  posted_at   timestamptz not null,
  title       text,
  price       numeric,
  in_stock    boolean not null default true,
  shape_x     bit(256),
  shape_y     bit(256),
  shape_m     bit(256),
  has_mask    boolean not null default false,
  color       bytea,
  tiny        bytea,
  primary key (user_id, channel_id, message_id)
);

alter table public.photo_index add column if not exists emb vector(256);   -- the photo AI's description of the picture
create index if not exists photo_index_noemb on public.photo_index (posted_at desc) where emb is null and tiny is not null;
create index if not exists photo_index_user_time on public.photo_index (user_id, posted_at desc);

-- the browser never reads these tables; only the server (service key) does
alter table public.user_telegram_sessions enable row level security;
alter table public.user_channels          enable row level security;
alter table public.photo_index            enable row level security;

-- remove every older version of the two functions, whatever their arguments were
do $$
declare r record;
begin
  for r in select oid::regprocedure as sig from pg_proc
           where pronamespace = 'public'::regnamespace and proname in ('search_photo_index', 'search_titles', 'browse_index', 'set_embeddings')
  loop
    execute 'drop function ' || r.sig;
  end loop;
end $$;

-- PHOTO search: p_embs = the customer's photo (and its mirror image) as AI vectors, e.g. '[0.12,-0.03,...]'.
-- dist = cosine distance: 0 = same picture, about 0.1 = same product in another colour, above 0.4 = unrelated.
create function public.search_photo_index(
  p_user uuid, p_embs text[], p_max double precision, p_days int, p_limit int)
returns table (
  channel_id bigint, message_id bigint, posted_at timestamptz, title text, price numeric,
  in_stock boolean, color bytea, tiny bytea, channel_title text, channel_username text, dist double precision)
language sql stable as $$
  with q as (select e::vector(256) as e from unnest(p_embs) as e)
  select pi.channel_id, pi.message_id, pi.posted_at, pi.title, pi.price, pi.in_stock, pi.color, pi.tiny,
         uc.title, uc.username, d.dist
  from public.photo_index pi
  join public.user_channels uc on uc.user_id = pi.user_id and uc.channel_id = pi.channel_id and uc.enabled
  cross join lateral (select min((pi.emb <=> q.e)::double precision) as dist from q) d
  where pi.user_id = p_user
    and pi.emb is not null
    and pi.posted_at > now() - make_interval(days => p_days)
    and d.dist <= p_max
  order by d.dist, pi.posted_at desc
  limit p_limit
$$;

-- used by the server to add the AI vector to products saved earlier (null vector = unreadable picture)
create function public.set_embeddings(p_rows jsonb)
returns void language sql as $$
  update public.photo_index pi
     set emb = r.e::vector(256),
         tiny = case when r.e is null then null else pi.tiny end
    from jsonb_to_recordset(p_rows) as r(u uuid, c bigint, m bigint, e text)
   where pi.user_id = r.u and pi.channel_id = r.c and pi.message_id = r.m
$$;

-- NAME search inside the saved index: instant, finds posts when ANY word matches (all words rank first).
create function public.search_titles(
  p_user uuid, p_words text[], p_channel bigint, p_days int, p_limit int)
returns table (
  channel_id bigint, message_id bigint, posted_at timestamptz, title text, price numeric,
  in_stock boolean, tiny bytea, channel_title text, channel_username text, hits int)
language sql stable as $$
  select pi.channel_id, pi.message_id, pi.posted_at, pi.title, pi.price, pi.in_stock, pi.tiny,
         uc.title, uc.username,
         (select count(*) from unnest(p_words) w where pi.title ilike '%' || w || '%')::int as hits
  from public.photo_index pi
  join public.user_channels uc on uc.user_id = pi.user_id and uc.channel_id = pi.channel_id and uc.enabled
  where pi.user_id = p_user
    and (p_channel is null or pi.channel_id = p_channel)
    and pi.posted_at > now() - make_interval(days => p_days)
    and exists (select 1 from unnest(p_words) w where pi.title ilike '%' || w || '%')
  order by hits desc, pi.posted_at desc
  limit p_limit
$$;

-- HOME page: newest products first, 'total' = how many products exist (for the counter)
create function public.browse_index(
  p_user uuid, p_channel bigint, p_days int, p_offset int, p_limit int)
returns table (
  channel_id bigint, message_id bigint, posted_at timestamptz, title text, price numeric,
  in_stock boolean, tiny bytea, channel_title text, channel_username text, total bigint)
language sql stable as $$
  select pi.channel_id, pi.message_id, pi.posted_at, pi.title, pi.price, pi.in_stock, pi.tiny,
         uc.title, uc.username, count(*) over ()
  from public.photo_index pi
  join public.user_channels uc on uc.user_id = pi.user_id and uc.channel_id = pi.channel_id and uc.enabled
  where pi.user_id = p_user
    and (p_channel is null or pi.channel_id = p_channel)
    and pi.posted_at > now() - make_interval(days => p_days)
  order by pi.posted_at desc, pi.message_id desc
  offset p_offset limit p_limit
$$;

revoke all on function public.browse_index(uuid, bigint, int, int, int) from public, anon, authenticated;
grant execute on function public.browse_index(uuid, bigint, int, int, int) to service_role;

revoke all on function public.search_photo_index(uuid, text[], double precision, int, int) from public, anon, authenticated;
revoke all on function public.set_embeddings(jsonb) from public, anon, authenticated;
grant execute on function public.set_embeddings(jsonb) to service_role;
revoke all on function public.search_titles(uuid, text[], bigint, int, int) from public, anon, authenticated;
grant execute on function public.search_photo_index(uuid, text[], double precision, int, int) to service_role;
grant execute on function public.search_titles(uuid, text[], bigint, int, int) to service_role;
