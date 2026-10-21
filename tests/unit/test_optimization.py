"""Offline analytic optima, numerical policy and independent solver validation."""

import numpy as np
import pandas as pd
import pytest
from scipy.optimize import OptimizeResult

from portfolio_lab.research import optimization
from portfolio_lab.research.optimization import OptimizationError, minimum_variance
from portfolio_lab.research.statistics import estimate_statistics


@pytest.fixture
def covariance():
    return pd.DataFrame(
        [[0.0001, 0.0], [0.0, 0.0004]],
        index=pd.Index(["ZZZ", "AAA"], name="asset"),
        columns=pd.Index(["ZZZ", "AAA"], name="asset"),
    )


@pytest.fixture
def solver_result(monkeypatch):
    result = OptimizeResult(
        x=np.array([0.8, 0.2]),
        success=True,
        status=0,
        message="Test solver success",
        nit=3,
        fun=123.0,
    )

    def fake_minimize(*args, **kwargs):
        return result

    monkeypatch.setattr(optimization, "minimize", fake_minimize)
    return result


def test_diagonal_covariance_gives_inverse_variance_weights(covariance):
    before = covariance.copy(deep=True)

    result = minimum_variance(covariance)

    # Inverse variances 10000 and 2500 normalize to 0.8 and 0.2.
    np.testing.assert_allclose(result.weights, [0.8, 0.2], atol=1e-6, rtol=0)
    assert result.daily_variance == pytest.approx(0.00008, abs=1e-14)
    assert result.solver_status == 0
    assert result.solver_message
    assert result.iterations > 0
    assert result.objective_scale == 0.0004
    assert result.scaled_objective == pytest.approx(0.2, abs=1e-10)
    assert result.covariance_condition_number == pytest.approx(4.0)
    assert abs(result.budget_residual) <= 1e-8
    assert result.lower_bound_violation <= 1e-8
    assert result.upper_bound_violation <= 1e-8
    pd.testing.assert_index_equal(result.weights.index, covariance.columns)
    pd.testing.assert_frame_equal(covariance, before)


def test_symmetric_equal_risk_assets_give_equal_weights(covariance):
    covariance.iloc[:, :] = [[0.0002, 0.00005], [0.00005, 0.0002]]

    result = minimum_variance(covariance)

    np.testing.assert_allclose(result.weights, [0.5, 0.5], atol=1e-6, rtol=0)
    assert result.daily_variance == pytest.approx(0.000125)


def test_correlated_assets_match_two_asset_analytic_solution(covariance):
    covariance.iloc[:, :] = [[0.0001, 0.00005], [0.00005, 0.0004]]

    result = minimum_variance(covariance)

    # w1 = (variance2 - covariance12) / (variance1 + variance2 - 2*covariance12).
    np.testing.assert_allclose(result.weights, [0.875, 0.125], atol=1e-6, rtol=0)
    assert result.daily_variance == pytest.approx(0.00009375, abs=1e-14)


def test_active_cap_changes_optimum(covariance):
    result = minimum_variance(covariance, max_weight=0.6)

    np.testing.assert_allclose(result.weights, [0.6, 0.4], atol=1e-6, rtol=0)
    assert result.daily_variance == pytest.approx(0.0001, abs=1e-14)


def test_multiple_active_caps_leave_budget_for_remaining_asset():
    covariance = pd.DataFrame(
        np.diag([1e-4, 2e-4, 9e-4]), index=list("ABC"), columns=list("ABC")
    )

    result = minimum_variance(covariance, max_weight=0.4)

    np.testing.assert_allclose(result.weights, [0.4, 0.4, 0.2], atol=1e-6, rtol=0)
    assert result.daily_variance == pytest.approx(0.000084, abs=1e-14)


def test_active_zero_bound(covariance):
    covariance.iloc[:, :] = [[0.0001, 0.0002], [0.0002, 0.0009]]

    result = minimum_variance(covariance)

    np.testing.assert_allclose(result.weights, [1.0, 0.0], atol=1e-6, rtol=0)
    assert result.daily_variance == pytest.approx(0.0001, abs=1e-14)


def test_exactly_feasible_cap_forces_equal_weights():
    covariance = pd.DataFrame(
        np.diag([1e-4, 2e-4, 9e-4]), index=list("ABC"), columns=list("ABC")
    )

    result = minimum_variance(covariance, max_weight=1 / 3)

    np.testing.assert_allclose(result.weights, np.full(3, 1 / 3), atol=1e-8, rtol=0)


def test_single_asset_is_fully_invested(covariance):
    result = minimum_variance(covariance.loc[["ZZZ"], ["ZZZ"]])

    assert result.weights.loc["ZZZ"] == pytest.approx(1.0)
    assert result.daily_variance == pytest.approx(0.0001)


