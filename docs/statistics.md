# Training-window statistics

`portfolio_lab.research.statistics.estimate_statistics(training_returns)` is a Python API.
It consumes the daily decimal return table produced by `calculate_returns`,
restricted by the caller to the chronological training window. No additional CLI
command is available.

```python
from portfolio_lab.research.statistics import estimate_statistics, validate_covariance

# `returns` is the calendar-validated table from preparation. Select only dates
# observed by this signal close; the rolling scheduler enforces 252 rows.
training_returns = returns.loc[:"2024-01-31"].tail(252)
statistics = estimate_statistics(training_returns)

print(statistics.correlation)
print(statistics.sample_covariance)
print(statistics.ledoit_wolf_covariance)
print(statistics.shrinkage)
print(statistics.sample_condition_number)
print(statistics.ledoit_wolf_condition_number)

# The validator is also available for other labelled covariance inputs.
condition_number = validate_covariance(statistics.ledoit_wolf_covariance)
```

The example's signal date and training length are caller choices. The API uses
every supplied row, requires at least two rows and one asset, and does not choose
a window, inspect future data, or enforce the strategy's 252-return history. The
[rolling scheduler](walk-forward.md) enforces that history and checks the exchange
calendar. Calendar completeness is also checked during preparation; this API has
no calendar argument and cannot detect an omitted exchange session. Do not pass
the entire research history when estimating an earlier signal.

## Estimates and units

All outputs are asset-by-asset pandas DataFrames with identical row and column
labels in the supplied column order. Inputs are left unchanged.

| Output | Convention |
|---|---|
| `correlation` | Pearson correlation after subtracting each asset's training mean; dimensionless |
| `sample_covariance` | Centered cross-products divided by N−1; daily squared decimal returns |
| `ledoit_wolf_covariance` | Centered Ledoit–Wolf shrinkage covariance; daily squared decimal returns |
| `shrinkage` | Estimated Ledoit–Wolf mixing coefficient in [0, 1] |
| `sample_condition_number` | Spectral (2-norm) condition number of sample covariance |
| `ledoit_wolf_condition_number` | Spectral (2-norm) condition number of shrinkage covariance |

Ledoit–Wolf uses scikit-learn on centered returns with `assume_centered=True`.
A common positive scale keeps fourth moments representable; the covariance is
then restored to daily units. This leaves the shrinkage coefficient unchanged.
It blends empirical covariance (N denominator) with `mu * I`, where `mu` is the
average empirical variance. It does not shrink the N−1 sample covariance. See the official
[LedoitWolf documentation](https://scikit-learn.org/stable/modules/generated/sklearn.covariance.LedoitWolf.html).
No estimate is multiplied by 252 or otherwise annualized.

## Validation and numerical policy

Return inputs must have unique nonempty string asset labels and a timezone-free
DatetimeIndex of unique daily dates in increasing order. Values must be real
numeric, finite, complete, and greater than −1 under the adjusted-price simple
return contract. Booleans, complex numbers and numeric strings are rejected.
Missing observations are rejected before any calculation; there is no filling
or pairwise deletion. Exactly constant assets are rejected before shrinkage,
including constant nonzero returns.

Covariance matrices must be nonempty and square, with matching unique asset
labels in the same order on both axes, finite real entries and strictly positive
diagonal variances. Symmetry errors and negative eigenvalues are tolerated only
up to `1e-10 * max(diagonal variance)`. There is no absolute tolerance floor, so
small daily covariances still receive a scale-aware check. Pearson correlation
also requires a unit diagonal and entries in [−1, 1], within `1e-10`.

Singular positive semidefinite sample covariance is valid as a diagnostic, for
example with perfectly correlated assets or fewer observations than assets.
The condition number may be infinity or a very large finite value due to
rounding. No cutoff is imposed, and shrinkage is not a guarantee of strict
positive definiteness in every input case. The available
[minimum-variance optimizer](optimization.md) accepts singular matrices without
jitter, reports the condition number and does not promise a unique optimum.

Tolerated roundoff does not trigger matrix repair, clipping, diagonal jitter,
asset deletion or weight adjustments. Materially indefinite matrices,
nonpositive variances, and numerical overflow in estimation fail explicitly.

## Verification

`tests/unit/test_statistics.py` uses offline examples with hand-calculated Pearson
correlation, N−1 sample covariance, and partial Ledoit–Wolf shrinkage, plus
prepared-price integration, singular matrices, scale-aware tolerance checks,
return-scale invariance and distinct invalid-input cases. These checks validate
the statistics API. Optimization and rolling scheduling have separate offline
checks; investment results remain future work.
