# Muse → hub: trial snapshots (Strategy Lab, 2026-12-08)

Push each Muse VM trial's full state to the hub after every run. The hub lists it on Strategy Lab → Stocks → Trials (source "Muse") at the next nightly build (22:45 UTC weekdays).

- **Route:** `POST https://trade.40-160-91-131.sslip.io/api/v1/lab/trial-snapshot`
- **Auth:** `Authorization: Bearer thk_…`, a machine key with scope `trials:write`. Kevin mints it on the Machine keys page.
- **Trial ids:** `retest-short`, `uw-flow`, `dissonance-gauge` (lowercase, digits and dashes, 3–40 chars).
- **Body:** JSON, exact fields only; any extra field is a 422 and nothing is stored:
  - `trial_id`, `name`, `status` (running | paused | killed | promoted | complete), `as_of` (YYYY-MM-DD)
  - `sessions_done`, `sessions_target`, `obs_count`, `obs_target` (integers ≥ 0)
  - `stats`: `{name: number | null}`; numbers only, at most 40 keys
  - `latest`: `{date, value: number | null, detail: string | null}`
  - `gates`: `{promote: "…", kill: "…"}`, your own promote/kill rules in words; the hub shows them verbatim
  - `series`: `[{date, value}]`, the **full history every run** (not a delta), at most 2000 points
- **Reply:** `201 {"stored": "<trial_id>", "as_of": "<date>"}`.
- **Staleness:** a snapshot whose `as_of` is more than 2 weekdays old is shown marked "stale". It is never dropped.
- **Scope:** paper research only. This route never places, sizes or changes an order.
