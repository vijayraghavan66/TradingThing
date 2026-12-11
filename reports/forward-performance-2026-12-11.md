# December 11: forward performance and medium-duration review

Evidence captured December 11, 2026, 22:59:41 IST, after deployment and acceptance.
Continuation of [checkpoint a8274b8](https://github.com/vijayraghavan66/TradingThing/commit/a8274b869c86903eacb4becde9915c5b030ba8fe).
This follow-up is deployed locally; it does not claim another GitHub publication.
All execution remains paper-only.

## What changed, and what did not

- Mission Control now compares the two NSE strategies with their actual passive
  books using existing ledger checkpoints. No new ledger, service or trading
  schedule was introduced.
- The operational USD portfolio is now included. Its legacy trade counter is
  not fabricated into fills. Summary exits now include the original NSE
  benchmark's one recorded sell, previously omitted from the aggregate.
- A standalone, read-only medium-duration diagnostic was added. Execution
  workers do not import it, and no new strategy was enabled.
- All 16 registered worker PIDs, the runtime guard PID and its assertion PID
  remained unchanged during deployment. Only the API and frontend were
  restarted. No swing rules, learning thresholds, controls or historical
  records were changed by this follow-up.

## First invested NSE session: actual controls, actual costs

All amounts below are INR. Each book began with its own 100,000; these are
independent virtual allocations, not available capital to aggregate.

Latest common recorded mark: **December 11, 15:29 IST**.

| Strategy | Strategy NLV estimate | Passive NLV estimate | Strategy net return | Passive net return | Excess, percentage points |
|---|---:|---:|---:|---:|---:|
| NSE trend | 100,993.54 | 99,185.67 | +0.99354% | -0.81433% | +1.80787 |
| NSE sector | 100,198.65 | 97,837.43 | +0.19865% | -2.16257% | +2.36122 |

These are **unrealized historical net-liquidation estimates, not realized
profits or current executable after-hours values**. Each source valuation
includes the frozen worker's bid, adverse slippage and delivery sell-fee policy.
Entry fees were already paid from cash. Estimated exit fees are not paid fees
and must not be deducted a second time from these NLVs.

| Book | Realized P&L | Unrealized liquidation component | Fees actually paid | Cash | Recorded buys / sells | Positions |
|---|---:|---:|---:|---:|---:|---:|
| Trend strategy | 0.00 | +993.54 | 226.26 | 8,621.16 | 5 / 0 | 5 |
| Trend passive | 0.00 | -814.33 | 518.63 | 20,520.78 | 18 / 0 | 18 |
| Sector strategy | 0.00 | +198.65 | 214.35 | 18,679.73 | 5 / 0 | 5 |
| Sector passive | 0.00 | -2,162.57 | 853.88 | 55,929.50 | 34 / 0 | 34 |

Strategy holdings and entry prices remain unchanged:

| Strategy | Holding | Quantity | Entry price, excluding fees |
|---|---|---:|---:|
| Trend | AXISBANK | 14 | 1,421.13 |
| Trend | DIVISLAB | 1 | 12,742.09 |
| Trend | HDFCBANK | 23 | 851.18 |
| Trend | ITC | 66 | 300.45 |
| Trend | SBIN | 17 | 1,123.99 |
| Sector | APOLLOHOSP | 2 | 9,322.97 |
| Sector | BANKBARODA | 67 | 293.64 |
| Sector | DIVISLAB | 1 | 12,744.09 |
| Sector | EICHERMOT | 2 | 8,249.36 |
| Sector | MARUTI | 1 | 13,543.29 |

The [runtime recovery report](runtime-recovery-2026-12-11.md) retains the
individual historical bid evidence and its different observation times. Those
marks must not be presented as live quotes or substituted into the paired
worker-checkpoint comparison above.

### Comparison limitations and continuing tracking

- December 10's cash-only initialization is excluded. December 11 is **one
  invested forward session**, not two sessions of demonstrated performance.
- There are 84 common recorded minutes for trend and 95 for sector after their
  first scheduled evaluation. This is not complete session coverage: the
  historical sleep/data gaps remain missing.
- Matching is exact on the stored minute bucket, not the underlying quote
  instant. Two valuations within one bucket can be almost a minute apart.
  Missing marks are never forward-filled or paired with another minute.
- Trend passive holds 18 of 20 intended symbols, with DIVISLAB and MARUTI
  unfilled. Sector passive holds 34 of 65; its 31 unfilled symbols and actual
  cash are expandable in Mission Control. Whole-share budgets, fees and expired
  entry windows were not bypassed to complete either basket.
- These are actual, partially invested controls, not fully invested index
  benchmarks. Different exposure and fee loads limit interpretation of excess
  return; this is not evidence of risk-adjusted alpha.
- Existing workers continue appending checkpoints. The read-only API displays
  the last common mark per recorded session, up to 90 displayed dates, without
  deleting older history. Realized P&L and paid fees remain current ledger
  fields; an unrealized component is withheld if subsequent fills would mix
  accounting periods.

## Additional medium-duration opportunities: completed investigation

Source: official public Kraken OHLC, BTC/USD, ETH/USD, SOL/USD, XRP/USD,
ADA/USD and LTC/USD. The immutable local capture contains 720 completed bars
per symbol at each of 30 minutes and 4 hours: 8,640 bars total. The provider's
current unfinished row was excluded. No account or order API was used.

Seven days of feature context leave usable entries from December 3 for the
shorter horizons and August 21 for the longer horizons. Short-horizon outcomes
end December 11; 72-hour outcomes end December 8. These different sample periods
are not directly comparable experiments.

Fixed long-only hypotheses, without fitting or threshold optimization:

- Momentum: previous 24-hour return above 1%, price above its seven-day mean.
- Pullback: previous 24-hour return below -3%, price above its seven-day mean.
- Breakout: close above the previous 24-hour high, volume above 1.5 times the
  previous 24-hour median.

Entry uses the open two bars after the signal bar, leaving a full extra bar of
delay after its close. Holding windows do not overlap within a symbol.
Gap-spanning windows are excluded. The early 60% / late 40% diagnostic uses a
clock boundary and purges outcomes crossing it. This is retrospective screening,
**not an untouched holdout, prospective confirmation or a portfolio backtest**.

Costs: 0.40% each side plus 10 basis points adverse friction each side;
stress uses 20 basis points each side. Base gross break-even is approximately
**1.005%**. Candle opens are proxies: no observed executable spread, depth,
latency or market-impact validation is available for these labels.

| Hold | All nonoverlapping labels | Mean absolute gross move, bp | Upward moves covering base costs |
|---|---:|---:|---:|
| 30 minutes | 762 | 62.33 | 8.53% |
| 2 hours | 378 | 108.48 | 16.67% |
| 6 hours | 162 | 173.47 | 30.86% |
| 12 hours | 810 | 166.84 | 23.95% |
| 24 hours | 504 | 268.31 | 29.17% |
| 72 hours | 198 | 460.99 | 33.84% |

Larger moves can mechanically exceed fees; selecting their direction and entry
time is the unresolved problem. Later-period means below are net basis points,
not percentage points; counts are labels, **not actual trades**.

| Hold | Unconditional later labels | Unconditional later mean | Momentum later labels / mean | Breakout later labels / mean |
|---|---:|---:|---:|---:|
| 30 minutes | 306 | -100.78 | 62 / -93.62 | 4 / -140.21 |
| 2 hours | 150 | -98.25 | 28 / -128.65 | 0 / unavailable |
| 6 hours | 60 | -90.26 | 13 / -152.33 | 2 / -72.56 |
| 12 hours | 324 | -101.35 | 45 / -141.87 | 21 / -134.38 |
| 24 hours | 198 | -205.21 | 27 / -280.96 | 4 / -104.76 |
| 72 hours | 78 | -264.64 | 7 / -141.78 | 3 / +359.68 |

The apparent 72-hour breakout exception is **three correlated assets on one
entry day**. Its stressed mean is +338.98 bp, but its earlier eight labels
averaged -192.91 bp. It is not a robust edge. Similarly, 72-hour momentum
reversed from +193.90 bp across 29 earlier labels to -141.78 bp across seven
later labels on just two days. The positive earlier 24-hour pullback had nine
labels and no later observations. No pullback horizon supplies convincing
later confirmation.

Conclusion: 6-72-hour movement is large enough to investigate, but **no new
cost-adjusted strategy was demonstrated**. These hypotheses remain research-only
candidates, not enabled workers or promised future profits. Existing forward
experiments continue without forced trades.

## Kraken learning and weekend continuity baseline

Between 22:52:03 and 22:59:41 IST, settled observations rose from 110,588 to
111,571; OOS-scored observations rose from 96,797 to 97,656. Every experiment's
counts were nondecreasing. Longer-horizon counts need not advance during this
approximately eight-minute interval.

| Experiment | Settled observations | OOS scored | Ready states | Actual entries / exits |
|---|---:|---:|---:|---:|
| scalp-5s | 65,977 | 54,219 | 27 | 0 / 0 |
| scalp-15s | 23,744 | 22,369 | 27 | 0 / 0 |
| scalp-30s | 11,907 | 11,502 | 23 | 0 / 0 |
| trade-1m | 5,935 | 5,808 | 11 | 0 / 0 |
| trade-5m | 1,184 | 1,126 | 0 | 0 / 0 |
| intraday-momentum-5m | 1,184 | 1,131 | 0 | 0 / 0 |
| intraday-meanrev-5m | 1,184 | 1,131 | 0 | 0 / 0 |
| swing-momentum-15m | 344 | 300 | 0 | 0 / 0 |
| swing-momentum-1h | 56 | 35 | 0 | 0 / 0 |
| swing-meanrev-1h | 56 | 35 | 0 | 0 / 0 |

Each of these ten books retains USD 1,000 cash/equity, no positions, zero fees
and zero realized P&L. All currently report entry-ineligible. Short-horizon
rejections include edge below fees/spread/buffer; longer-horizon books remain
under-sampled or need more uninterrupted feature context. Learning accuracy or
a pre-cost directional signal is not a cost-adjusted tradable edge.

The trade stream reports zero cursor gaps. However, the runtime journal
recorded microstructure health degrading at 22:52:06 and 22:52:32, recovering
at 22:52:21 and 22:52:46 without a PID change. The precise transient error was
not retained in those journal records; current telemetry is error-free.
Consequently, this report does **not** certify uninterrupted worker processing.

The existing guard and its owned `caffeinate -is` assertion remain active.
AC power was verified. PaperTrade's assertion permits display sleep; unrelated
applications' assertions were not changed. The guard reports 2,733.93 seconds
of observed Kraken feed availability, zero observed down time and zero unknown
time at this snapshot. This is approximately 10-second sampled observation,
not proof that no sub-sample outage occurred. NSE is correctly session-closed.
No new sleep/wake event was recorded during the deployment interval.

**The weekend is still in the future.** Its uninterrupted coverage cannot be
certified now. The existing persistent guard/journal remains enabled to retain
subsequent worker, feed and power transitions and monitoring gaps. Keep the host
powered with its lid open; explicit sleep, lid closure and power loss can still
suspend workers. Reboot recovery requires user login/FileVault unlock. No
physical sleep or reboot was forced on this shared machine.

Earlier late evaluations and expired passive entry windows remain recorded;
zero currently recorded missed evaluations does not turn failed executions into
successful cash decisions. Kraken swing's next displayed evaluation is
December 21 at 05:30 IST, not a daily weekend evaluation. The next NSE swing
date remains explicitly `calendar_unavailable`: the next 20-session schedule
requires verified calendar coverage beyond the available calendar.

## Deployed Mission Control and acceptance

- API port 8011 and actual frontend port 3000: HTTP 200.
- Frontend production build and TypeScript check passed. The accepted release
  is selected in the existing frontend LaunchAgent for subsequent login/reboot.
- **53 focused Python tests passed**: dashboard isolation/accounting/matching,
  runtime recovery, overnight/experiment behavior and medium-duration checks.
- **26/26 automated actual-browser checks passed on port 3000**, with no page
  errors. Acceptance ran in read-only mode: no pause/resume or trading toggles.
- 16/16 registered workers currently healthy; 21 loaded PaperTrade services;
  58 portfolios; 87 open positions; zero pending orders; zero worker/ledger
  errors; four intentionally unmarked portfolios after hours.
- 195 recorded exit fills across available books, including the original NSE
  benchmark's one exit. This is not a claim that partial exits are completed
  round trips or that missing legacy history has been reconstructed.
- Original benchmark preserved: NLV 100,295.45, cash 62,440.40, realized
  -4.28, unrealized +299.73, paid fees 53.20, five positions, seven fills.
- Operational USD book: cash/equity 975.15, realized -24.85, paid fees 18.90,
  no positions. Its legacy counter is 41 while reconstructed fill rows are
  zero; the discrepancy is disclosed, not erased or invented into trade rows.
- Shared-host sample: CPU 34.6% over one second; 16 GiB physical RAM, 85.7%
  reported utilization, 2.30 GiB available; swap used 9.59 GiB. Unified-memory
  process RSS is not additive. No unrelated process was stopped to improve
  these figures.

Temporary preview servers were stopped. Trading ledgers and raw runtime
evidence remain private and local; historical results were not reset.
