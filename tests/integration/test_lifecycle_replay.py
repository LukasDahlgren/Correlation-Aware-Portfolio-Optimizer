"""Explicit lifecycle events through native replay and an independent oracle."""

import hashlib
import json
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from examples.prepare_lifecycle_demo import observation, prepare_demo
from portfolio_lab.cli import main
from portfolio_lab.lifecycle import (
    load_lifecycle_bundle,
    load_lifecycle_result,
    prepare_lifecycle_request,
    run_lifecycle_cpp,
    write_lifecycle_bundle,
)
from tests.integration.test_cpp_replay import engine as native_engine
from tests.lifecycle_reference import replay_lifecycle_bundle


@pytest.fixture(scope="session")
def engine(tmp_path_factory):
    return native_engine.__wrapped__(tmp_path_factory)


def assert_parity(actual, expected):
    for name in ("equity", "holdings", "trades", "settlements"):
        left = getattr(actual, name)
        right = getattr(expected, name)
        assert left.columns.tolist() == right.columns.tolist()
        assert len(left) == len(right)
        for column in left:
            if column.endswith("session") or column in (
                "asset_id",
                "execution_status",
                "source_ref",
            ):
                assert left[column].tolist() == right[column].tolist()
            else:
                tolerance = 1e-12 if column == "net_daily_return" else 1e-8
                np.testing.assert_allclose(
                    left[column], right[column], atol=tolerance, rtol=1e-10
                )


def write(source: Path, manifest: dict, observations: dict, targets: pd.DataFrame):
    manifest = dict(manifest)
    manifest.pop("sha256", None)
    manifest.pop("configuration_sha256", None)
    return write_lifecycle_bundle(
        source, manifest=manifest, observations=observations, targets=targets
    )


def single_asset_bundle(
    tmp_path, *, capital=1000.0, cost=0.0, factor=0.0, pending=False
):
    prototype = load_lifecycle_bundle(prepare_demo(tmp_path / "prototype"))
    manifest = dict(prototype.manifest)
    manifest.update(
        assets=["A"],
        sessions=["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"],
        initial_states=["active"],
        initial_capital=capital,
        cost_bps_per_side=cost,
    )
    observations = {
        "schema_version": 2,
        "assets": ["A"],
        "observations": [
            {"session": "2024-01-03", "values": [observation("active", 0.0)]},
            {
                "session": "2024-01-04",
                "values": [
                    observation(
                        "settled",
                        settlement_factor=factor,
                        source_ref='invented,"terminal"',
                    )
                ],
            },
            {"session": "2024-01-05", "values": [observation("settled")]},
        ],
    }
    signals = ["2024-01-02", "2024-01-03"] if pending else ["2024-01-02"]
    targets = pd.DataFrame(1.0, index=pd.DatetimeIndex(signals), columns=["A"])
    return write(tmp_path / "source", manifest, observations, targets).directory


@pytest.mark.parametrize("cost", [0.0, 10.0])
def test_listing_suspension_and_terminal_events_have_full_ledger_parity(
    tmp_path, engine, cost
):
    source = prepare_demo(tmp_path / "source", cost_bps=cost)
    result = run_lifecycle_cpp(source, executable=engine, output=tmp_path / "native")
    assert_parity(result, replay_lifecycle_bundle(source))
    assert result.status["schema_version"] == 2
    assert len(result.equity) == 5
    assert len(result.holdings) == 15
    assert len(result.trades) == 6
    assert result.settlements.asset_id.tolist() == ["OLD", "IPO"]
    assert result.settlements.settlement_factor.tolist() == [0.4, 0.0]
    assert result.settlements.cash_proceeds.iloc[1] == 0
    assert load_lifecycle_result(result.directory).status == result.status


