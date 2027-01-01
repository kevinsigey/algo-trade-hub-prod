-- Kalshi calibration map: where the market's own price is biased, and whether
-- the bias survives the spread and fee. Every journal snapshot of a Kalshi
-- price (kalshi_implied_*) that later settled, bucketed by family x price
-- decile. Standard errors are clustered by event (one event = one strike
-- ladder), because strikes in a ladder settle together.
-- Run by a host cron straight into the DB container (no migration):
--   docker exec stack-tradehub-1 cat /app/tradehub/sql/calibration_map.sql
--     | docker exec -i hubdb-db psql -U postgres -d postgres -At
-- Output: one JSON document, served by /api/calibration-map.
SET statement_timeout = '300s';
WITH r AS (
  SELECT replace(f.forecaster, 'kalshi_implied_', '') AS fam,
         regexp_replace(f.target, '-[^-]*$', '') AS ev,
         least(width_bucket(f.probability, 0, 1, 10), 10) AS b,
         f.probability AS p,
         (f.payload->>'yes_bid')::float AS bid,
         (f.payload->>'yes_ask')::float AS ask,
         s.outcome::float AS o,
         f.frozen_at
  FROM journal_forecasts f
  JOIN journal_settlements s USING (target)
  WHERE f.forecaster LIKE 'kalshi\_implied\_%'
    AND f.probability BETWEEN 0 AND 1
    AND s.outcome IN (0, 1)
), t AS (  -- taker P&L per contract: buy YES at the ask, or buy NO at 1 - bid; fee 0.07 p(1-p)
  SELECT *,
         CASE WHEN ask > 0 AND ask < 1 THEN o - ask - 0.07 * ask * (1 - ask) END AS yes_take,
         CASE WHEN bid > 0 AND bid < 1 THEN bid - o - 0.07 * bid * (1 - bid) END AS no_take
  FROM r
), e AS (  -- per event inside each cell, so the spread of event means gives a clustered SE
  SELECT fam, b, ev, count(*) AS n,
         avg(o - p) AS bias, avg(yes_take) AS yes_take, avg(no_take) AS no_take
  FROM t GROUP BY fam, b, ev
), c AS (
  SELECT t.fam, t.b,
         count(*) AS n,
         count(DISTINCT t.ev) AS events,
         avg(t.p) AS price, avg(t.o) AS hit,
         avg(t.o - t.p) AS bias,
         avg((t.ask - t.bid) / 2) FILTER (WHERE t.ask >= t.bid AND t.bid > 0) AS half_spread,
         avg(t.yes_take) AS yes_take, avg(t.no_take) AS no_take,
         min(t.frozen_at)::date AS since, max(t.frozen_at)::date AS until
  FROM t GROUP BY t.fam, t.b
), s AS (
  SELECT fam, b,
         stddev_samp(bias) / sqrt(count(*)) AS bias_se,
         stddev_samp(yes_take) / sqrt(count(yes_take)) AS yes_se,
         stddev_samp(no_take) / sqrt(count(no_take)) AS no_se
  FROM e GROUP BY fam, b
)
SELECT json_build_object(
  'generated_at', now(),
  'fee_model', '0.07 * p * (1 - p) per contract (Kalshi taker)',
  'cells', coalesce(json_agg(json_build_object(
      'family', c.fam, 'bucket', c.b, 'n', c.n, 'events', c.events,
      'price', round(c.price::numeric, 4), 'hit', round(c.hit::numeric, 4),
      'bias', round(c.bias::numeric, 4), 'bias_se', round(s.bias_se::numeric, 4),
      'half_spread', round(c.half_spread::numeric, 4),
      'yes_take', round(c.yes_take::numeric, 4), 'yes_se', round(s.yes_se::numeric, 4),
      'no_take', round(c.no_take::numeric, 4), 'no_se', round(s.no_se::numeric, 4),
      'since', c.since, 'until', c.until
    ) ORDER BY c.fam, c.b), '[]'::json)
)
FROM c JOIN s USING (fam, b)
WHERE c.n >= 30 AND c.events >= 5;
