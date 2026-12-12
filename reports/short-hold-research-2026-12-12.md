# December 12: independent NSE short-hold research and Kraken review

Continuation of published checkpoint `0e98455daea0c39bc7c994bc589ed87cc728e72c`.
Runtime snapshot: December 12, 2026, 09:15 IST. All execution remains paper-only.

## Decision

**No new short-hold strategy is sufficiently validated for worker enablement.**
The independent prototypes evaluate opportunities every trading session and
manage 1-, 3- or 5-session lots, but their cost-adjusted results do not establish
robust profitability. There is one sparse positive exception, disclosed below;
it is not a reliable daily trading opportunity.

Existing frozen swing strategies, Kraken workers, learning statistics, ledgers
and launch services were not changed or restarted. No trades were forced.

## Fixed hypotheses and accounting

The new research-only module is isolated in the published `frozen-swing` bundle.
It never calls a worker loop, order API, forward book or database writer.

| Hypothesis | Selection and management |
| --- | --- |
| Persistence | Positive 5- and 21-session returns, above the 20-session mean, at least three positive daily returns in the last five; rank 5-session momentum divided by 21-session volatility. |
| Sector-centered ranking | Center scores within illustrative sectors; require positive relative score and persistence; at most one position per known sector. Unclassified securities and sectors without peers are excluded. |
| Correlation-aware allocation | Persistence ranking, one position per known sector, trailing 63-session positive pair correlation at entry no greater than 0.70; inverse-volatility allocation capped at 25% per entry, with unused capital retained as cash. |
| Capital rotation | Persistence with an additional replacement-advantage gate covering incremental exit/entry fees, friction and a 20 bp buffer. Compare incumbent and replacement forecasts over the same horizon; position age alone must not create an apparent advantage. |

The first three hypotheses use every combination of holding limit 1/3/5 and
entry cadence 1/5/20 sessions: 27 cases. Rotation adds three 3-session cases,
for **30 fixed hypotheses**. Cadence gates new entries and rank rotation, not
daily evaluation or mandatory exits. Every model checks completed-close signal
invalidation and holding-limit exits each session. Holding limits apply per lot;
the same symbol can qualify again after an exit, incurring another round trip.

Features use the previous completed close. Sizing and fills use the next daily
open proxy, adversely rounded to cents. Whole-share budgets include conservative
NSE delivery fees, including the sell-side DP charge. The two friction scenarios
are 30 and 60 bp per round trip, **in addition to explicit fees**.

The deliberately uncalibrated forecast is previous 5-session return multiplied
by holding limit / 5. It must exceed estimated delivery round-trip cost plus
20 bp. For a 20,000 INR budget and a 100 INR quote, the base hurdle including
buffer is approximately 1.083%; this requires a previous five-session move of
about 5.413%, 1.804% or 1.083% for a 1-, 3- or 5-session hypothesis. This is a
filter, not evidence that the projected return will occur.

The existing 3,000 INR new-entry loss brake is reproduced: realized P&L at or
below -3,000, or liquidation NAV at or below 97,000, blocks new entries. It does
not force a loss liquidation. Incomplete terminal entry windows are purged; no
lot crosses a fold boundary. Every synthetic account starts with 100,000 INR.

## Independent chronological comparison

Input: completed Upstox daily archive, December 1, 2024 through December 9,
2026; 502 common rows per security. Universes: core 20, expansion 45 and
combined 65. Archive SHA-256:
`b1aeb2cd457f8e6362b6eef5a8b2ef9f8ff80bacd9532b1b5574cdf33af7d534`.
The archive and generated trade-level results remain private.

| Fold | Window | Role |
| --- | --- | --- |
| 1 | 2025-06-05 to 2025-09-03 | Earlier diagnostic |
| 2 | 2025-09-04 to 2025-12-04 | Earlier diagnostic |
| 3 | 2025-12-05 to 2026-03-06 | Earlier diagnostic |
| 4 | 2026-03-09 to 2026-06-11 | Earlier diagnostic |
| 5 | 2026-06-12 to 2026-09-09 | Later chronological validation |
| 6 | 2026-09-10 to 2026-12-09 | Later chronological validation |

The 30 cases plus unchanged frozen trend20, frozen sector20 and passive controls,
across three universes, six folds and two cost scenarios, produce **1,188 runs**.
These are independent synthetic accounts, not deployed trades. The archive was
previously inspected in other research: chronological separation is not untouched
confirmation. No parameters were fitted or retuned to improve the observed results.

### Core universe: 3-session holding, mean net return across six folds

Percentages are arithmetic means of fold returns, not annualized or compounded
performance. Each cell compares entry cadence 1 / 5 / 20 sessions.

