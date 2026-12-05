"""Small hand calculations for the independent lifecycle oracle itself."""

from types import SimpleNamespace

import pandas as pd
import pytest

from tests.lifecycle_reference import LifecycleReferenceError, replay_lifecycle_bundle


def _cell(state, *, total_return=None, settlement_factor=None):
    return {
        "state": state,
        "total_return": total_return,
        "settlement_factor": settlement_factor,
        "source_ref": "synthetic-hand-calculation",
    }


def _bundle(observations, targets, *, cost_bps=0, initial_capital=1000):
    return SimpleNamespace(
        manifest={
            "assets": ["A", "B"],
            "initial_states": ["active", "active"],
            "initial_capital": initial_capital,
            "cost_bps_per_side": cost_bps,
            "sessions": ["2024-01-02"],
        },
        observations={"observations": observations},
        targets=pd.DataFrame(
            [row[1] for row in targets],
            index=pd.to_datetime([row[0] for row in targets]),
            columns=["A", "B"],
        ),
        execution_sessions=pd.to_datetime([row[2] for row in targets]),
    )


def _run(monkeypatch, tmp_path, bundle):
    monkeypatch.setattr(
        "tests.lifecycle_reference.load_lifecycle_bundle", lambda _: bundle
    )
    return replay_lifecycle_bundle(tmp_path)


@pytest.mark.parametrize("cost_bps", [0, 10])
@pytest.mark.parametrize("initial_capital", [1000, 1e12])
def test_total_loss_absorbs_equity_and_cancels_pending_targets(
    monkeypatch, tmp_path, cost_bps, initial_capital
):
    observations = [
        {
            "session": "2024-01-03",
            "values": [
                _cell("active", total_return=0),
                _cell("active", total_return=0),
            ],
        },
        {
            "session": "2024-01-04",
            "values": [
                _cell("suspended", total_return=-0.2),
                _cell("active", total_return=0),
            ],
        },
        {
            "session": "2024-01-05",
            "values": [
                _cell("settled", settlement_factor=0),
                _cell("active", total_return=0),
            ],
        },
        {
            "session": "2024-01-08",
            "values": [_cell("settled"), _cell("active", total_return=0)],
        },
    ]
    bundle = _bundle(
        observations,
        [("2024-01-02", [1, 0], "2024-01-03"), ("2024-01-04", [0, 1], "2024-01-05")],
        cost_bps=cost_bps,
        initial_capital=initial_capital,
    )
    result = _run(monkeypatch, tmp_path, bundle)
    first_equity = initial_capital / (1 + cost_bps / 10000)
    assert result.equity.equity_after_trades.tolist() == pytest.approx(
        [first_equity, first_equity * 0.8, 0, 0]
    )
    assert result.equity.net_daily_return.tolist() == pytest.approx(
        [first_equity / initial_capital - 1, -0.2, -1, 0]
    )
    assert result.equity.cash.tolist() == [0, 0, 0, 0]
    assert result.settlements.entering_exposure.tolist() == pytest.approx(
        [first_equity * 0.8]
    )
    assert result.settlements.cash_proceeds.tolist() == [0]
    cancelled = result.trades.loc[
        result.trades.execution_status == "bankrupt_cancelled"
    ]
    assert cancelled.asset_id.tolist() == ["A", "B"]
    assert cancelled.signed_traded_notional.tolist() == [0, 0]
    assert cancelled.allocated_cost.tolist() == [0, 0]
    assert result.holdings.loc[
        result.holdings.session >= "2024-01-05", "weight"
    ].tolist() == [0, 0, 0, 0]


def test_positive_settlement_is_cash_without_trade_fee(monkeypatch, tmp_path):
    observations = [
        {
            "session": "2024-01-03",
            "values": [
                _cell("active", total_return=0),
                _cell("active", total_return=0),
            ],
        },
        {
            "session": "2024-01-04",
            "values": [
                _cell("settled", settlement_factor=1.2),
                _cell("settled", settlement_factor=0.5),
            ],
        },
    ]
    result = _run(
        monkeypatch,
        tmp_path,
        _bundle(observations, [("2024-01-02", [1, 0], "2024-01-03")]),
    )
    assert result.equity.equity_after_trades.tolist() == [1000, 1200]
    assert result.equity.cash.tolist() == [0, 1200]
    assert result.equity.costs.tolist() == [0, 0]
    assert result.equity.gross_traded_notional.tolist() == [1000, 0]
    assert result.settlements.entering_exposure.tolist() == [1000, 0]
    assert result.settlements.cash_proceeds.tolist() == [1200, 0]


def test_suspended_holdings_cannot_be_sold_on_due_rebalance(monkeypatch, tmp_path):
    observations = [
        {
            "session": "2024-01-03",
            "values": [
                _cell("active", total_return=0),
                _cell("active", total_return=0),
            ],
        },
        {
            "session": "2024-01-04",
            "values": [
                _cell("suspended", total_return=0.1),
                _cell("active", total_return=0),
            ],
        },
    ]
    bundle = _bundle(
        observations,
        [("2024-01-02", [1, 0], "2024-01-03"), ("2024-01-03", [0, 1], "2024-01-04")],
    )
    with pytest.raises(LifecycleReferenceError, match="Cannot trade suspended asset A"):
        _run(monkeypatch, tmp_path, bundle)
