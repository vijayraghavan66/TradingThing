# Low-turnover strategy discovery — December 10, 2026

This is a read-only research checkpoint, not a paper rollout. It reads genuine market history, never reads or writes trading ledgers, and has no broker transport. No candidate passed the retrospective screen; no deployment or promotion was warranted.

## Hypotheses and references

- Moskowitz, Ooi and Pedersen, [Time Series Momentum](https://www.aqr.com/Insights/Research/Journal-Article/Time-Series-Momentum) (2012), motivates a volatility-scaled trend score; the paper's futures and horizons are not this cash-equity/spot implementation.
- Asness, Moskowitz and Pedersen, [Value and Momentum Everywhere](https://www.aqr.com/Insights/Research/Journal-Article/Value-and-Momentum-Everywhere) (2013), motivates cross-sectional selection; the replay does not claim to reproduce the paper's long-short or value portfolios.
- Additional fixed hypotheses: volume-confirmed 40-day highs, positive sector momentum for static peer groups, long-only residual reversal, low-volatility selection conditional on market trend, and a price/volume shock proxy. The reversal is not hedged statistical arbitrage. The event proxy is not an earnings or news strategy; there was no verified point-in-time announcement corpus. Low-volatility selection and equal sleeves with a retention band test turnover control, not a full covariance optimizer.
- Reviewed [Qlib TopkDropout and weight strategies](https://github.com/microsoft/qlib/blob/main/qlib/contrib/strategy/signal_strategy.py), [Lean equal-weight construction](https://github.com/QuantConnect/Lean/blob/master/Algorithm.Framework/Portfolio/EqualWeightingPortfolioConstructionModel.py), and [Zipline slippage](https://github.com/quantopian/zipline/blob/master/zipline/finance/slippage.py). Useful patterns are a retention band, separation of allocation from fills, and isolating impact assumptions. No upstream code or dependency was imported; the isolated replay is much smaller than embedding any of the engines.

## Data and protocol

NSE: 253,780 genuine Upstox five-minute inputs, 20 current-roster equities and 169 complete regular sessions from April 2 to December 8, 2026. A daily bar requires all 75 exact grid intervals for each symbol. The retained Upstox action response lists 33 dividends across the roster; the strategy suppresses a symbol's signals for the feature window after a reported action. It does not adjust prices or restore dividend cash, and cannot prove action history complete. Point-in-time membership, delistings and total-return reconstruction remain open. The NSE result is a price-return sensitivity study, not a market-wide result.

Kraken: 720 completed UTC daily observations per pair (8,640 total), 12 liquid-spot research pairs, December 20, 2024–December 9, 2026, from the official public OHLC endpoint. The open candle is excluded. A complete common panel is required. The roster has survivor/selection bias; results apply to this roster only.

Fixed hypotheses, no parameter search. Signals use daily closes and fill only at a later daily open: the next NSE session or an extra day after the Kraken close/open boundary. Each 25-session NSE or 90-day Kraken block starts with fresh virtual cash, applies the same lookback, and liquidates at the last open for comparability. The last two complete blocks are treated as confirmation blocks. The rule book separately compares cash, a costed equal-weight basket, and on Kraken costed BTC. Passive is measured both with fold-level resets and as a continuous hold over the same period; chained strategy results are not a continuous ledger. There is no fill on a future selected peak. Unused suffix dates are not part of the reported blocks and should not be recycled to tune the rules and claim independent evidence. Block separation does not make returns IID.

Costs: [Upstox charges](https://upstox.com/brokerage-charges/) via the existing delivery-accrual function for equity swings (whole shares, brokerage, STT, stamp duty, exchange/SEBI/GST and modeled sell DP). Matched same-session intraday charges are a different product and cannot be substituted for overnight holds. [Kraken spot](https://support.kraken.com/articles/360000526126-what-are-maker-and-taker-fees-) uses the existing 40 bp taker assumption per side; no unverified volume discount or maker-fill credit. On both markets, add 10/30/60 bp round-trip adverse price friction in separate runs. These are open-candle price scenarios, not measured depth or guaranteed executions. No margin, shorting, derivatives, leverage, or assumed broker funding. ETFs were not included: an ETF study requires verified fund-specific charges, distributions and point-in-time constituents rather than equity tariff substitution.

Retrospective eligibility requires at least five blocks and 25 closes, cash and cost-adjusted passive outperformance in >=75% of pre-confirmation blocks at central friction, strict outperformance in both confirmation blocks at stressed friction, and positive aggregate stress results. Passing that screen alone would still require fresh-quote execution verification and independent prospective assessment. No inference claim is made from multiple correlated candidates or from a single positive aggregate.

## Central friction results

| Market / rule | Chained return | Closes | Positive blocks |
|---|---:|---:|---:|
| NSE trend | +1.365% | 16 | 2/4 |
| NSE relative strength | −1.350% | 6 | 0/4 |
| NSE sector | −1.598% | 12 | 1/4 |
| NSE breakout | −0.349% | 8 | 1/4 |
| NSE residual reversal | −0.776% | 5 | 0/4 |
| NSE low volatility | −1.450% | 6 | 0/4 |
| NSE price/volume event proxy | −0.711% | 1 | 0/4 |
| Kraken trend | −39.528% | 55 | 3/7 |
| Kraken relative strength | −57.835% | 46 | 1/7 |
| Kraken breakout | +7.994% | 16 | 2/7 |
| Kraken residual reversal | −3.895% | 11 | 2/7 |
| Kraken low volatility | −51.586% | 51 | 2/7 |
| Kraken price/volume event proxy | 0% | 0 | 0/7 |

Cash: 0% in both. Continuous passive: NSE equal basket **+1.916%**, Kraken equal basket **−57.783%**, BTC **−30.133%**. Reset-at-fold passive: NSE basket −2.841%, Kraken basket −54.731%, BTC −27.564%.

NSE trend: ₹97.51 net per simulated close, 7/16 wins, 1.260 profit factor, 31.56% mean utilization and 3.05% worst within-fold marked drawdown. The last two central blocks returned −3.051% and +0.371%. With stressed costs the latter turned negative (−0.016%). The aggregate did not beat the continuous passive hold.

Kraken breakout: $5.10 net per simulated close, 7/16 wins, 1.572 profit factor, 6.25% mean utilization and 5.99% worst within-fold marked drawdown. At stressed costs the chained return remained +6.710%, but the seven central blocks were −2.396%, +8.384%, −1.260%, 0%, −1.007%, 0%, +4.441%. One confirmation block sat in cash and the other lagged BTC. Not repeatable forward evidence.

## Reproduction and status

Run `ml/swing_discovery.py` using the project backend on `PYTHONPATH`: use market `nse` with the private Upstox archive and `--actions` pointing at the local action snapshot; use market `kraken` with a private Kraken JSON archive (`--download` creates a new archive using official public daily OHLC). Keep output local. The report includes the archive digest and all costs/windows. Targeted research regressions: 16 passed. Existing workers and shadows were not restarted; broker health still reported `live_mutations: false`. No prospective trades or profitability claim. A useful next test is frozen-breakout confirmation on genuinely unseen data and executable quotes, plus an independently sourced, adjusted NSE panel, not retuning either lead on the blocks above.
