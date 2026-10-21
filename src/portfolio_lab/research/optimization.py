"""Long-only minimum variance for a caller-supplied daily covariance matrix."""

from dataclasses import dataclass
from numbers import Real

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from portfolio_lab.research.statistics import (
    MATRIX_RELATIVE_TOLERANCE,
    validate_covariance,
)

WEIGHT_TOLERANCE = 1e-8
SOLVER_FTOL = 1e-12
SOLVER_MAX_ITERATIONS = 1000


class OptimizationError(RuntimeError):
    """The solver failed or its returned solution failed independent validation."""


@dataclass(frozen=True)
class MinimumVarianceResult:
    """Validated target weights and diagnostics; variance is in daily units.

    Budget residual is signed (sum(weights) - 1). Bound violations are nonnegative
    distances outside [0, max_weight]. No returned weight is clipped or rescaled.
    """

    weights: pd.Series
    daily_variance: float
    solver_status: int
    solver_message: str
    iterations: int
    scaled_objective: float
    objective_scale: float
    covariance_condition_number: float
    budget_residual: float
    lower_bound_violation: float
    upper_bound_violation: float


def _validate_weights(weights: np.ndarray, asset_count: int) -> np.ndarray:
    if weights.shape != (asset_count,):
        raise OptimizationError(
            f"Solver weights must have shape ({asset_count},), got {weights.shape}"
        )
    if not np.issubdtype(weights.dtype, np.number) or np.iscomplexobj(weights):
        raise OptimizationError("Solver weights must be real numeric values")
    if not np.isfinite(weights).all():
        raise OptimizationError("Solver weights must be finite")
    return weights.astype(float, copy=True)


def minimum_variance(
    covariance: pd.DataFrame, *, max_weight: float = 1.0
) -> MinimumVarianceResult:
    """Minimize w.T @ covariance @ w with sum(w)=1 and 0 <= w <= max_weight.

    Reuse statistics validation, including its scale-aware roundoff tolerances.
    Accept singular PSD matrices without jitter or a uniqueness guarantee. Start
    SLSQP from equal weights and divide the objective by the largest diagonal
    variance, so a common positive covariance scale does not change the solve.
    Dates, window selection and file I/O belong to the caller.

    Raise ValueError for invalid inputs or infeasibility, and OptimizationError
    for solver failure or invalid output. Never substitute a fallback portfolio.
    """
    condition_number = validate_covariance(covariance)
    if (
        isinstance(max_weight, bool)
        or not isinstance(max_weight, Real)
        or not 0 < max_weight <= 1
        or not np.isfinite(max_weight)
    ):
        raise ValueError("max_weight must be finite and in (0, 1]")
    asset_count = len(covariance.columns)
    if asset_count * max_weight < 1:
        raise ValueError(
            f"Infeasible cap: {asset_count} assets * max_weight {max_weight} < 1"
        )

    values = covariance.to_numpy(dtype=float)
    objective_scale = float(np.diag(values).max())
    scaled_covariance = values / objective_scale

    def objective(weights: np.ndarray) -> float:
        return float(weights @ scaled_covariance @ weights)

    def gradient(weights: np.ndarray) -> np.ndarray:
        # This is 2 * covariance @ weights for exactly symmetric inputs. The
        # full derivative also handles tolerated asymmetry without matrix repair.
        return scaled_covariance @ weights + scaled_covariance.T @ weights

    def budget(weights: np.ndarray) -> float:
        return float(weights.sum() - 1.0)

    def budget_gradient(weights: np.ndarray) -> np.ndarray:
        return np.ones_like(weights)

    initial_weights = np.full(asset_count, 1.0 / asset_count)
    solution = minimize(
        objective,
        initial_weights,
        method="SLSQP",
        jac=gradient,
        bounds=[(0.0, float(max_weight))] * asset_count,
        constraints={"type": "eq", "fun": budget, "jac": budget_gradient},
        options={"ftol": SOLVER_FTOL, "maxiter": SOLVER_MAX_ITERATIONS},
    )
    diagnostic = (
        f"SLSQP status {solution.status}, iterations {solution.nit}: {solution.message}"
    )
    if not solution.success:
        raise OptimizationError(f"Minimum-variance solve failed; {diagnostic}")

    try:
        weights = _validate_weights(np.asarray(solution.x), asset_count)
        budget_residual = budget(weights)
        lower_violation = max(0.0, float(-weights.min()))
        upper_violation = max(0.0, float(weights.max() - max_weight))
        if abs(budget_residual) > WEIGHT_TOLERANCE:
            raise OptimizationError(
                f"Solver budget residual {budget_residual} exceeds absolute 1e-8"
            )
        if lower_violation > WEIGHT_TOLERANCE:
            raise OptimizationError(f"Solver lower bound violation {lower_violation}")
        if upper_violation > WEIGHT_TOLERANCE:
            raise OptimizationError(f"Solver upper bound violation {upper_violation}")

        # Recompute from validated weights, rather than trusting solution.fun.
        scaled_objective = objective(weights)
        daily_variance = scaled_objective * objective_scale
        if not np.isfinite(daily_variance):
            raise OptimizationError("Solver portfolio variance must be finite")
        if scaled_objective < -MATRIX_RELATIVE_TOLERANCE:
            raise OptimizationError("Solver portfolio variance is materially negative")
    except OptimizationError as error:
        raise OptimizationError(f"{error}; {diagnostic}") from error

    return MinimumVarianceResult(
        weights=pd.Series(weights, index=covariance.columns.copy(), name="weight"),
        daily_variance=daily_variance,
        solver_status=int(solution.status),
        solver_message=str(solution.message),
        iterations=int(solution.nit),
        scaled_objective=scaled_objective,
        objective_scale=objective_scale,
        covariance_condition_number=condition_number,
        budget_residual=budget_residual,
        lower_bound_violation=lower_violation,
        upper_bound_violation=upper_violation,
    )
