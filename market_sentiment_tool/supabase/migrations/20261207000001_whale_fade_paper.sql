-- Real-time NFL whale-fade PAPER record (kevinsigey/predictor-hub#204; Kevin's go
-- 2026-12-07: real-time paper first, NFL only, no orders). One row per (ticker,
-- version): the first qualifying large YES print on a market, the NO ask and depth
-- read from the live public order book 10 minutes later, the tape price for the
-- same moment, and the settled result. Written and read by tradehub/whale_fade.py.
-- Observation only: no order path reads or writes this table.
create table if not exists public.whale_fade_paper (
  id bigint generated always as identity primary key,
  ticker text not null,
  version text not null,
  series text not null,
  event_ticker text,
  anchor timestamptz not null,
  trigger_ts timestamptz not null,
  trigger_trade_id text,
  trigger_yes_price double precision,
  trigger_contracts double precision,
  trigger_notional double precision,
  detected_at timestamptz not null,
  detect_lag_s double precision,
  tape_complete boolean,
  status text not null,
  book_read_at timestamptz,
  read_lag_s double precision,
  read_late boolean,
  no_ask double precision,
  ask_depth double precision,
  cost_one double precision,
  cap_contracts integer,
  cap_cost double precision,
  tape_no_price double precision,
  tape_ts timestamptz,
  outcome text,
  pnl_one double precision,
  pnl_cap double precision,
  pnl_tape_one double precision,
  settled_at timestamptz,
  created_at timestamptz not null default now(),
  unique (ticker, version)
);

alter table public.whale_fade_paper enable row level security;
revoke all on public.whale_fade_paper from anon, authenticated;
grant select, insert, update, delete on public.whale_fade_paper to service_role;