def test_hand_calculated_exposures_payout_and_loss(tmp_path, engine):
    source = prepare_demo(tmp_path / "source")
    result = run_lifecycle_cpp(source, executable=engine, output=tmp_path / "native")
    np.testing.assert_allclose(
        result.equity.equity_after_trades, [1000, 1000, 670, 703.5, 335]
    )
    np.testing.assert_allclose(result.settlements.entering_exposure, [550, 368.5])
    assert result.settlements.cash_proceeds.tolist() == [220, 0]
    held = result.holdings.pivot(index="session", columns="asset_id", values="exposure")
    assert held.loc["2024-01-03", "IPO"] == 0
    assert held.loc["2024-01-04", "IPO"] == 0
    assert held.loc["2024-01-04", "OLD"] == 550
    assert held.loc["2024-01-05", "OLD"] == 0
    assert held.loc["2024-01-05", "IPO"] == 335
    final = result.equity.iloc[-1]
    assert final.gross_traded_notional == 0
    assert final.costs == 0
    assert final.equity_after_trades == 335


@pytest.mark.parametrize("cost", [0.0, 10.0, 5000.0])
@pytest.mark.parametrize("capital", [1e-6, 1000.0, 1e12])
def test_total_portfolio_loss_has_exact_zero_equity_and_cancelled_targets(
    tmp_path, engine, cost, capital
):
    source = single_asset_bundle(tmp_path, capital=capital, cost=cost, pending=True)
    result = run_lifecycle_cpp(source, executable=engine, output=tmp_path / "native")
    assert_parity(result, replay_lifecycle_bundle(source))
    assert result.equity.equity_after_trades.iloc[1:].tolist() == [0, 0]
    assert result.equity.net_daily_return.iloc[1:].tolist() == [-1, 0]
    assert result.equity.cash.tolist() == [0, 0, 0]
    assert result.holdings.exposure.iloc[1:].tolist() == [0, 0]
    assert result.holdings.weight.iloc[1:].tolist() == [0, 0]
    cancelled = result.trades.iloc[1]
    assert cancelled.execution_status == "bankrupt_cancelled"
    assert cancelled.signed_traded_notional == 0
    assert cancelled.allocated_cost == 0
    assert result.settlements.cash_proceeds.tolist() == [0]


@pytest.mark.parametrize("factor", [0.4, 1.2])
def test_terminal_cash_payout_is_neither_a_trade_nor_a_second_dividend(
    tmp_path, engine, factor
):
    source = single_asset_bundle(tmp_path, cost=10, factor=factor)
    result = run_lifecycle_cpp(source, executable=engine, output=tmp_path / "native")
    assert_parity(result, replay_lifecycle_bundle(source))
    assert result.equity.iloc[1].cash == pytest.approx(1000 / 1.001 * factor)
    assert result.equity.iloc[1].gross_traded_notional == 0
    assert result.equity.iloc[1].costs == 0
    assert result.equity.iloc[2].cash == result.equity.iloc[1].cash
    assert len(result.settlements) == 1
    assert result.settlements.source_ref.tolist() == ['invented,"terminal"']


def test_unicode_and_large_floating_capital_preserve_native_configuration_identity(
    tmp_path, engine
):
    prototype = load_lifecycle_bundle(prepare_demo(tmp_path / "prototype"))
    assets = ['Å,"OLD"', "IPO", "STABLE"]
    manifest = dict(prototype.manifest)
    manifest.update(
        assets=assets, description="Invented Å securities", initial_capital=1e20
    )
    observations = dict(prototype.observations)
    observations["assets"] = assets
    targets = prototype.targets.copy()
    targets.columns = assets
    source = write(tmp_path / "source", manifest, observations, targets)
    result = run_lifecycle_cpp(
        source.directory, executable=engine, output=tmp_path / "native"
    )
    assert_parity(result, replay_lifecycle_bundle(source.directory))
    assert result.settlements.asset_id.iloc[0] == assets[0]


