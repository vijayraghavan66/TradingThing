# December 11, 2026: runtime recovery and trading checkpoint

All times are IST unless specified. All balances and fills are **paper only**.
No orders, deposits, forced trades, historical resets or swing-rule changes were authorized or performed.
This supplements [the completed-session audit](runtime-audit-2026-12-11.md), not yesterday's readiness report.

## Incident and verified deployment

The actual HTTP 500 traceback was `mission_control -> classify -> book_rows`:
`TypeError: unsupported operand type(s) for /: 'NoneType' and 'float'`.
Closed-session swing books correctly had no fresh liquidation mark; their `equity=None`
was incorrectly divided by the monetary scale. Null valuation is now retained.
Malformed/nonfinite telemetry and unavailable/locked ledgers are isolated and reported,
not allowed to break the dashboard. Schedule history is no longer counted as pending
orders, and fills from all model versions are counted.

The actual API on 8011, frontend on 3000 and frontend's same-origin API proxy returned
HTTP 200. Chromium acceptance against **the deployed port 3000** passed **26/26**:
portfolio switching, counts, learning, history, pause/restore, frozen-book protection,
sleep guard, persistent sleep history and feed availability; no page errors.
The existing release directory was retained; a separately built and browser-tested
frontend release was selected through the launchd environment. The temporary preview
was stopped. No database or learning files were replaced.

## Sleep prevention and safe recovery

- Installed a PaperTrade-owned, RunAtLoad + KeepAlive user LaunchAgent.
- Its supervised `caffeinate -is -w <guard PID>` inhibits idle system sleep without
  requesting display wakefulness. Its actual PreventUserIdleSystemSleep and
  PreventSystemSleep assertions were observed in `pmset -g assertions`.
- An unrelated manually started display-blocking caffeinate process was left untouched.
  Thus PaperTrade allows display sleep, but cannot promise that another application's
  assertion will allow the display to sleep.
- Private SQLite journaling retains heartbeat/boot history, actual macOS sleep/wake
  facts, worker health, missed/late swing evaluations, expired entry windows,
  interrupted/overdue position management and delayed completed exits.
- `pmset` history enumeration initially exceeded a 10-second bound. It was moved out of
  the heartbeat's blocking path and successfully ingested actual sleep, full wake and
  maintenance-wake history. A monitoring gap alone is **not** labeled confirmed sleep.
- Feed statistics separate observed up/down seconds, closed sessions and unknown
  monitoring intervals. They start at installation; no historical uptime was invented.
- The monitor inspects trading ledgers read-only. Existing owners retain all session,
  expiry, quote-age, execution-delay and depth checks. An expired entry is not replayed.
  Overdue exits remain blocked without a fresh executable quote.
- Persistently stale loaded workers receive a rate-limited SIGTERM and recover via
  their existing KeepAlive agents. Unloaded services are not automatically enabled.
- Microstructure orders/known partial fills are now durably journaled. Queue priority is
  invalidated after time/feed discontinuity, restart and controlled shutdown. Known
  partial entries/exits are settled without inventing fills; remaining positions and
  their original deadlines survive. Post-expiry prints cannot fill an order.
- Transient features and unfinished labels are discarded across unobservable gaps;
  settled learning and OOS statistics are not reset. Completed tick learning, orders
  and fills now share one fully synchronous WAL commit.

**Limits:** idle sleep prevention applies on battery; the system-sleep assertion applies
on AC. Closed-lid sleep, explicit sleep, logout, shutdown, depleted battery and power
loss can still interrupt execution. A user LaunchAgent recovers after reboot **at user
login/FileVault unlock**, not before. A stopped guard can itself be detected as stale
by Mission Control; no program on a sleeping host can provide continuous monitoring.

### Recovery verification, and what was not tested

- Actual graceful SIGTERM/KeepAlive recovery of the guard, backend and microstructure
  owner was verified. The guard reacquired its assertion.
- All **270** previously persisted microstructure states were retained. Every state
  count and OOS sample/hit count was nondecreasing across restart.
  The first measured total progressed from **105,462 to 105,607** settled labels.
- Actual fills remained **zero**, positions **zero**, and all ten independent books
  retained **$1,000 cash, $0 realized P&L and $0 fees**.
- Disposable regressions cover restart/unclean-close transaction recovery, partial
  fills, expired prints, unknown queue cancellation, boot changes, heartbeat gaps,
  read-only reconciliation, missed schedules and feed unknown-time accounting.
- The unchanged deployed model owner's lifecycle/restart tests passed **6/6**.
  The unchanged deployed swing owner's tests passed **10/10**, including an overdue exit
  after restart while the expired rebalance entry remains prohibited.
- Recovery/dashboard/depth regressions passed **47/47**; actual frontend production
  build and TypeScript validation passed.
