# PaperTrade 2.0 execution console

## Deployment and boundaries

Paper remains the default at `http://localhost:3000/`. The Sandbox and Live navigation links lead to `/execution/console` on the same origin. The existing paper backend remains the sole owner of its ledgers. Next.js forwards the execution console, its script, and its separate API prefix to the broker service, which must bind `127.0.0.1:8012` with access logging and proxy-header trust disabled. Do not expose either service beyond loopback. The `owner` login uses the existing Keychain owner password. Do not forward real credentials or session data to a model.

Optionally set `PAPERTRADE_NSE_LEARNING` to the local NSE learner SQLite file in the broker LaunchAgent environment. The service uses a read-only SQLite connection and selects only recent, unexpired positive forecasts. Those forecasts are advisory, lack executable cost and downside estimates, and cannot generate an order. No database or environment files belong in Git.

The live account tab reads official V3 cash and buying power and V2 holdings, positions, orders and trades. The ordinary order and trade books cover the **current broker day**, not lifetime history. Buying power includes pledged margin; the cash preflight deliberately excludes it. Partial fills are derived from matching trade-book rows, never from acknowledgement. Reconciliation is a read-only projection; snapshot races or mismatches stay unresolved and cannot trigger replay.

The live limit-buy review records the exact draft and optional owner review receipt. Neither step authorizes submission. The cash preflight does **not** authorize or reserve money. Exact intent hashes, append-only reservation records, and restart persistence are implemented and fixture-tested in a disconnected local primitive. They are not a production funds ledger: reservations aren't released against broker executions and the primitive is not called by any live HTTP route. The separate sandbox gateway retains its prior official place/modify/cancel verification and persistent emergency pause. That pause does not cancel already-dispatched requests or affect other portfolios.

## Account and regulatory setup

Read-only OAuth is owner initiated from the backend environment with `python -m app.broker_oauth connect`. Register `http://127.0.0.1:8013/oauth/callback` exactly. Keychain stores the app credentials and token session; the dashboard shows scheduled expiry in IST, not the token. Reauthorize when expired or denied. No plaintext JSON configuration is needed.

For any future live release, verify the broker-reported IP registration against a fixed public outbound IP and confirm the applicable Algo App setup, `X-Algo-Name`, rate limits and eligibility in [Upstox’s regulatory guidance](https://upstox.com/developer/api-documentation/announcements/algo-trading-circular/). The readiness check reports registration without showing IP addresses; it does not certify the actual egress or compliance. Don't register localhost or a guessed public address. Changing registered IPs can invalidate tokens.

## Acceptance and remaining blockers

- Verified the connected account through Upstox: profile, cash/margin, holdings, positions, and broker-day orders and trades. A positive-value preflight failed locally on insufficient cash. No broker mutation was sent in this acceptance round.
- Authenticated Chrome loaded the console via `localhost:3000`, rendered real cash from Upstox and displayed the prior official sandbox acknowledgements. An unauthenticated request and an external-origin mutation were rejected. A new official sandbox order was not required or sent.
- Fixture tests cover cash versus pledge, reservation persistence and duplicate prevention, conflicting trade legs and partial execution, and expired advisory forecasts. Real partial fills were not observed.
- Next.js production dependency audit reported no known vulnerabilities at the check. This is not a full security review of inherited Python packages or the paper APIs.
- **Live writes are not implemented or configurable in this deployment.** Remaining go-live requirements include owner-confirmed, one-time exact order authorizations; fresh quote, session, instrument, cost, and full exposure/daily-loss validation; production funds reservation and transactional settlement; cross-session reconciliation; verified static egress and broker compliance; and acceptance of live emergency controls without performing real financial transactions. No AI may authorize an order.
- If rolling back, restore only the previous frontend and broker launch settings. Keep the sandbox journal and all paper ledgers in place. A local recovery copy of the sandbox journal and launch settings was verified before cutover.
