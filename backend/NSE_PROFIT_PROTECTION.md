# NSE profit-protection research

The operational NSE portfolio remains the unchanged benchmark. The forward observer reads its ledger and the official candle store in SQLite read-only mode, takes a single snapshot of the existing basket and cash, and writes only to its own private research journal. It neither submits orders nor changes any paper account. The four entry shadow policies and the NSE decision-time stream are independent and unchanged.

## Fixed hypotheses

- **Hold:** same inherited basket and cash, no fills.
- **Portfolio high-watermark:** arm after a 0.50% marked gain from the start of the observation; signal when drawdown exceeds both 0.25% of starting equity and 35% of the gain. Full and one-time half exits use the same trigger.
- **Volatility-adjusted trailing exit:** exit below a symbol high by the greater of three 12-period intraday ATRs or 1% of its high. True range is computed from completed same-session bars, not across gaps or overnight.
- **Momentum deterioration:** require negative one-hour momentum and underperformance of the fixed basket; this is a relative filter, not a sector model.
- **Rotation and re-entry:** only the original universe, no leverage or new names. A candidate must clear discounted momentum, complete modeled switching costs and a 20 bp buffer. The observer requires quotes for both legs before simulating an atomic replacement, caps shares at the original sleeve size, and enforces a one-hour cooldown. A weak holding may be exited independently when all sleeves are occupied. This is not a calibrated expected-return model.

Historical decisions use completed bars, fill no earlier than a later same-session bar open, and apply the existing conservative delivery schedule, adverse slippage, and modeled 4/10/20 bp spreads. Historical depth is not known: the ₹25,000 per-symbol execution cap is a scenario assumption, not proof that depth existed. Marks are gross on retained holdings; actual simulated fills reduce cash by fees and friction. No end-of-window liquidation is forced. Missed upside is quantified as maximum marked equity lag against matched hold; turnover and fees track whipsaw burden. The replay starts after the last operational fill, then uses the exact inherited quantities. The archived basket study uses equal sleeve budgets and fixed parameters in 15 successive non-overlapping ten-session windows before the operational entry, excluding dates identified in the retained corporate-action snapshot. The basket is selected retrospectively and action coverage is incomplete; this is chronological testing, not proof of generalization or corporate-action-adjusted total return.

## Replay evidence

The December 8 journal peak was **₹101,189.40 at 11:31:49 IST**. The matched journal endpoint was **₹100,462.45 on December 10 at 10:51:58 IST**, within ₹0.05 of the reported mark. There were no intervening operational trades. The five-minute candle hold proxy was ₹100,467.55 at the endpoint. The December 8 valuation journal lacks afternoon observations; timestamped historical candles and journal observations are not interchangeable.

A hindsight-only full sale using the first subsequent complete basket opening prices (11:35 IST), a modeled 10 bp quoted spread and 5 bp adverse slippage would have left **₹100,851.84**, including **₹276.16** in fees. That retains **₹851.84** of the marked ₹1,189.40 peak gain (about 72%), or ₹389.39 more than the matched later observed mark. It is not an executable quote reconstruction, a threshold, or a policy result.

| Fixed policy | December episode vs. modeled hold | Earlier windows: mean vs. hold | Windows beating hold | Mean sampled drawdown |
|---|---:|---:|---:|---:|
| Hold | — | — | — | 1.150% |
| High-watermark | −₹32.42 | −₹346.15 | 0/15 | 1.149% |
| ATR trail | −₹436.06 | −₹487.06 | 6/15 | 0.529% |
| Half exit | −₹166.38 | −₹189.78 | 0/15 | 1.174% |
| Momentum deterioration | −₹615.03 | −₹615.51 | 4/15 | 0.765% |
| Rotation/re-entry | −₹154.12 | +₹10.86 | 7/15 | 0.984% |

The watermark and half-exit rules acted the next morning; the watermark lagged hold under all three spread assumptions. The ATR rule reduced sampled drawdown, but the episode's maximum lag versus hold was ₹934.85 and its earlier-window mean equity lag was ₹487.06 at the endpoint. The rotation proxy had 15 risk exits, zero replacement buys and ₹810.71 in fees over the earlier windows; the small average lift does not validate replacement or re-entry. No strategy was promoted.

## Forward verification and operation

The dedicated `com.papertrading.nse-profit-protection` launchd observer uses a separate mode-0700 research directory. It waits for official, same-session completed bars no more than 90 seconds old. If the shared collector lags, at most two bounded passes across the five original symbols per five-minute boundary can fetch official intraday candles. It logs matched marks and proposed actions. Only after a delay may a fresh observed bid/ask with sufficient displayed depth price a hypothetical fill. Pending signals can expire and are not carried over to the next session. State is persisted through an atomic private journal replacement and protected by a single-process lock. The original basket is not silently reseeded after a restart or operational change.

Run `ml/nse_protection_replay.py` with the operational ledger, official archive, current candle collector database, local corporate-action snapshot, target date, and optional UNIX `--until`; run `ml/nse_protection_forward.py` with the ledger, collector and a private research home (`--once` for diagnostics). Set `PYTHONPATH` to the backend and use the existing backend Python environment. Store reports locally, not in Git. At the December 10, 11:21 IST probe, the forward observer had recorded three genuine matched basket contexts. No rule signaled an action, so no quote checks or hypothetical fills occurred in this observer. Forward profitability and exit/rotation execution remain unverified.

The independent decision-time observer had reconciled 75 overlapping streamed bars against official history: 74 matched and one differed. It replaces provisional candles for future contexts without rewriting recorded decisions. Its journal held 107 decision-time samples: 11 had settled on executable quotes, 79 awaited exits, and 17 failed the entry check. The 11 settled probes averaged −52.15 bp net and one was positive. These probes are not trades from the profit-protection observer. The decision-time journal passed SQLite checks.