def test_singular_flat_objective_accepts_nonunique_optimum(covariance):
    covariance.iloc[:, :] = 0.0001

    result = minimum_variance(covariance)

    # Every fully invested allocation has the same variance; the equal start is
    # already optimal. No jitter, matrix inversion or uniqueness is needed.
    np.testing.assert_allclose(result.weights, [0.5, 0.5], atol=1e-8, rtol=0)
    assert result.daily_variance == pytest.approx(0.0001)
    assert result.covariance_condition_number > 1e12


def test_singular_covariance_can_have_zero_risk_optimum(covariance):
    covariance.iloc[:, :] = [[0.0001, -0.0002], [-0.0002, 0.0004]]

    result = minimum_variance(covariance)

    # Variance = 0.0001 * (w1 - 2*w2)^2 vanishes at (2/3, 1/3).
    np.testing.assert_allclose(result.weights, [2 / 3, 1 / 3], atol=1e-6, rtol=0)
    assert abs(result.daily_variance) <= 1e-14


@pytest.mark.parametrize("scale", [1e-100, 1e-6, 252.0, 1e100])
@pytest.mark.parametrize("cap", [0.7, 1.0])
def test_common_covariance_scale_preserves_weights(covariance, scale, cap):
    original = minimum_variance(covariance, max_weight=cap)

    scaled = minimum_variance(covariance * scale, max_weight=cap)

    np.testing.assert_allclose(scaled.weights, original.weights, atol=1e-6, rtol=0)
    assert scaled.daily_variance / scale == pytest.approx(original.daily_variance)


def test_reordering_assets_preserves_labelled_allocation(covariance):
    original = minimum_variance(covariance)
    assets = ["AAA", "ZZZ"]

    reordered = minimum_variance(covariance.loc[assets, assets])

    assert reordered.weights.index.tolist() == assets
    np.testing.assert_allclose(
        reordered.weights.loc[original.weights.index],
        original.weights,
        atol=1e-6,
        rtol=0,
    )


@pytest.mark.parametrize("estimator", ["sample_covariance", "ledoit_wolf_covariance"])
def test_statistics_estimators_feed_optimizer(estimator):
    returns = pd.DataFrame(
        {"B": [0.02, 0.03, 0.04, 0.03], "A": [0.02, 0.04, 0.06, 0.04]},
        index=pd.date_range("2024-01-02", periods=4),
    )
    statistics = estimate_statistics(returns)
    covariance = getattr(statistics, estimator)

    result = minimum_variance(covariance, max_weight=0.8)

    # Sample covariance has rank one and chooses the cap; shrinkage gives the
    # interior analytic optimum (0.75, 0.25) for this hand-calculated example.
    expected = [0.8, 0.2]
    if estimator == "ledoit_wolf_covariance":
        expected = [0.75, 0.25]
    np.testing.assert_allclose(result.weights, expected, atol=1e-6, rtol=0)
    assert result.daily_variance == pytest.approx(
        float(result.weights @ covariance @ result.weights)
    )


def test_explicit_gradient_matches_finite_differences(covariance, monkeypatch):
    scipy_minimize = optimization.minimize
    # Tolerated asymmetry must still have the correct derivative.
    covariance.iloc[0, 1] = 1e-14

    def check_gradient(fun, initial_weights, **kwargs):
        weights = np.array([0.3, 0.7])
        differences = []
        for index in range(len(weights)):
            step = np.zeros_like(weights)
            step[index] = 1e-6
            differences.append((fun(weights + step) - fun(weights - step)) / 2e-6)
        np.testing.assert_allclose(
            kwargs["jac"](weights), differences, atol=1e-8, rtol=0
        )
        return scipy_minimize(fun, initial_weights, **kwargs)

    monkeypatch.setattr(optimization, "minimize", check_gradient)

    minimum_variance(covariance)


@pytest.mark.parametrize("cap", [np.nan, np.inf, -np.inf])
def test_nonfinite_cap_rejected(covariance, cap):
    with pytest.raises(ValueError, match="max_weight must be finite"):
        minimum_variance(covariance, max_weight=cap)


@pytest.mark.parametrize("cap", [0.0, -0.1, 1.1, 10**400])
def test_out_of_range_cap_rejected(covariance, cap):
    with pytest.raises(ValueError, match=r"in \(0, 1\]"):
        minimum_variance(covariance, max_weight=cap)


@pytest.mark.parametrize("cap", [True, "0.6", 0.6j, None])
def test_non_real_cap_rejected(covariance, cap):
    with pytest.raises(ValueError, match="max_weight must be finite"):
        minimum_variance(covariance, max_weight=cap)


