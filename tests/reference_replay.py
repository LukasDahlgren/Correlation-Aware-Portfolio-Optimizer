"""Small, tests-only accounting oracle for the future C++ replay engine.

Only input validation is shared with production Python. Holdings and fees are
calculated here independently. Values are synthetic total-return exposures in
the bundle currency, not exchange shares. No files or input objects are changed.
"""

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import brentq

from portfolio_lab.run_bundle import load_run_bundle

MONEY_ABSOLUTE_TOLERANCE = 1e-8
MONEY_RELATIVE_TOLERANCE = 1e-10
# Match the version-1 target contract, without clipping or renormalizing weights.
WEIGHT_RESIDUAL_TOLERANCE = 1e-8
ROOT_TOLERANCE = 1e-14  # Applied to post/pre equity, a dimensionless quantity.


class ReplayError(RuntimeError):
    """A session could not be replayed without invalid or unreconciled state."""


@dataclass(frozen=True)
class ReferenceReplay:
    """Separate initial valuation and complete, ordered end-of-session ledgers."""

    initial_session: pd.Timestamp
    initial_capital: float
    equity: pd.DataFrame
    holdings: pd.DataFrame
    trades: pd.DataFrame


def _require_close(actual: float, expected: float, description: str) -> None:
    tolerance = MONEY_ABSOLUTE_TOLERANCE + MONEY_RELATIVE_TOLERANCE * max(
        abs(actual), abs(expected)
    )
    if not math.isfinite(actual) or not math.isfinite(expected):
        raise ReplayError(f"{description}: nonfinite value")
    if abs(actual - expected) > tolerance:
        raise ReplayError(f"{description}: {actual} != {expected} within {tolerance}")


def _check_state(exposures: np.ndarray, cash: float, equity: float) -> None:
    if not np.isfinite(exposures).all() or not math.isfinite(cash):
        raise ReplayError("Nonfinite exposures or cash")
    if not math.isfinite(equity) or equity <= 0:
        raise ReplayError("Equity must remain finite and positive")
    # Accepted weight roundoff can produce tiny negative exposures or cash.
    # This allowance is separate from the stricter accounting equality check.
    balance_tolerance = MONEY_ABSOLUTE_TOLERANCE + WEIGHT_RESIDUAL_TOLERANCE * equity
    if cash < -balance_tolerance or (exposures < -balance_tolerance).any():
        raise ReplayError("Material negative exposure or cash balance")
    _require_close(math.fsum([cash, *exposures]), equity, "Cash plus exposures")


def _rebalance(
    exposures: np.ndarray,
    cash: float,
    equity: float,
    weights: np.ndarray,
    cost_rate: float,
) -> tuple[np.ndarray, float, float, np.ndarray, np.ndarray]:
    """Solve fees on [0, pre-equity], normalized to avoid currency-scale bias.

    z + c * sum(abs(w*z - h/E_pre)) - 1 = 0, where z = E_post/E_pre.
    The unmodified target weights define post-trade exposures. Actual cash is
    carried explicitly, including accepted target-budget and root residuals.
    """
    normalized_exposures = exposures / equity

    def fee_equation(equity_fraction: float) -> float:
        trades = weights * equity_fraction - normalized_exposures
        gross_notional = math.fsum(abs(value) for value in trades)
        return equity_fraction + cost_rate * gross_notional - 1.0

    if fee_equation(0.0) >= 0:
        raise ReplayError("Insolvent rebalance: no positive self-financing equity")
    equity_fraction = brentq(
        fee_equation, 0.0, 1.0, xtol=ROOT_TOLERANCE, rtol=ROOT_TOLERANCE
    )
    solved_equity = equity * equity_fraction
    post_exposures = weights * solved_equity
    trades = post_exposures - exposures
    allocated_costs = cost_rate * np.abs(trades)
    total_cost = math.fsum(allocated_costs)
    post_equity = equity - total_cost
    post_cash = math.fsum([cash, *(-trades), *(-allocated_costs)])

    _require_close(solved_equity, post_equity, "Self-financing fee equation")
    _check_state(post_exposures, post_cash, post_equity)
    for actual, target in zip(post_exposures / post_equity, weights, strict=True):
        if abs(actual - target) > WEIGHT_RESIDUAL_TOLERANCE:
            raise ReplayError("Post-trade weight does not match its target")
    return post_exposures, post_cash, post_equity, trades, allocated_costs


