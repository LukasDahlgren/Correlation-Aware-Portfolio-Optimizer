"""Calendar-aware rolling targets, without file I/O or portfolio replay."""

from dataclasses import dataclass
from datetime import date, timedelta
from numbers import Real

import numpy as np
import pandas as pd

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.research.optimization import (
    MinimumVarianceResult,
    OptimizationError,
    minimum_variance,
)
from portfolio_lab.research.statistics import ReturnStatistics, estimate_statistics

TRAINING_OBSERVATIONS = 252


@dataclass(frozen=True)
class SignalTargets:
    """Three strategies sharing a training window, universe and execution close."""

    signal_session: pd.Timestamp
    execution_session: pd.Timestamp
    training_start_session: pd.Timestamp
    statistics: ReturnStatistics
    ledoit_wolf: MinimumVarianceResult
    sample: MinimumVarianceResult
    equal_weight: pd.Series


@dataclass(frozen=True)
class TargetSchedule:
    """Initial and monthly targets; dates are timezone-free exchange labels.

    The first evaluation interval holds cash. Targets execute at its closing
    valuation and first earn asset returns on the following session. This object
    describes decisions only; it does not simulate holdings, costs or equity.
    """

    calendar: str
    assets: tuple[str, ...]
    valuation_start_session: pd.Timestamp
    first_evaluation_session: pd.Timestamp
    last_evaluation_session: pd.Timestamp
    max_weight: float
    signals: tuple[SignalTargets, ...]


def _validate_returns(returns: pd.DataFrame) -> None:
    """Check the whole panel; window-specific variance checks happen when fitted."""
    if not isinstance(returns, pd.DataFrame) or returns.empty:
        raise ValueError("Returns must be a nonempty labelled DataFrame")
    if returns.columns.has_duplicates:
        raise ValueError("Return asset labels must be unique")
    for asset in returns.columns:
        if not isinstance(asset, str) or not asset.strip():
            raise ValueError("Return asset labels must be nonempty strings")
        values = returns[asset]
        if (
            not pd.api.types.is_numeric_dtype(values)
            or pd.api.types.is_bool_dtype(values)
            or pd.api.types.is_complex_dtype(values)
        ):
            raise ValueError(f"{asset}: returns must be real numeric values")
    sessions = returns.index
    if not isinstance(sessions, pd.DatetimeIndex):
        raise ValueError("Returns must have a DatetimeIndex of sessions")
    if sessions.tz is not None:
        raise ValueError("Return sessions must be timezone-free date labels")
    if sessions.hasnans or not sessions.equals(sessions.normalize()):
        raise ValueError("Returns contain invalid daily session labels")
    if sessions.has_duplicates:
        raise ValueError("Returns contain duplicate sessions")
    if not sessions.is_monotonic_increasing:
        raise ValueError("Return sessions must be in chronological order")
    values = returns.to_numpy(dtype=float, na_value=np.nan)
    if not np.isfinite(values).all():
        raise ValueError("Returns must be finite; missing observations rejected")
    if (values <= -1).any():
        raise ValueError("Simple returns must be greater than -1")


