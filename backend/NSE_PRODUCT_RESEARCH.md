# NSE equity product-cost audit and research

Checked against the [Upstox tariff](https://upstox.com/brokerage-charges/) on December 9, 2026. Exchange charges from March 1, 2026 are 0.00307%, inclusive of IPFT; SEBI turnover fees are 0.00010%. The tariff lists 18% GST on taxable service charges. Broker STT rounding and intraday matching are illustrated in [Zerodha's STT note](https://support.zerodha.com/category/account-opening/charges-at-zerodha/statutory-and-exchange/articles/how-is-the-securities-transaction-tax-stt-calculated). This is a paper model, not a contract note or a claim about account-specific discounts.

## Four ZENTEC shares

Buy ₹2,070.04 × 4 = ₹8,280.16; sell ₹2,064.06 × 4 = ₹8,256.24. Prices already incorporate modeled slippage. The gross loss is ₹23.92. Do not add slippage to these recorded prices a second time.

| Model | Brokerage | STT | Buy stamp | Sell DP (before GST) | Total statutory and broker fees |
|---|---|---|---|---|---:|
| Booked conservative delivery | ₹20 per order | 0.1% each side, accrued without rupee rounding | 0.015% | ₹20 | ₹89.21 (₹33.44 buy / ₹55.77 sell) |
| Illustrative delivery with single-order STT rounding | ₹20 per order | ₹8 per side | 0.015% | ₹20 | ₹88.67 |
| Matched intraday, no broker square-off | Lower of 0.1% or ₹20 per order | ₹2, using average matched price and nearest rupee | 0.003% | None | ₹22.38 |

The exchange and SEBI charges plus applicable GST are included in all three totals. DP is normally assessed per scrip per day, not per sell order. The existing model book intentionally reserves the full delivery charge on each sale; do not use it to reproduce a multi-fill contract note. Where executions are netted as intraday or no demat debit occurs, the booked delivery estimate is not the correct product benchmark. Intraday rates must **not** be obtained simply by waiving DP from delivery. Any future live intraday simulator must model closing deadlines and unfilled exits; the illustrative matched round trip does not include broker auto-square-off, penalties, or an overnight conversion. ETF-specific levies and BSE scrip-group mapping are not certified by this calculation.

`app.intel.nse_equity_costs` centralizes the decimal tariff calculations. The existing NSE model simulator keeps its conservative delivery policy, so its booking and risk thresholds do not change. The ₹113.13 realized loss remains in the journal.

## Separate product research

`ml/nse_product_replay.py` tests predeclared momentum, relative-strength and reversion rules at 30/120/180 minutes and 1/3 regular sessions. It assumes cash-funded whole shares, one open research slot, ₹10,000 per entry, ₹100,000 starting capital, 5 bps half-spread proxy and 5 bps slippage per side, and a delayed intraday entry. Positions are closed by 15:15 IST in the intraday replay. The code uses the exchange calendar to avoid shortening overnight horizons across data gaps. `ml/nse_net_challenger.py` fits LightGBM and CatBoost to after-cost rupee outcomes rather than raw close returns and evaluates the minimum of both estimates as a consensus. Both tools read the learning database without writing or publishing predictions. Run with the backend calendar dependencies and `backend` on the module search path. Supply a verified equity-only symbol roster; the December 9 run selected NSE lot-one INE equity from Upstox metadata.

The research run used 271,571 completed candles across 219 symbols and one independent five-session test block (November 26–December 2) after ten training sessions. All eight product/horizon selections stayed in cash after comparing after-cost training results. Fixed 120-minute momentum lost ₹84.41 intraday and ₹682.21 under delivery charges (nine closes each). Fixed 180-minute intraday momentum made ₹200.64 across five closes, but lost in the training comparison. The three-session delivery result of ₹49.32 came from just one close.

The 120-minute model holdout covered 35,629 labeled rows and 174 stocks. Intraday: LightGBM −₹305.90 (3 replay closes), CatBoost −₹774.02 (8), consensus −₹59.67 (1). Delivery: CatBoost −₹970.60 (7); LightGBM and consensus made no trades. The models improved MAE versus the zero-net predictor, but this did not translate into profits. These are candle-price replays on a present-day roster, not bid/ask/depth replay, a survivorship-controlled universe, or live fills. The strategies and challengers were not promoted. The independent forward objective remains ₹2,000 average net per day.
