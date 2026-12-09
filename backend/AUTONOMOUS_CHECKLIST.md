# Autonomous paper research — acceptance checklist

Source baseline: `3bda4df`. All original books and learners stay online. No order API, resets, or operational promotion. The ₹2,000/day net objective is a research benchmark, not an execution input.

| Requirement | Evidence required before acceptance | State |
|---|---|---|
| NSE 50/100/200+ on a whole-market dynamic shortlist, equity and commodity/sector ETFs | Per model: recent unique durable forecasts, rankings, stale/depth rejection counts, and held-position quote service; sustained full session per tier | Open; baseline was 16 per tree model |
| Broader Kraken inference | Fresh executable spot quotes and new pairs receiving durable predictions and decisions | Open |
| BSE isolated books; additional markets | Independent official calendar, fees, tick/lot rules, fresh venue-specific quotes, delayed entry/exit and accounting; review feed rights | Open; do not substitute NSE quotes or use delayed data |
| Seconds to multiday research | Genuine timestamped quotes/depth for microstructure, candles for slower strategies, independently held-out results and costs | Open; minute research cannot establish scalping fills |
| Larger 120-minute momentum study | Separate sessions for parameter selection and test, next-bar entry, fees, cash baseline, number of trades and days, cost sensitivity | In progress |
| LightGBM, CatBoost, Kronos, ensembles and alternatives | Matched fresh forecasts and settled return/downside/calibration by model, version and horizon; compare cash and quantitative baselines | Open |
| Experimental rotation, dynamic sizing and capacities | Held-to-candidate ranking, complete two-leg costs and observed paired accounting; test exits and equivalent risk/capital across capacities | Open; never rotate operational holdings |
| Learning and experimental promotion | Independent forward evidence, durable version-specific promotion and rollback audit, no operational promotion without explicit approval | Open |
| Profitability scenarios | Forward net daily returns, drawdown, profit factor, expectancy, utilization and activity; separate zero trades from profitability | Open |
| Resource scaling and deployment | Before/after PIDs, memory/CPU/paging, ingress latency/backlog, HTTP errors; deploy only validated changes and verify remote SHA | In progress |

Record actual eligible paper entries and exits, forecasts settled, and realized results separately from fixtures. Preserve gaps when market data is missing.

## December 9, 2026 — initial rollout evidence (IST)

- Only the NSE history collector was redeployed through launchd. The backend and NSE portfolio worker retained their original PIDs. The collector remains single-request at a four-second interval; no parallel model jobs were added. Both NSE database backups passed integrity and foreign-key checks. The backend suite passed 122 tests; the targeted research suite passed 12.
- The NSE ledger reached 34 cumulative distinct symbols per tree model and 9 for Kronos (32 and 5, respectively, in the 15-minute sample). Both trees evaluated Nifty BeES, Gold BeES and Silver BeES. Bank BeES gained completed candle history, but sector ETF inference was not established at the probe. Fifty-name collection is not fifty-name inference. Before scaling beyond 50, the execution worker needs a held-first scheduler that fairly rotates the remainder of its fixed 64-name quote batch, plus sustained per-model freshness and queue measurements.
- At the 125-decision snapshot, NSE recorded 79 negative forecasts without a holding, 39 cost/buffer rejections and 7 spread/depth rejections. The best recorded delayed-quote check in the sampled ranking was about −62.5 bps net. NSE had no fills or settlements. Kraken showed 18 settled forecasts for each tree model and no fills. Realized results from zero trades do not establish profitability.
- `ml/nse_walk_forward.py` replayed 48,233 completed Upstox candles across 39 symbols with one five-session holdout following ten training sessions. All three training thresholds lost after 130 bps modeled friction, so the selected policy stayed in cash. The predeclared 1.8% momentum comparator lost 0.42% of simulated portfolio NAV at 130 bps, over six trades, and also lost at 100 and 160 bps. This is a candle proxy on a liquidity-selected universe, not bid/ask/depth replay or a survivorship-controlled universe. No strategy was enabled on this evidence.
- The short resource trial showed active paging even as used swap declined from approximately 13.2 to 12.5 GiB. The collector observed one transport read error, recovered after cooldown, and reported no HTTP 429s at the probe. These samples do not establish sustained latency or identify the source of host swap. Next gate: a complete refresh and model-inference cycle with measured age and backlog, before expanding the tier.

BSE books, additional venues, expanded Kraken inference, microstructure-to-multiday strategy coverage, ensembles, live capital rotation, and experimental promotion/rollback remain open. No new live entries or exits are claimed.
