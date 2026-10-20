"""Offline, hand-calculated statistics and distinct validation failures."""

import numpy as np
import pandas as pd
import pytest

from portfolio_lab.preparation import calculate_returns
from portfolio_lab.statistics import estimate_statistics, validate_covariance


@pytest.fixture
def training_returns():
    return pd.DataFrame(
        {"ZZZ": [0.0, 0.01, 0.02], "AAA": [0.0, 0.02, 0.01]},
        index=pd.date_range("2024-01-02", periods=3, name="session"),
    )


@pytest.fixture
def covariance():
    return pd.DataFrame(
        [[0.0001, 0.00005], [0.00005, 0.0001]],
        index=["ZZZ", "AAA"],
        columns=["ZZZ", "AAA"],
    )


def test_pearson_and_sample_covariance_match_hand_calculations(training_returns):
    before = training_returns.copy(deep=True)

    result = estimate_statistics(training_returns)

    # Both means are 0.01; sums of squared deviations are 0.0002 and
    # the cross-product sum is 0.0001. Divide by N - 1 = 2.
    np.testing.assert_allclose(
        result.sample_covariance,
        [[0.0001, 0.00005], [0.00005, 0.0001]],
        atol=1e-18,
        rtol=0,
    )
    np.testing.assert_allclose(result.correlation, [[1, 0.5], [0.5, 1]], atol=1e-14)
    assert result.sample_condition_number == pytest.approx(3.0)
    pd.testing.assert_frame_equal(training_returns, before)
    for matrix in (
        result.correlation,
        result.sample_covariance,
        result.ledoit_wolf_covariance,
    ):
        pd.testing.assert_index_equal(matrix.index, training_returns.columns)
        pd.testing.assert_index_equal(matrix.columns, training_returns.columns)


def test_ledoit_wolf_matches_independent_partial_shrinkage_example():
    returns = pd.DataFrame(
        {"A": [0.02, 0.03, 0.04, 0.03], "B": [0.02, 0.04, 0.06, 0.04]},
        index=pd.date_range("2024-01-02", periods=4),
    )

    result = estimate_statistics(returns)

    # Centered rows: (-.01, -.02), (0, 0), (.01, .02), (0, 0).
    # Empirical covariance (N denominator): [[5e-5, 1e-4], [1e-4, 2e-4]].
    # Target = 1.25e-4 I; squared Frobenius distance to target = 3.125e-8.
    # Estimated covariance noise = (1.25e-7 - 6.25e-8) / 4 = 1.5625e-8.
    # Shrinkage = noise / distance = 0.5.
    assert result.shrinkage == pytest.approx(0.5)
    np.testing.assert_allclose(
        result.ledoit_wolf_covariance,
        [[0.0000875, 0.00005], [0.00005, 0.0001625]],
        atol=1e-18,
        rtol=0,
    )
    np.testing.assert_allclose(result.correlation, np.ones((2, 2)), atol=1e-14)
    assert result.sample_condition_number > 1e12
    assert result.ledoit_wolf_condition_number == pytest.approx(3.0)


def test_negative_correlation_is_preserved(training_returns):
    training_returns["AAA"] = -training_returns["ZZZ"]

    result = estimate_statistics(training_returns)

    np.testing.assert_allclose(result.correlation, [[1, -1], [-1, 1]], atol=1e-14)


def test_single_asset_keeps_matrix_shape_and_daily_units(training_returns):
    result = estimate_statistics(training_returns[["ZZZ"]])

    assert result.correlation.shape == (1, 1)
    assert result.correlation.iloc[0, 0] == pytest.approx(1.0)
    assert result.sample_covariance.iloc[0, 0] == pytest.approx(0.0001)
    assert result.ledoit_wolf_covariance.iloc[0, 0] == pytest.approx(0.0002 / 3)
    assert result.shrinkage == 0
    assert result.sample_condition_number == pytest.approx(1.0)
    assert result.ledoit_wolf_condition_number == pytest.approx(1.0)


def test_two_observations_are_supported(training_returns):
    result = estimate_statistics(training_returns.iloc[:2])

    np.testing.assert_allclose(
        result.sample_covariance, [[0.00005, 0.0001], [0.0001, 0.0002]], atol=1e-18
    )


def test_more_assets_than_observations_allows_singular_sample(training_returns):
    training_returns["CCC"] = training_returns["ZZZ"] * 2
    training_returns["DDD"] = training_returns["AAA"] * 3

    result = estimate_statistics(training_returns)

    assert result.sample_covariance.shape == (4, 4)
    assert result.sample_condition_number > 1e12
    assert np.isfinite(result.ledoit_wolf_condition_number)
    assert np.linalg.eigvalsh(result.ledoit_wolf_covariance).min() > 0


