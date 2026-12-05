"""Independent tests-only lifecycle accounting oracle with a SciPy fee root.

Share input validation only with production. This module does not call C++, use
production replay helpers or replace failed native simulation. All holdings are
currency total-return exposures, not share counts.
"""

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import brentq

from portfolio_lab.lifecycle import load_lifecycle_bundle

MONEY_ABSOLUTE_TOLERANCE = 1e-8
MONEY_RELATIVE_TOLERANCE = 1e-10
WEIGHT_TOLERANCE = 1e-8
ROOT_TOLERANCE = 1e-14


class LifecycleReferenceError(RuntimeError):
    """Validated observations or targets could not be accounted for exactly."""


@dataclass(frozen=True)
class LifecycleReference:
    """Initial valuation plus complete equity, holdings, trades and settlements."""

    initial_session: pd.Timestamp
    initial_capital: float
    equity: pd.DataFrame
    holdings: pd.DataFrame
    trades: pd.DataFrame
    settlements: pd.DataFrame


def _close(
    actual: float, expected: float, description: str, *, root_cash_allowance: float = 0
) -> None:
    if not math.isfinite(actual) or not math.isfinite(expected):
        raise LifecycleReferenceError(f"{description}: nonfinite amount")
    tolerance = (
        MONEY_ABSOLUTE_TOLERANCE
        + MONEY_RELATIVE_TOLERANCE * max(abs(actual), abs(expected))
        + root_cash_allowance
    )
    if abs(actual - expected) > tolerance:
        raise LifecycleReferenceError(f"{description}: {actual} != {expected}")


def _state(exposures: np.ndarray, cash: float, equity: float) -> None:
    if not np.isfinite(exposures).all() or not math.isfinite(cash):
        raise LifecycleReferenceError("Nonfinite holdings or cash")
    if not math.isfinite(equity) or equity < 0:
        raise LifecycleReferenceError("Negative or nonfinite portfolio equity")
    tolerance = MONEY_ABSOLUTE_TOLERANCE + WEIGHT_TOLERANCE * equity
    if cash < -tolerance or (exposures < -tolerance).any():
        raise LifecycleReferenceError("Material negative cash or exposure")
    _close(math.fsum([cash, *exposures]), equity, "Cash plus holdings")
    if equity == 0 and (cash != 0 or np.any(exposures != 0)):
        raise LifecycleReferenceError("Zero equity requires exact zero holdings/cash")


def _trade(
    exposures: np.ndarray,
    cash: float,
    equity: float,
    weights: np.ndarray,
    cost_rate: float,
) -> tuple[np.ndarray, float, float, np.ndarray, np.ndarray]:
    """Solve normalized post-fee capital independently using Brent's method."""
    entering_fractions = exposures / equity

    def residual(post_fraction: float) -> float:
        signed_fractions = weights * post_fraction - entering_fractions
        turnover_fraction = math.fsum(abs(value) for value in signed_fractions)
        return post_fraction + cost_rate * turnover_fraction - 1

    if residual(0) >= 0:
        raise LifecycleReferenceError("No positive self-financing rebalance root")
    fraction = brentq(residual, 0, 1, xtol=ROOT_TOLERANCE, rtol=ROOT_TOLERANCE)
    solved_equity = equity * fraction
    new_exposures = weights * solved_equity
    signed_trades = new_exposures - exposures
    allocated_costs = np.abs(signed_trades) * cost_rate
    fees = math.fsum(allocated_costs)
    transaction_cash = math.fsum([cash, *(-signed_trades), *(-allocated_costs)])
    # V2 represents the target budget explicitly: a fully invested vector has
    # exact zero cash even when the numerical fee root has a tiny residual.
    new_cash = (1 - math.fsum(weights)) * solved_equity
    new_equity = equity - fees
    # Only this comparison accumulates a dimensionless fee-root residual
    # scaled by pre-trade capital; ordinary cash continuity stays unchanged.
    _close(
        new_cash,
        transaction_cash,
        "Target-budget cash versus cashflows",
        root_cash_allowance=2e-14 * equity,
    )
    _close(solved_equity, new_equity, "Self-financing fee root")
    _state(new_exposures, new_cash, new_equity)
    for actual, target in zip(new_exposures / new_equity, weights, strict=True):
        if abs(actual - target) > WEIGHT_TOLERANCE:
            raise LifecycleReferenceError("Post-trade weight mismatch")
    return new_exposures, new_cash, new_equity, signed_trades, allocated_costs