def replay_bundle(directory: Path) -> ReferenceReplay:
    """Load validated version-1 inputs and replay every evaluation session.

    Invalid inputs raise the bundle reader's ValueError. Accounting failures
    raise ReplayError with the session. Initial cash earns zero; old holdings
    earn the interval ending at each close before targets due there execute.
    All assets appear in holdings and each scheduled trade vector, even zeros.
    There is no terminal liquidation, production CLI, or output serialization.
    """
    bundle = load_run_bundle(directory)
    assets = bundle.manifest["assets"]
    initial_capital = float(bundle.manifest["initial_capital"])
    cost_rate = bundle.manifest["cost_bps_per_side"] / 10000.0
    exposures = np.zeros(len(assets), dtype=float)
    cash = initial_capital
    previous_equity = initial_capital
    execution_positions = {}
    for position, session in enumerate(bundle.execution_sessions):
        execution_positions[session] = position

    equity_rows = []
    holdings_rows = []
    trade_rows = []
    for session, daily_returns in bundle.returns.iterrows():
        try:
            with np.errstate(over="raise", invalid="raise", divide="raise"):
                exposures = exposures * (1.0 + daily_returns.to_numpy(dtype=float))
                pre_equity = math.fsum([cash, *exposures])
                _check_state(exposures, cash, pre_equity)
                post_equity = pre_equity
                costs = 0.0
                gross_notional = 0.0
                if session in execution_positions:
                    position = execution_positions[session]
                    weights = bundle.targets.iloc[position].to_numpy(dtype=float)
                    pre_exposures = exposures.copy()
                    exposures, cash, post_equity, trades, allocated_costs = _rebalance(
                        exposures, cash, pre_equity, weights, cost_rate
                    )
                    costs = math.fsum(allocated_costs)
                    gross_notional = math.fsum(abs(value) for value in trades)
                    for asset_index, asset in enumerate(assets):
                        trade_rows.append(
                            {
                                "signal_session": bundle.targets.index[position],
                                "execution_session": session,
                                "asset_id": asset,
                                "pre_exposure": pre_exposures[asset_index],
                                "post_exposure": exposures[asset_index],
                                "signed_traded_notional": trades[asset_index],
                                "allocated_cost": allocated_costs[asset_index],
                            }
                        )

                net_return = post_equity / previous_equity - 1.0
                if not math.isfinite(net_return):
                    raise ReplayError("Nonfinite net daily return")
                _require_close(post_equity, pre_equity - costs, "Equity less fees")
                _check_state(exposures, cash, post_equity)
                equity_rows.append(
                    {
                        "session": session,
                        "equity_before_trades": pre_equity,
                        "costs": costs,
                        "equity_after_trades": post_equity,
                        "net_daily_return": net_return,
                        "gross_traded_notional": gross_notional,
                        "cash": cash,
                    }
                )
                for asset_index, asset in enumerate(assets):
                    holdings_rows.append(
                        {
                            "session": session,
                            "asset_id": asset,
                            "exposure": exposures[asset_index],
                            "weight": exposures[asset_index] / post_equity,
                        }
                    )
                previous_equity = post_equity
        except (RuntimeError, FloatingPointError, OverflowError, ValueError) as error:
            raise ReplayError(f"Session {session.date()}: {error}") from error

    return ReferenceReplay(
        initial_session=pd.Timestamp(bundle.manifest["valuation_start_session"]),
        initial_capital=initial_capital,
        equity=pd.DataFrame(equity_rows),
        holdings=pd.DataFrame(holdings_rows),
        trades=pd.DataFrame(trade_rows),
    )