def test_prepared_returns_feed_statistics_without_reapplying_prices():
    prices = pd.DataFrame(
        {"A": [100.0, 102.0, 99.96, 99.96], "B": [50.0, 50.0, 55.0, 49.5]},
        index=pd.date_range("2024-01-02", periods=4),
    )
    returns = calculate_returns(prices, calendar="XNYS")

    result = estimate_statistics(returns)

    # Return columns are [.02, -.02, 0] and [0, .1, -.1], both with mean zero.
    np.testing.assert_allclose(
        result.sample_covariance, [[0.0004, -0.001], [-0.001, 0.01]], atol=1e-16
    )


def test_future_data_cannot_change_estimates_of_supplied_training_slice(
    training_returns,
):
    history = pd.concat(
        [
            training_returns,
            pd.DataFrame(
                {"ZZZ": [0.1, -0.1], "AAA": [-0.2, 0.2]},
                index=pd.date_range("2024-01-05", periods=2),
            ),
        ]
    )
    signal = training_returns.index[-1]
    before = estimate_statistics(history.loc[:signal])
    history.loc[history.index > signal] = [10.0, 20.0]

    after = estimate_statistics(history.loc[:signal])

    pd.testing.assert_frame_equal(after.correlation, before.correlation)
    pd.testing.assert_frame_equal(after.sample_covariance, before.sample_covariance)
    pd.testing.assert_frame_equal(
        after.ledoit_wolf_covariance, before.ledoit_wolf_covariance
    )
    assert after.shrinkage == before.shrinkage


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf])
def test_missing_or_nonfinite_return_is_rejected(training_returns, value):
    training_returns.iloc[1, 0] = value

    with pytest.raises(ValueError, match="finite; missing observations rejected"):
        estimate_statistics(training_returns)


def test_nullable_missing_return_is_rejected(training_returns):
    training_returns["ZZZ"] = pd.array([0.0, pd.NA, 0.02], dtype="Float64")

    with pytest.raises(ValueError, match="finite; missing observations rejected"):
        estimate_statistics(training_returns)


@pytest.mark.parametrize(
    "values", [["0", "1", "2"], [False, True, False], [1j, 2j, 3j]]
)
def test_non_real_numeric_returns_are_rejected(training_returns, values):
    training_returns["ZZZ"] = values

    with pytest.raises(ValueError, match="ZZZ: values must be real numeric"):
        estimate_statistics(training_returns)


@pytest.mark.parametrize("value", [-1.0, -1.1])
def test_total_loss_or_lower_return_is_rejected(training_returns, value):
    training_returns.iloc[1, 0] = value

    with pytest.raises(ValueError, match="greater than -1"):
        estimate_statistics(training_returns)


@pytest.mark.parametrize("value", [0.0, 0.1])
def test_constant_asset_is_rejected_before_shrinkage(training_returns, value):
    training_returns["ZZZ"] = value

    with pytest.raises(ValueError, match="ZZZ: zero-variance"):
        estimate_statistics(training_returns)


def test_numerically_unrepresentable_covariance_is_rejected(training_returns):
    training_returns["ZZZ"] = [1e200, 2e200, 3e200]

    # BLAS implementations differ in whether NumPy's overflow handler sees the
    # matrix multiplication overflow or validation first sees its infinite result.
    with pytest.raises(
        ValueError,
        match="exceed numerical precision|Covariance: values must be finite",
    ):
        estimate_statistics(training_returns)


def test_numerically_unrepresentable_fourth_moments_are_rejected(training_returns):
    training_returns["ZZZ"] = [1e100, 2e100, 3e100]

    with pytest.raises(ValueError, match="exceed numerical precision"):
        estimate_statistics(training_returns)


@pytest.mark.parametrize("count", [0, 1])
def test_insufficient_training_observations_are_rejected(training_returns, count):
    with pytest.raises(ValueError, match="At least two training observations"):
        estimate_statistics(training_returns.iloc[:count])


def test_no_assets_are_rejected(training_returns):
    with pytest.raises(ValueError, match="Asset labels must be nonempty and unique"):
        estimate_statistics(training_returns.iloc[:, :0])


def test_duplicate_assets_are_rejected(training_returns):
    training_returns.columns = ["A", "A"]

    with pytest.raises(ValueError, match="Asset labels must be nonempty and unique"):
        estimate_statistics(training_returns)


