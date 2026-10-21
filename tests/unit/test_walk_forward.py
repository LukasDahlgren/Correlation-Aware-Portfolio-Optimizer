"""Offline checks for rolling windows, exchange timing and future-data isolation."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.research.optimization import OptimizationError
from portfolio_lab.research.walk_forward import generate_target_schedule


@pytest.fixture
def returns():
    sessions = trading_sessions(date(2022, 12, 1), date(2024, 6, 1), "XNYS")
    positions = np.arange(len(sessions))
    return pd.DataFrame(
        {
            "ZZZ": 0.012 * np.sin(positions / 3) + 0.004 * np.cos(positions / 11),
            "AAA": 0.008 * np.cos(positions / 5) + 0.003 * np.sin(positions / 7),
        },
        index=sessions,
    )


def schedule(returns, **overrides):
    arguments = {
        "calendar": "XNYS",
        "valuation_start_session": date(2024, 1, 25),
        "first_evaluation_session": date(2024, 1, 26),
        "last_evaluation_session": date(2024, 5, 15),
        "max_weight": 0.6,
    }
    arguments.update(overrides)
    return generate_target_schedule(returns, **arguments)


def test_schedule_uses_252_observed_returns_and_matched_strategy_dates(returns):
    before = returns.copy(deep=True)

    result = schedule(returns)

    assert result.calendar == "XNYS"
    assert result.assets == ("ZZZ", "AAA")
    assert result.max_weight == 0.6
    assert result.valuation_start_session == pd.Timestamp("2024-01-25")
    assert result.first_evaluation_session == pd.Timestamp("2024-01-26")
    assert result.last_evaluation_session == pd.Timestamp("2024-05-15")
    assert [signal.signal_session for signal in result.signals] == list(
        pd.to_datetime(
            ["2024-01-25", "2024-01-31", "2024-02-29", "2024-03-28", "2024-04-30"]
        )
    )
    assert [signal.execution_session for signal in result.signals] == list(
        pd.to_datetime(
            ["2024-01-26", "2024-02-01", "2024-03-01", "2024-04-01", "2024-05-01"]
        )
    )
    for signal in result.signals:
        # Label-based slicing and pandas covariance independently check the
        # scheduler's positional window, including the signal-close observation.
        training = returns.loc[: signal.signal_session].tail(252)
        assert signal.training_start_session == training.index[0]
        pd.testing.assert_frame_equal(
            signal.statistics.sample_covariance, training.cov(), atol=1e-18, rtol=1e-12
        )
        for allocation, covariance in (
            (signal.sample, signal.statistics.sample_covariance),
            (signal.ledoit_wolf, signal.statistics.ledoit_wolf_covariance),
        ):
            assert allocation.weights.index.tolist() == ["ZZZ", "AAA"]
            assert allocation.weights.sum() == pytest.approx(1, abs=1e-8)
            assert allocation.weights.min() >= -1e-8
            assert allocation.weights.max() <= 0.6 + 1e-8
            weights = allocation.weights.to_numpy()
            variance = float(weights @ covariance.to_numpy() @ weights)
            assert allocation.daily_variance == pytest.approx(variance)
        pd.testing.assert_series_equal(
            signal.equal_weight,
            pd.Series([0.5, 0.5], index=returns.columns, name="weight"),
        )
    pd.testing.assert_frame_equal(returns, before)


def test_month_end_initial_signal_is_deduplicated_and_skips_good_friday(returns):
    result = schedule(
        returns,
        valuation_start_session=date(2024, 3, 28),
        first_evaluation_session=date(2024, 4, 1),
        last_evaluation_session=date(2024, 4, 2),
    )

    assert len(result.signals) == 1
    assert result.signals[0].signal_session == pd.Timestamp("2024-03-28")
    assert result.signals[0].execution_session == pd.Timestamp("2024-04-01")


def test_truncated_final_month_does_not_create_a_false_month_end(returns):
    result = schedule(returns.loc[:"2024-05-15"])

    assert result.signals[-1].signal_session == pd.Timestamp("2024-04-30")
    assert result.signals[-1].execution_session == pd.Timestamp("2024-05-01")


@pytest.mark.parametrize(
    ("end", "last_signal", "execution"),
    [
        (date(2024, 2, 29), "2024-01-31", "2024-02-01"),
        (date(2024, 3, 1), "2024-02-29", "2024-03-01"),
    ],
)
def test_only_signals_executable_by_run_end_are_included(
    returns, end, last_signal, execution
):
    result = schedule(returns, last_evaluation_session=end)

    assert result.signals[-1].signal_session == pd.Timestamp(last_signal)
    assert result.signals[-1].execution_session == pd.Timestamp(execution)
    assert all(
        signal.execution_session <= pd.Timestamp(end) for signal in result.signals
    )


def test_one_evaluation_session_allows_only_initial_deployment(returns):
    result = schedule(returns, last_evaluation_session=date(2024, 1, 26))

    assert len(result.signals) == 1
    assert result.signals[0].execution_session == result.last_evaluation_session


def test_mutating_all_future_returns_preserves_past_estimates_and_weights(returns):
    original = schedule(returns)
    changed = returns.copy()
    future = changed.index > "2024-01-31"
    changed.loc[future, "ZZZ"] *= 3
    changed.loc[future, "AAA"] *= -0.5

    mutated = schedule(changed)

    for before, after in zip(original.signals, mutated.signals, strict=True):
        assert before.signal_session == after.signal_session
        assert before.execution_session == after.execution_session
        if before.signal_session <= pd.Timestamp("2024-01-31"):
            for field in ("correlation", "sample_covariance", "ledoit_wolf_covariance"):
                pd.testing.assert_frame_equal(
                    getattr(before.statistics, field), getattr(after.statistics, field)
                )
            pd.testing.assert_series_equal(before.sample.weights, after.sample.weights)
            pd.testing.assert_series_equal(
                before.ledoit_wolf.weights, after.ledoit_wolf.weights
            )
            pd.testing.assert_series_equal(before.equal_weight, after.equal_weight)
    assert not original.signals[-1].sample.weights.equals(
        mutated.signals[-1].sample.weights
    )


def test_insufficient_history_reports_signal_date(returns):
    # Exactly 251 observed returns through the initial signal must fail.
    initial_window = returns.loc[:"2024-01-25"]
    shortened = returns.loc[initial_window.index[-251] :]

    with pytest.raises(ValueError, match="Signal 2024-01-25: requires 252.*got 251"):
        schedule(shortened)


def test_exactly_252_initial_observations_are_sufficient(returns):
    initial_window = returns.loc[:"2024-01-25"]
    shortened = returns.loc[initial_window.index[-252] :]

    result = schedule(shortened)

    assert result.signals[0].training_start_session == shortened.index[0]


@pytest.mark.parametrize("missing", ["2023-06-13", "2024-01-26"])
def test_missing_training_or_evaluation_session_is_rejected(returns, missing):
    incomplete = returns.drop(pd.Timestamp(missing))

    with pytest.raises(
        ValueError, match=f"calendar mismatch; missing sessions.*{missing}"
    ):
        schedule(incomplete)


def test_non_exchange_return_session_is_rejected(returns):
    extra = pd.DataFrame(
        {"ZZZ": [0.01], "AAA": [0.02]}, index=[pd.Timestamp("2024-01-27")]
    )
    malformed = pd.concat([returns, extra]).sort_index()

    with pytest.raises(ValueError, match="unexpected sessions.*2024-01-27"):
        schedule(malformed)


def test_panel_must_cover_evaluation_end(returns):
    with pytest.raises(
        ValueError, match="cover valuation start through evaluation end"
    ):
        schedule(returns.loc[:"2024-05-14"])


@pytest.mark.parametrize(
    ("boundary", "value"),
    [
        ("valuation_start_session", date(2024, 1, 21)),
        ("first_evaluation_session", date(2024, 1, 27)),
        ("last_evaluation_session", date(2024, 5, 12)),
    ],
)
def test_boundaries_must_be_exchange_sessions(returns, boundary, value):
    with pytest.raises(ValueError, match="not an exchange session"):
        schedule(returns, **{boundary: value})


def test_first_evaluation_must_immediately_follow_valuation(returns):
    with pytest.raises(ValueError, match="session after valuation start"):
        schedule(returns, first_evaluation_session=date(2024, 1, 29))


def test_evaluation_end_cannot_precede_first_evaluation(returns):
    with pytest.raises(ValueError, match="valuation start < first evaluation"):
        schedule(returns, last_evaluation_session=date(2024, 1, 25))


def test_boundaries_require_explicit_dates(returns):
    with pytest.raises(
        ValueError, match="valuation_start_session must be a Python date"
    ):
        schedule(returns, valuation_start_session="2024-01-25")


@pytest.mark.parametrize("cap", [True, np.nan, 0, 1.1])
def test_invalid_common_cap_is_rejected(returns, cap):
    with pytest.raises(ValueError, match="max_weight must be finite and in"):
        schedule(returns, max_weight=cap)


def test_infeasible_common_cap_is_rejected(returns):
    with pytest.raises(ValueError, match="Infeasible cap"):
        schedule(returns, max_weight=0.49)


def test_missing_value_outside_training_is_rejected(returns):
    returns.loc["2024-05-15", "ZZZ"] = np.nan

    with pytest.raises(ValueError, match="finite; missing observations rejected"):
        schedule(returns)


def test_invalid_simple_return_is_rejected(returns):
    returns.loc["2024-05-15", "ZZZ"] = -1.0

    with pytest.raises(ValueError, match="Simple returns must be greater than -1"):
        schedule(returns)


def test_non_numeric_return_is_rejected(returns):
    returns["ZZZ"] = returns["ZZZ"].astype(str)

    with pytest.raises(ValueError, match="ZZZ: returns must be real numeric"):
        schedule(returns)


def test_reversed_return_order_is_rejected(returns):
    with pytest.raises(ValueError, match="chronological order"):
        schedule(returns.iloc[::-1])


def test_duplicate_return_session_is_rejected(returns):
    duplicate = pd.concat([returns.iloc[:1], returns])

    with pytest.raises(ValueError, match="duplicate sessions"):
        schedule(duplicate)


def test_duplicate_asset_is_rejected(returns):
    returns.columns = ["AAA", "AAA"]

    with pytest.raises(ValueError, match="asset labels must be unique"):
        schedule(returns)


def test_constant_asset_in_later_window_reports_signal_date(returns):
    returns.loc["2023-03-01":"2024-02-29", "ZZZ"] = 0

    with pytest.raises(ValueError, match="Signal 2024-02-29: ZZZ: zero-variance"):
        schedule(returns)


def test_solver_failure_retains_type_and_signal_context(returns, monkeypatch):
    def fail_solve(*args, **kwargs):
        raise OptimizationError("Synthetic solver failure")

    monkeypatch.setattr(
        "portfolio_lab.research.walk_forward.minimum_variance", fail_solve
    )

    with pytest.raises(OptimizationError, match="Signal 2024-01-25: Synthetic solver"):
        schedule(returns)
