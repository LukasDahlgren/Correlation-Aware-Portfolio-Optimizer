"""Explicit bankruptcy metrics without changing the positive-equity defaults."""

import numpy as np
import pandas as pd
import pytest

from portfolio_lab.research.comparison import baseline_metrics

POLICY = "absorbing_zero_cancel_targets"


@pytest.fixture
def ledgers():
    sessions = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"])
    equity = pd.DataFrame(
        {
            "session": sessions,
            "equity_before_trades": [100.0, 50.0, 0.0, 0.0],
            "equity_after_trades": [100.0, 50.0, 0.0, 0.0],
            "net_daily_return": [0.0, -0.5, -1.0, 0.0],
            "costs": [0.0, 0.0, 0.0, 0.0],
            "gross_traded_notional": [100.0, 0.0, 0.0, 0.0],
            "cash": [0.0, 0.0, 0.0, 0.0],
        }
    )
    rows = []
    for position, session in enumerate(sessions):
        for asset, weight in (("A", 0.6), ("B", 0.4)):
            actual_weight = weight if position < 2 else 0.0
            rows.append(
                {
                    "session": session,
                    "asset_id": asset,
                    "weight": actual_weight,
                    "exposure": equity.equity_after_trades.iloc[position]
                    * actual_weight,
                }
            )
    return equity, pd.DataFrame(rows)


def metrics(equity, holdings, **overrides):
    arguments = {
        "initial_capital": 100.0,
        "issuer_groups": {"A": "issuer-A", "B": "issuer-B"},
        "bankruptcy_policy": POLICY,
    }
    arguments.update(overrides)
    return baseline_metrics(equity, holdings, **arguments)


def test_hand_calculated_bankruptcy_includes_loss_and_excludes_zero_concentration(
    ledgers,
):
    values = metrics(*ledgers)
    assert len(values) == 10
    assert values["net_growth"] == -1
    assert values["annualized_growth"] == -1
    assert values["max_drawdown"] == -1
    assert values["annualized_volatility"] == pytest.approx(
        np.std([0, -0.5, -1, 0], ddof=1) * np.sqrt(252)
    )
    assert values["fees"] == 0
    assert values["gross_turnover"] == 1
    assert values["max_realized_weight"] == 0.6
    assert values["max_issuer_weight"] == 0.6
    assert values["mean_hhi"] == pytest.approx(0.6**2 + 0.4**2)
    assert values["min_effective_assets"] == pytest.approx(1 / (0.6**2 + 0.4**2))
    assert all(np.isfinite(value) for value in values.values())


def test_default_still_rejects_zero_equity(ledgers):
    with pytest.raises(ValueError, match="remain positive"):
        metrics(*ledgers, bankruptcy_policy=None)


def test_funded_positive_ledgers_have_identical_metrics_with_opt_in(ledgers):
    equity, holdings = ledgers
    equity = equity.iloc[:2]
    holdings = holdings.loc[holdings.session <= equity.session.iloc[-1]]
    assert metrics(equity, holdings) == metrics(
        equity, holdings, bankruptcy_policy=None
    )


@pytest.mark.parametrize("policy", ["unknown", "", False])
def test_unknown_policy_is_rejected(ledgers, policy):
    with pytest.raises(ValueError, match="Unsupported.*policy"):
        metrics(*ledgers, bankruptcy_policy=policy)


def test_bankruptcy_cannot_restart_capital(ledgers):
    equity, holdings = ledgers
    equity.loc[3, ["equity_before_trades", "equity_after_trades"]] = 1
    with pytest.raises(ValueError, match="absorbing"):
        metrics(equity, holdings)


@pytest.mark.parametrize("column", ["costs", "gross_traded_notional", "cash"])
def test_bankrupt_cash_fees_and_notional_are_exact_zero(ledgers, column):
    equity, holdings = ledgers
    equity.loc[2, column] = 1e-14
    with pytest.raises(ValueError, match="exactly zero"):
        metrics(equity, holdings)


@pytest.mark.parametrize("column", ["exposure", "weight"])
def test_bankrupt_holdings_balances_are_exact_zero(ledgers, column):
    equity, holdings = ledgers
    holdings.loc[holdings.session == equity.session.iloc[2], column] = 1e-14
    with pytest.raises(ValueError, match="exactly zero"):
        metrics(equity, holdings)


@pytest.mark.parametrize(("position", "reported"), [(2, -1 + 1e-14), (3, 1e-14)])
def test_loss_and_later_zero_returns_use_exact_convention(ledgers, position, reported):
    equity, holdings = ledgers
    equity.loc[position, "net_daily_return"] = reported
    with pytest.raises(ValueError, match="exactly -1 on loss then zero"):
        metrics(equity, holdings)


@pytest.mark.parametrize("column", ["equity_before_trades", "equity_after_trades"])
def test_negative_equity_is_rejected(ledgers, column):
    equity, holdings = ledgers
    equity.loc[2, column] = -1e-14
    with pytest.raises(ValueError, match="nonnegative"):
        metrics(equity, holdings)


def test_zero_before_cannot_fund_positive_after(ledgers):
    equity, holdings = ledgers
    equity.loc[2, "equity_after_trades"] = 1
    with pytest.raises(ValueError, match="Zero pre-trade"):
        metrics(equity, holdings)


def test_no_funded_end_of_day_session_cannot_define_concentration(ledgers):
    equity, holdings = ledgers
    equity[["equity_before_trades", "equity_after_trades"]] = 0
    with pytest.raises(ValueError, match="at least one funded"):
        metrics(equity, holdings)


def test_lifecycle_requires_exposures_to_validate_zero_balances(ledgers):
    equity, holdings = ledgers
    with pytest.raises(ValueError, match="require holdings exposures"):
        metrics(equity, holdings.drop(columns="exposure"))


@pytest.mark.parametrize("column", ["costs", "gross_traded_notional"])
def test_negative_funded_fees_or_notional_is_rejected(ledgers, column):
    equity, holdings = ledgers
    equity.loc[0, column] = -1e-14
    with pytest.raises(ValueError, match="nonnegative"):
        metrics(equity, holdings)


def test_missing_funded_weight_fails_instead_of_dropping_security(ledgers):
    equity, holdings = ledgers
    holdings.loc[0, "weight"] = np.nan
    with pytest.raises(ValueError, match="complete and finite"):
        metrics(equity, holdings)


def test_partial_settlement_cash_is_a_concentration_exposure(ledgers):
    equity, holdings = ledgers
    equity = equity.iloc[:2].copy()
    holdings = holdings.loc[holdings.session <= equity.session.iloc[-1]].copy()
    equity.loc[1, "cash"] = 50
    holdings.loc[holdings.session == equity.session.iloc[1], ["weight", "exposure"]] = 0
    values = metrics(equity, holdings)
    assert values["net_growth"] == -0.5
    assert values["mean_hhi"] == pytest.approx((0.52 + 1) / 2)
    assert values["min_effective_assets"] == 1
