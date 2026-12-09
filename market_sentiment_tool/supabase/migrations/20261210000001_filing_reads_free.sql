-- Free-model filing reads (Kevin, 2026-12-09): a free OpenRouter model classifies each
-- earnings release the guidance poller already stores (guidance_filings) as improved /
-- intact / deteriorated, graded on the Strategy Lab next to Muse's calls. Its own table on
-- purpose: forward_file_classifications feeds band_crossing and the debate candidates
-- (latest row wins, any source), so these reads must never land there. Paper research
-- only: no order path reads this table. `backfill` marks filings dated before the test's
-- start (2026-12-10); a model may already know how those stocks moved.
create table if not exists public.filing_reads_free (
  id bigint generated always as identity primary key,
  accession text not null unique,
  ticker text not null,
  as_of date not null,
  classification text check (classification in ('improved', 'intact', 'deteriorated')),
  reason text,
  model text,
  error text,
  backfill boolean not null default false,
  created_at timestamptz not null default now()
);
create index if not exists filing_reads_free_as_of_idx on public.filing_reads_free (as_of);

alter table public.filing_reads_free enable row level security;
revoke all on public.filing_reads_free from anon, authenticated;
grant select, insert, update, delete on public.filing_reads_free to service_role;
