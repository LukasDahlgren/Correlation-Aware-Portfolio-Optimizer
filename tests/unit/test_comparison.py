"""Hand-calculated descriptive metrics and invalid ledger inputs."""

import numpy as np
import pandas as pd
import pytest

from portfolio_lab.research.comparison import baseline_metrics


@pytest.fixture
def ledgers():
    sessions = pd.to_datetime(["2024-01-02", "2024-01-03"])
    equity = pd.DataFrame(
        {
            "session": sessions,
            "equity_before_trades": [91.0, 110.0],
            "equity_after_trades": [90.0, 108.0],
            "net_daily_return": [-0.1, 0.2],
            "costs": [1.0, 2.0],
            "gross_traded_notional": [45.0, 55.0],
            "cash": [0.0, 0.0],
        }
    )
    holdings = pd.DataFrame(
        {
            "session": [sessions[0], sessions[0], sessions[1], sessions[1]],
            "asset_id": ["A", "B", "A", "B"],
            "weight": [0.6, 0.4, 0.6, 0.4],
        }
    )
    return equity, holdings


def metrics(equity, holdings):
    return baseline_metrics(
        equity,
        holdings,
        initial_capital=100.0,
        issuer_groups={"A": "same-company", "B": "same-company"},
    )


def test_hand_calculated_metrics_include_initial_drawdown_and_entry(ledgers):
    values = metrics(*ledgers)
    assert values["net_growth"] == pytest.approx(0.08)
    assert values["annualized_growth"] == pytest.approx(1.08**126 - 1)
    assert values["annualized_volatility"] == pytest.approx(
        np.std([-0.1, 0.2], ddof=1) * np.sqrt(252)
    )
    assert values["max_drawdown"] == pytest.approx(-0.1)
    assert values["gross_turnover"] == pytest.approx(45 / 91 + 55 / 110)
    assert values["fees"] == 3
    assert values["max_realized_weight"] == 0.6
    assert values["max_issuer_weight"] == 1
    assert values["mean_hhi"] == pytest.approx(0.52)
    assert values["min_effective_assets"] == pytest.approx(1 / 0.52)


def test_inconsistent_daily_return_rejected(ledgers):
    equity, holdings = ledgers
    equity.loc[0, "net_daily_return"] = 0
    with pytest.raises(ValueError, match="reconcile"):
        metrics(equity, holdings)


def test_missing_holding_rejected(ledgers):
    equity, holdings = ledgers
    with pytest.raises(ValueError, match="complete and finite"):
        metrics(equity, holdings.iloc[:-1])


def test_incomplete_issuer_mapping_rejected(ledgers):
    equity, holdings = ledgers
    with pytest.raises(ValueError, match="every security"):
        baseline_metrics(
            equity, holdings, initial_capital=100, issuer_groups={"A": "A"}
        )


def test_duplicate_holding_rejected(ledgers):
    equity, holdings = ledgers
    with pytest.raises(ValueError, match="Duplicate holdings"):
        metrics(equity, pd.concat([holdings, holdings.iloc[:1]]))


def test_cash_counts_as_explicit_concentration_exposure(ledgers):
    equity, holdings = ledgers
    equity["cash"] = equity["equity_after_trades"] * 0.5
    holdings["weight"] *= 0.5
    values = metrics(equity, holdings)
    assert values["mean_hhi"] == pytest.approx(0.09 + 0.04 + 0.25)


def test_nonfinite_ledger_rejected(ledgers):
    equity, holdings = ledgers
    equity.loc[0, "costs"] = np.nan
    with pytest.raises(ValueError, match="finite"):
        metrics(equity, holdings)
