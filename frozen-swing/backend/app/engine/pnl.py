"""P&L calculation engine"""

from typing import Optional
from app.models.trade import Trade
from app.models.position import Position
from app.core.logging import get_logger

logger = get_logger(__name__)


class PnLCalculator:
    """Calculate realized and unrealized P&L"""
    
    @staticmethod
    def calculate_realized_pnl(trade: Trade) -> float:
        """
        Calculate realized P&L for a sell trade.
        For buy trades, returns 0 (P&L is unrealized until sell).
        """
        if trade.side == "buy":
            return 0.0
        
        # For sell trades, we need to match with previous buy trades
        # This is a simplified FIFO implementation
        # In production, this would query the database for matching buy trades
        return trade.pnl or 0.0
    
    @staticmethod
    def calculate_unrealized_pnl(position: Position) -> float:
        """Calculate unrealized P&L for an open position"""
        return position.unrealized_pnl
    
    @staticmethod
    def calculate_position_return_percent(position: Position) -> float:
        """Calculate position return as percentage"""
        if position.side == "long":
            cost_basis = position.quantity * position.average_price
            if cost_basis == 0:
                return 0.0
            return ((position.market_value - cost_basis) / cost_basis) * 100
        else:  # short
            cost_basis = position.quantity * position.average_price
            if cost_basis == 0:
                return 0.0
            return ((cost_basis - position.market_value) / cost_basis) * 100
    
    @staticmethod
    def calculate_trade_pnl(
        sell_trade: Trade,
        buy_price: float,
        buy_quantity: float,
        sell_quantity: float,
        sell_transaction_cost: float,
        buy_transaction_cost: float
    ) -> float:
        """
        Calculate P&L for a trade pair (buy + sell).
        Uses FIFO matching.
        """
        # Calculate P&L per share
        pnl_per_share = sell_trade.fill_price - buy_price
        
        # Total P&L before costs
        gross_pnl = pnl_per_share * sell_quantity
        
        # Subtract transaction costs
        net_pnl = gross_pnl - sell_transaction_cost - buy_transaction_cost
        
        return net_pnl
    
    @staticmethod
    def calculate_portfolio_metrics(trades: list, positions: list) -> dict:
        """
        Calculate comprehensive portfolio metrics.
        Returns dictionary with various performance metrics.
        """
        if not trades:
            return {
                "total_realized_pnl": 0.0,
                "total_unrealized_pnl": 0.0,
                "win_rate": 0.0,
                "profit_factor": 0.0,
                "sharpe_ratio": 0.0,
                "max_drawdown": 0.0,
                "avg_trade_pnl": 0.0,
                "best_trade": 0.0,
                "worst_trade": 0.0,
            }
        
        # Calculate realized P&L from sell trades
        realized_pnl_values = []
        winning_trades = 0
        losing_trades = 0
        total_wins = 0.0
        total_losses = 0.0
        
        for trade in trades:
            if trade.pnl is not None:
                realized_pnl_values.append(trade.pnl)
                if trade.pnl > 0:
                    winning_trades += 1
                    total_wins += trade.pnl
                else:
                    losing_trades += 1
                    total_losses += abs(trade.pnl)
        
        total_realized_pnl = sum(realized_pnl_values) if realized_pnl_values else 0.0
        
        # Calculate unrealized P&L from positions
        total_unrealized_pnl = sum(p.unrealized_pnl for p in positions)
        
        # Win rate
        total_trades = winning_trades + losing_trades
        win_rate = (winning_trades / total_trades * 100) if total_trades > 0 else 0.0
        
        # Profit factor
        profit_factor = (total_wins / total_losses) if total_losses > 0 else float('inf') if total_wins > 0 else 0.0
        
        # Average trade P&L
        avg_trade_pnl = total_realized_pnl / len(realized_pnl_values) if realized_pnl_values else 0.0
        
        # Best and worst trades
        best_trade = max(realized_pnl_values) if realized_pnl_values else 0.0
        worst_trade = min(realized_pnl_values) if realized_pnl_values else 0.0
        
        return {
            "total_realized_pnl": round(total_realized_pnl, 2),
            "total_unrealized_pnl": round(total_unrealized_pnl, 2),
            "win_rate": round(win_rate, 2),
            "profit_factor": round(profit_factor, 2),
            "sharpe_ratio": 0.0,  # Would need time series for accurate calculation
            "max_drawdown": 0.0,  # Would need equity curve for accurate calculation
            "avg_trade_pnl": round(avg_trade_pnl, 2),
            "best_trade": round(best_trade, 2),
            "worst_trade": round(worst_trade, 2),
            "winning_trades": winning_trades,
            "losing_trades": losing_trades,
        }