def generate_target_schedule(
    returns: pd.DataFrame,
    *,
    calendar: str,
    valuation_start_session: date,
    first_evaluation_session: date,
    last_evaluation_session: date,
    max_weight: float = 1.0,
) -> TargetSchedule:
    """Fit 252-return windows at the initial close and exchange month ends.

    Supply a complete daily decimal return panel, including training history and
    every evaluation session. All boundaries are Python dates and must be actual
    exchange sessions. The first evaluation session must immediately follow the
    valuation start. Evaluation boundaries are inclusive.

    A signal uses returns through its own close, executes at the next session's
    close, and first earns the interval after execution. Month-end signals whose
    execution would fall beyond the evaluation end are omitted. An initial signal
    that is also month end appears once. No weights or observations are repaired.

    Raise ValueError for invalid inputs or estimation failures; retain
    OptimizationError for solver failures. Signal-specific failures include their
    date. No partial schedule or fallback allocation is returned.
    """
    _validate_returns(returns)
    for name, boundary in (
        ("valuation_start_session", valuation_start_session),
        ("first_evaluation_session", first_evaluation_session),
        ("last_evaluation_session", last_evaluation_session),
    ):
        if type(boundary) is not date:
            raise ValueError(f"{name} must be a Python date")
    valuation = pd.Timestamp(valuation_start_session)
    first = pd.Timestamp(first_evaluation_session)
    last = pd.Timestamp(last_evaluation_session)
    if not valuation < first <= last:
        raise ValueError(
            "Require valuation start < first evaluation <= last evaluation"
        )
    if returns.index[0] > valuation or returns.index[-1] < last:
        raise ValueError(
            "Return panel must cover valuation start through evaluation end"
        )

    # Include the complete final month: a truncated input month is not month end.
    final_month_end = max(last, returns.index[-1]) + pd.offsets.MonthEnd(0)
    sessions = trading_sessions(
        returns.index[0].date(),
        final_month_end.date() + timedelta(days=1),
        calendar,
    )
    expected = sessions[
        (sessions >= returns.index[0]) & (sessions <= returns.index[-1])
    ]
    missing = expected.difference(returns.index)
    unexpected = returns.index.difference(expected)
    if not missing.empty or not unexpected.empty:
        raise ValueError(
            "Return calendar mismatch; missing sessions "
            f"{missing.strftime('%Y-%m-%d').tolist()[:5]}, unexpected sessions "
            f"{unexpected.strftime('%Y-%m-%d').tolist()[:5]}"
        )
    for name, boundary in (
        ("Valuation start", valuation),
        ("First evaluation", first),
        ("Last evaluation", last),
    ):
        if boundary not in sessions:
            raise ValueError(f"{name} {boundary.date()} is not an exchange session")
    if sessions[sessions.get_loc(valuation) + 1] != first:
        raise ValueError("First evaluation must be the session after valuation start")

    asset_count = len(returns.columns)
    if (
        isinstance(max_weight, bool)
        or not isinstance(max_weight, Real)
        or not np.isfinite(max_weight)
        or not 0 < max_weight <= 1
    ):
        raise ValueError("max_weight must be finite and in (0, 1]")
    if asset_count * max_weight < 1:
        raise ValueError(
            f"Infeasible cap: {asset_count} assets * max_weight {max_weight} < 1"
        )

    month_ends = sessions.to_series().groupby(sessions.to_period("M")).last()
    signal_sessions = [valuation]
    for month_end in month_ends:
        if valuation < month_end < last:
            signal_sessions.append(month_end)

    signals = []
    for signal_session in signal_sessions:
        execution_session = sessions[sessions.get_loc(signal_session) + 1]
        end_position = returns.index.get_loc(signal_session) + 1
        if end_position < TRAINING_OBSERVATIONS:
            raise ValueError(
                f"Signal {signal_session.date()}: requires 252 training returns, "
                f"got {end_position}"
            )
        training = returns.iloc[end_position - TRAINING_OBSERVATIONS : end_position]
        try:
            statistics = estimate_statistics(training)
            ledoit_wolf = minimum_variance(
                statistics.ledoit_wolf_covariance, max_weight=max_weight
            )
            sample = minimum_variance(
                statistics.sample_covariance, max_weight=max_weight
            )
        except OptimizationError as error:
            raise OptimizationError(
                f"Signal {signal_session.date()}: {error}"
            ) from error
        except ValueError as error:
            raise ValueError(f"Signal {signal_session.date()}: {error}") from error

        equal_weight = pd.Series(
            1.0 / asset_count, index=returns.columns.copy(), name="weight"
        )
        signals.append(
            SignalTargets(
                signal_session=signal_session,
                execution_session=execution_session,
                training_start_session=training.index[0],
                statistics=statistics,
                ledoit_wolf=ledoit_wolf,
                sample=sample,
                equal_weight=equal_weight,
            )
        )

    return TargetSchedule(
        calendar=calendar,
        assets=tuple(returns.columns),
        valuation_start_session=valuation,
        first_evaluation_session=first,
        last_evaluation_session=last,
        max_weight=float(max_weight),
        signals=tuple(signals),
    )