@pytest.mark.parametrize("label", ["", " ", 123])
def test_invalid_asset_labels_are_rejected(training_returns, label):
    training_returns.columns = [label, "AAA"]

    with pytest.raises(ValueError, match="Asset labels must be nonempty strings"):
        estimate_statistics(training_returns)


def test_non_datetime_sessions_are_rejected(training_returns):
    training_returns.index = [0, 1, 2]

    with pytest.raises(ValueError, match="DatetimeIndex"):
        estimate_statistics(training_returns)


def test_timezone_aware_sessions_are_rejected(training_returns):
    training_returns.index = training_returns.index.tz_localize("UTC")

    with pytest.raises(ValueError, match="timezone-free"):
        estimate_statistics(training_returns)


def test_intraday_sessions_are_rejected(training_returns):
    training_returns.index += pd.Timedelta(hours=1)

    with pytest.raises(ValueError, match="invalid daily session labels"):
        estimate_statistics(training_returns)


def test_missing_session_label_is_rejected(training_returns):
    training_returns.index = pd.DatetimeIndex(["2024-01-02", pd.NaT, "2024-01-04"])

    with pytest.raises(ValueError, match="invalid daily session labels"):
        estimate_statistics(training_returns)


def test_duplicate_sessions_are_rejected(training_returns):
    training_returns.index = pd.to_datetime(["2024-01-02", "2024-01-02", "2024-01-03"])

    with pytest.raises(ValueError, match="duplicate sessions"):
        estimate_statistics(training_returns)


def test_non_chronological_sessions_are_rejected(training_returns):
    with pytest.raises(ValueError, match="chronological order"):
        estimate_statistics(training_returns.iloc[::-1])


def test_covariance_validation_returns_condition_number_without_mutation(covariance):
    before = covariance.copy(deep=True)

    condition_number = validate_covariance(covariance)

    assert condition_number == pytest.approx(3.0)
    pd.testing.assert_frame_equal(covariance, before)


def test_nonsquare_covariance_is_rejected(covariance):
    with pytest.raises(ValueError, match="square asset-by-asset"):
        validate_covariance(covariance.iloc[:1])


def test_covariance_with_wrong_label_order_is_rejected(covariance):
    with pytest.raises(ValueError, match="labels must match in order"):
        validate_covariance(covariance.iloc[::-1])


def test_covariance_with_duplicate_labels_is_rejected(covariance):
    covariance.columns = ["A", "A"]

    with pytest.raises(ValueError, match="Asset labels must be nonempty and unique"):
        validate_covariance(covariance)


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf])
def test_nonfinite_covariance_is_rejected(covariance, value):
    covariance.iloc[0, 0] = value

    with pytest.raises(ValueError, match="Covariance: values must be finite"):
        validate_covariance(covariance)


@pytest.mark.parametrize("value", [0.0, -0.0001])
def test_nonpositive_covariance_variance_is_rejected(covariance, value):
    covariance.iloc[0, 0] = value

    with pytest.raises(ValueError, match="strictly positive variances"):
        validate_covariance(covariance)


def test_asymmetric_covariance_is_rejected(covariance):
    covariance.iloc[0, 1] += 1e-8

    with pytest.raises(ValueError, match="must be symmetric"):
        validate_covariance(covariance)


@pytest.mark.parametrize("scale", [1.0, 1e-12])
def test_materially_indefinite_covariance_is_rejected_at_any_scale(covariance, scale):
    covariance.iloc[0, 1] = 0.0002
    covariance.iloc[1, 0] = 0.0002

    with pytest.raises(ValueError, match="materially negative eigenvalue"):
        validate_covariance(covariance * scale)


def test_singular_covariance_is_accepted_as_a_diagnostic(covariance):
    covariance.iloc[:, :] = 0.0001

    assert validate_covariance(covariance) > 1e12


def test_tiny_negative_eigenvalue_is_tolerated_without_repair(covariance):
    covariance.iloc[:, :] = [[1.0, 1.0 + 1e-12], [1.0 + 1e-12, 1.0]]
    before = covariance.copy(deep=True)

    assert validate_covariance(covariance) > 1e10
    pd.testing.assert_frame_equal(covariance, before)


def test_tiny_asymmetry_is_tolerated_without_repair(covariance):
    covariance.iloc[0, 1] += 1e-16
    before = covariance.copy(deep=True)

    assert validate_covariance(covariance) == pytest.approx(3.0)
    pd.testing.assert_frame_equal(covariance, before)
