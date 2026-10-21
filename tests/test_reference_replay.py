"""Independent hand examples and invariants for the tests-only replay oracle."""

import hashlib
import json
import math
from datetime import date
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.research.walk_forward import generate_target_schedule
from portfolio_lab.run_bundle import RunSettings, write_run_bundle
from tests.reference_replay import (
    ReferenceReplay,
    ReplayError,
    _check_state,
    replay_bundle,
)

FIXTURE = Path(__file__).parent / "fixtures" / "tiny_accounting"


def _json_bytes(value: object) -> bytes:
    return (
        json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode()


def _digest(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def _fixed_bundle(
    directory: Path,
    returns: list[list[float]],
    targets: list[list[float]],
    *,
    assets: list[str] | None = None,
    cost_bps: float = 100.0,
    capital: float = 1000.0,
    cap: float = 1.0,
) -> Path:
    """Write explicit fixed inputs; always exercise the real bundle validator.

    Signals are consecutive, starting at the valuation close; remaining days
    have no trades. The existing fixture provides only contract boilerplate.
    """
    if assets is None:
        assets = [f"ASSET_{index}" for index in range(len(returns[0]))]
    sessions = trading_sessions(date(2024, 1, 30), date(2024, 4, 1), "XNYS")
    evaluation = sessions[1 : len(returns) + 1]
    manifest = json.loads((FIXTURE / "input" / "manifest.json").read_text())
    manifest.update(
        assets=assets,
        initial_capital=capital,
        cost_bps_per_side=cost_bps,
        max_weight=cap,
        last_evaluation_session=str(evaluation[-1].date()),
    )
    manifest["provenance"]["description"] = "Synthetic reference replay inputs"
    manifest["provenance"]["metadata"] = {
        "adjustment": "Synthetic total returns; no separate dividends",
        "source_hash_recipe": "SHA-256 of source CSV and test module bytes",
    }
    manifest["software"].update(
        revision="offline-replay-tests",
        working_tree_dirty=True,
        source_sha256=_digest(Path(__file__).read_bytes()),
    )
    manifest["experiment"]["universe_policy"] = (
        f"{len(assets)} synthetic assets; accounting tests only"
    )
    files = {
        "returns.csv": pd.DataFrame(
            returns, index=pd.DatetimeIndex(evaluation, name="session"), columns=assets
        )
        .to_csv(float_format="%.17g")
        .encode()
    }
    target_rows = []
    estimate_files = []
    for index, weights in enumerate(targets):
        signal = str(sessions[index].date())
        for asset, weight in zip(assets, weights, strict=True):
            target_rows.append([signal, asset, weight])
        estimate = {
            "signal_session": signal,
            "execution_session": str(sessions[index + 1].date()),
            "training_start_session": None,
            "training_observations": None,
            "covariance": None,
            "condition_number": None,
            "shrinkage": None,
            "optimizer": None,
        }
        filename = f"estimates/{signal}.json"
        estimate_files.append(filename)
        files[filename] = _json_bytes(estimate)
    files["targets.csv"] = (
        pd.DataFrame(
            target_rows, columns=["signal_session", "asset_id", "target_weight"]
        )
        .to_csv(index=False, float_format="%.17g")
        .encode()
    )
    manifest["estimates_files"] = estimate_files
    manifest["provenance"]["source_sha256"] = {
        "returns.csv": _digest(files["returns.csv"]),
        "targets.csv": _digest(files["targets.csv"]),
    }
    manifest.pop("configuration_sha256")
    manifest.pop("sha256")
    configuration_hash = _digest(_json_bytes(manifest))
    manifest["configuration_sha256"] = configuration_hash
    manifest["sha256"] = {}
    for filename, contents in files.items():
        manifest["sha256"][filename] = _digest(contents)
        path = directory / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
    (directory / "manifest.json").write_bytes(_json_bytes(manifest))
    return directory


def _assert_invariants(result: ReferenceReplay, cost_bps: float) -> None:
    """Reconcile all ledger rows, not only final wealth."""
    previous_equity = result.initial_capital
    for row in result.equity.itertuples(index=False):
        holdings = result.holdings[result.holdings["session"] == row.session]
        trades = result.trades[result.trades["execution_session"] == row.session]
        assert row.equity_after_trades > 0
        assert math.isfinite(row.net_daily_return)
        assert row.costs >= 0
        assert row.equity_after_trades <= row.equity_before_trades
        assert row.equity_after_trades == pytest.approx(
            row.equity_before_trades - row.costs, abs=1e-8, rel=1e-10
        )
        assert row.equity_after_trades == pytest.approx(
            row.cash + math.fsum(holdings["exposure"]), abs=1e-8, rel=1e-10
        )
        assert row.net_daily_return == pytest.approx(
            row.equity_after_trades / previous_equity - 1, abs=1e-14
        )
        np.testing.assert_allclose(
            holdings["weight"],
            holdings["exposure"] / row.equity_after_trades,
            atol=1e-14,
            rtol=1e-12,
        )
        assert row.gross_traded_notional == pytest.approx(
            math.fsum(abs(value) for value in trades["signed_traded_notional"]),
            abs=1e-8,
            rel=1e-10,
        )
        assert row.costs == pytest.approx(
            math.fsum(trades["allocated_cost"]), abs=1e-8, rel=1e-10
        )
        np.testing.assert_allclose(
            trades["signed_traded_notional"],
            trades["post_exposure"] - trades["pre_exposure"],
            atol=1e-8,
            rtol=1e-10,
        )
        np.testing.assert_allclose(
            trades["allocated_cost"],
            abs(trades["signed_traded_notional"]) * cost_bps / 10000,
            atol=1e-8,
            rtol=1e-10,
        )
        previous_equity = row.equity_after_trades


def test_every_golden_ledger_field_matches_hand_calculation():
    result = replay_bundle(FIXTURE / "input")

    assert result.initial_session == pd.Timestamp("2024-01-30")
    assert result.initial_capital == 1000
    for name in ("equity", "holdings", "trades"):
        dates = ["session"]
        if name == "trades":
            dates = ["signal_session", "execution_session"]
        expected = pd.read_csv(FIXTURE / "expected" / f"{name}.csv", parse_dates=dates)
        for column in expected.columns:
            if column in dates:
                expected[column] = expected[column].astype("datetime64[ns]")
            elif column != "asset_id":
                expected[column] = expected[column].astype(float)
        pd.testing.assert_frame_equal(
            getattr(result, name), expected, check_exact=False, atol=1e-8, rtol=1e-10
        )
    _assert_invariants(result, 100)


def test_flat_market_without_further_trades_preserves_post_entry_equity(tmp_path):
    directory = _fixed_bundle(tmp_path, [[0, 0]] * 3, [[0.5, 0.5]])

    result = replay_bundle(directory)

    np.testing.assert_allclose(result.equity["equity_after_trades"], 1000 / 1.01)
    assert result.equity["costs"].tolist() == pytest.approx([1000 / 101, 0, 0])
    assert result.equity["net_daily_return"].tolist() == pytest.approx([-1 / 101, 0, 0])
    assert len(result.trades) == 2
    _assert_invariants(result, 100)


def test_zero_cost_single_asset_entry_lag_and_no_terminal_liquidation(tmp_path):
    directory = _fixed_bundle(tmp_path, [[0.9], [0.1], [-0.2]], [[1]], cost_bps=0)

    result = replay_bundle(directory)

    np.testing.assert_allclose(result.equity["equity_after_trades"], [1000, 1100, 880])
    np.testing.assert_allclose(result.holdings["exposure"], [1000, 1100, 880])
    assert result.equity["costs"].tolist() == [0, 0, 0]
    assert result.trades["execution_session"].tolist() == [pd.Timestamp("2024-01-31")]
    assert result.holdings.iloc[-1]["weight"] == 1
    _assert_invariants(result, 0)


def test_drift_can_exceed_target_cap_without_unscheduled_rebalance(tmp_path):
    directory = _fixed_bundle(
        tmp_path, [[0, 0], [1, 0], [0, 0]], [[0.5, 0.5]], cost_bps=0, cap=0.6
    )

    result = replay_bundle(directory)

    last = result.holdings[result.holdings["session"] == pd.Timestamp("2024-02-02")]
    np.testing.assert_allclose(last["weight"], [2 / 3, 1 / 3])
    np.testing.assert_allclose(last["exposure"], [1000, 500])
    assert len(result.trades) == 2
    _assert_invariants(result, 0)


def test_rebalance_to_current_realized_weights_has_no_material_trade_or_fee(tmp_path):
    directory = _fixed_bundle(
        tmp_path, [[0, 0], [0.5, -0.5]], [[0.5, 0.5], [0.75, 0.25]]
    )

    result = replay_bundle(directory)

    assert result.equity.iloc[1]["costs"] == pytest.approx(0, abs=1e-12)
    assert result.equity.iloc[1]["gross_traded_notional"] == pytest.approx(0, abs=1e-10)
    np.testing.assert_allclose(result.holdings.iloc[-2:]["weight"], [0.75, 0.25])
    _assert_invariants(result, 100)


def test_changed_stock_set_sells_removed_assets_and_preserves_asset_order(tmp_path):
    assets = ["Z,quoted", 'A"quoted', "M", "B"]
    directory = _fixed_bundle(
        tmp_path,
        [[0] * 4] * 3,
        [[0.5, 0.5, 0, 0], [0, 0, 0.25, 0.75]],
        assets=assets,
    )

    result = replay_bundle(directory)

    entry_equity = 1000 / 1.01
    rebalance_equity = entry_equity * 0.99 / 1.01
    np.testing.assert_allclose(
        result.equity["equity_after_trades"],
        [entry_equity, rebalance_equity, rebalance_equity],
    )
    rebalance = result.trades.iloc[4:]
    assert rebalance["asset_id"].tolist() == assets
    assert (rebalance.iloc[:2]["signed_traded_notional"] < 0).all()
    assert (rebalance.iloc[2:]["signed_traded_notional"] > 0).all()
    np.testing.assert_allclose(rebalance.iloc[:2]["post_exposure"], 0, atol=0)
    np.testing.assert_allclose(result.holdings.iloc[-4:]["weight"], [0, 0, 0.25, 0.75])
    assert len(result.holdings) == 12
    _assert_invariants(result, 100)


def test_future_returns_do_not_change_earlier_ledgers(tmp_path):
    original = _fixed_bundle(
        tmp_path / "original",
        [[0.5, -0.5], [0.1, 0], [-0.1, 0.2]],
        [[0.6, 0.4], [0.5, 0.5]],
    )
    changed = _fixed_bundle(
        tmp_path / "changed",
        [[0.5, -0.5], [0.1, 0], [0.8, -0.2]],
        [[0.6, 0.4], [0.5, 0.5]],
    )

    before = replay_bundle(original)
    after = replay_bundle(changed)

    for name in ("equity", "holdings", "trades"):
        date_column = "execution_session" if name == "trades" else "session"
        first = getattr(before, name)
        second = getattr(after, name)
        pd.testing.assert_frame_equal(
            first[first[date_column] < "2024-02-02"],
            second[second[date_column] < "2024-02-02"],
            check_exact=True,
        )
    assert (
        before.equity.iloc[-1]["equity_after_trades"]
        != (after.equity.iloc[-1]["equity_after_trades"])
    )


@pytest.mark.parametrize("capital", [1e-6, 1000, 1e12])
def test_currency_scale_does_not_change_fee_solution(tmp_path, capital):
    directory = _fixed_bundle(
        tmp_path, [[0, 0], [0, 0]], [[1, 0], [0, 1]], capital=capital, cost_bps=250
    )

    result = replay_bundle(directory)

    np.testing.assert_allclose(
        result.equity["equity_after_trades"] / capital,
        [1 / 1.025, 0.975 / 1.025**2],
        rtol=1e-12,
        atol=1e-14,
    )
    _assert_invariants(result, 250)


def test_accepted_weight_residuals_remain_in_exposures_and_cash(tmp_path):
    weights = [-1e-9, 1 + 2e-9]
    directory = _fixed_bundle(tmp_path, [[0, 0], [0, 0]], [weights])

    result = replay_bundle(directory)

    np.testing.assert_allclose(result.holdings.iloc[:2]["weight"], weights, atol=1e-14)
    assert result.holdings.iloc[0]["exposure"] < 0
    assert result.equity.iloc[0]["cash"] < 0
    assert result.equity.iloc[0]["cash"] == pytest.approx(
        -1e-9 * result.equity.iloc[0]["equity_after_trades"], abs=1e-11
    )
    _assert_invariants(result, 100)


def test_underinvested_roundoff_leaves_positive_cash_without_reinvestment(tmp_path):
    directory = _fixed_bundle(tmp_path, [[0], [0.1]], [[1 - 1e-9]], cost_bps=0)

    result = replay_bundle(directory)

    assert result.equity.iloc[0]["cash"] == pytest.approx(1e-6, abs=1e-12)
    assert result.equity.iloc[1]["cash"] == result.equity.iloc[0]["cash"]
    assert result.holdings.iloc[1]["exposure"] == pytest.approx((1000 - 1e-6) * 1.1)
    _assert_invariants(result, 0)


def test_near_total_transaction_cost_still_matches_analytic_rotation(tmp_path):
    directory = _fixed_bundle(
        tmp_path, [[0, 0], [0, 0]], [[1, 0], [0, 1]], cost_bps=9999
    )

    result = replay_bundle(directory)

    expected_final = 1000 * (1 - 0.9999) / (1 + 0.9999) ** 2
    assert result.equity.iloc[-1]["equity_after_trades"] == pytest.approx(
        expected_final, abs=1e-10, rel=1e-10
    )
    _assert_invariants(result, 9999)


@pytest.mark.parametrize("asset_count", [1, 5, 20])
def test_seeded_portfolios_reconcile_all_sessions_and_zero_targets(
    tmp_path, asset_count
):
    random = np.random.default_rng(12345)
    returns = random.uniform(-0.1, 0.1, size=(15, asset_count)).tolist()
    targets = []
    for signal_index in range(10):
        weights = random.dirichlet(np.ones(asset_count))
        if asset_count > 1 and signal_index % 2 == 1:
            # The final asset can be held initially, then explicitly sold out.
            weights[-1] = 0
            weights = weights / weights.sum()
        targets.append(weights.tolist())
    directory = _fixed_bundle(tmp_path, returns, targets, cost_bps=25)

    result = replay_bundle(directory)

    assert len(result.holdings) == 15 * asset_count
    assert len(result.trades) == 10 * asset_count
    assert (result.holdings["exposure"] >= 0).all()
    _assert_invariants(result, 25)


def test_replay_is_deterministic_and_leaves_input_files_unchanged():
    directory = FIXTURE / "input"
    before = {}
    for path in directory.rglob("*"):
        if path.is_file():
            before[path] = path.read_bytes()

    first = replay_bundle(directory)
    second = replay_bundle(directory)

    for name in ("equity", "holdings", "trades"):
        pd.testing.assert_frame_equal(getattr(first, name), getattr(second, name))
    after = {}
    for path in directory.rglob("*"):
        if path.is_file():
            after[path] = path.read_bytes()
    assert before == after


def test_invalid_input_fails_before_accounting_starts(tmp_path):
    directory = _fixed_bundle(tmp_path, [[0]], [[1]])
    (directory / "returns.csv").write_text("session,ASSET_0\n2024-01-31,nan\n")

    with patch("tests.reference_replay._rebalance") as rebalance:
        with pytest.raises(ValueError, match="Checksum"):
            replay_bundle(directory)
        rebalance.assert_not_called()


def test_exposure_overflow_fails_with_session_context(tmp_path):
    directory = _fixed_bundle(tmp_path, [[0], [1e308]], [[1]], cost_bps=0)

    with pytest.raises(ReplayError, match="Session 2024-02-01:.*overflow"):
        replay_bundle(directory)


def test_equity_underflow_to_zero_is_rejected(tmp_path):
    directory = _fixed_bundle(
        tmp_path,
        [[0], [-0.99999999999999], [-0.99999999999999]],
        [[1]],
        cost_bps=0,
        capital=1e-300,
    )

    with pytest.raises(ReplayError, match="Session 2024-02-02:.*positive"):
        replay_bundle(directory)


def test_negative_roundoff_exposure_cannot_grow_into_material_short_position(tmp_path):
    directory = _fixed_bundle(
        tmp_path, [[0, 0], [100, 0]], [[-1e-9, 1 + 1e-9]], cost_bps=0
    )

    with pytest.raises(ReplayError, match="Session 2024-02-01:.*negative"):
        replay_bundle(directory)


def test_nonfinite_fee_solution_is_rejected(tmp_path):
    directory = _fixed_bundle(tmp_path, [[0]], [[1]])

    with patch("tests.reference_replay.brentq", return_value=float("nan")):
        with pytest.raises(ReplayError, match="Session 2024-01-31:.*nonfinite"):
            replay_bundle(directory)


def test_incorrect_fee_solution_is_rejected(tmp_path):
    directory = _fixed_bundle(tmp_path, [[0]], [[1]])

    with patch("tests.reference_replay.brentq", return_value=0.5):
        with pytest.raises(ReplayError, match="Self-financing fee equation"):
            replay_bundle(directory)


def test_material_negative_cash_is_rejected():
    with pytest.raises(ReplayError, match="Material negative"):
        _check_state(np.array([1100.0]), -100.0, 1000.0)


def test_unreconciled_state_is_rejected():
    with pytest.raises(ReplayError, match="Cash plus exposures"):
        _check_state(np.array([900.0]), 0.0, 1000.0)


@pytest.mark.parametrize("strategy", ["ledoit_wolf", "sample", "equal_weight"])
def test_scheduled_multistock_bundle_replays_continuously(tmp_path, strategy):
    sessions = trading_sessions(date(2022, 12, 1), date(2024, 4, 3), "XNYS")
    positions = np.arange(len(sessions))
    returns = pd.DataFrame(index=sessions)
    for index in range(5):
        returns[f"ASSET_{index}"] = 0.01 * np.sin(positions / (index + 2))
    schedule = generate_target_schedule(
        returns,
        calendar="XNYS",
        valuation_start_session=date(2024, 1, 25),
        first_evaluation_session=date(2024, 1, 26),
        last_evaluation_session=date(2024, 4, 2),
        max_weight=1.0,
    )
    fixture_manifest = json.loads((FIXTURE / "input" / "manifest.json").read_text())
    fixture_manifest["software"].update(
        revision="offline-replay-tests",
        working_tree_dirty=True,
        source_sha256=_digest(Path(__file__).read_bytes()),
    )
    fixture_manifest["experiment"]["universe_policy"] = (
        "Five synthetic assets; accounting tests only"
    )
    settings = RunSettings(
        run_id=f"reference-{strategy}",
        currency="USD",
        initial_capital=1000,
        cost_bps_per_side=10,
        provenance={
            "description": "Five deterministic synthetic return series",
            "source_sha256": {"full_return_panel": _digest(returns.to_csv().encode())},
            "metadata": {"source_hash_recipe": "DataFrame.to_csv UTF-8 bytes"},
        },
        software=fixture_manifest["software"],
        experiment=fixture_manifest["experiment"],
    )
    directory = tmp_path / "bundle"
    write_run_bundle(
        directory,
        returns=returns,
        schedule=schedule,
        strategy=strategy,
        settings=settings,
    )

    result = replay_bundle(directory)

    assert len(result.equity) == 46
    assert len(result.holdings) == 46 * 5
    assert len(result.trades) == 4 * 5
    assert result.equity.iloc[0]["net_daily_return"] == pytest.approx(-0.001 / 1.001)
    _assert_invariants(result, 10)
    # Explicitly check holdings continue to earn returns across each month-end;
    # there must be no reset of capital or free redeployment between blocks.
    previous = np.zeros(5)
    cash = result.initial_capital
    for row in result.equity.itertuples(index=False):
        expected_pre_equity = cash + np.sum(previous * (1 + returns.loc[row.session]))
        assert row.equity_before_trades == pytest.approx(expected_pre_equity)
        previous = result.holdings.loc[
            result.holdings["session"] == row.session, "exposure"
        ].to_numpy()
        cash = row.cash
