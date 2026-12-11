# December 11: first-session attribution, independent validation and Monday preparation

This continues [the forward review](forward-performance-2026-12-11.md) and
[checkpoint a8274b8](https://github.com/vijayraghavan66/TradingThing/commit/a8274b869c86903eacb4becde9915c5b030ba8fe).
All portfolios are paper-only. No frozen strategy, learning threshold, roster,
live cadence or entry/exit gate was changed. No forced trade or ledger reset was
performed.

## Why the first NSE trend session was positive

The frozen score is positive 21-session momentum divided by 21-session daily
return volatility, conditional on price being at or above its 63-session average.
It ranks candidates; **position sizing is not inverse-volatility risk parity**.
Five capital slots, whole shares and retention within the top seven govern
allocation and turnover.

Completed December 10 bars were re-fetched from the official daily-data provider
and combined with the earlier archive. The unchanged scorer reproduced the
actual December 11 target order exactly:

| Rank | Symbol | Prior 21-session momentum | Daily volatility | Momentum / volatility |
|---|---|---:|---:|---:|
| 1 | ITC | +8.00% | 1.406% | 5.689 |
| 2 | SBIN | +8.49% | 1.619% | 5.245 |
| 3 | DIVISLAB | +10.09% | 1.943% | 5.197 |
| 4 | AXISBANK | +8.64% | 1.861% | 4.646 |
| 5 | HDFCBANK | +7.00% | 1.596% | 4.385 |

All five were above their 63-session averages. This is a reconstruction using
later-retrieved completed bars and the archived action response, not proof that
the provider's original point-in-time payload was identical.

### Historical contribution cross-check

The worker retains aggregate minute-bucket NLV, not each constituent quote used
in that valuation. A separate cross-check therefore uses the last available
**common fresh, best-bid-size-sufficient depth frame** for all five holdings:
December 11, **15:25:04 IST**. It applies the unchanged 15 bp sell slippage,
down-cent price rounding and actual delivery sell-fee function.

| Holding | Estimated net contribution at that historical frame, INR |
|---|---:|
| AXISBANK | +505.32 |
| HDFCBANK | +325.86 |
| ITC | +237.15 |
| SBIN | +121.04 |
| DIVISLAB | -173.22 |
| Total | +1,016.15 |

The three banks accounted for 58.72% of initial capital at entry and approximately
94% of this proxy's net gain. The result was concentrated banking exposure,
not five independent successes. DIVISLAB detracted.

Bid-versus-original-entry-ask movement contributed +1,850.95 before 834.80 of
entry/sell slippage, actual entry fees and estimated exit fees. This illustrates
the economic requirement: a sufficiently large favorable price move can exceed
costs, but costs consumed a substantial part of that move.

The actual last common worker mark at **15:29 IST** remains **100,993.54**
versus actual passive **99,185.67**, or +1.80787 percentage points excess return.
The depth proxy is 22.61 higher than the worker NLV: that is an unreconciled
observation-time/source difference, **not additional profit**. The stricter
five-holding sector depth cross-check was only available at 10:30:30; it is
unsuitable for explaining the sector's closing NLV and is not substituted for it.

The trend passive control paid 518.63 in entry fees versus 226.26 for the
strategy, a 292.37 accounting difference. It held 18/20 targets and retained
20,520.78 cash; it is not a fully invested index. Different exposure, selection,
execution timing, paid fees and modeled liquidation fees all affect excess
return. They have not been isolated into a causal alpha estimate.

**Realized P&L is still zero.** One invested session does not establish a
durable edge, validate sector concentration, or explain the economic cause of
the underlying bank-price moves.

## Independent historical accounting, not an untouched holdout

A separate, read-only accounting engine was run on the existing official daily
archive: 65 equities, 502 common sessions, December 2024 through December 9,
2026. It reuses the unchanged score definitions but does not call either the
forward `Book` or the original historical replay's transaction implementation.

It independently accounts for whole shares, cent-rounded adverse opens, actual
delivery taxes/fees, cash, entry basis, realized exits and terminal liquidation.
The frozen 3,000 loss gate blocks new strategy entries without inventing a
stop-loss exit. Every fold asserts cash-to-realized-P&L reconciliation.

Three fixed universes were evaluated: original 20, expansion 45 and combined 65.
Six nonoverlapping folds span June 5, 2025 through December 9, 2026; the first
five contain 63 sessions and the last 61. Each fold starts an independent
synthetic 100,000 account. These research resets do not touch live ledgers.
Regimes use only the preceding 63-session basket return and volatility versus
the preceding 63-session window, not the fold's future result.

The central assumption is 30 bp round-trip adverse price friction, plus explicit
delivery costs. Stress is 60 bp plus the same fee model. Daily open prices are
proxies: observed spread, depth, opening gaps within the five-second execution
delay and provider availability are not simulated.

### Mean net return per independent fold

These are arithmetic means of six retrospective fold returns, **not chained
wealth, annualized forecasts or actual profits**.

| Universe | Trend 20-session, central | Trend, stressed | Sector 20-session, central | Sector, stressed |
|---|---:|---:|---:|---:|
| Original 20 | +0.8880% | +0.3897% | -0.1843% | -0.5710% |
| Expansion 45 | -2.0835% | -2.3787% | -0.7448% | -1.3717% |
| Combined 65 | -1.8625% | -2.4303% | +0.1901% | -0.4286% |

Core trend was positive and beat both cash and the price-only passive proxy in
only 3/6 folds. Expansion trend did so in 1/6. Combined sector did so in 3/6;
its small positive central average became negative under stress.

For the original 20-equity universe at central costs:

| Fold | Pre-entry regime | Trend return | Sector return |
|---|---|---:|---:|
| Jun 5-Sep 3, 2025 | Rising / higher volatility | -4.061% | -3.888% |
| Sep 4-Dec 4, 2025 | Rising / lower volatility | +4.179% | +2.605% |
| Dec 5, 2025-Mar 6, 2026 | Rising / lower volatility | +3.212% | -0.127% |
| Mar 9-Jun 11, 2026 | Falling / higher volatility | -0.289% | -1.224% |
| Jun 12-Sep 9, 2026 | Falling / higher volatility | +3.945% | +0.808% |
| Sep 10-Dec 9, 2026 | Rising / lower volatility | -1.658% | +0.719% |

Regime labels do not consistently predict success. In particular, a rising
market was not sufficient for trend profitability, and an isolated strong
falling-market fold is not evidence that the rule hedges bear markets.

### Lower-turnover sensitivity

A predeclared research-only 40-session cadence was compared with 20, without
changing the running workers:

- Core trend's central mean rose from +0.8880% to +0.9316%; stressed mean
  from +0.3897% to +0.5271%. Positive folds remained only 3/6.
- Core trend exits fell from 54 to 43 across the six synthetic folds; total
  paid fees fell from 6,074.61 to 4,824.27. Mean holding time rose from
  23.7 to 34.0 sessions.
- The result did not generalize: expansion trend's central mean was -2.2690%
  at 40 sessions, and combined sector worsened to -1.5185%.

Lower turnover can reduce costs, but does not create selection skill.
These results do not authorize a 40-session live strategy or a new worker.
The earlier six-asset Kraken 30-minute-to-72-hour study likewise supplies no
robust new cost-adjusted edge; its apparent three-day breakout success came
from three correlated assets on one entry day.

### Material historical-data limitations

- The present-day roster and illustrative sector membership are not
  effective-dated histories; survivorship and membership bias remain.
- This is independent accounting on previously available data, not independent
  strategy selection, a fresh untouched sample or confirmation of expected
  future performance.
- Known action dates mask subsequent signal context; held events are flagged,
  not silently adjusted or used to anticipate an exit.
- Core strategy folds cross ten dividends for trend and four for sector.
  Dividends are not credited, so these are price-only rather than total returns.
  Expansion/combined passive proxies additionally cross a split and a bonus.
  Their unadjusted wealth is **not a valid total-return benchmark**.
- Consequently, benchmark-beating counts are exploratory price-accounting
  comparisons, not certification of economic alpha. Verified adjusted prices,
  distributions and historical membership are prerequisites for stronger claims.

Conclusion: core trend remains worth observing forward. Neither broader trend
generalization nor sector robustness has been demonstrated. No frozen rule
should be changed based on the first successful session.

## Monday, December 14 operating preparation

The existing verified 2026 calendar reports Monday open **09:15-15:30 IST**,
Saturday closed, 09:14 Monday pre-open, 09:15 open and 15:30 closed. The next
session start is Monday at 09:15. No calendar or trading rule was altered.
An attempted fresh public holiday/timings cross-check returned HTTP 403 for
both routes; this readiness check therefore relies on the already verified,
bundled 2026 calendar, not a newly retrieved holiday circular.

Both NSE owners' actual scheduling function was evaluated read-only through
Monday's close. Its sole due entry remains December 11: **neither 20-session
swing strategy has a scheduled rebalance on Monday**. Both current strategy
plans are complete, both passive windows expired, and neither has an
`exit_pending` plan.

The unchanged owners will resume direct fresh-quote valuation during the next
open session. They do not contain a newly invented daily stop or Monday forced
liquidation. Existing target-removal/exit-pending management retains session,
quote freshness, size and delay gates. Expired Friday entries are not replayed.
Other existing intraday/model owners retain their own execution and exit rules.

The NSE depth hub retains its configured **09:35** session start. Swing owners
use their own direct quote path and are not dependent on that later research
hub start. Kraken research continues over the weekend; the frozen Kraken swing
rebalance is next due December 21, not daily.

The analytics credential successfully served the read-only market-data
reconstruction and its recorded expiry extends beyond Monday. This is not a
guarantee against later revocation, provider failure or rate limits. The next
20-session NSE rebalance extends beyond verified 2026 calendar coverage; Mission
Control correctly reports that future date unavailable. That is a later
calendar dependency, not a Monday closure.

## Continuity, visibility and power requirement

At the start of this follow-up, all 16 registered workers were healthy,
58 portfolios were selectable, 87 positions and 195 recorded exit fills were
reported, and ledger errors were empty. The sleep guard was fresh and active;
sampled Kraken feed availability had no recorded down/unknown interval.
The previous report retains the two brief microstructure health degradations;
they are not erased by a later healthy snapshot.

The existing user LaunchAgents, KeepAlive recovery and private runtime journal
remain enabled; no extra worker or monitoring service was added. Statistics
remain in their existing ledgers, not copied into replacement live stores.
Mission Control retains paired NSE performance, individual book accounting,
legacy-history warnings, worker health and learning progress. Unmarked
after-hours equity remains explicitly unavailable, not replaced with cash.

**Power requires operator attention:** during this follow-up the host changed
from AC to battery, at 85% with about four hours estimated remaining.
PaperTrade still owns its idle-sleep assertion, but it cannot prevent battery
depletion or guarantee system-sleep prevention on battery. Reconnect external
power and keep the lid open for the weekend. No software-only claim of
uninterrupted weekend operation is valid while that dependency is unmet.
Explicit sleep, shutdown, logout and FileVault login remain documented limits.

## Verified source publication

The checkpoint extends the existing recovery branch rather than rewriting main.
It includes the previously verified dashboard/recovery source, matched-forward
tracking, the medium-duration diagnostic, this review, and an isolated frozen
swing source/dependency bundle with provenance hashes.

The source bundle is separate because the running swing owners use a different
checkout from the operational API. Merging their backend modules blindly would
misrepresent the deployment. The bundle preserves that distinction and provides
research/test commands; it is not an instruction to start duplicate workers.

Credentials, keychain contents, runtime SQLite/WAL/SHM files, market-data
archives, raw telemetry, logs, backups, model artifacts and unrelated dirty
working-tree changes are excluded. Publication validation and final live
continuity results are recorded below after the checks complete.

### Completed verification, 23:37 IST

- All 16 worker PIDs remain unchanged and all 16 report healthy. Frozen
  owner/scorer hashes match their original source; no service was restarted
  for this follow-up.
- Kraken settled counts advanced from 114,672 to 117,191 and OOS-scored counts
  from 100,447 to 102,729. Every individual experiment's counters were
  nondecreasing. All ten microstructure books still have no actual fills or
  positions and retain their original cash and zero paid fees.
- Guard assertion and heartbeat remain active/fresh. Cumulative sampled Kraken
  availability is 5,012.72 seconds with zero observed down/unknown time.
  No new worker-health or sleep event was recorded during this follow-up.
- **53 operational/research regression tests and 18 exported frozen-owner/
  independent-accounting tests passed.** Re-running the full historical study
  from the exported bundle reproduced the original result file byte-for-byte.
- Production build and TypeScript checks passed on the exported frontend.
  **26/26 read-only browser checks passed on the actual port 3000 application,
  and independently 26/26 passed on the exported frontend against the live
  API.** The temporary exported-source preview was then stopped.
- All 274 staged source/documentation files passed the credential/private-path
  and runtime-file exclusion scan. The frozen backend dependency copies retain
  inherited whitespace to preserve source provenance; changed operational and
  new research files passed the whitespace check.
- Dependency installation reported 19 moderate advisories in the existing
  frontend dependency tree. No broad dependency upgrade or forced audit fix
  was performed as part of this trading/research checkpoint.
- At 23:37 the machine was **still on battery, 83%, approximately four hours
  estimated remaining**. Software preparation is verified, but power-dependent
  weekend continuity remains unresolved until external power is restored.