def replay_lifecycle_bundle(directory: Path) -> LifecycleReference:
    """Load a validated lifecycle bundle and independently account for all rows.

    Settlements precede trading and are fee-free corporate events. Suspensions
    retain explicit valuation returns but prohibit trading. Bankruptcy is an
    absorbing exact-zero state, with full cancelled scheduled trade vectors.
    """
    bundle = load_lifecycle_bundle(directory)
    manifest = bundle.manifest
    assets = manifest["assets"]
    prior_states = list(manifest["initial_states"])
    initial_capital = float(manifest["initial_capital"])
    cost_rate = float(manifest["cost_bps_per_side"]) / 10000
    exposures = np.zeros(len(assets), dtype=float)
    cash = initial_capital
    previous_equity = initial_capital
    execution_positions = {}
    for position, session in enumerate(bundle.execution_sessions):
        execution_positions[pd.Timestamp(session)] = position
    equity_rows = []
    holding_rows = []
    trade_rows = []
    settlement_rows = []
    for observation in bundle.observations["observations"]:
        session = pd.Timestamp(observation["session"])
        try:
            with np.errstate(over="raise", invalid="raise", divide="raise"):
                states = []
                for asset_index, asset in enumerate(assets):
                    cell = observation["values"][asset_index]
                    state = cell["state"]
                    previous_state = prior_states[asset_index]
                    states.append(state)
                    entering_exposure = float(exposures[asset_index])
                    if state == "settled" and previous_state != "settled":
                        factor = float(cell["settlement_factor"])
                        proceeds = entering_exposure * factor
                        cash = math.fsum([cash, proceeds])
                        exposures[asset_index] = 0
                        settlement_rows.append(
                            {
                                "session": session,
                                "asset_id": asset,
                                "entering_exposure": entering_exposure,
                                "settlement_factor": factor,
                                "cash_proceeds": proceeds,
                                "source_ref": cell["source_ref"],
                            }
                        )
                    elif previous_state in ("active", "suspended"):
                        exposures[asset_index] *= 1 + float(cell["total_return"])
                    elif entering_exposure != 0:
                        raise LifecycleReferenceError("Inactive asset has an exposure")

                pre_equity = math.fsum([cash, *exposures])
                _state(exposures, cash, pre_equity)
                post_equity = pre_equity
                costs = 0.0
                gross_notional = 0.0
                if session in execution_positions:
                    position = execution_positions[session]
                    weights = bundle.targets.iloc[position].to_numpy(dtype=float)
                    pre_exposures = exposures.copy()
                    if pre_equity == 0:
                        signed_trades = np.zeros(len(assets), dtype=float)
                        allocated_costs = np.zeros(len(assets), dtype=float)
                        status = "bankrupt_cancelled"
                    else:
                        for asset_index, state in enumerate(states):
                            if state != "active" and weights[asset_index] != 0:
                                raise LifecycleReferenceError(
                                    f"Positive target for {state} asset "
                                    f"{assets[asset_index]}"
                                )
                        exposures, cash, post_equity, signed_trades, allocated_costs = (
                            _trade(exposures, cash, pre_equity, weights, cost_rate)
                        )
                        for asset_index, state in enumerate(states):
                            if state != "active" and signed_trades[asset_index] != 0:
                                raise LifecycleReferenceError(
                                    f"Cannot trade {state} asset {assets[asset_index]}"
                                )
                        status = "filled"
                    costs = math.fsum(allocated_costs)
                    gross_notional = math.fsum(abs(value) for value in signed_trades)
                    for asset_index, asset in enumerate(assets):
                        trade_rows.append(
                            {
                                "signal_session": bundle.targets.index[position],
                                "execution_session": session,
                                "asset_id": asset,
                                "pre_exposure": pre_exposures[asset_index],
                                "post_exposure": exposures[asset_index],
                                "signed_traded_notional": signed_trades[asset_index],
                                "allocated_cost": allocated_costs[asset_index],
                                "execution_status": status,
                            }
                        )
                if previous_equity == 0:
                    net_return = 0.0
                else:
                    net_return = post_equity / previous_equity - 1
                _close(post_equity, pre_equity - costs, "Equity less trading fees")
                _state(exposures, cash, post_equity)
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
                    weight = 0.0
                    if post_equity != 0:
                        weight = exposures[asset_index] / post_equity
                    holding_rows.append(
                        {
                            "session": session,
                            "asset_id": asset,
                            "exposure": exposures[asset_index],
                            "weight": weight,
                        }
                    )
                previous_equity = post_equity
                prior_states = states
        except (RuntimeError, FloatingPointError, OverflowError, ValueError) as error:
            raise LifecycleReferenceError(
                f"Session {session.date()}: {error}"
            ) from error
    return LifecycleReference(
        initial_session=pd.Timestamp(manifest["sessions"][0]),
        initial_capital=initial_capital,
        equity=pd.DataFrame(equity_rows),
        holdings=pd.DataFrame(holding_rows),
        trades=pd.DataFrame(
            trade_rows,
            columns=[
                "signal_session",
                "execution_session",
                "asset_id",
                "pre_exposure",
                "post_exposure",
                "signed_traded_notional",
                "allocated_cost",
                "execution_status",
            ],
        ),
        settlements=pd.DataFrame(
            settlement_rows,
            columns=[
                "session",
                "asset_id",
                "entering_exposure",
                "settlement_factor",
                "cash_proceeds",
                "source_ref",
            ],
        ),
    )
