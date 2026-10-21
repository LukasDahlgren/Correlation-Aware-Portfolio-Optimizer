# Minimum-variance optimization

`portfolio_lab.research.optimization.minimum_variance(covariance, *, max_weight=1.0)`
solves the fully invested long-only problem:

```text
minimize       wᵀ Σ w
subject to     sum(w) = 1
               0 <= w[i] <= max_weight
```

The input is a labelled daily covariance DataFrame, such as either estimate from
the [statistics API](statistics.md). The optimizer uses the complete supplied
matrix; the caller is responsible for selecting an observed training window.
It does not read files, choose dates, annualize covariance or create a schedule.

```python
import pandas as pd
from portfolio_lab.research.optimization import minimum_variance

covariance = pd.DataFrame(
    [[0.0001, 0.0], [0.0, 0.0004]],
    index=["ASSET_A", "ASSET_B"],
    columns=["ASSET_A", "ASSET_B"],
)
result = minimum_variance(covariance, max_weight=1.0)
print(result.weights)  # Approximately 0.8, 0.2 (inverse variance).
print(result.daily_variance)  # Approximately 0.00008, without annualization.

capped = minimum_variance(covariance, max_weight=0.6)
print(capped.weights)  # Approximately 0.6, 0.4.
```

## Inputs and solver policy

`statistics.validate_covariance` checks shape, matching unique asset labels,
finite real entries, strictly positive diagonal variances, symmetry and positive
semidefiniteness within `1e-10 * max(diagonal variance)`. Inputs are not modified.
The cap must be a real finite number in `(0, 1]`; booleans and numeric strings are
rejected. `asset_count * max_weight < 1` fails before invoking the solver, without
an infeasibility tolerance. The default cap is 100%, suitable for small examples;
research runs must explicitly choose their concentration limit.

SLSQP starts from equal weights. The objective is divided by the largest diagonal
variance to avoid premature convergence on tiny daily variances. The analytic
gradient is `2 * scaled_covariance @ w` for symmetric input; for tolerated
asymmetry the exact quadratic derivative `(scaled_covariance +
scaled_covariance.T) @ w` is used. The budget equality also has an explicit
gradient. The fixed settings are `ftol=1e-12` and `maxiter=1000`.

Singular positive semidefinite matrices are accepted. The algorithm does not
invert the matrix, add jitter or impose a condition-number cutoff. Multiple
optimal allocations may exist; the equal starting allocation is retained if
already optimal, with no additional tie-breaking objective. The returned weights
are a numerical solution, not evidence of uniqueness. Poor conditioning can
reduce weight accuracy even when SLSQP reports convergence.

## Output and failure handling

The returned frozen `MinimumVarianceResult` contains:

| Field | Meaning |
|---|---|
| `weights` | pandas Series named `weight`, in the input asset order |
| `daily_variance` | Recomputed `wᵀ Σ w`, in squared daily decimal-return units |
| `solver_status`, `solver_message` | SLSQP termination diagnostics; only success returns a result |
| `iterations` | Solver iteration count |
| `scaled_objective` | Recomputed `daily_variance / objective_scale`, before restoring daily units |
| `objective_scale` | Largest input diagonal variance |
| `covariance_condition_number` | Validator's 2-norm condition number; can be infinite for singular inputs |
| `budget_residual` | Signed `sum(weights) - 1` |
| `lower_bound_violation` | `max(0, -min(weights))` |
| `upper_bound_violation` | `max(0, max(weights) - max_weight)` |

Independently of the solver success flag, output must be a real finite vector of
exactly one weight per asset. Absolute budget residual and each bound violation
must be at most `1e-8`. Variance is recomputed from the validated weights rather
than trusting the solver's cached objective. It must be finite and no more
negative than `1e-10 * objective_scale`. Tolerated input roundoff can produce a
tiny negative quadratic value around a zero-risk solution; it is returned raw,
not clipped, and must be interpreted as numerical near-zero rather than negative
economic risk. Similarly, accepted weight and budget residuals are reported
without clipping or renormalization.

Invalid inputs and infeasible caps raise `ValueError`. Failed solves or rejected
solver output raise `OptimizationError` (a `RuntimeError`) with solver status,
iteration count and message. There is no fallback portfolio. The
[rolling scheduler](walk-forward.md) attaches the signal date and stops on failure.
The [run-bundle writer](run-bundles.md) saves a selected strategy's diagnostics,
covariance and input hashes.

## Verification and limits

`tests/unit/test_optimization.py` checks inverse-variance and correlated two-asset
analytic optima, symmetric equal-risk inputs, active upper/zero bounds, multiple
active caps, exact cap feasibility and one-asset input. It also checks singular
flat/zero-risk objectives, gradients against finite differences, both statistics
estimators, preserved asset order and unchanged input matrices. Common positive
covariance scales from `1e-100` to `1e100` preserve weights within absolute `1e-6`
on the tested active/inactive-cap examples. This is a fixture accuracy check, not
a universal weight-error guarantee from SLSQP's `ftol` setting.

Failure tests cover invalid inputs, infeasible caps, failed solver status and
malformed, nonfinite or infeasible output despite a success flag. Tests also
verify that accepted roundoff residuals are retained and the objective is
independently recomputed. All tests use offline deterministic inputs.

This API implements only one-window optimization. Calendar-aware rolling windows,
equal-weight targets and execution dates are available through the separate
rolling scheduler, and versioned run inputs can be saved with the bundle API.
Holdings, costs and out-of-sample performance evaluation remain planned.
These optimizer checks make no claim about investment
performance.
