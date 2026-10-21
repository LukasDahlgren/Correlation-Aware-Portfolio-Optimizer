"""Offline integration of the implemented provider-to-portfolio pipeline."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

from portfolio_lab.data.preparation import calculate_returns, load_yahoo_snapshot
from portfolio_lab.data.yahoo import download_yahoo_snapshot
from portfolio_lab.research.optimization import minimum_variance
from portfolio_lab.research.statistics import estimate_statistics


@pytest.mark.parametrize("estimator", ["sample_covariance", "ledoit_wolf_covariance"])
def test_downloaded_snapshot_produces_known_portfolio(tmp_path, monkeypatch, estimator):
    # B has half of A's return deviations. The sample optimum hits the 80% cap;
    # Ledoit-Wolf's partial shrinkage gives the interior optimum (0.75, 0.25).
    expected_returns = pd.DataFrame(
        {"B": [0.02, 0.03, 0.04, 0.03], "A": [0.02, 0.04, 0.06, 0.04]},
        index=pd.to_datetime(["2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08"]),
    )
    sessions = pd.to_datetime(
        ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08"]
    ).tz_localize("America/New_York")
    tickers = {}
    for symbol in expected_returns.columns:
        prices = np.concatenate(
            ([100.0], 100.0 * np.cumprod(1.0 + expected_returns[symbol].to_numpy()))
        )
        history = pd.DataFrame({"Adj Close": prices}, index=sessions)
        tickers[symbol] = SimpleNamespace(
            history=Mock(return_value=history),
            get_history_metadata=Mock(return_value={"currency": "USD"}),
        )
    monkeypatch.setattr("portfolio_lab.data.yahoo.yf.Ticker", tickers.__getitem__)

    directory = download_yahoo_snapshot(
        ["B", "A"],
        date(2024, 1, 1),
        date(2024, 1, 9),
        tmp_path / "snapshot",
        currency="USD",
        calendar="XNYS",
    )
    snapshot = load_yahoo_snapshot(directory)
    returns = calculate_returns(snapshot.prices, calendar=snapshot.metadata["calendar"])
    statistics = estimate_statistics(returns)
    covariance = getattr(statistics, estimator)
    result = minimum_variance(covariance, max_weight=0.8)

    expected_returns.index.name = "session"
    pd.testing.assert_frame_equal(returns, expected_returns, atol=1e-14, rtol=0)
    assert result.weights.index.tolist() == ["B", "A"]
    expected_weights = [0.8, 0.2]
    if estimator == "ledoit_wolf_covariance":
        expected_weights = [0.75, 0.25]
    np.testing.assert_allclose(result.weights, expected_weights, atol=1e-6, rtol=0)
