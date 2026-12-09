# Quant research: forecast-to-fill attribution and peer ranking

## Operating boundary

Research only. No new portfolio, execution rule, order path, or deployment change. Running workers and historical results remain untouched. Raw audits, market-data archives and reports stay in the owner-private research directory, not Git. The next NSE session remains an untouched forward benchmark for this research; do not tune on it and then call it independent.

## Completed model-paper trades, December 9 snapshot

The audit reconciles each sale with its forecast and buy using one read transaction per ledger. Monetary gross is the recorded cash-flow difference before fees; quote attribution compares midpoint-to-midpoint movement with spread and simulated slippage (including price rounding). A settled candle return is measured at the forecast horizon and is not the return during the actual hold.

| Ledger | Closes | Quote midpoint P&L | Spread | Slippage | Gross at fills | Fees | Realized net | Median hold |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| NSE intraday | 12 | −₹172.37 | ₹33.84 | ₹115.87 | −₹322.08 | ₹299.87 | −₹621.95 | 8.22 min |
| NSE delivery | 1 | −₹13.40 | ₹2.20 | ₹8.32 | −₹23.92 | ₹89.21 | −₹113.13 | 10.12 min |
| Kraken models | 6 | +$0.5977 | $0.3065 | $0.2988 | −$0.0075 | $2.3904 | −$2.3980 | 5.40 min |

All 19 entry forecasts were positive and all 19 settlements were negative. Mean forecast overshoot: 83.9 bp for NSE intraday, 156.8 bp for the NSE delivery trade, and 137.5 bp for Kraken. The fills followed entry quotes whose midpoints were below the original model price anchor in all 19 cases. Median midpoint drift was −46.0 bp intraday, −16.7 bp delivery, and −92.3 bp Kraken. The legacy formula reprices a fixed forecast target against a newer quote: falling prices can improve its projected net edge without fresh evidence for the target. In a hindsight diagnostic, none of these trades' original forecast returns exceeded the observed entry-spread proxy plus recorded fees, simulated slippage and the 10 bp buffer. This is not a deployable counterfactual: realized exit fees and rounding were used as proxies and the audit contains only accepted trades, not the universe of rejected quotes.

Costs dominate the Kraken and NSE delivery losses; NSE intraday lost on the underlying move even before friction, which substantially increased the loss. Seventeen exits followed a newer negative forecast and two exited on expiry. Original horizon settlements were also negative, but are not executable counterfactuals. The evidence does not establish that changing exit policy would improve outcomes. The ensemble delivery and existing cross-section books had no completed round trips; rotation had four buys and no sells. The legacy rule-based shadow baseline (separate, not AI forecasts) had 105 crypto closes at −$70.52 and nine NSE closes at −₹181.71.

## Walk-forward experiments

`ml/nse_research_archive.py` uses existing Upstox Analytics authentication, 28-calendar-day windows, a single paced request stream, regular-session validation and a separate resumable archive. The verified archive contains 101,868 genuine five-minute bars across 12 equities and 114 recorded dates, June 25–December 8, 2026. The chosen set is a current roster, not historical index membership; corporate-action adjustment and sector classifications were not verified. This archive supports price/volume regime research, not point-in-time sector attribution or live-sized market-wide performance claims.

`ml/peer_rank_walk_forward.py` uses observed-bar features: peer-relative strength, short reversal, trailing volatility, relative volume, bar range and cross-sectional drift and dispersion. LightGBM LambdaRank learns ordinal after-cost relevance within decision-time cohorts. LightGBM and CatBoost net-return regression, LightGBM 25th quantile and a conservative tree ensemble use the same candidate feature frame. The ranker uses a separate net-return gate, not its ranking scores as calibrated P&L. Comparators are cash, relative strength, short reversal and volume expansion; equal-weight same-time peers measure gross selection alpha, not buy-and-hold. The replay uses nonoverlapping decision times, an additional bar of delay, whole-share NSE cost estimates, and 10% fixed capital slots (at most three per cohort, no reinvestment). Incomplete outcome cohorts are excluded, not reassigned; this conditioning and absent quote/depth replay limit interpretation. Training labels are purged by completion time. Test windows do not overlap; settings or model choices selected after viewing these results require a separate locked evaluation period.

NSE: six 10-session test folds after rolling 30-session training windows. At 30 minutes, the ranker's top three beat peers by only 0.30 bp gross, on average across folds, and no ML policy cleared its net-entry gate. At 60 minutes, the ranker trailed peers by 1.64 bp, and CatBoost lost 0.356% of reference NAV over seven replay trades. At 120 minutes the ranker lost 0.188% over four replay trades; no ML policy beat cash. A 120-minute up/high-volatility subset showed +10.66 bp gross peer alpha in just 13 cohorts, versus −5.66 bp in 23 down/high-volatility cohorts. This is descriptive, not a validated regime switch. The deterministic strategies lost money after modeled costs at all three horizons despite occasional small positive gross selection alpha.

Kraken: genuine completed OHLC from the running collector, five one-day test folds after rolling three-day training windows. At 30 minutes, LightGBM and CatBoost each beat cash on just one replay trade (+0.008% and +0.025% reference NAV respectively); the ensemble and ranker took none. The 60- and 120-minute ML policies either stayed in cash or finished negative. At 120 minutes volume expansion picked names about 29 bp ahead of peers gross but still lost 9.34% of reference NAV under the deliberately ungated deterministic baseline. These are replay results, not fills. The live journal independently recorded 41 recent pairs and 197 forecasts for each Kraken tree, with genuine fresh public quotes verified on three sampled pairs. No model was replaced overnight.

## Next session protocol

1. Preserve incumbent rules and collect the original forecast target, quote-relative anchor drift and decision reason before inspecting later outcomes.
2. Compare the fixed-target gate with a conservative no-drift-credit gate in read-only replay on **accepted and rejected** decisions. Require an independently timestamped new observation or reforecast before treating a large favorable quote move as extra edge. Keep session, risk, freshness, spread/depth, and exit gates unchanged.
   Initial retrospective check: `ml/quote_edge_audit.py` read 8,582 recorded checks and reproduced 8,291 projections within 0.01 bp. Of those, 6,516 passed the observed spread/depth screen and 6,497 were already below the entry buffer. The capped target (`min(anchor, current ask)`) would have blocked all 19 recorded buys, including every audited losing round trip. The 291 unmatched projections are excluded; this check does not simulate subsequent allocations or establish forward expectancy.
3. Require a new untouched interval, usable quote coverage and meaningful closed-trade evidence before activating any challenger. Full sector-factor evidence needs effective-dated memberships, benchmarks and corporate-action handling. Kronos retraining, tick/depth replay and a causal exit-policy comparison were not completed in this pass.

Example research commands (from repository root, with the installed research environment and private paths):

```sh
PYTHONPATH=backend python ml/nse_research_archive.py "$ARCHIVE" "$ROSTER" --start 2026-06-25 --stop 2026-12-08
PYTHONPATH=backend python ml/peer_rank_walk_forward.py "$ARCHIVE" --market nse --horizon 6 --train-days 30 --test-days 10
python ml/trade_forensics.py "$NSE_PAPER" "$NSE_INTRADAY" "$KRAKEN_PAPER" > "$PRIVATE_REPORT"
```

No forward candidate demonstrated repeatable positive expectancy. Do not promote one on these results.
