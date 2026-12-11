# PaperTrade - December 11, 2026 completed-session runtime checkpoint

Captured 2026-12-11T20:40:21.002396+05:30. All times below are IST. Paper only; no real orders, deposits, risk-limit changes, ledger resets or backfilled fills.

This is today's observed execution audit, not a readiness report. Machine-readable evidence: [runtime-audit-2026-12-11.json](./runtime-audit-2026-12-11.json). Independent virtual books must not be summed as spendable capital.

## 1. Mission Control incident, correction and deployment

- Reproduced HTTP 500 directly at `127.0.0.1:8011/api/system/mission-control`; frontend on port 3000 was reachable but its Mission Control API also failed.
- Actual traceback: `mission_control()` -> `classify()` -> `book_rows()` at the former line 84, `equity=b['equity'] / scale`: `TypeError: unsupported operand type(s) for /: 'NoneType' and 'float'`.
- The producer intentionally emits null swing equity when holdings lack fresh executable marks. Four NSE swing books were unmarked after the session. This was a projection/null-handling bug, not a damaged ledger or a reason to value holdings at zero.
- Null equity/return is now preserved for swing, model and protection books. Known data-shape exceptions are isolated per worker, logged with traceback and exposed as unhealthy telemetry; unavailable/locked ledgers are returned in `ledger_errors` and counted. A missing benchmark portfolio is also explicit.
- Reconciliation found another projection bug: a dictionary overwrote previous model versions. Counts now sum every version: NSE intraday LightGBM has 18 fills / 9 closes, not 16 / 8. Completed experimental closes are 194, not 193.
- Historical swing schedule ticks are no longer counted as pending orders. All three swing workers have completed/closed plans; actual pending orders are zero, not three.
- Found and fixed an NSE hub restart blocker: its connection epoch reset to zero although session IDs 1-5 existed. It now resumes at persisted MAX(epoch); a simulated reconnect test proves that session 6 can be appended without overwriting history. Restarted the actual hub; health reports epoch 5, and all 5 sessions / 179,447 samples remain.
- Deployed by restarting only `com.papertrading.backend` and `com.papertrading.market-hub-nse`. The existing frontend build was not replaced. Backend source runs from PaperTradingWebapp; the deployed frontend runs from TradingThing-v2. Several older model workers run from TradingThing-coverage/v2. This multi-checkout layout is real, but the reproduced null arithmetic—not deployment routing—caused this 500.
- Actual deployed API on 8011, frontend on 3000 and same-origin API proxy now return HTTP 200. No ledger locks or missing schema fields were observed as the incident cause; all audited ledgers passed `PRAGMA quick_check`.
- Automated Chromium acceptance against `http://127.0.0.1:3000`: **23/23 passed**, including runtime counts, all 57 portfolio options, switching books, microstructure chart/history/rejections/learning, and pause/resume round trip with original state restored; no browser page errors. Backend focused regression suite: **36 passed**. Future NSE dates remain explicitly `calendar_unavailable` rather than fabricated; browser checks now accept that documented state.

## 2. Scheduled swing evaluations and actual fills

### Kraken, due 05:30

The evaluation was not wholly missed: persisted plans were created at **05:38:03.881**, using the December 9 signal origin required by the frozen two-day crypto alignment. Strategy target `[]`, state `complete`: no qualifying breakout under the fixed price-breakout/volume rule, so its $1,000 cash decision is legitimate. There were no entries, exits, holdings or fees.

The passive 12-pair basket and passive BTC control instead had non-empty targets and finished `window_closed` with **zero fills**. These are execution misses, not bearish/no-edge decisions. macOS power logs show sleep at 05:22:55, a brief maintenance wake 05:37:55-05:38:05, and the next wake at 05:53:05. The plan required a quote at/after creation + 5 seconds (05:38:08.881), after the machine had slept again; the allowed window ended 05:45. No per-symbol historical quote/rejection journal exists for these plans, so no additional specific depth rejection is invented.

### NSE trend, due 09:15