def test_explicit_budget_cash_is_not_deleted_when_held_asset_loses_everything(
    tmp_path, engine
):
    prototype = load_lifecycle_bundle(single_asset_bundle(tmp_path))
    targets = prototype.targets.copy()
    targets.iloc[0, 0] = 1 - 5e-9
    source = write(
        tmp_path / "residual", prototype.manifest, prototype.observations, targets
    )
    result = run_lifecycle_cpp(
        source.directory, executable=engine, output=tmp_path / "native"
    )
    assert_parity(result, replay_lifecycle_bundle(source.directory))
    cash = result.equity.cash.iloc[0]
    assert 0 < cash < 1e-4
    assert result.equity.cash.tolist() == [cash, cash, cash]
    assert result.equity.equity_after_trades.iloc[1:].tolist() == [cash, cash]


def test_cli_dispatches_lifecycle_bundle_without_rewriting_it(tmp_path, engine, capsys):
    source = prepare_demo(tmp_path / "source")
    contents = (source / "manifest.json").read_bytes()
    output = tmp_path / "native"
    assert (
        main(
            [
                "replay",
                "--bundle",
                str(source),
                "--engine",
                str(engine),
                "--output",
                str(output),
            ]
        )
        == 0
    )
    assert "Verified C++ replay: 5 sessions" in capsys.readouterr().out
    assert (source / "manifest.json").read_bytes() == contents
    assert load_lifecycle_result(output).status["success"] is True


def test_suspended_sale_fails_native_without_free_exit(tmp_path, engine):
    prototype = load_lifecycle_bundle(prepare_demo(tmp_path / "prototype"))
    targets = pd.DataFrame(
        [[0.5, 0.0, 0.5], [0.0, 0.0, 1.0]],
        index=pd.DatetimeIndex(["2024-01-02", "2024-01-03"]),
        columns=prototype.manifest["assets"],
    )
    source = write(
        tmp_path / "source", prototype.manifest, prototype.observations, targets
    )
    output = tmp_path / "native"
    with pytest.raises(ValueError, match="lifecycle replay failed"):
        run_lifecycle_cpp(source.directory, executable=engine, output=output)
    status = json.loads((output / "results/status.json").read_bytes())
    assert status["success"] is False
    assert "suspended" in status["error"]
    with pytest.raises(ValueError):
        load_lifecycle_result(output)


def test_funded_target_cannot_buy_asset_settled_at_execution(tmp_path, engine):
    source = single_asset_bundle(tmp_path, factor=0.4, pending=True)
    output = tmp_path / "native"
    with pytest.raises(ValueError, match="lifecycle replay failed"):
        run_lifecycle_cpp(source, executable=engine, output=output)
    status = json.loads((output / "results/status.json").read_bytes())
    assert "active" in status["error"]


def test_zero_exposure_settlement_still_has_event_audit_row(tmp_path, engine):
    prototype = load_lifecycle_bundle(prepare_demo(tmp_path / "prototype"))
    targets = prototype.targets.copy()
    targets.loc[:, :] = [0.0, 0.0, 1.0]
    source = write(
        tmp_path / "source", prototype.manifest, prototype.observations, targets
    )
    result = run_lifecycle_cpp(
        source.directory, executable=engine, output=tmp_path / "native"
    )
    assert len(result.settlements) == 2
    assert result.settlements.entering_exposure.tolist() == [0, 0]
    assert result.settlements.cash_proceeds.tolist() == [0, 0]


def rehash_ledger(output: Path, name: str) -> None:
    path = output / "results/status.json"
    status = json.loads(path.read_bytes())
    status["sha256"][name] = hashlib.sha256(
        (output / "results" / name).read_bytes()
    ).hexdigest()
    path.write_text(json.dumps(status))


