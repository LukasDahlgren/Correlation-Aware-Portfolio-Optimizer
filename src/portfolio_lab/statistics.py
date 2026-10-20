"""Daily return statistics fitted only to a caller-supplied training window."""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.covariance import ledoit_wolf

# Absolute symmetry/eigenvalue tolerance is this fraction of the largest variance.
# There is no absolute floor: small daily covariances still need valid structure.
MATRIX_RELATIVE_TOLERANCE = 1e-10


@dataclass(frozen=True)
class ReturnStatistics:
    """Labelled daily estimates and diagnostics, in the input asset order.

    Sample covariance uses N - 1; Ledoit-Wolf shrinks the N-denominator empirical
    covariance towards a scaled identity. Neither covariance is annualized.
    Condition numbers use the spectral (2-)norm; singular matrices can produce
    infinity or very large finite values because of floating-point rounding.
    """

    correlation: pd.DataFrame
    sample_covariance: pd.DataFrame
    ledoit_wolf_covariance: pd.DataFrame
    sample_condition_number: float
    ledoit_wolf_condition_number: float
    shrinkage: float


def _validate_assets(assets: pd.Index) -> None:
    if assets.empty or assets.has_duplicates:
        raise ValueError("Asset labels must be nonempty and unique")
    for asset in assets:
        if not isinstance(asset, str) or not asset.strip():
            raise ValueError("Asset labels must be nonempty strings")


def _real_values(table: pd.DataFrame, *, name: str) -> np.ndarray:
    for asset in table.columns:
        values = table[asset]
        if (
            not pd.api.types.is_numeric_dtype(values)
            or pd.api.types.is_bool_dtype(values)
            or pd.api.types.is_complex_dtype(values)
        ):
            raise ValueError(f"{name}, {asset}: values must be real numeric values")
    values = table.to_numpy(dtype=float, na_value=np.nan)
    if not np.isfinite(values).all():
        raise ValueError(
            f"{name}: values must be finite; missing observations rejected"
        )
    return values


def validate_covariance(covariance: pd.DataFrame) -> float:
    """Validate a labelled covariance matrix and return its 2-norm condition number.

    Require matching row/column asset order, finite real values, positive diagonal
    variances, symmetry and positive semidefiniteness. Symmetry errors and negative
    eigenvalues up to 1e-10 times the largest diagonal variance are tolerated.
    Singular matrices are allowed as diagnostics. No values are repaired or added
    to the diagonal, and no condition-number cutoff is imposed.
    """
    if not isinstance(covariance, pd.DataFrame):
        raise ValueError("Covariance must be a labelled DataFrame")
    _validate_assets(covariance.columns)
    asset_count = len(covariance.columns)
    if covariance.shape != (asset_count, asset_count):
        raise ValueError("Covariance must be a square asset-by-asset matrix")
    if not covariance.index.equals(covariance.columns):
        raise ValueError("Covariance row and column labels must match in order")
    values = _real_values(covariance, name="Covariance")
    variances = np.diag(values)
    if (variances <= 0).any():
        raise ValueError("Covariance must have strictly positive variances")
    tolerance = MATRIX_RELATIVE_TOLERANCE * float(variances.max())
    if not np.allclose(values, values.T, atol=tolerance, rtol=0):
        raise ValueError("Covariance must be symmetric within numerical tolerance")
    try:
        eigenvalues = np.linalg.eigvalsh(values)
        if eigenvalues[0] < -tolerance:
            raise ValueError("Covariance has a materially negative eigenvalue")
        condition_number = float(np.linalg.cond(values))
    except np.linalg.LinAlgError as error:
        raise ValueError(f"Covariance decomposition failed: {error}") from error
    if not np.isfinite(eigenvalues).all() or np.isnan(condition_number):
        raise ValueError("Covariance decomposition produced invalid diagnostics")
    return condition_number