Plan created **09:15:48.608**, December 10 signal origin. Strategy completed all five intended entries by 09:16:16. No exits. Passive control filled 18/20 intended names, then `window_closed`; DIVISLAB and MARUTI remained unfilled. Its approximately INR 5,000 equal-weight budget cannot buy a whole share of those names (observed asks above INR 12,680 / 13,640 later in today's recorded session). This is whole-share sizing/cash drag, not a missing strategy evaluation. Exact opening rejection records are not persisted.

### NSE sector-relative v1, due 09:15

Plan created **09:16:41.056**, December 10 signal origin. Strategy completed all five entries at 09:16:49. No exits. The 65-name passive control filled 34 names and retained INR 55,929.50 cash; 31 targets remained unfilled at window close. The roughly INR 1,538 per-name budget, fees and whole-share constraint explain substantial cash drag; 30 of those names remained above that budget in the later recorded quotes. HCLTECH is near the boundary, so its exact failed opening attempt cannot be proven from the retained data. No fabricated rejection reason or retroactive fill was added.

### Persisted execution detail: swing-forward-nse
| Book | Plan created | Signal origin | State | Intended / held |
| --- | --- | --- | --- | --- |
| strategy | 2026-12-11 09:15:48 | 2026-12-10 | complete | 5 / 5 |
| passive | 2026-12-11 09:15:48 | 2026-12-10 | window_closed | 20 / 18 |

All recorded fills below are today's BUY entries and remain held; no SELL fills exist in these swing ledgers.

| Book | Symbol | Quantity | Fill price | Fee | Filled IST |
| --- | --- | --- | --- | --- | --- |
| strategy | ITC.NS | 66 | 300.45 | 47.15 | 2026-12-11 09:15:59 |
| strategy | SBIN.NS | 17 | 1123.99 | 46.29 | 2026-12-11 09:15:59 |
| strategy | DIVISLAB.NS | 1 | 12742.09 | 38.74 | 2026-12-11 09:15:59 |
| strategy | AXISBANK.NS | 14 | 1421.13 | 47.23 | 2026-12-11 09:15:59 |
| passive | ADANIPOWER.NS | 26 | 188.78 | 29.43 | 2026-12-11 09:15:59 |
| passive | AXISBANK.NS | 3 | 1421.13 | 28.67 | 2026-12-11 09:15:59 |
| passive | BHARTIARTL.NS | 2 | 1986.38 | 28.32 | 2026-12-11 09:15:59 |
| passive | HINDUNILVR.NS | 2 | 2214.52 | 28.86 | 2026-12-11 09:15:59 |
| passive | ICICIBANK.NS | 3 | 1653.48 | 29.50 | 2026-12-11 09:15:59 |
| passive | INFY.NS | 4 | 1219.73 | 29.40 | 2026-12-11 09:15:59 |
| passive | ITC.NS | 16 | 300.45 | 29.31 | 2026-12-11 09:15:59 |
| passive | LT.NS | 1 | 4098.14 | 28.47 | 2026-12-11 09:15:59 |
| passive | NTPC.NS | 15 | 313.37 | 29.19 | 2026-12-11 09:15:59 |
| passive | POWERGRID.NS | 18 | 263.40 | 29.23 | 2026-12-11 09:15:59 |
| passive | RELIANCE.NS | 3 | 1274.91 | 28.15 | 2026-12-11 09:15:59 |
| passive | SBIN.NS | 4 | 1123.99 | 28.94 | 2026-12-11 09:15:59 |
| passive | TATACONSUM.NS | 4 | 1131.80 | 28.98 | 2026-12-11 09:15:59 |
| passive | TCS.NS | 1 | 2691.74 | 26.80 | 2026-12-11 09:15:59 |
| passive | TITAN.NS | 1 | 4720.68 | 29.21 | 2026-12-11 09:15:59 |
| strategy | HDFCBANK.NS | 23 | 851.18 | 46.85 | 2026-12-11 09:16:16 |
| passive | HDFCBANK.NS | 5 | 853.78 | 28.67 | 2026-12-11 09:16:49 |
| passive | ONGC.NS | 22 | 219.65 | 29.34 | 2026-12-11 09:16:49 |
| passive | SUNPHARMA.NS | 2 | 1919.58 | 28.16 | 2026-12-11 09:17:15 |

Unfilled passive targets: DIVISLAB.NS, MARUTI.NS.

### Persisted execution detail: swing-forward-kraken
| Book | Plan created | Signal origin | State | Intended / held |
| --- | --- | --- | --- | --- |
| strategy | 2026-12-11 05:38:03 | 2026-12-09 | complete | 0 / 0 |
| passive | 2026-12-11 05:38:03 | 2026-12-09 | window_closed | 12 / 0 |
| passive_btc | 2026-12-11 05:38:03 | 2026-12-09 | window_closed | 1 / 0 |

Unfilled passive targets: ADAUSD, ATOMUSD, AVAXUSD, BCHUSD, DOGEUSD, DOTUSD, ETHUSD, LINKUSD, LTCUSD, SOLUSD, XBTUSD, XRPUSD.

Unfilled passive_btc targets: XBTUSD.

### Persisted execution detail: swing-forward-nse-sector-v1
| Book | Plan created | Signal origin | State | Intended / held |
| --- | --- | --- | --- | --- |
| strategy | 2026-12-11 09:16:41 | 2026-12-10 | complete | 5 / 5 |
| passive | 2026-12-11 09:16:41 | 2026-12-10 | window_closed | 65 / 34 |

All recorded fills below are today's BUY entries and remain held; no SELL fills exist in these swing ledgers.

| Book | Symbol | Quantity | Fill price | Fee | Filled IST |
| --- | --- | --- | --- | --- | --- |
| strategy | EICHERMOT.NS | 2 | 8249.36 | 43.20 | 2026-12-11 09:16:49 |
| strategy | DIVISLAB.NS | 1 | 12744.09 | 38.74 | 2026-12-11 09:16:49 |
| strategy | APOLLOHOSP.NS | 2 | 9322.97 | 45.75 | 2026-12-11 09:16:49 |
| strategy | BANKBARODA.NS | 67 | 293.64 | 46.97 | 2026-12-11 09:16:49 |
| strategy | MARUTI.NS | 1 | 13543.29 | 39.69 | 2026-12-11 09:16:49 |
| passive | ADANIPOWER.NS | 8 | 188.89 | 25.40 | 2026-12-11 09:16:49 |
| passive | AXISBANK.NS | 1 | 1423.04 | 25.29 | 2026-12-11 09:16:49 |
| passive | BAJFINANCE.NS | 1 | 1071.51 | 24.88 | 2026-12-11 09:16:49 |
| passive | BANKBARODA.NS | 5 | 293.64 | 25.35 | 2026-12-11 09:16:49 |
| passive | BPCL.NS | 5 | 300.05 | 25.39 | 2026-12-11 09:16:49 |
| passive | CANBK.NS | 11 | 135.19 | 25.37 | 2026-12-11 09:16:49 |
| passive | CIPLA.NS | 1 | 1490.64 | 25.37 | 2026-12-11 09:16:49 |
| passive | DABUR.NS | 3 | 396.80 | 25.02 | 2026-12-11 09:16:49 |
| passive | DRREDDY.NS | 1 | 1411.12 | 25.28 | 2026-12-11 09:16:49 |
| passive | GAIL.NS | 7 | 201.10 | 25.28 | 2026-12-11 09:16:49 |
| passive | GODREJCP.NS | 1 | 891.99 | 24.66 | 2026-12-11 09:16:49 |
| passive | HDFCBANK.NS | 1 | 853.78 | 24.62 | 2026-12-11 09:16:49 |
| passive | HINDALCO.NS | 1 | 896.10 | 24.67 | 2026-12-11 09:16:49 |
| passive | INDUSINDBK.NS | 1 | 966.45 | 24.75 | 2026-12-11 09:16:49 |
| passive | IOC.NS | 10 | 147.29 | 25.35 | 2026-12-11 09:16:49 |
| passive | ITC.NS | 5 | 301.01 | 25.39 | 2026-12-11 09:16:49 |
| passive | JINDALSTEL.NS | 1 | 1102.86 | 24.91 | 2026-12-11 09:16:49 |
| passive | JSWENERGY.NS | 3 | 466.30 | 25.27 | 2026-12-11 09:16:49 |
| passive | JSWSTEEL.NS | 1 | 1303.76 | 25.15 | 2026-12-11 09:16:49 |
| passive | KOTAKBANK.NS | 2 | 509.52 | 24.82 | 2026-12-11 09:16:49 |
| passive | NESTLEIND.NS | 1 | 1283.63 | 25.13 | 2026-12-11 09:16:49 |
| passive | NHPC.NS | 19 | 77.35 | 25.35 | 2026-12-11 09:16:49 |
| passive | NTPC.NS | 4 | 313.17 | 25.09 | 2026-12-11 09:16:49 |
| passive | ONGC.NS | 6 | 219.65 | 25.17 | 2026-12-11 09:16:49 |
| passive | POWERGRID.NS | 5 | 262.85 | 25.17 | 2026-12-11 09:16:49 |
| passive | RELIANCE.NS | 1 | 1278.82 | 25.12 | 2026-12-11 09:16:49 |
| passive | SBIN.NS | 1 | 1123.99 | 24.94 | 2026-12-11 09:16:49 |
| passive | TATACONSUM.NS | 1 | 1132.00 | 24.95 | 2026-12-11 09:16:49 |
| passive | TATAPOWER.NS | 4 | 322.34 | 25.14 | 2026-12-11 09:16:49 |
| passive | TATASTEEL.NS | 9 | 160.12 | 25.32 | 2026-12-11 09:16:49 |
| passive | TECHM.NS | 1 | 954.33 | 24.74 | 2026-12-11 09:16:49 |
| passive | VEDL.NS | 6 | 231.22 | 25.25 | 2026-12-11 09:16:49 |
| passive | WIPRO.NS | 7 | 198.17 | 25.25 | 2026-12-11 09:16:49 |
| passive | INFY.NS | 1 | 1212.52 | 25.04 | 2026-12-11 09:16:58 |

Unfilled passive targets: ABB.NS, APOLLOHOSP.NS, ASIANPAINT.NS, AUROPHARMA.NS, BAJAJ-AUTO.NS, BAJAJFINSV.NS, BHARTIARTL.NS, BRITANNIA.NS, COFORGE.NS, DIVISLAB.NS, DMART.NS, EICHERMOT.NS, GRASIM.NS, HCLTECH.NS, HEROMOTOCO.NS, HINDUNILVR.NS, ICICIBANK.NS, INDIGO.NS, LT.NS, M&M.NS, MANKIND.NS, MARUTI.NS, PERSISTENT.NS, PIDILITIND.NS, SIEMENS.NS, SUNPHARMA.NS, TCS.NS, TITAN.NS, TRENT.NS, TVSMOTOR.NS, ULTRACEMCO.NS.

## 3. NSE depth hub: actual session from 09:35

Read-only Upstox V3 full-depth hub, 65 symbols, configured start-after 09:35. First connection **2026-12-11 09:35:51**, first sample **2026-12-11 09:36:03**, last sample **2026-12-11 15:30:00**; **179,447 samples** retained.
| Epoch | Connected | Disconnected | Recorded reason |
| --- | --- | --- | --- |
| 1 | 2026-12-11 09:35:51 | 2026-12-11 09:48:16 | ConnectionClosedError: no close frame received or sent |
| 2 | 2026-12-11 09:48:39 | 2026-12-11 09:53:09 | ConnectionClosedError: no close frame received or sent |
| 3 | 2026-12-11 10:01:44 | 2026-12-11 14:25:08 | TimeoutError: no_fresh_updates_30s |
| 4 | 2026-12-11 15:12:05 | 2026-12-11 15:22:53 | ConnectionClosedError: no close frame received or sent |
| 5 | 2026-12-11 15:22:58 | 2026-12-11 15:30:00 | normal session close |

Actual sample gaps over 30 seconds (not merely socket uptime):

| Last sample before gap | Next sample | Gap seconds |
| --- | --- | --- |
| 2026-12-11T09:46:40+05:30 | 2026-12-11T09:48:39+05:30 | 119 |
| 2026-12-11T09:52:51+05:30 | 2026-12-11T10:01:45+05:30 | 534 |
| 2026-12-11T11:23:14+05:30 | 2026-12-11T15:12:06+05:30 | 13732 |
| 2026-12-11T15:12:11+05:30 | 2026-12-11T15:22:59+05:30 | 648 |

Mean sampled receive/exchange lag 0.441s; maximum 9.999s; 9,148 samples exceeded the 3s execution freshness threshold. The collector stores up to 10s-lag frames, but executable-quote validation rejects >3s. These are observations, not proof of executable fills. Current post-close disconnect/zero fresh quotes is expected; it does not prove uninterrupted daytime operation.


macOS power logs independently show clamshell sleep at 11:23:07/12; only short maintenance wakes followed at 11:27, 12:07, 13:24, 14:25 and 15:11, with full wake at 15:22:52. The machine booted again at 15:41:48. Today's missing intervals are therefore real infrastructure/session gaps. The application cannot reconstruct missed opportunities. No global power settings were changed on this shared machine; an always-awake execution host remains an operational requirement.

## 4. NSE short-duration experiments versus existing intraday models

**The new NSE 5s/15s/30s/60s/300s depth-based paper experiments were not enabled.** No such execution worker is registered/running; the hub is read-only and `app.marketdata.nse_research` is an offline read-only study. During this audit that study was run on today's stored observations without creating a cash ledger, position or order.

Existing separate **30-minute NSE intraday forecast books were enabled** (`--entries`, plus `--rotation-entries`); NSE model/ensemble/cross-section services also have entries enabled. These must not be confused with new depth-based short-duration execution.

Today's depth study at INR 50,000 notional (chronological 60/40 split; non-overlapping labels and connection-epoch guards):

| Horizon | Labels | Holdout | Directional accuracy | Gross edge bp | Modeled executable trades |
| --- | --- | --- | --- | --- | --- |
| 5s | 49657 | 19863 | 55.35% | 0.218 | 0 |
| 15s | 21289 | 8478 | 53.88% | 0.239 | 0 |
| 30s | 11810 | 4695 | 54.19% | 0.351 | 0 |
| 60s | 6182 | 2385 | 49.46% | -0.014 | 0 |
| 300s | 1231 | 352 | 45.22% | -0.510 | 0 |

Modeled fees alone are 12.88812 bp/round trip, plus observed spread (roughly 1.88-2.30 bp). All five horizons returned `no_cost_beating_signal`. These are retrospective research results, not actual trades or a claim that the session was continuously captured.

### Today's other model decisions, entries and execution misses

**NSE intraday**

| Model | Forecasts published today | First publication | Last publication |
| --- | --- | --- | --- |
| catboost | 17 | 2026-12-11 11:21:06 | 2026-12-11 15:29:29 |
| kronos-mlx | 9 | 2026-12-11 11:16:21 | 2026-12-11 15:29:30 |
| lightgbm | 17 | 2026-12-11 11:21:06 | 2026-12-11 15:29:29 |
| tree-consensus | 16 | 2026-12-11 11:21:06 | 2026-12-11 15:29:29 |

| Model | Action | Reason | Count today |
| --- | --- | --- | --- |
| catboost | HOLD | edge_below_cost_and_buffer | 4 |
| catboost | HOLD | negative_forecast_no_available_position | 5 |
| catboost | HOLD | session_closed_or_horizon_crosses_close | 7 |
| catboost | HOLD | stale_forecast | 1 |
| kronos-mlx | HOLD | edge_below_cost_and_buffer | 3 |
| kronos-mlx | HOLD | negative_forecast_no_available_position | 3 |
| kronos-mlx | HOLD | session_closed_or_horizon_crosses_close | 2 |
| kronos-mlx | HOLD | spread_or_depth | 1 |
| lightgbm | BUY | cost_clearing_forecast | 1 |
| lightgbm | EXIT_BLOCKED | no_fresh_delayed_exit_quote | 1 |
| lightgbm | EXIT_PENDING | horizon | 1 |
| lightgbm | HOLD | edge_below_cost_and_buffer | 1 |
| lightgbm | HOLD | negative_forecast_no_available_position | 8 |
| lightgbm | HOLD | session_closed_or_horizon_crosses_close | 6 |
| lightgbm | HOLD | stale_forecast | 1 |
| lightgbm | SELL | horizon | 1 |
| tree-consensus | HOLD | edge_below_cost_and_buffer | 2 |
| tree-consensus | HOLD | negative_forecast_no_available_position | 9 |
| tree-consensus | HOLD | session_closed_or_horizon_crosses_close | 5 |

| Model | Symbol | Side | Qty | Price | Fee | P&L on close | Time |
| --- | --- | --- | --- | --- | --- | --- | --- |
| lightgbm | BANCOINDIA.NS | BUY | 12 | 788.85 | 11.81 | unavailable | 2026-12-11 11:22:54 |
| lightgbm | BANCOINDIA.NS | SELL | 12 | 797.40 | 13.65 | 77.14 | 2026-12-11 15:11:59 |


**NSE model**

| Model | Forecasts published today | First publication | Last publication |
| --- | --- | --- | --- |
| catboost | 18 | 2026-12-11 11:21:06 | 2026-12-11 15:29:29 |
| kronos-mlx | 9 | 2026-12-11 11:16:21 | 2026-12-11 15:29:30 |
| lightgbm | 18 | 2026-12-11 11:21:06 | 2026-12-11 15:29:29 |

| Model | Action | Reason | Count today |
| --- | --- | --- | --- |
| catboost | HOLD | edge_below_cost_and_buffer | 4 |
| catboost | HOLD | negative_forecast_no_available_position | 6 |
| catboost | HOLD | session_closed_or_horizon_crosses_close | 7 |
| catboost | HOLD | stale_forecast | 1 |
| kronos-mlx | HOLD | edge_below_cost_and_buffer | 2 |
| kronos-mlx | HOLD | negative_forecast_no_available_position | 3 |
| kronos-mlx | HOLD | session_closed_or_horizon_crosses_close | 2 |
| kronos-mlx | HOLD | spread_or_depth | 2 |
| lightgbm | HOLD | edge_below_cost_and_buffer | 2 |
| lightgbm | HOLD | negative_forecast_no_available_position | 9 |
| lightgbm | HOLD | session_closed_or_horizon_crosses_close | 6 |
| lightgbm | HOLD | stale_forecast | 1 |


**NSE ensemble**

| Model | Forecasts published today | First publication | Last publication |
| --- | --- | --- | --- |
| tree-consensus | 17 | 2026-12-11 11:21:06 | 2026-12-11 15:29:29 |

| Model | Action | Reason | Count today |
| --- | --- | --- | --- |
| tree-consensus | HOLD | edge_below_cost_and_buffer | 2 |
| tree-consensus | HOLD | negative_forecast_no_available_position | 10 |
| tree-consensus | HOLD | session_closed_or_horizon_crosses_close | 5 |


**NSE cross-section**

No forecasts, execution events or fills today. Cross-section recorded 140 cash NAV samples but zero ranked peers: upstream consensus groups never reached the required 20 contemporaneous names (only 17 consensus publications total today). This is an insufficient-input/no-evaluation condition, not a measured cost-based cash decision.


**Kraken model**

| Model | Forecasts published today | First publication | Last publication |
| --- | --- | --- | --- |
| catboost | 242 | 2026-12-11 00:00:23 | 2026-12-11 20:35:59 |
| kronos-mlx | 22 | 2026-12-11 08:57:32 | 2026-12-11 20:36:00 |
| lightgbm | 242 | 2026-12-11 00:00:23 | 2026-12-11 20:35:59 |

| Model | Action | Reason | Count today |
| --- | --- | --- | --- |
| catboost | HOLD | edge_below_cost_and_buffer | 68 |
| catboost | HOLD | fresh_delayed_quote_unavailable | 2 |
| catboost | HOLD | negative_forecast_no_available_position | 148 |
| catboost | HOLD | spread_or_depth | 24 |
| kronos-mlx | HOLD | edge_below_cost_and_buffer | 4 |
| kronos-mlx | HOLD | negative_forecast_no_available_position | 15 |
| kronos-mlx | HOLD | spread_or_depth | 3 |
| lightgbm | HOLD | edge_below_cost_and_buffer | 55 |
| lightgbm | HOLD | fresh_delayed_quote_unavailable | 1 |
| lightgbm | HOLD | negative_forecast_no_available_position | 171 |
| lightgbm | HOLD | spread_or_depth | 15 |


The only new model-book round trip today was **12 BANCOINDIA shares in NSE intraday LightGBM**, BUY 788.85 at 11:22:54, SELL 797.40 at 15:11:59, net realized **INR +77.14**, fees **INR 25.46**. Forecast expiry was 11:50. Exit became pending on a maintenance wake and was explicitly blocked for lack of a fresh delayed quote; it eventually filled during the 15:11 wake. The late exit is an execution failure even though the eventual P&L was positive. No stale or candle-only price was substituted.

Only 1,986 NSE upstream bars across 64 names were retained today; tree-model publications occurred in the 11:00, 12:00 and 15:00 hours. A fresh, healthy post-reboot process must not be used to claim full-day evaluation coverage. Cost/negative-forecast rejections above are legitimate **where evaluations exist**; sleep gaps, stale forecasts, missing delayed quotes and the peer-cohort shortfall are separately identified failures or unavailable inputs.

### Profit-protection comparison books
These inherit benchmark holdings/cash and are independent virtual comparisons, not changes to the operational benchmark. Today's actual comparison exits:

| Policy | Symbol | Side | Qty | Price | Fee | Time |
| --- | --- | --- | --- | --- | --- | --- |
| atr | ITC.NS | SELL | 27 | 300.84 | 55.63 | 2026-12-11 10:40:28 |
| atr | HINDUNILVR.NS | SELL | 3 | 2200.39 | 54.05 | 2026-12-11 10:55:30 |
| momentum | ITC.NS | SELL | 27 | 300.84 | 55.63 | 2026-12-11 10:40:28 |
| momentum | HINDUNILVR.NS | SELL | 3 | 2195.8 | 54.04 | 2026-12-11 11:15:32 |

Hold/watermark/partial made no sales; rotation had no new trade today. ATR sold its final ITC and HINDUNILVR; momentum sold ITC and HINDUNILVR, retaining TCS. No comparison rebuys occurred.

## 5. All ten Kraken microstructure experiments

All ten are enabled, none paused. Each still has **USD 1,000 equity/cash, zero realized P&L, zero fees, zero actual fills, zero holdings**. Learning figures below are persisted accumulated progress as of this capture, not invented today-only deltas. A midnight learner snapshot is not available, so exact daily label increments cannot be reconstructed. Their gate requires 200 settled observations in the applicable state and positive expected net after maker+taker fees (65 bp), spread and buffer.

| Experiment | Settled labels | Ready / states | Best current obs / 200 | OOS accuracy (n) | Best expected net | Actual entries / exits | Eligible |
| --- | --- | --- | --- | --- | --- | --- | --- |
| scalp-5s | 53851 | 27 / 27 | 3758 / 200 | 53.60% (43444) | -0.7252% | 0 / 0 | False |
| scalp-15s | 19415 | 25 / 27 | 1591 / 200 | 51.44% (18163) | -0.7286% | 0 / 0 | False |
| scalp-30s | 9753 | 20 / 27 | 878 / 200 | 51.62% (9398) | -0.7239% | 0 / 0 | False |
| trade-1m | 4863 | 7 / 27 | 440 / 200 | 49.13% (4743) | -0.7243% | 0 / 0 | False |
| trade-5m | 976 | 0 / 27 | 82 / 200 | 49.46% (918) | -0.7425% | 0 / 0 | False |
| intraday-momentum-5m | 976 | 0 / 27 | 37 / 200 | 48.10% (923) | -0.8258% | 0 / 0 | False |
| intraday-meanrev-5m | 976 | 0 / 27 | 37 / 200 | 48.10% (923) | -0.8258% | 0 / 0 | False |
| swing-momentum-15m | 288 | 0 / 27 | 47 / 200 | 52.46% (244) | -0.7168% | 0 / 0 | False |
| swing-momentum-1h | 40 | 0 / 27 | 6 / 200 | 85.71% (21) | -1.0795% | 0 / 0 | False |
| swing-meanrev-1h | 40 | 0 / 27 | 6 / 200 | 85.71% (21) | -1.0795% | 0 / 0 | False |

| Experiment | Persisted rejection reasons (accumulated counts) |
| --- | --- |
| scalp-5s | edge_below_fees_spread_buffer x244514; state_under_sampled x33232; insufficient_feature_history x528 |
| scalp-15s | edge_below_fees_spread_buffer x196305; state_under_sampled x81585; insufficient_feature_history x528 |
| scalp-30s | state_under_sampled x146170; edge_below_fees_spread_buffer x131720; insufficient_feature_history x528 |
| trade-1m | state_under_sampled x216640; edge_below_fees_spread_buffer x61250; insufficient_feature_history x528 |
| trade-5m | state_under_sampled x276921; edge_below_fees_spread_buffer x969; insufficient_feature_history x528 |
| intraday-momentum-5m | state_under_sampled x37928; insufficient_feature_history x528 |
| intraday-meanrev-5m | state_under_sampled x45994; insufficient_feature_history x528 |
| swing-momentum-15m | state_under_sampled x29476; insufficient_feature_history x13071 |
| swing-momentum-1h | insufficient_feature_history x71568; state_under_sampled x8249 |
| swing-meanrev-1h | insufficient_feature_history x71568; state_under_sampled x38245 |

All ten have negative best current expected net. Short-horizon books have learned some/all states but do not clear costs; longer-horizon books remain under-sampled. Directional accuracy or a positive pre-cost t-stat alone is not tradable net edge. The two 1h books' tiny scored sample must not be represented as validated performance.

## 6. Every funded portfolio: reconciliation

57 dashboard options (benchmark plus 56 experimental/comparison books), plus the separate operational crypto book = **58 funded virtual books/comparisons**. Observation-only decision-time and entry-shadow journals have no cash/equity portfolio and are excluded. Equity is never summed across these independent books.

All currency values below are per-row INR or USD. `last 15:29` for the four NSE swing books means the latest observed executable liquidation checkpoint, **not a fresh post-close equity**; the live API correctly leaves those values null. Protection comparisons use the last completed-bar observation (15:20 bar, decision at 15:25:17), not a fresh quote. Other cash-only books have equity = cash.

| Portfolio | CCY | Equity / mark | Cash | Realized | Fees | Open positions | Fills |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Original operational (benchmark) | INR | 100,295.45 | 62,440.40 | -4.28 | 53.20 | 5 | 7 |
| Swing NSE trend / strategy | INR | 100,993.54 (last 15:29) | 8,621.16 | 0.00 | 226.26 | 5 | 5 |
| Swing NSE trend / passive | INR | 99,185.67 (last 15:29) | 20,520.78 | 0.00 | 518.63 | 18 | 18 |
| Swing Kraken breakout / strategy | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Swing Kraken breakout / passive | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Swing Kraken breakout / passive_btc | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Swing NSE sector-relative v1 / strategy | INR | 100,198.65 (last 15:29) | 18,679.73 | 0.00 | 214.35 | 5 | 5 |
| Swing NSE sector-relative v1 / passive | INR | 97,837.43 (last 15:29) | 55,929.50 | 0.00 | 853.88 | 34 | 34 |
| NSE intraday models / catboost | INR | 99,384.68 | 99,384.68 | -615.32 | 355.92 | 0 | 28 |
| NSE intraday models / kronos-mlx | INR | 99,842.20 | 99,842.20 | -157.80 | 76.86 | 0 | 6 |
| NSE intraday models / lightgbm | INR | 99,830.56 | 99,830.56 | -169.44 | 221.60 | 0 | 18 |
| NSE intraday models / tree-consensus | INR | 99,771.61 | 99,771.61 | -228.39 | 148.21 | 0 | 12 |
| NSE model paper / catboost | INR | 100,000.00 | 100,000.00 | 0.00 | 0.00 | 0 | 0 |
| NSE model paper / kronos-mlx | INR | 99,886.87 | 99,886.87 | -113.13 | 89.21 | 0 | 2 |
| NSE model paper / lightgbm | INR | 100,000.00 | 100,000.00 | 0.00 | 0.00 | 0 | 0 |
| NSE cross-section rotation / cross-sectional | INR | 100,000.00 | 100,000.00 | 0.00 | 0.00 | 0 | 0 |
| NSE ensemble / tree-consensus | INR | 100,000.00 | 100,000.00 | 0.00 | 0.00 | 0 | 0 |
| NSE profit protection / hold | INR | 100,306.65 (bar mark) | 62,440.40 | 0.00 | 0.00 | 5 | 0 |
| NSE profit protection / watermark | INR | 100,306.65 (bar mark) | 62,440.40 | 0.00 | 0.00 | 5 | 0 |
| NSE profit protection / atr | INR | 99,923.39 (bar mark) | 99,923.39 | -72.33 | 275.19 | 0 | 5 |
| NSE profit protection / partial | INR | 100,306.65 (bar mark) | 62,440.40 | 0.00 | 0.00 | 5 | 0 |
| NSE profit protection / momentum | INR | 99,899.91 (bar mark) | 91,969.41 | -509.46 | 219.69 | 1 | 4 |
| NSE profit protection / rotation | INR | 100,191.97 (bar mark) | 68,402.22 | -118.98 | 53.45 | 4 | 1 |
| Kraken microstructure / scalp-5s | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Kraken microstructure / scalp-15s | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Kraken microstructure / scalp-30s | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Kraken microstructure / trade-1m | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Kraken microstructure / trade-5m | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Kraken microstructure / intraday-momentum-5m | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Kraken microstructure / intraday-meanrev-5m | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Kraken microstructure / swing-momentum-15m | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Kraken microstructure / swing-momentum-1h | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Kraken microstructure / swing-meanrev-1h | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Legacy shadow / marketwide-crypto-v1-breakout | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Legacy shadow / marketwide-crypto-v1-mean_reversion | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Legacy shadow / marketwide-crypto-v1-momentum | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Legacy shadow / marketwide-nse-v2-rotation-10 | INR | 100,000.00 | 100,000.00 | 0.00 | 0.00 | 0 | 0 |
| Legacy shadow / marketwide-nse-v2-rotation-15 | INR | 100,000.00 | 100,000.00 | 0.00 | 0.00 | 0 | 0 |
| Legacy shadow / marketwide-nse-v2-rotation-20 | INR | 100,000.00 | 100,000.00 | 0.00 | 0.00 | 0 | 0 |
| Legacy shadow / marketwide-nse-v2-rotation-5 | INR | 100,000.00 | 100,000.00 | 0.00 | 0.00 | 0 | 0 |
| Legacy shadow / shadow-crypto-breakout | USD | 986.60 | 986.60 | -13.40 | 7.95 | 0 | 40 |
| Legacy shadow / shadow-crypto-det | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Legacy shadow / shadow-crypto-ema_rsi | USD | 1,000.00 | 1,000.00 | 0.00 | 0.00 | 0 | 0 |
| Legacy shadow / shadow-crypto-mean_reversion | USD | 968.99 | 968.99 | -31.01 | 17.88 | 0 | 90 |
| Legacy shadow / shadow-crypto-momentum | USD | 973.90 | 973.90 | -26.10 | 15.90 | 0 | 80 |
| Legacy shadow / shadow-nse-breakout | INR | 99,935.29 | 99,935.29 | -64.71 | 21.18 | 0 | 4 |
| Legacy shadow / shadow-nse-det | INR | 100,000.00 | 100,000.00 | 0.00 | 0.00 | 0 | 0 |
| Legacy shadow / shadow-nse-ema_rsi | INR | 100,000.00 | 100,000.00 | 0.00 | 0.00 | 0 | 0 |
| Legacy shadow / shadow-nse-mean_reversion | INR | 99,975.96 | 99,975.96 | -24.04 | 35.04 | 0 | 8 |
| Legacy shadow / shadow-nse-momentum | INR | 99,907.03 | 99,907.03 | -92.97 | 31.95 | 0 | 6 |
| NSE intraday rotation / marketwide-nse-v2-rotation-10 | INR | 100,048.95 | 100,048.95 | 48.95 | 92.30 | 0 | 2 |
| NSE intraday rotation / marketwide-nse-v2-rotation-15 | INR | 100,050.63 | 100,050.63 | 50.63 | 85.37 | 0 | 2 |
| NSE intraday rotation / marketwide-nse-v2-rotation-20 | INR | 100,022.05 | 100,022.05 | 22.05 | 81.95 | 0 | 2 |
| NSE intraday rotation / marketwide-nse-v2-rotation-5 | INR | 100,048.95 | 100,048.95 | 48.95 | 92.30 | 0 | 2 |
| Kraken model paper / catboost | USD | 993.99 | 993.99 | -6.01 | 7.58 | 0 | 38 |
| Kraken model paper / kronos-mlx | USD | 996.33 | 996.33 | -3.67 | 2.79 | 0 | 14 |
| Kraken model paper / lightgbm | USD | 996.43 | 996.43 | -3.57 | 2.79 | 0 | 14 |
| Operational crypto (legacy) | USD | 975.15 | 975.15 | -24.85 | 18.90 | 0 | 41 historical counter; 0 migration-ledger fills |


Reconciliation results and limitations:

- All three swing ledgers: initial capital + sum(fill cash deltas) = cash exactly; remaining entry costs + cash reconcile to initial capital because no exits occurred.
- All five model-ledger groups: cash and realized P&L reconcile exactly to persisted fills in integer microunits. All are flat now.
- Both legacy-shadow ledger groups: cash reconciles exactly for INR, within USD 0.000000027 for historical decimal crypto calculations; fee totals reconcile exactly. No trades occurred in either group today. Legacy decision retention is bounded, so retained decision counts are not all-day totals.
- All six protection books' cash reconciles exactly to seed cash and event proceeds. Their worker does not persist realized P&L. The table therefore derives **incremental realized since clone against inherited original entry cost basis**, including inherited entry costs allocated to sold shares, excluding the benchmark's pre-clone closed-trade loss. This is not realized versus the cohort's first mark. Their policy return baseline is INR 100,443.50, not newly funded INR 100,000.
- All ten microstructure ledgers preserve initial cash, no fills/positions/fees and their existing learner/OOS statistics.
- Original benchmark: INR 62,440.40 cash + INR 37,855.05 observed holdings = **INR 100,295.45**, and INR -4.28 realized + INR 299.73 unrealized = **INR +295.45 net**. Fees INR 51.46 entry + INR 1.74 exit = INR 53.20; 6 buys and 1 sell reconcile to 7 recorded trades and the five holdings listed below. Journal mark at 15:31:02 is an observed post-close publication, not a claim of a live tradable quote.
- Operational crypto: USD 975.15 cash/equity, USD -24.85 realized, USD 0 unrealized, USD 18.90 historical fees. Its historical counter is 41 but the later-migrated `crypto_fills` ledger contains **zero rows**. Current balance accounting reconciles, but full historical per-fill/fee verification is impossible; no old fills were synthesized.
- The previously generated `daily-2026-12-11.json` incorrectly called cash-only INR 62,440.40 total equity and reported 37.56% drawdown despite holdings. That old report is not reliable valuation evidence. This corrected checkpoint uses the valuation journal/live portfolio API and supersedes those figures; the original report was retained, not rewritten as fake historical evidence.

### Original benchmark holdings (unchanged)
| Symbol | Quantity | Average fill | Entry cost basis incl. fees |
| --- | --- | --- | --- |
| BHARTIARTL.NS | 3.0 | 2,024.25 | 6,080.80 |
| HINDUNILVR.NS | 3.0 | 2,156.55 | 6,478.23 |
| ITC.NS | 27.0 | 299.20 | 8,089.11 |
| RELIANCE.NS | 7.0 | 1,339.70 | 9,390.33 |
| TCS.NS | 3.0 | 2,502.30 | 7,516.85 |

Stored per-position current-price fields are stale; they must not be summed to replace the journal's marked aggregate.

### Protection holdings
| Policy | Remaining quantities |
| --- | --- |
| hold | BHARTIARTL.NS: 3, HINDUNILVR.NS: 3, ITC.NS: 27, RELIANCE.NS: 7, TCS.NS: 3 |
| watermark | BHARTIARTL.NS: 3, HINDUNILVR.NS: 3, ITC.NS: 27, RELIANCE.NS: 7, TCS.NS: 3 |
| atr | none |
| partial | BHARTIARTL.NS: 3, HINDUNILVR.NS: 3, ITC.NS: 27, RELIANCE.NS: 7, TCS.NS: 3 |
| momentum | TCS.NS: 3 |
| rotation | HINDUNILVR.NS: 3, ITC.NS: 27, RELIANCE.NS: 7, TCS.NS: 3 |

All other non-swing funded books are flat. Swing quantity/price detail is recorded in section 2 and the JSON.

## 7. Current runtime health and resources

At capture: **16/16 registered strategy/feed workers running; 16 healthy, 0 degraded, 0 unhealthy, 0 stopped** under the current freshness/error definition. There are 20 PaperTrade launchd services total (including backend/frontend/Ollama/preview), 5 scanning, 3 managing, 8 idle, zero evaluating, waiting, pending paper orders or training jobs; 87 independent open positions; 194 experimental completed closes. This health snapshot is **not** a retrospective all-day SLA.

One-second sampled system CPU **47.3%** across 10 logical CPUs. RAM **85.5%**, 2.32 GiB available of 16 GiB; platform-reported `vm.used` 7.87 GiB (macOS memory categories are not the same as total-minus-available). Swap **6.91/8.00 GiB (86.4%)**. Swap pressure is material; no unrelated process was killed and no global memory/power settings were altered.

| Worker | PID | Current health / phase | Sampled CPU % | RSS MiB |
| --- | --- | --- | --- | --- |
| swing-nse | 1762 | healthy / managing | 0.0 | 7.31 |
| swing-kraken | 1775 | healthy / scanning | 2.0 | 16.20 |
| swing-nse-sector-v1 | 1798 | healthy / managing | 0.0 | 6.89 |
| nse-intraday | 1787 | healthy / idle | 0.0 | 22.62 |
| nse-model | 1788 | healthy / idle | 0.0 | 8.11 |
| nse-cross-section | 1785 | healthy / idle | 0.0 | 6.33 |
| nse-ensemble | 1760 | healthy / idle | 0.0 | 7.56 |
| nse-profit-protection | 1768 | healthy / managing | 0.0 | 5.50 |
| decision-time-crypto | 1756 | healthy / scanning | 3.5 | 19.22 |
| decision-time-nse | 1753 | healthy / idle | 0.0 | 7.62 |
| decision-time-nse-stream | 1758 | healthy / idle | 0.0 | 6.16 |
| entry-shadow-crypto | 1755 | healthy / scanning | 3.5 | 18.33 |
| entry-shadow-nse | 1751 | healthy / idle | 0.0 | 6.69 |
| market-hub-kraken | 1750 | healthy / scanning | 9.5 | 27.92 |
| kraken-microstructure | 3413 | healthy / scanning | 2.0 | 31.77 |
| market-hub-nse | 48083 | healthy / idle | 0.1 | 14.59 |

Per-process CPU above uses a timed sample; the dashboard's initial non-blocking psutil CPU call can show 0 before a comparison interval. RSS is not additive on Apple unified memory.

## 8. Corrected checkpoint verdict

**Dashboard regression fixed and verified on the actual deployment. All tested runtime fixes are persistent source changes. Ledgers and learning statistics preserved.**

Legitimate cash: Kraken breakout strategy's empty target; evaluated model forecasts rejected for negative expected return/costs; all ten Kraken microstructure books' unprofitable or under-sampled states. Not legitimate cash decisions: Kraken passive control window misses, stale/unavailable execution quotes, absent cross-sectional peer cohort, unobserved sleep intervals and the late BANCOINDIA exit.

Remaining limitations are explicit: the Mac was asleep during market hours and the overnight execution window; exact unlogged historical rejection details and pre-migration crypto fills cannot be recovered; full historical fee reconstruction and a live post-restart NSE reconnect cannot be asserted after the market closed. The reconnect fix was verified in an isolated simulated connection and by preserved deployed state, not misrepresented as a new live market session. No real trading authorization or attempt occurred.