def test_rehashed_settlement_cannot_invent_cash(tmp_path, engine):
    source = prepare_demo(tmp_path / "source")
    output = tmp_path / "native"
    run_lifecycle_cpp(source, executable=engine, output=output)
    path = output / "results/settlements.csv"
    settlements = pd.read_csv(path)
    settlements.loc[0, "cash_proceeds"] += 1
    settlements.to_csv(path, index=False, float_format="%.17g")
    rehash_ledger(output, "settlements.csv")
    with pytest.raises(ValueError):
        load_lifecycle_result(output)


def test_rehashed_cancelled_target_cannot_become_filled(tmp_path, engine):
    source = single_asset_bundle(tmp_path, pending=True)
    output = tmp_path / "native"
    run_lifecycle_cpp(source, executable=engine, output=output)
    path = output / "results/trades.csv"
    trades = pd.read_csv(path)
    trades.loc[1, "execution_status"] = "filled"
    trades.to_csv(path, index=False, float_format="%.17g")
    rehash_ledger(output, "trades.csv")
    with pytest.raises(ValueError):
        load_lifecycle_result(output)


def native_observations(tmp_path, engine, edit):
    source = prepare_demo(tmp_path / "source")
    _, request_path = prepare_lifecycle_request(source, tmp_path / "native")
    observations_path = request_path.parent / "observations.json"
    observations = json.loads(observations_path.read_bytes())
    edit(observations)
    observations_path.write_text(json.dumps(observations))
    request = json.loads(request_path.read_bytes())
    request["sha256"]["observations.json"] = hashlib.sha256(
        observations_path.read_bytes()
    ).hexdigest()
    # Keep all copied source/request digests coherent, so rejection proves
    # native lifecycle validation rather than an earlier checksum mismatch.
    manifest_path = request_path.parent / "bundle-manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["sha256"]["observations.json"] = request["sha256"]["observations.json"]
    manifest_path.write_text(json.dumps(manifest))
    source_hash = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    request["sha256"]["bundle-manifest.json"] = source_hash
    request["source_manifest_sha256"] = source_hash
    request_path.write_text(json.dumps(request))
    output = tmp_path / "native/results"
    process = subprocess.run(
        [str(engine), "--request", str(request_path), "--output", str(output)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert process.returncode != 0
    status = json.loads((output / "status.json").read_bytes())
    assert status["schema_version"] == 2
    assert status["success"] is False
    assert status["processed_sessions"] == 0
    assert status["sha256"] == {}
    assert "checksum" not in status["error"]
    return status["error"]


def test_native_rejects_missing_suspension_valuation(tmp_path, engine):
    def edit(record):
        record["observations"][1]["values"][0]["total_return"] = None

    assert "return > -1" in native_observations(tmp_path, engine, edit)


def test_native_rejects_unknown_terminal_outcome(tmp_path, engine):
    def edit(record):
        record["observations"][2]["values"][0]["settlement_factor"] = None

    assert "payout factor" in native_observations(tmp_path, engine, edit)


def test_native_rejects_repeated_terminal_payout(tmp_path, engine):
    def edit(record):
        record["observations"][3]["values"][0]["settlement_factor"] = 0.4

    assert "null return and payout" in native_observations(tmp_path, engine, edit)


def test_native_rejects_fabricated_prelisting_return(tmp_path, engine):
    def edit(record):
        record["observations"][0]["values"][1]["total_return"] = 0.0

    assert "null return and payout" in native_observations(tmp_path, engine, edit)


def test_native_rejects_ordinary_total_loss_without_terminal_event(tmp_path, engine):
    def edit(record):
        record["observations"][1]["values"][0]["total_return"] = -1.0

    assert "return > -1" in native_observations(tmp_path, engine, edit)


def test_existing_lifecycle_output_is_never_overwritten(tmp_path, engine):
    source = prepare_demo(tmp_path / "source")
    output = tmp_path / "native"
    output.mkdir()
    sentinel = output / "sentinel"
    sentinel.write_text("preserve")
    with pytest.raises(FileExistsError):
        run_lifecycle_cpp(source, executable=engine, output=output)
    assert sentinel.read_text() == "preserve"
