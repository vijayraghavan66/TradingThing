# NSE event discovery: reserved-period replay

## Protocol

`ml/nse_event_study.py` uses daily OHLCV from the official Upstox archive collector. This run used 15,333 complete observations across 57 currently listed equities and 269 provider sessions from November 2023 through November 2024. None of these outcome dates overlaps the preceding swing study's source archive (December 2024 onward). This is independence of dates, not an effective-dated universe or prospective confirmation. Older sessions are corroborated across the common panel, not independently checked against a historical exchange calendar.

Eight fixed rules are evaluated once, after 65 sessions of warmup, over five successive 40-session blocks (February 5 to November 25, 2024). There is no fitted model or threshold search. Signals use completed daily data; gap rules use the session's close to confirm direction and do not enter at that morning's opening price. Fills use the following open, whole shares, five equal virtual capital sleeves, and a five-session exit at a later open; trades that would run past the fold boundary are not opened. Proceeds can be reinvested. Costs use the existing conservative NSE delivery model and 10/30/60 basis points of additional round-trip friction. Opening prints are price proxies, not observed bid/ask, available depth, or verified auction fills. Sizing uses contemporaneously available prices and caps spending to the sleeve and cash.

Sector proxies use static peer groups (and leave the stock out of its own comparison); market regime uses the sample basket rather than a tradeable index. Corporate action responses covered all 57 symbols. An effective date suppresses subsequent new signals on that stock, but does not adjust the price series, fix peer metrics, or credit dividends or adjust held shares. The exchange announcements page and historical endpoint did not return data in the probe. An official timestamped dissemination archive, verified timestamps/revisions and effective-dated identifiers are needed before testing earnings or announcements. Price and volume triggers are not verified catalysts; up-volume is not evidence of identifiable buyer accumulation.

## Results

Returns are chained from reset folds, not continuous simulated equity. Cash is 0%. A continuous cost-adjusted equal-weight passive basket was +2.56% at central costs (+2.39% under stress); its repeated fold liquidation comparator was −11.20% centrally. Both are shown because resetting can materially change benchmark results. Showing a gain relative to the resetting comparator alone is not a sufficient hurdle.

| Rule | Central net | Stress net | Positive central folds | Central closes |
|---|---:|---:|---:|---:|
| Unusual relative volume | −18.61% | −25.53% | 2/5 | 156 |
| Sector leadership change | −18.80% | −24.58% | 1/5 | 132 |
| Sector outperformance on weak days | −22.40% | −27.08% | 0/5 | 106 |
| Consolidation and volume breakout | −12.79% | −14.15% | 0/5 | 27 |
| Positive-gap continuation | −7.88% | −11.27% | 2/5 | 65 |
| Negative-gap reversal | −1.54% | −4.13% | 3/5 | 47 |
| Relative strength in recovery | −13.85% | −17.60% | 2/5 | 80 |
| Multi-day accumulation proxy | −23.91% | −30.48% | 1/5 | 173 |

Negative-gap reversal was closest (+0.21% at low friction); at central costs its average net result was −₹24.88 per close and its final block lost 7.14%. All rules failed to beat cash at central costs, so none was deployed. Do not retune on these dates and present them as fresh validation. The next useful independent study would require verified announcements or untouched future data with entry-time depth and actual quote-based costs, rather than testing more thresholds on these outcomes.

## Swing preflight — December 10, 2026

The three existing workers kept their PIDs and each journal passed its read-only SQLite quick check. No live plans or fills existed at the probe. Kraken's first scheduled window is December 11 00:00–00:15 UTC (05:30–05:45 IST), with inputs available under its extra daily lag. Both NSE workers are scheduled December 11 09:15–09:30 IST; they require the completed December 10 daily bars, not available at the midday check. The earlier-data previews ranked 11 NSE trend names and 12 NSE sector names; preview ranks are not orders or next-session decisions. The workers already retain plans, simulated fills and benchmark checkpoints in their private ledgers. Actual opening decisions, fills, and passive initialization remain future observations. No service was restarted or changed; broker health confirmed live mutations were disabled.

The CLI accepts a private archive created by `ml/nse_swing_archive.py`. Raw records and replay output remain local. Targeted tests cover causal signals, later fills, both-side charges, schedule boundaries and restart behavior.
