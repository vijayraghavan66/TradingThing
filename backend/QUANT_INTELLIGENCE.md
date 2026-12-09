# Quant intelligence: cross-sectional forward challenger

This experiment is paper-only. It has no broker mutation path, no access to live order credentials, and no authority over any existing ledger. Upstream candle and consensus stores are opened read-only. The separate private home holds the candidate rankings, forecast inbox, fills, exit deadlines, equity samples and one exclusive worker lock. No schema migration or restart is needed for existing workers.

## Forward experiment

At each eligible origin and horizon, use the first cohort with at least 20 sufficiently fresh matched tree-consensus forecasts and complete 13-bar close histories. Reject history gaps and mismatched anchors. The volatility-scaled forecast plus peer-relative strength forms a deterministic score. The peer median is not a market index or sector benchmark. Select up to five positive forecasts, screening for high short-window correlation with selected and observable held names. This is not learned ranking or an optimizer: the fixed correlation window is noisy, and missing history for held names makes the diversification check incomplete. Rankings are persisted separately from execution outcomes. The simulator retains the original expected return (not the ranking score), then independently prices it against a fresh delayed quote and the modeled full round-trip costs. It may reject all candidates. Cash, realized-loss limits, whole-share sizing, spread/depth gates, and held-first quote scheduling all apply. Weak forecasts can signal exits even if there are too few peers to rank entries. Forecast horizon and stop exits remain enabled when entries are paused. No paired replacement is performed by this book.

Launch the module `app.intel.cross_section` from `backend` under the existing Python environment with `--bars` pointing to the NSE learning DB, `--ensemble` pointing to the tree-consensus learning DB, and `--home` pointing to a separate owner-private runtime directory. Add `--entries` to allow virtual entries. Remove that flag and restart **only this sidecar** to pause new entries while preserving exit management. Use the same directory on future restarts. Do not copy runtime data into source control. `status.json` is a local probe, not a public API. A null equity sample means at least one position could not be marked at executable depth. Sampled drawdown is not tick-level drawdown. Capital utilization uses deployed entry cost over initial capital at sampled times. Zero fills do not establish zero expected loss or positive expectancy.

## Research and component decisions

| Project | Published license | Design reviewed / integration decision |
|---|---|---|
| Qlib | MIT | `TopkDropoutStrategy` separates rank and rebalance; use the idea for this lightweight isolated challenger rather than replacing Python services. Qlib dataset/benchmark integration is a separate dependency and data-validation decision. |
| NautilusTrader | LGPL-3.0 | Event-driven backtest, fill models and order lifecycle provide a reference. A parallel Rust/Python runtime is unnecessary until there are validated order-book recordings and a reason to migrate. |
| Freqtrade | GPL-3.0 | Follow its look-ahead audit principle: isolate what each timestamp can see. Do not vendor GPL code into this application. |
| HftBacktest | MIT | Distinguishes queue models and partial executions, and notes that replay cannot change the historical market. Defer queue simulation until synchronized depth and trades are captured. |
| QuantConnect Lean | Apache-2.0 | Isolates fee models from signals. Keep the local market/product cost boundary; no C# runtime introduced. |
| FinRL | MIT | Stock environment steps an allocation policy with transaction costs. Evaluate RL separately only after establishing strong deterministic baselines and genuinely independent test periods. |

No upstream source was copied or dependency imported. `ml/cross_section_audit.py` replays genuine recorded publication times from read-only stores. It compares the shortlisted candle returns to an equal-weight peer reference over matched, fully settled cohorts and to cash (zero). The peer reference is not a buy-and-hold account, and neither candle series represents executable P&L. The audit is retrospective, not an independent holdout, and is limited by vendor revisions, incomplete point-in-time universe membership and unverified corporate-action adjustments. Keep an untouched date range before fitting a ranker or tuning the score. Settlement uses the exact constituent version, symbol and origin and is distinct from realized trading P&L.

## Broker and additional markets

The Upstox brokerage endpoint is a read-only estimate. It excludes the DP fee from the reported total, and account-specific brokerage may differ from the simulator's conservative tariff. An authenticated read-only spot check returned itemized delivery and intraday estimates; it was not an order or a contract note. Do not overwrite old fees or globally reduce execution costs from a single sample. BSE still needs effective-dated, verified scrip-group fees and a BSE-native simulated entry/exit acceptance. The published Upstox US Stocks beta documents orders, holdings, funds, charges and session endpoints under `/v2/us`; market quotes and tick streaming are on its roadmap. It is not currently a verified executable US quote feed. No new venue or live order route is enabled.

## December 9, 2026 acceptance snapshot (after NSE close)

`com.papertrading.nse-cross-section` started with entries enabled against a new ₹100,000 book. Startup and ledger integrity checks passed; the exchange was closed, so no live ranking, quote, or fill was claimed. The existing backend, NSE, ensemble, rotation/intraday and collector processes were not restarted. Fixture tests exercised ranking, correlation rejection, gap rejection, delayed entry and exit, net fee accounting, candle settlement, and an exit signal despite too few peers to rank entries.

The same-day retrospective audit identified 38 cohorts, 186 shortlisted names across cohorts, and 176 shortlist observations with candle settlements. Only 31 cohorts had complete matched outcomes. Their average shortlisted gross return was −1.00 bp versus −0.54 bp for equal-weight peers and 0 for cash, before any costs. The rule was not tuned to this result or promoted.

Private ledger results are intentionally not included in the repository. Combine independent books only for aggregate P&L reporting, not as if they shared one capital base. Neither the retrospective audit nor the new deployment establishes profitable net expectancy.

## Acceptance still open

- Observe a full market session with fresh rankings, quote service, entry rejections and any naturally eligible entry and exit in this new book. Do not backfill live orders from the replay.
- Compare independently funded forward books to cash and a timed, costed passive benchmark. Measure realized expectancy, profit factor and marked drawdown before selecting or promoting any version.
- Train a purged cross-sectional ranker, cost-target regression and downside/quantile outputs on longer independently partitioned point-in-time datasets. Sector mappings, corporate actions, market intelligence, additional strategy families, online retraining and automatic experimental promotion/rollback are not implemented by this checkpoint.
- Complete executable depth replay and evidence-driven queue/partial-fill modeling. Existing top-of-book depth limits are not order queue simulation.
- Live dispatch remains disabled. Production owner authorization, funds settlement, complete risk gating and regulatory readiness remain separate work; no real order or deposit is part of this experiment.