- **Physical system sleep and reboot were not forced on this shared machine.**
  Simulated discontinuities, unclean ledger close and actual process recovery are not
  represented as a physical sleep/reboot acceptance test.

## Today's evaluation versus execution failures

| Evaluation | Actual result | Classification |
|---|---|---|
| Kraken 05:30 | Plan created 05:38:03.881. Strategy target empty; controls had targets but no entries | Strategy cash was legitimate. Control execution was missed, not a valid abstention |
| NSE trend 09:15 | Plan 09:15:48.608; five entries at 09:15:59.566 / 09:16:16.190 | Evaluation and execution occurred |
| NSE sector-relative 09:15 | Plan 09:16:41.056; five entries at 09:16:49.702 | Late evaluation, successful in-window execution |

Actual power records show sleep 05:22:55, maintenance wake 05:37:55, sleep
05:38:05 and wake 05:53:05. The Kraken plan's five-second execution delay ended
05:38:08.881, during sleep; its 05:45 entry deadline then expired.
The evaluations were therefore not all absent: **a late plan plus missed execution is
distinct from a missing evaluation**.

The confirmed NSE clamshell interruption ran from approximately 11:23 until full
wake 15:22:52, with intermittent maintenance wakes. BANCOINDIA's 12-share intraday
paper position was bought at 788.85 at 11:22:54, expired at 11:50 and sold at 797.40
at 15:11:59 after exit-quote blocking. Net realized P&L was +77.14 after 25.46 fees.
That profitable result does **not** make its delayed exit acceptable or on-time.
The durable observer now also records verifiable historical exit deadline overruns.

## Exact new NSE swing holdings and marks

The session is closed. **There is no current executable mark or current executable
net liquidation value for either portfolio.** The following are the exact ledger
quantities/entry prices and latest **stale, observed hub bids**, not invented live marks,
official closing prices or executed liquidation prices.

| Portfolio | Symbol | Shares | Entry price | Last observed bid | Bid receipt time |
|---|---|---:|---:|---:|---|
| Trend | AXISBANK | 14 | 1,421.13 | 1,465.20 | 15:29:59.304 |
| Trend | DIVISLAB | 1 | 12,742.09 | 12,700.00 | 15:30:00.128 |
| Trend | HDFCBANK | 23 | 851.18 | 871.35 | 15:29:59.822 |
| Trend | ITC | 66 | 300.45 | 305.50 | 15:29:55.897 |
| Trend | SBIN | 17 | 1,123.99 | 1,138.50 | 15:29:59.304 |
| Sector-relative v1 | APOLLOHOSP | 2 | 9,322.97 | 9,352.00 | 15:29:59.596 |
| Sector-relative v1 | BANKBARODA | 67 | 293.64 | 300.00 | 15:29:59.822 |
| Sector-relative v1 | DIVISLAB | 1 | 12,744.09 | 12,700.00 | 15:30:00.128 |
| Sector-relative v1 | EICHERMOT | 2 | 8,249.36 | 8,328.00 | 15:29:58.393 |
| Sector-relative v1 | MARUTI | 1 | 13,543.29 | 13,735.00 | 15:29:58.817 |

All amounts below are INR. Each portfolio has five entries, five open positions,
zero exits and zero realized P&L.

| Portfolio | Cash | Entry fees paid | Last authoritative worker NLV (15:29 minute) | Later historical hub-only NLV proxy |
|---|---:|---:|---:|---:|
| Trend | 8,621.16 | 226.26 | **100,993.54** | 100,952.14 at 15:29:54.794 |
| Sector-relative v1 | 18,679.73 | 214.35 | **100,198.65** | 100,131.00 at 15:29:59.992 |

The later proxies use the most recent **common valid historical valuation frame**
with every holding's quote <=15 seconds old, exchange lag <=3 seconds and sufficient
displayed top-level depth. They use the existing swing policy: bid less 15 bp,
NSE price rounded down to cents, and conservative delivery sell fees. They are
not the worker's own checkpoint, a new fill, or a fresh post-close valuation.
In particular, the very last AXISBANK snapshot has only seven shares at its top bid,
insufficient to liquidate 14 shares there. Five-level aggregate depth does not supply
the missing execution prices. The simultaneous trend proxy therefore uses an earlier frame.

The original benchmark remains at its last observed **100,295.45**, with five positions
and seven recorded trades. The complete independent-book reconciliation and control
holdings remain in the companion audit; independent virtual capital is never summed.

## NSE depth validation: what 179,447 samples support

- Preserved all **179,447 samples**, **65 symbols**, and all five connection sessions.
  The first socket connected 09:35:51; samples run 09:36:03 through 15:30:00.
- No crossed/invalid BBO or nonpositive top-level sizes in the persisted sample count.
  **9,148 samples (5.10%)** have exchange-frame lag above three seconds.
- All-symbol observation holes were approximately **119 s, 534 s, 13,732 s and 648 s**.
  A connection being nominally open did not mean continuous usable data.
