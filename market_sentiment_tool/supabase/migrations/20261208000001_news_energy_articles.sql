-- Energy news for the news-as-volatility-input work (news spec Phase 2; Kevin's go
-- 2026-12-08). One row per GDELT GKG article that passes the study's energy filters,
-- written every 15 minutes by tradehub/news_ingest.py, kept 60 days. `strict` marks
-- headlines that are about energy themselves; only those carry topics and a direction.
-- `seen_at` is when we stored the row: the minute-5 freeze reads only what was seen by
-- then. Observation only: no order path reads or writes this table.
create table if not exists public.news_energy_articles (
  id bigint generated always as identity primary key,
  t timestamptz not null,
  seen_at timestamptz not null default now(),
  source text,
  url text not null unique,
  title text,
  tone real,
  strict boolean not null default false,
  topics text[] not null default '{}',
  direction smallint
);
create index if not exists news_energy_articles_t_idx on public.news_energy_articles (t);

alter table public.news_energy_articles enable row level security;
revoke all on public.news_energy_articles from anon, authenticated;
grant select, insert, update, delete on public.news_energy_articles to service_role;

-- Per 15-minute bucket of energy headlines: count and its z-score vs the trailing 24 hours,
-- per-topic counts, the direction lean vs the trailing 24 hours, and the 7-day conflict share.
-- Trailing frames count buckets that have rows (a GDELT gap shortens the frame slightly).
create or replace view public.news_features_15m with (security_invoker = true) as
with b as (
  select date_bin('15 minutes', t, timestamptz '2000-01-01') as bucket,
         count(*) as n,
         max(seen_at) as seen_max,
         coalesce(sum(direction), 0) as dir_sum,
         count(*) filter (where 'opec' = any(topics)) as opec,
         count(*) filter (where 'conflict' = any(topics)) as conflict,
         count(*) filter (where 'inventories' = any(topics)) as inventories,
         count(*) filter (where 'demand' = any(topics)) as demand,
         count(*) filter (where 'weather' = any(topics)) as weather,
         count(*) filter (where 'recap' = any(topics)) as recap
  from public.news_energy_articles
  where strict
  group by 1
), w as (
  select b.*,
         avg(n) over d as n_mean_24h,
         stddev_samp(n) over d as n_sd_24h,
         sum(dir_sum) over d as dir_24h,
         sum(n) over d as n_24h,
         sum(conflict) over wk as conflict_7d,
         sum(n) over wk as n_7d
  from b
  window d as (order by bucket rows between 96 preceding and 1 preceding),
         wk as (order by bucket rows between 671 preceding and current row)
)
select bucket, seen_max, n, opec, conflict, inventories, demand, weather, recap,
       round(((n - n_mean_24h) / nullif(n_sd_24h, 0))::numeric, 3)::float8 as n_z,
       round((dir_sum::numeric / n - dir_24h::numeric / nullif(n_24h, 0)), 4)::float8 as lean,
       round(conflict_7d::numeric / nullif(n_7d, 0), 4)::float8 as conflict_share_7d
from w;

grant select on public.news_features_15m to service_role;
revoke all on public.news_features_15m from anon, authenticated;

-- The news the minute-5 freeze knew, frozen onto the offset-5 row (tradehub/fifteen_tracking.py).
alter table public.fifteen_window_offsets add column if not exists news jsonb;