@pytest.mark.parametrize("cap", [0.49, np.nextafter(0.5, 0.0)])
def test_infeasible_cap_rejected_before_solver(covariance, monkeypatch, cap):
    def unexpected_solve(*args, **kwargs):
        pytest.fail("Infeasible cap must be rejected before solving")

    monkeypatch.setattr(optimization, "minimize", unexpected_solve)

    with pytest.raises(ValueError, match="Infeasible cap"):
        minimum_variance(covariance, max_weight=cap)


def test_unlabelled_covariance_rejected():
    with pytest.raises(ValueError, match="labelled DataFrame"):
        minimum_variance(np.eye(2))


def test_materially_indefinite_covariance_rejected(covariance):
    covariance.iloc[:, :] = [[0.0001, 0.0003], [0.0003, 0.0004]]

    with pytest.raises(ValueError, match="materially negative eigenvalue"):
        minimum_variance(covariance)


def test_solver_failure_stops_with_diagnostics(covariance, solver_result):
    solver_result.success = False
    solver_result.status = 9
    solver_result.nit = 1000
    solver_result.message = "Iteration limit reached"

    with pytest.raises(
        OptimizationError, match="status 9, iterations 1000: Iteration limit reached"
    ):
        minimum_variance(covariance)


@pytest.mark.parametrize("weights", [[0.8], [[0.8, 0.2]], [0.8, 0.2, 0.0]])
def test_success_with_wrong_weight_dimensions_rejected(
    covariance, solver_result, weights
):
    solver_result.x = np.array(weights)

    with pytest.raises(OptimizationError, match="must have shape"):
        minimum_variance(covariance)


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf])
def test_success_with_nonfinite_weights_rejected(covariance, solver_result, value):
    solver_result.x[0] = value

    with pytest.raises(OptimizationError, match="weights must be finite"):
        minimum_variance(covariance)


@pytest.mark.parametrize("weights", [["0.8", "0.2"], [True, False], [0.8j, 0.2j]])
def test_success_with_non_real_weights_rejected(covariance, solver_result, weights):
    solver_result.x = np.array(weights)

    with pytest.raises(OptimizationError, match="weights must be real numeric"):
        minimum_variance(covariance)


def test_success_with_bad_budget_rejected(covariance, solver_result):
    solver_result.x = np.array([0.5, 0.4])

    with pytest.raises(OptimizationError, match="budget residual"):
        minimum_variance(covariance)


def test_success_with_negative_weight_rejected(covariance, solver_result):
    solver_result.x = np.array([-0.01, 0.51, 0.5])
    covariance = pd.DataFrame(np.eye(3), index=list("ABC"), columns=list("ABC"))

    with pytest.raises(OptimizationError, match="lower bound violation"):
        minimum_variance(covariance)


def test_success_with_weight_above_cap_rejected(covariance, solver_result):
    solver_result.x = np.array([0.7, 0.3])

    with pytest.raises(OptimizationError, match="upper bound violation"):
        minimum_variance(covariance, max_weight=0.6)


def test_roundoff_weights_are_reported_without_clipping(covariance, solver_result):
    solver_result.x = np.array([-5e-9, 1.0 + 5e-9])

    result = minimum_variance(covariance)

    np.testing.assert_array_equal(result.weights, solver_result.x)
    assert result.lower_bound_violation == pytest.approx(5e-9)
    assert result.upper_bound_violation == pytest.approx(5e-9)
    assert result.budget_residual == pytest.approx(0.0, abs=1e-15)


def test_small_budget_residual_is_reported_without_normalizing(
    covariance, solver_result
):
    solver_result.x = np.array([0.8, 0.2 + 5e-9])

    result = minimum_variance(covariance)

    np.testing.assert_array_equal(result.weights, solver_result.x)
    assert result.budget_residual == pytest.approx(5e-9)


def test_tolerated_negative_variance_roundoff_is_not_clipped(covariance):
    covariance.iloc[:, :] = np.array([[1, -1 - 5e-11], [-1 - 5e-11, 1]]) * 1e-4

    result = minimum_variance(covariance)

    # The eigenvalue is negative only within the shared covariance tolerance.
    # Keep the raw near-zero quadratic value, rather than silently clipping it.
    assert -1e-14 <= result.daily_variance < 0.0
    np.testing.assert_allclose(result.weights, [0.5, 0.5], atol=1e-8, rtol=0)


def test_variance_is_recomputed_instead_of_trusting_solver_fun(
    covariance, solver_result
):
    result = minimum_variance(covariance)

    assert solver_result.fun == 123.0
    assert result.daily_variance == pytest.approx(0.00008)
    assert result.scaled_objective == pytest.approx(0.2)
