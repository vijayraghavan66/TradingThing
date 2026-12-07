"""Conservative, experimental-only expected-return ranking. No order interfaces."""
from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class Opportunity:
    symbol: str
    forecast: float  # future reference price / current reference price - 1
    downside: float  # absolute downside allowance on the same return scale
    uncertainty: float  # held-out error allowance, not a probability
    bid: float
    ask: float
    entry_fee: float
    exit_fee: float
    slippage: float  # one side, decimal
    notional: float
    available_notional: float
    horizon_s: int
    # Upper bound of absolute, validated correlation with held positions.
    correlation: float | None = None


def rank(opportunities, max_correlation=.85):
    """Apply executable quote and costs exactly once; rank by lower-bound net return per hour.

    Downside and uncertainty are additive conservative haircuts, not guarantees.
    No calibrated probability is inferred from a point forecast.
    """
    if not 0 <= max_correlation <= 1:
        raise ValueError('invalid correlation limit')
    eligible, rejected = [], []
    for x in opportunities:
        values = (x.forecast, x.downside, x.uncertainty, x.bid, x.ask, x.entry_fee,
                  x.exit_fee, x.slippage, x.notional, x.available_notional, x.horizon_s)
        reason = None
        if (not all(map(isfinite, values)) or not 0 < x.bid <= x.ask or x.forecast <= -1
                or min(x.downside, x.uncertainty, x.available_notional) < 0
                or not all(0 <= c < 1 for c in (x.entry_fee, x.exit_fee, x.slippage))
                or min(x.notional, x.horizon_s) <= 0
                or (x.correlation is not None and not 0 <= x.correlation <= 1)):
            reason = 'invalid_input'
        elif x.notional > x.available_notional:
            reason = 'insufficient_liquidity'
        elif x.correlation is not None and x.correlation > max_correlation:
            reason = 'correlation_limit'
        else:
            fill_ratio = (x.bid/x.ask) * ((1-x.slippage)/(1+x.slippage)) * ((1-x.exit_fee)/(1+x.entry_fee))
            conservative = (1+x.forecast-x.downside-x.uncertainty)*fill_ratio - 1
            if conservative <= 0:
                reason = 'below_cost_and_risk_buffer'
            else:
                eligible.append(dict(symbol=x.symbol, modeled_friction=1-fill_ratio,
                                     expected_net=(1+x.forecast)*fill_ratio-1,
                                     conservative_net=conservative, score=conservative*3600/x.horizon_s))
        if reason:
            rejected.append(dict(symbol=x.symbol, reason=reason))
    return sorted(eligible, key=lambda x: (-x['score'], x['symbol'])), rejected