- The hub restart collision was fixed by resuming the highest persisted session epoch;
  earlier sessions and samples were not deleted.
- The corrected read-only study rejects internal gaps, not just mismatched endpoint
  epochs; rejects stale frames; purges overlapping training labels; assumes one-second
  decision latency; and requires whole-share capacity at both observed top levels.
- At INR 50,000 notional, baseline round-trip fees alone are **12.88812 bp**, before
  spread and the five-basis-point entry buffer.

| Horizon | Eligible nonoverlapping labels | Supported holdout labels | Gross directional edge (bp) | Cost-beating hypothetical candidates |
|---|---:|---:|---:|---:|
| 5 s | 7,384 | 2,907 | 0.176 | 0 |
| 15 s | 1,677 | 548 | 0.194 | 0 |
| 30 s | 416 | 25 | 0.967 | 0 |
| 60 s | 77 | None: no state with 30 training observations | N/A | Not estimable |
| 300 s | 0 | Insufficient continuity | N/A | Not estimable |

These are exploratory labels, not independent days, actual orders or executable P&L.
The 30-second holdout is especially small. Some samples describe sizes observed at an
instant, not liquidity guaranteed to remain after a hypothetical order arrives.
The dataset can support restricted signal/data-quality research and conservative
taker proxies, **not realistic maker/queue-fill certification**. There are no order IDs,
queue/cancellation messages, full persisted level prices, or reliable event ordering;
volume-delta "trades" are inferred, not a complete trade-by-trade tape.
No reliable queue position or profitable short-duration strategy is established.
**NSE short-duration paper execution remains disabled**; existing intraday forecast
models and all frozen swing experiments continue unchanged.

## All ten Kraken experiments: learning, not fabricated trades

Observed at approximately 22:19; learning continues. "Ready states" meet 200 settled
nonoverlapping observations; readiness alone does not clear fees/spread/buffer.
OOS signal counters are hypothetical predictions, not actual fills.

| Experiment | Settled labels | Ready states | Scored OOS | Directional accuracy | Actual entries/exits |
|---|---:|---:|---:|---:|---:|
| scalp-5s | 62,565 | 27 | 51,267 | 53.50% | 0 / 0 |
| scalp-15s | 22,536 | 27 | 21,209 | 51.17% | 0 / 0 |
| scalp-30s | 11,307 | 22 | 10,921 | 51.49% | 0 / 0 |
| trade-1m | 5,647 | 10 | 5,523 | 48.63% | 0 / 0 |
| trade-5m | 1,128 | 0 | 1,070 | 50.47% | 0 / 0 |
| intraday-momentum-5m | 1,128 | 0 | 1,075 | 49.12% | 0 / 0 |
| intraday-meanrev-5m | 1,128 | 0 | 1,075 | 49.12% | 0 / 0 |
| swing-momentum-15m | 344 | 0 | 300 | 51.67% | 0 / 0 |
| swing-momentum-1h | 56 | 0 | 35 | 71.43% | 0 / 0 |
| swing-meanrev-1h | 56 | 0 | 35 | 71.43% | 0 / 0 |

All ten: cash/equity $1,000 each, realized P&L $0, fees $0, zero positions.
Shorter books reject insufficient net edge; longer books remain undersampled.
No forced trades or minimum-activity target was introduced.

## Health, publication and remaining limitations

At the final deployment checks: **16/16 registered workers running and healthy**,
21 PaperTrade launchd services including the new guard, 57 dashboard portfolios,
87 positions, 194 experimental closes, zero pending orders, four explicitly unmarked
books, and no worker/ledger errors. The operational crypto book is separately audited:
there are 58 funded books/comparisons when it is included.

Resource snapshots varied: CPU 31-33%, RAM approximately 85-87% of 16 GiB, and
swap **8.66/9 GiB (96.2%)** at the holdings/depth capture. Swap pressure remains a
capacity risk, not a resolved issue or an excuse to label delayed execution healthy.
The post-change microstructure full-sync WAL commit median/p95 measured about
0.80/1.59 ms over the first 18 ticks; that short sample is not a long-run latency guarantee.

Publication uses the explicitly requested **separate full-source checkpoint branch**.
It exports the committed operational source baseline plus only these intended fixes,
not unrelated dirty research changes. Frontend manifests use the deployed checkout's
committed Next 16.5.1 dependency baseline, with its matching generated-type/JSX settings.
The sanitized publication snapshot also passed the 47 focused Python regressions and
its own production frontend build/type check. The worker host uses multiple existing checkouts;
this is not a claim that one repository branch independently installs all 16 agents.
No private ledgers, raw telemetry JSON, credentials, model artifacts, logs, personal
home-directory paths or backup databases are included. Public main is not replaced.
Physical sleep/reboot acceptance and a future complete live NSE session remain
unverified; today's recorded session and deployed browser checks are verified.
