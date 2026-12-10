# Swing forward operations — December 10, 2026

## Deployed changes

- The two NSE swing services now honor numeric `Retry-After` on HTTP 429 (minimum 60 seconds). While rate limited they keep their heartbeat and paper state but do not initiate quote or planning requests. An account-wide provider limit can still prevent a session plan; the opening window and data requirements are unchanged.
- A genuine HTTP 200 quote sample was rejected because provider timestamps were about 20 ms ahead of the local clock. Only the NSE swing callers opt in to a 250 ms tolerance. Accepted stamps are conservatively backdated by that tolerance, and the resulting age and existing trade freshness limits still apply. Other callers retain strict timestamp handling.
- The existing Strategies view now reads the paper ledgers through a localhost-only, read-only frontend endpoint (Node 22.13+). It distinguishes current marks from unavailable marks, shows realized P&L and fees, and displays recent fills and holdings. Passive swing books are labeled separately. The allowlist is host-specific to this deployment and takes no paths from requests.

## Acceptance before the opening windows

- Verified 27 local databases with read-only quick checks and foreign-key checks; made integrity-checked copies of all three live swing ledgers. The two NSE swing services were rolled one at a time against their original ledgers, with exclusive writer locks confirmed. The Kraken swing process and incumbent backend, research, and learning processes were not restarted.
- As of the December 10 midday check, Kraken breakout, NSE trend, and NSE sector-relative strength had 11, 20, and 65 fresh quotes respectively, and zero plans, fills, or positions. All three still had their original start markers and virtual cash.
- The December 11 windows are 05:30–05:45 IST for Kraken and 09:15–09:30 IST for both NSE strategies. Kraken's lagged signal panel was already available. Actual NSE opening plans still require fresh quotes, official December 10 bars, complete context and corporate-action checks. The prior-session sector preflight now invokes the actual sector rule.
- The deployed dashboard rendered 40 ledger views in headless Chrome: 36 strategy books and four passive benchmark books. The endpoint and browser showed unavailable marks rather than zero on open holdings lacking current executable valuation. Broker health confirmed `live_mutations=false`.
- 188 backend and targeted research tests, 21 frontend tests, TypeScript and the production build passed. Fixtures cover opening windows, cash-only decisions with passive initialization, delayed entry, queued exits, and reinvestment after recovery. These are not actual forward fills.

## Opening acceptance still pending

Read the original ledgers after each opening window. Distinguish a completed empty strategy plan (abstention) from no plan (input, quota or schedule failure), and confirm passive initialization separately. Reconcile fills, fees, balances and holdings; a zero-fill session is valid if nothing qualifies. No entry should be recreated after its window expires. An older lane may still lose its independent REST quote access during market-wide throttling; this release does not change its thresholds, shadow policies or worker deployment.

At the review snapshot, the decision-time journals had 4,486 settled Kraken labels, 135 settled NSE stream labels, and 111 settled NSE legacy observer labels. The chronological benchmark produced zero eligible folds on all three; no new model was fitted, staged or promoted.