| Hypothesis | Base costs: daily / weekly / 20-session | Stressed costs: daily / weekly / 20-session |
| --- | --- | --- |
| Persistence | -2.786% / -3.037% / -1.407% | -3.236% / -3.261% / -1.099% |
| Sector-centered | -3.565% / -1.931% / -0.889% | -4.242% / -2.519% / -0.897% |
| Correlation-aware | -3.354% / -2.416% / -0.785% | -3.926% / -2.751% / -0.844% |
| Rotation | -2.794% / -3.037% / -1.407% | -3.648% / -3.261% / -1.099% |

The unchanged frozen trend20 accounting control averages +0.888% at base costs
and +0.390% under stress; frozen sector20 averages -0.184% and -0.571%.
These are retrospective controls, not new forward profits or proof of robustness.
Their longer holdings differ from the new 1-5-session limits, so this is not a
pure causal experiment on rebalance frequency alone.

### Persistence: holding-period sensitivity, core universe, base costs

| Per-lot limit | Daily cadence | Weekly cadence | 20-session cadence |
| --- | --- | --- | --- |
| 1 session | -3.232% | -0.280% | -0.069% |
| 3 sessions | -2.786% | -3.037% | -1.407% |
| 5 sessions | -2.562% | -3.087% | -1.697% |

For 3-session persistence, six-fold entry counts are 190 / 103 / 36 and total
fees are 21,262.01 / 11,541.30 / 3,997.75 INR. These fees belong to six separate
synthetic accounts, not one live portfolio. Mean holding periods are approximately
2.08 / 2.49 / 2.36 sessions. Lower frequency reduces turnover but also spends
more time in cash; it does not automatically improve stock selection.
Stricter costs can occasionally reduce losses by rejecting different trades,
so stressed returns need not be monotonically lower.

### Generalization and the sparse exception

Base-cost mean daily / weekly 3-session persistence returns are -3.496% / -3.836%
in expansion and -3.712% / -4.279% in combined. Combined daily sector-centered,
correlation-aware and rotation returns are -3.664%, -3.563% and -3.529%.
The larger universes do not rescue these short-hold hypotheses.

No new core or expansion case has positive returns in both later stressed folds.
**Combined persistence, 1-session hold and 20-session entry cadence, is the
exception:** +0.37198% and +0.35093%, from only **one and five entries** respectively.
It also beats the computed passive price replay in those two folds, but that
combined passive crosses unadjusted corporate actions and is not a valid total-return
benchmark. This sparse exception neither generalizes across universes nor validates
a daily-entry strategy. No case combines adequately populated later folds,
cross-universe robustness and a credible after-cost benchmark advantage.

## Sector and correlation risk: do not confuse cash with diversification

For core daily 3-session cases, maximum single-sector gross exposure / liquidation
NAV is 78.04% for persistence, 21.25% for sector-centered and 26.99% for
correlation-aware. The 25% correlation allocation cap is an **entry cap**:
subsequent price drift can exceed it. The pair-correlation constraint is likewise
an entry check, not a perpetual guarantee.

Lower peak NAV exposure does not establish better diversification of invested
capital. Mean invested-sector HHI, averaged across folds and excluding all-cash
days, is approximately **0.566 / 0.631 / 0.579** respectively. The constrained
models often hold less capital or fewer positions; they do not improve this
conditional concentration measure. All-cash portfolios report unavailable HHI,
not an artificial diversification score of zero.

There are 3 / 11 / 14 unclassified securities in core / expansion / combined.
Classification is illustrative and static, not historical sector membership.
Centered scores and long-only sector caps are **not dollar-neutral or
market-neutral exposure**. Risk controls do not demonstrate positive economics.

## Kraken learning and actual trades

At 09:15 IST the ten microstructure books retain **198,764 settled observations**,
up from 196,705 at this follow-up's start. Per-book settled and prequential scored
counts are nondecreasing; statistics were not reset. Counts across books and
horizons are correlated and must not be treated as independent trade samples.

| Microstructure book | Settled observations | Actual entries / exits |
| --- | --- | --- |
| scalp-5s | 116,097 | 0 / 0 |
| scalp-15s | 42,920 | 0 / 0 |
| scalp-30s | 21,503 | 0 / 0 |
| trade-1m | 10,820 | 0 / 0 |
| trade-5m | 2,168 | 0 / 0 |
| intraday-momentum-5m | 2,168 | 0 / 0 |
| intraday-meanrev-5m | 2,168 | 0 / 0 |
| swing-momentum-15m | 664 | 0 / 0 |
| swing-momentum-1h | 128 | 0 / 0 |
| swing-meanrev-1h | 128 | 0 / 0 |

All ten remain at 1,000 USD each, with zero paid fees and no positions. This is
legitimate cash retention under the learning/cost gate, not proof of an execution
failure.

