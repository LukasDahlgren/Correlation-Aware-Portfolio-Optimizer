"""Training-only, deterministic subset choice and selected optimizer contracts."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.research.selection import select_stock_set


@pytest.fixture
def returns():
    sessions = trading_sessions(date(2022, 1, 1), date(2024, 6, 1), "XNYS")
    positions = np.arange(len(sessions))
    return pd.DataFrame(
        {
            "Z": 0.01 * np.sin(positions / 3),
            "A": 0.02 * np.cos(positions / 5),
            "B": 0.01 * np.sin(positions / 3) + 0.003 * np.cos(positions / 7),
            "excluded": np.nan,
        },
        index=sessions,
    )


def select(returns, **overrides):
    arguments = {
        "decision_session": date(2024, 1, 31),
        "eligible_assets": ("B", "Z", "A"),
        "subset_size": 2,
        "candidate_score_budget": 5,
    }
    arguments.update(overrides)
    return select_stock_set(returns, **arguments)


def test_scores_independently_match_pearson_and_all_evaluations_recorded(returns):
    result = select(returns)
    training = returns.loc[:"2024-01-31", ["Z", "A", "B"]].tail(252)
    correlation = training.corr().abs()

    assert result.selection_order == ("A", "Z")
    assert result.selected_assets == ("Z", "A")
    assert result.eligible_assets == ("Z", "A", "B")
    assert result.score_evaluations == result.candidate_score_budget == 5
    assert result.training_start_session == training.index[0]
    assert result.training_end_session == pd.Timestamp("2024-01-31")
    for score in result.audit:
        expected = correlation.loc[score.asset, list(score.compared_assets)].mean()
        assert score.mean_absolute_correlation == pytest.approx(expected)
    for step in (0, 1):
        scores = [score for score in result.audit if score.step == step]
        assert sum(score.selected for score in scores) == 1
    pd.testing.assert_frame_equal(
        result.statistics.sample_covariance, training[["Z", "A"]].cov()
    )
    assert result.weights.index.equals(returns.columns)
    assert result.weights["B"] == 0
    assert result.weights["excluded"] == 0
    assert result.weights.sum() == pytest.approx(1)
    np.testing.assert_array_equal(
        result.weights.loc[["Z", "A"]], result.optimization.weights
    )


def test_hand_calculated_orthogonal_scores_and_exact_ties(returns):
    # 252 rows repeats these centered, orthogonal vectors 63 times.
    training_index = returns.loc[:"2024-01-31"].tail(252).index
    first = np.tile([-0.01, -0.01, 0.01, 0.01], 63)
    second = np.tile([-0.01, 0.01, -0.01, 0.01], 63)
    panel = pd.DataFrame({"Z": first, "A": first, "B": second}, index=training_index)

    result = select(panel)

    assert result.selection_order == ("B", "A")
    scores = {
        (row.step, row.asset): row.mean_absolute_correlation for row in result.audit
    }
    assert scores[(0, "A")] == pytest.approx(0.5)
    assert scores[(0, "Z")] == pytest.approx(0.5)
    assert scores[(0, "B")] == pytest.approx(0)
    assert scores[(1, "A")] == pytest.approx(0)
    assert scores[(1, "Z")] == pytest.approx(0)


def test_repeated_runs_and_future_mutation_preserve_every_decision_output(returns):
    result = select(returns)
    changed = returns.copy()
    changed.loc[changed.index > "2024-01-31", "Z"] = np.nan
    changed.loc[changed.index > "2024-01-31", "A"] = -1.5
    for repeated in (select(returns), select(changed)):
        assert result.audit == repeated.audit
        assert result.selection_order == repeated.selection_order
        pd.testing.assert_series_equal(result.weights, repeated.weights)
        pd.testing.assert_frame_equal(
            result.statistics.ledoit_wolf_covariance,
            repeated.statistics.ledoit_wolf_covariance,
        )
        assert (
            result.optimization.daily_variance == repeated.optimization.daily_variance
        )


def test_candidate_order_does_not_override_stable_id_ties(returns):
    panel = returns[["Z", "A", "B"]].copy()
    panel["B"] = panel["Z"]
    panel["A"] = panel["Z"]
    result = select(panel)
    permuted = select(panel[["B", "A", "Z"]], eligible_assets=("A", "B", "Z"))
    assert result.selection_order == permuted.selection_order == ("A", "B")
    assert result.selected_assets == ("A", "B")
    assert permuted.selected_assets == ("B", "A")


def test_single_eligible_asset_has_explicit_zero_seed_score(returns):
    result = select(
        returns, eligible_assets=("Z",), subset_size=1, candidate_score_budget=1
    )
    assert result.selection_order == ("Z",)
    assert result.audit[0].mean_absolute_correlation == 0
    assert result.audit[0].compared_assets == ()
    assert result.weights["Z"] == pytest.approx(1)


@pytest.mark.parametrize("subset_size", [True, 0, -1, 4, 1.5])
def test_subset_size_must_be_declared_and_feasible(returns, subset_size):
    with pytest.raises(ValueError, match="subset_size"):
        select(returns, subset_size=subset_size)


@pytest.mark.parametrize("budget", [True, 0, -1, 5.0])
def test_budget_requires_positive_integer(returns, budget):
    with pytest.raises(ValueError, match="positive integer"):
        select(returns, candidate_score_budget=budget)


def test_budget_cannot_truncate_the_search(returns):
    with pytest.raises(ValueError, match="cannot cover 5 required"):
        select(returns, candidate_score_budget=4)


@pytest.mark.parametrize("eligible", [(), ["Z"], ("Z", "Z"), ("missing",), (1,)])
def test_invalid_eligible_ids_fail_explicitly(returns, eligible):
    with pytest.raises(
        ValueError, match="eligible_assets|Duplicate|missing from panel|stable-ID"
    ):
        select(returns, eligible_assets=eligible)


def test_infeasible_selected_weight_cap_is_rejected(returns):
    with pytest.raises(ValueError, match="Infeasible cap"):
        select(returns, max_weight=0.49)


def test_missing_training_session_cannot_shift_the_window_back(returns):
    panel = returns.drop(pd.Timestamp("2024-01-30"))
    with pytest.raises(ValueError, match="252 consecutive.*2024-01-30"):
        select(panel)


def test_insufficient_training_fails(returns):
    panel = returns.loc[:"2024-01-31"].tail(251)
    with pytest.raises(ValueError, match="252 consecutive"):
        select(panel)


def test_unexpected_training_weekend_fails(returns):
    extra = returns.loc[["2024-01-26"]].copy()
    extra.index = pd.to_datetime(["2024-01-27"])
    panel = pd.concat([returns, extra]).sort_index()
    with pytest.raises(ValueError, match="unexpected.*2024-01-27"):
        select(panel)


def test_missing_eligible_training_return_is_not_silently_excluded(returns):
    returns.loc["2024-01-30", "B"] = np.nan
    with pytest.raises(ValueError, match="missing observations rejected"):
        select(returns)


def test_zero_variance_eligible_candidate_fails(returns):
    returns["B"] = 0.0
    with pytest.raises(ValueError, match="zero-variance"):
        select(returns)


def test_return_bound_is_validated_within_window(returns):
    returns.loc["2024-01-30", "B"] = -1
    with pytest.raises(ValueError, match="greater than -1"):
        select(returns)


def test_decision_must_be_exchange_session(returns):
    with pytest.raises(ValueError, match="XNYS session"):
        select(returns, decision_session=date(2024, 2, 3))


def test_decision_requires_explicit_python_date(returns):
    with pytest.raises(ValueError, match="Python date"):
        select(returns, decision_session="2024-01-31")