def _validate_training_returns(training_returns: pd.DataFrame) -> np.ndarray:
    if not isinstance(training_returns, pd.DataFrame):
        raise ValueError("Training returns must be a labelled DataFrame")
    _validate_assets(training_returns.columns)
    if len(training_returns) < 2:
        raise ValueError("At least two training observations are required")
    sessions = training_returns.index
    if not isinstance(sessions, pd.DatetimeIndex):
        raise ValueError("Training returns must have a DatetimeIndex of sessions")
    if sessions.tz is not None:
        raise ValueError("Training sessions must be timezone-free date labels")
    if sessions.hasnans or not sessions.equals(sessions.normalize()):
        raise ValueError("Training returns contain invalid daily session labels")
    if sessions.has_duplicates:
        raise ValueError("Training returns contain duplicate sessions")
    if not sessions.is_monotonic_increasing:
        raise ValueError("Training sessions must be in chronological order")
    values = _real_values(training_returns, name="Training returns")
    if (values <= -1).any():
        raise ValueError("Training simple returns must be greater than -1")
    # Test constant columns directly: subtracting a rounded mean can otherwise
    # give an exactly constant series a tiny, spurious positive variance.
    for asset_index, asset in enumerate(training_returns.columns):
        if np.all(values[:, asset_index] == values[0, asset_index]):
            raise ValueError(f"{asset}: zero-variance training returns")
    return values


def estimate_statistics(training_returns: pd.DataFrame) -> ReturnStatistics:
    """Estimate Pearson correlation, sample covariance and Ledoit-Wolf covariance.

    Rows must be complete chronological sessions of decimal simple returns and
    columns unique asset strings. The caller must select the training window and
    validate its exchange calendar during preparation. This function uses every
    supplied row; it does not select dates, fill gaps or delete observations.
    Require at least two observations and one nonconstant asset. Inputs are not
    modified; all output matrices preserve asset order on both axes.
    """
    values = _validate_training_returns(training_returns)
    assets = training_returns.columns
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            # Shapes: centered is (sessions, assets); covariance is (assets, assets).
            centered = values - values.mean(axis=0)
            sample_values = centered.T @ centered / (len(values) - 1)
            sample_covariance = pd.DataFrame(
                sample_values, index=assets, columns=assets
            )
            sample_condition_number = validate_covariance(sample_covariance)
            standard_deviations = np.sqrt(np.diag(sample_values))
            correlation_values = sample_values / standard_deviations[:, None]
            correlation_values = correlation_values / standard_deviations[None, :]
            # Shrinkage depends on fourth moments. A common scale keeps those
            # moments representable without changing the mixing coefficient.
            return_scale = float(np.abs(centered).max())
            normalized_returns = centered / return_scale
            normalized_covariance, shrinkage = ledoit_wolf(
                normalized_returns, assume_centered=True
            )
            shrunk_values = normalized_covariance * return_scale * return_scale
    except FloatingPointError as error:
        raise ValueError(
            f"Return statistics exceed numerical precision: {error}"
        ) from error

    correlation = pd.DataFrame(correlation_values, index=assets, columns=assets)
    validate_covariance(correlation)
    if (
        not np.allclose(
            np.diag(correlation_values), 1.0, atol=MATRIX_RELATIVE_TOLERANCE, rtol=0
        )
        or (np.abs(correlation_values) > 1.0 + MATRIX_RELATIVE_TOLERANCE).any()
    ):
        raise ValueError(
            "Pearson correlation must have unit diagonal and values in [-1, 1]"
        )
    ledoit_wolf_covariance = pd.DataFrame(shrunk_values, index=assets, columns=assets)
    ledoit_wolf_condition_number = validate_covariance(ledoit_wolf_covariance)
    if not np.isfinite(shrinkage) or not 0 <= shrinkage <= 1:
        raise ValueError(
            "Ledoit-Wolf shrinkage coefficient must be finite and in [0, 1]"
        )
    return ReturnStatistics(
        correlation=correlation,
        sample_covariance=sample_covariance,
        ledoit_wolf_covariance=ledoit_wolf_covariance,
        sample_condition_number=sample_condition_number,
        ledoit_wolf_condition_number=ledoit_wolf_condition_number,
        shrinkage=float(shrinkage),
    )