The audit enumerated **all** persisted learner states, applied the frozen
200-observation minimum and family direction filters, rather than relying on
Mission Control's count-prioritized `best_current`. No sufficiently sampled,
family-eligible state clears even the **zero-spread 70 bp fee-plus-buffer floor**.
Maximum gross state means for 5s / 15s / 30s / 1m / 5m are approximately
0.54 / 0.79 / 1.37 / 0.75 / 3.29 bp. Actual spread only increases the hurdle.
The other five books have no family-eligible state with 200 observations.

Each one-hour book has three prequential cost-clearing prediction labels, with
mean realized label net return **-5.35 bp**. These are insufficiently sampled,
shared/correlated labels, **not executed trades**.

Separately, the existing Kraken **model-paper catboost** book completed a real
paper LTC round trip: 1.30542635 units bought at 38.149065 USD and sold at
38.760610 USD, held approximately 22.58 minutes. Entry/exit fees were
0.199204 / 0.202397 USD; realized after-fee profit was **+0.396725 USD**.
It was an ordinary existing-worker trade, not a research label or forced order.

| Existing Kraken model-paper book | Cash = equity, USD | Realized P&L, USD | Paid fees, USD | Fills / exits | Open positions |
| --- | --- | --- | --- | --- | --- |
| catboost | 994.386617 | -5.613383 | 7.977608 | 40 / 20 | 0 |
| kronos-mlx | 996.331508 | -3.668492 | 2.785303 | 14 / 7 | 0 |
| lightgbm | 996.426067 | -3.573933 | 2.785700 | 14 / 7 | 0 |

The positive LTC trade does not validate aggregate model profitability. Fees are
already incorporated in realized P&L; do not subtract them a second time.

## Forward books, continuity and verification

The existing NSE matched-session estimates remain historical December 11 marks:
trend 100,993.54 INR versus passive 99,185.67; sector 100,198.65 versus 97,837.43.
Both strategies have zero realized P&L. These are liquidation estimates, not
realized profits or fresh Saturday quotes. See the
[forward review](forward-performance-2026-12-11.md) and
[weekend attribution](weekend-validation-2026-12-11.md).

- Actual API on port 8011 and frontend on port 3000 remain functional.
  Production read-only browser acceptance: **26/26 passed**, including all
  portfolio selectors, matched comparisons, trade history and learning panels.
- **16/16 workers healthy**, all worker PIDs and guard start unchanged during
  the follow-up; 58 portfolios, 87 open positions, 196 recorded exits, zero
  pending orders and no ledger errors. Four unmarked books remain explicitly
  unavailable rather than receiving fictitious cash valuations.
- The overnight journal records a **10.275-second Kraken feed outage** at
  07:26 and recovery, and a roughly 10-second swing-Kraken health degradation
  at 07:42 and recovery. No new recorded sleep/wake or missed-evaluation event
  occurred during this follow-up. Do not call the exchange feed uninterrupted.
- Guard assertion remains active with `-is`, allowing display sleep. Observed
  Kraken feed accounting at the snapshot: 39,653.02 seconds up, 10.275 seconds
  down, zero unknown; approximately 99.974% sampled availability. Sampling
  cannot exclude shorter outages. NSE is correctly not expected on Saturday.
- CPU snapshot: 36.3%; RAM 6.78 GiB / 76.6%. A subsequent host sample showed
  approximately **9.16 GiB swap used**, indicating substantial existing memory
  pressure. Research ran single-threaded at low priority; workers were not stopped.
- **Still on battery: 78%, discharging.** Idle-sleep inhibition does not prevent
  depletion, lid-close suspension, explicit sleep or power loss. External power
  and an open lid are needed for reliable weekend operation. Future continuity
  and physical sleep/reboot recovery have not been certified by forcing them.
- **25 focused/shared/frozen tests passed**. The rotation regression was
  reproduced before correcting its unequal-horizon comparison. Full output
  verification checked all 1,188 runs, per-lot holding bounds, daily evaluations,
  equal entry/exit counts and realized-P&L reconciliation. Actual orders from
  the research engine: zero; execution enabled: false.
  The exported bundle also passed all 25 tests and reproduced the complete
  1,188-run JSON output byte-for-byte.

## Material limitations and publication boundary

No dividends are credited and corporate actions are flagged, not economically
adjusted. Expansion/combined passive crosses a split and bonus; it is not a
valid total-return comparator. Current rosters and sectors introduce survivorship
and classification bias. Daily opens do not verify executable spread, depth,
five-second quote delays, impact or queue position. Multiple retrospective
hypotheses do not constitute confirmed alpha.

Only research source, focused tests, provenance and this aggregate report belong
in the checkpoint. No live ledger, learning database, raw archive, generated
trade-level results, model artifact, log, credential or private runtime path is
published. No new workers or production strategy modifications are included.
