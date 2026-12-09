# PaperTrade 2.0 — broker preview

## Operating boundary

PaperTrade 1.0 runs unchanged. This is a separate localhost FastAPI service and does not open a paper ledger or provide models access to brokerage. Existing paper APIs retain their execution ownership. The new gateway has explicit mode dispatch and no fallback. The standalone service intentionally does not attach a paper adapter. There is **no live mutation transport or runtime option that enables it**. The Live view may read broker data only. A zero from the broker is shown as zero; missing, expired and unconfigured credentials never become a fabricated balance.

Upstox V3 sandbox placement, modification and cancellation use `api-sandbox.upstox.com`, the host and supported routes specified in the official Python SDK. Account reads and the OAuth code exchange use `api.upstox.com`. Redirects, environment-configured proxies and arbitrary host/path input are disabled for broker traffic. The sandbox audit is append-only at the application/SQLite level, not tamper-proof against the operating-system owner. An acknowledgement is not a fill. Ambiguous submissions are never retried automatically. Sandbox acknowledgement is not order-state reconciliation; unresolved orders need independent inspection. This preview does not infer sandbox fills from the real account.

## Owner configuration

From `backend/`, using the service's Python environment, run `python -m app.broker_oauth store owner-password` and use a unique, randomly generated password. No preset password is supplied. Then open `http://127.0.0.1:8012/` as `owner`. Do not reverse-proxy this service or expose it beyond loopback.

1. Generate an official sandbox token in the Upstox developer console. Store it with `python -m app.broker_oauth store sandbox-token`. Use only disposable sandbox orders. Inspect the acknowledgement and audit; if an outcome is unknown, do not blindly repeat it.
2. For read-only access to the actual account, register an OAuth app and redirect URI with Upstox. Store its secret with `python -m app.broker_oauth store oauth-client-secret`, then run `python -m app.broker_oauth authorize CLIENT_ID REGISTERED_REDIRECT_URI`. Follow the official login in your browser and paste the complete resulting callback into the hidden prompt. Verify the account and funds views yourself. The token is stored in a separate Keychain item and is not returned to the dashboard. Repeat authorization when needed. Don't paste the callback or tokens into chat or shell arguments.
3. The sandbox pause blocks subsequent placement and modification and leaves cancellation available. It cannot recall an already-dispatched request. To resume, remove `pause-sandbox-entries` in the private `~/Library/Application Support/PaperTrade2/` directory after independently checking outstanding sandbox orders.

Launchd template: `launchd/com.papertrading.broker-preview.plist`. Replace the placeholders with absolute Python, checkout backend, and private state paths. Keep the loopback bind, disabled access logs, and disabled proxy-header trust. No 1.0 service configuration changes are needed.

## Acceptance matrix

| Area | Preview status |
| --- | --- |
| Paper preservation | Existing paper routes and service processes unchanged; regression suite exercises isolated paper ledgers. |
| Sandbox | The deployed localhost service authenticated the owner and sent one official V3 limit-order placement, one modification and one cancellation using the owner-provisioned sandbox token. Upstox acknowledged all three with the same order identifier. The authenticated audit API exposed all six journal events (dispatch plus acknowledgement per action). No sandbox fill or final order-status reconciliation was inferred. Fixtures separately cover rejection, network ambiguity, duplicate suppression and restart persistence. |
| Live account | Official OAuth flow and fixed read routes implemented; owner authentication and actual funds not verified with Upstox. |
| Live mutations | No transport. Partial fills/reconciliation, funds reservation, market/session checks, static-IP and regulatory approval, exact order authorization and broker kill switch remain live-readiness blockers. No real order is authorized. |
| AI | Existing autonomous paper lanes unchanged. Live AI proposals, normalized risk/charges ticket, and routing into a unified production execution service are not included. |
| Research | No new forward profitability result; retain ₹2,000 average daily net as a research objective. |

## Local verification

The recovery point is tagged `papertrade-1.0-recovery`. The local private recovery manifest includes 25 SQLite snapshots verified with `integrity_check` and `foreign_key_check`, 44 artifact files, launch settings and the active checkout's uncommitted source. The SQLite copies were taken online per database, not as a single cross-database transaction. Do not publish the recovery directory or restore it over an active worker.

For the deployed unified dashboard and current account acceptance, see [Execution console](EXECUTION_CONSOLE.md). The original preview's backend suite passed 153 tests, including 10 broker-preview fixture cases. A headless Chrome smoke check loaded the deployed loopback health endpoint, and an unauthenticated account request returned 401. Authenticated headless Chrome loaded the deployed dashboard and rendered all three official sandbox acknowledgements using the audit control. The browser check was read-only; the lifecycle requests were made separately through the same localhost gateway. Real wallet retrieval remains unverified and requires separate owner OAuth configuration. A spot check of inherited dependency pins found advisories for older Starlette and python-multipart versions; this is not a clean dependency audit. The preview did not change the running paper environment or install python-multipart. Audit and update the distribution environment before live readiness review.

Official reference: [Upstox sandbox](https://upstox.com/developer/api-documentation/sandbox/), [V3 place](https://upstox.com/developer/api-documentation/v3/place-order/), [V3 modify](https://upstox.com/developer/api-documentation/v3/modify-order/), [V3 cancel](https://upstox.com/developer/api-documentation/v3/cancel-order/), [regulatory announcement](https://upstox.com/developer/api-documentation/announcements/algo-trading-circular/). Do not treat the sandbox tests as proof of regulatory compliance or live readiness.
