"""Offline contract checks, with independently hand-calculated accounting inputs."""

import hashlib
import json
import shutil
from dataclasses import replace
from datetime import date
from fractions import Fraction
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.research.walk_forward import generate_target_schedule
from portfolio_lab.run_bundle import RunSettings, load_run_bundle, write_run_bundle

FIXTURE = Path(__file__).parents[1] / "fixtures" / "tiny_accounting"


def json_bytes(value):
    return (
        json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode()


def digest(contents):
    return hashlib.sha256(contents).hexdigest()


@pytest.fixture
def source_returns():
    sessions = trading_sessions(date(2022, 12, 1), date(2024, 4, 3), "XNYS")
    positions = np.arange(len(sessions))
    return pd.DataFrame(
        {
            "Z,quoted": 0.01 * np.sin(positions / 3),
            'A"quoted': 0.02 * np.cos(positions / 5),
        },
        index=sessions,
    )


@pytest.fixture
def schedule(source_returns):
    return generate_target_schedule(
        source_returns,
        calendar="XNYS",
        valuation_start_session=date(2024, 1, 25),
        first_evaluation_session=date(2024, 1, 26),
        last_evaluation_session=date(2024, 4, 2),
        max_weight=0.6,
    )


@pytest.fixture
def settings(source_returns):
    return RunSettings(
        run_id="offline-contract-test",
        currency="USD",
        initial_capital=100000.0,
        cost_bps_per_side=10.0,
        provenance={
            "description": "Deterministic synthetic total returns",
            "source_sha256": {
                "complete_return_panel": digest(source_returns.to_csv().encode())
            },
            "metadata": {"source_hash_recipe": "DataFrame.to_csv UTF-8 bytes"},
        },
        software={
            "revision": "synthetic-test-configuration",
            "working_tree_dirty": False,
            "source_sha256": digest(Path(__file__).read_bytes()),
            "lockfile_sha256": digest(
                (Path(__file__).parents[2] / "uv.lock").read_bytes()
            ),
        },
        experiment={
            "phase": "development",
            "universe_policy": "Two synthetic assets; no stock selection claim",
            "procedure_frozen": False,
            "holdout": {
                "start_session": "2024-05-01",
                "end_session": "2025-04-30",
                "policy": "No tuning on the reserved interval",
            },
        },
    )


@pytest.fixture
def tiny_bundle(tmp_path):
    destination = tmp_path / "tiny"
    shutil.copytree(FIXTURE / "input", destination)
    return destination


def amend_manifest(directory, **changes):
    """Rehash intentional test edits so the semantic validator is actually reached."""
    path = directory / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest.update(changes)
    for filename in manifest["sha256"]:
        file_path = directory / filename
        if file_path.is_file():
            manifest["sha256"][filename] = digest(file_path.read_bytes())
    configuration = dict(manifest)
    del configuration["configuration_sha256"]
    del configuration["sha256"]
    manifest["configuration_sha256"] = digest(json_bytes(configuration))
    path.write_bytes(json_bytes(manifest))


def edit_estimate(directory, **changes):
    path = directory / "estimates" / "2024-01-30.json"
    estimate = json.loads(path.read_text())
    estimate.update(changes)
    path.write_bytes(json_bytes(estimate))
    amend_manifest(directory)


@pytest.mark.parametrize("strategy", ["ledoit_wolf", "sample", "equal_weight"])
def test_schedule_round_trip_preserves_values_order_dates_and_diagnostics(
    tmp_path, source_returns, schedule, settings, strategy, monkeypatch
):
    directory = tmp_path / strategy
    before = source_returns.copy(deep=True)

    written = write_run_bundle(
        directory,
        returns=source_returns,
        schedule=schedule,
        strategy=strategy,
        settings=settings,
    )
    monkeypatch.chdir(tmp_path.parent)
    loaded = load_run_bundle(directory)

    expected = source_returns.loc["2024-01-26":"2024-04-02"].copy()
    expected.index = pd.DatetimeIndex(expected.index, name="session", freq=None)
    pd.testing.assert_frame_equal(loaded.returns, expected, check_exact=True)
    pd.testing.assert_frame_equal(loaded.returns, written.returns, check_exact=True)
    assert loaded.manifest == written.manifest
    assert loaded.manifest["experiment"] == settings.experiment
    assert loaded.manifest["provenance"] == settings.provenance
    assert loaded.execution_sessions.tolist() == list(
        pd.to_datetime(["2024-01-26", "2024-02-01", "2024-03-01", "2024-04-01"])
    )
    for signal, estimate in zip(schedule.signals, loaded.estimates, strict=True):
        result = getattr(signal, strategy)
        weights = result if strategy == "equal_weight" else result.weights
        np.testing.assert_array_equal(
            loaded.targets.loc[signal.signal_session], weights
        )
        assert estimate["training_start_session"] == str(
            signal.training_start_session.date()
        )
        if strategy == "equal_weight":
            assert estimate["optimizer"] is None
        else:
            assert estimate["optimizer"]["daily_variance"] == result.daily_variance
            np.testing.assert_array_equal(
                estimate["covariance"],
                getattr(signal.statistics, f"{strategy}_covariance"),
            )
    pd.testing.assert_frame_equal(source_returns, before)


def test_writer_never_overwrites_existing_directory(
    tmp_path, source_returns, schedule, settings
):
    directory = tmp_path / "existing"
    directory.mkdir()
    marker = directory / "user-file"
    marker.write_text("preserve me")

    with pytest.raises(FileExistsError):
        write_run_bundle(
            directory,
            returns=source_returns,
            schedule=schedule,
            strategy="sample",
            settings=settings,
        )

    assert marker.read_text() == "preserve me"
    assert list(directory.iterdir()) == [marker]


def test_writer_rejects_invalid_schedule_before_creating_files(
    tmp_path, source_returns, schedule, settings
):
    invalid = replace(schedule, signals=schedule.signals[:-1])
    directory = tmp_path / "invalid"

    with pytest.raises(ValueError, match="month-end signals"):
        write_run_bundle(
            directory,
            returns=source_returns,
            schedule=invalid,
            strategy="sample",
            settings=settings,
        )

    assert not directory.exists()


def test_writer_rejects_asset_reordering(tmp_path, source_returns, schedule, settings):
    with pytest.raises(ValueError, match="schedule order"):
        write_run_bundle(
            tmp_path / "invalid",
            returns=source_returns.iloc[:, ::-1],
            schedule=schedule,
            strategy="sample",
            settings=settings,
        )


def test_tiny_fixture_has_exact_timing_and_fixed_targets():
    bundle = load_run_bundle(FIXTURE / "input")

    assert bundle.manifest["strategy"] == "fixed"
    assert bundle.manifest["initial_capital"] == 1000
    assert bundle.manifest["cost_bps_per_side"] == 100
    assert bundle.returns.index.tolist() == list(
        pd.to_datetime(["2024-01-31", "2024-02-01", "2024-02-02"])
    )
    np.testing.assert_array_equal(bundle.targets, [[0.6, 0.4], [0.5, 0.5]])
    np.testing.assert_array_equal(bundle.returns, [[0.5, -0.5], [0.1, 0], [-0.1, 0.2]])
    assert bundle.execution_sessions.tolist() == list(
        pd.to_datetime(["2024-01-31", "2024-02-01"])
    )
    assert all(estimate["optimizer"] is None for estimate in bundle.estimates)


def test_hand_calculated_expected_ledgers_reconcile():
    # Fractions come from the worked equations in the fixture README, not replay.
    equity = pd.read_csv(
        FIXTURE / "expected" / "equity.csv", float_precision="round_trip"
    )
    holdings = pd.read_csv(
        FIXTURE / "expected" / "holdings.csv", float_precision="round_trip"
    )
    trades = pd.read_csv(
        FIXTURE / "expected" / "trades.csv", float_precision="round_trip"
    )
    expected_equity = [
        Fraction(100000, 101),
        Fraction(105740, 101),
        Fraction(111027, 101),
    ]
    np.testing.assert_allclose(
        equity.equity_after_trades,
        [float(value) for value in expected_equity],
        atol=1e-12,
        rtol=0,
    )
    np.testing.assert_allclose(
        equity.costs,
        [float(Fraction(1000, 101)), float(Fraction(260, 101)), 0],
        atol=1e-12,
        rtol=0,
    )
    prior = np.array([1000, *equity.equity_after_trades.iloc[:-1]])
    np.testing.assert_allclose(
        equity.net_daily_return,
        equity.equity_after_trades / prior - 1,
        atol=1e-15,
        rtol=0,
    )
    np.testing.assert_allclose(
        equity.equity_before_trades - equity.costs,
        equity.equity_after_trades,
        atol=1e-12,
        rtol=0,
    )
    np.testing.assert_allclose(
        holdings.groupby("session").exposure.sum(),
        equity.equity_after_trades,
        atol=1e-12,
        rtol=0,
    )
    gross = trades.signed_traded_notional.abs().groupby(trades.execution_session).sum()
    np.testing.assert_allclose(
        gross, equity.gross_traded_notional.iloc[:2], atol=1e-12, rtol=0
    )
    fees = trades.groupby("execution_session").allocated_cost.sum()
    np.testing.assert_allclose(fees, equity.costs.iloc[:2], atol=1e-12, rtol=0)
    np.testing.assert_allclose(
        holdings.weight.iloc[-2:], [3 / 7, 4 / 7], atol=1e-15, rtol=0
    )
    np.testing.assert_allclose(
        trades.allocated_cost,
        0.01 * trades.signed_traded_notional.abs(),
        atol=1e-14,
        rtol=0,
    )
    np.testing.assert_allclose(
        trades.post_exposure - trades.pre_exposure,
        trades.signed_traded_notional,
        atol=1e-12,
        rtol=0,
    )
    assert trades.execution_session.max() == "2024-02-01"  # No terminal liquidation.


def test_writer_rejects_intraday_schedule_without_discarding_time(
    tmp_path, source_returns, schedule, settings
):
    invalid = replace(
        schedule, valuation_start_session=pd.Timestamp("2024-01-25 12:00")
    )
    with pytest.raises(ValueError, match="daily session labels"):
        write_run_bundle(
            tmp_path / "invalid",
            returns=source_returns,
            schedule=invalid,
            strategy="sample",
            settings=settings,
        )


@pytest.mark.parametrize("version", [2, True, "1"])
def test_unsupported_schema_is_rejected(tiny_bundle, version):
    amend_manifest(tiny_bundle, schema_version=version)
    with pytest.raises(ValueError, match="schema_version"):
        load_run_bundle(tiny_bundle)


def test_missing_manifest_is_incomplete(tiny_bundle):
    (tiny_bundle / "manifest.json").unlink()
    with pytest.raises(ValueError, match="Incomplete"):
        load_run_bundle(tiny_bundle)


def test_missing_referenced_file_is_incomplete(tiny_bundle):
    (tiny_bundle / "returns.csv").unlink()
    with pytest.raises(ValueError, match="Incomplete"):
        load_run_bundle(tiny_bundle)


def test_changed_file_checksum_is_rejected(tiny_bundle):
    with (tiny_bundle / "returns.csv").open("a") as stream:
        stream.write("\n")
    with pytest.raises(ValueError, match="Checksum mismatch"):
        load_run_bundle(tiny_bundle)


def test_changed_configuration_hash_is_rejected(tiny_bundle):
    path = tiny_bundle / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["cost_bps_per_side"] = 0
    path.write_bytes(json_bytes(manifest))
    with pytest.raises(ValueError, match="Configuration checksum"):
        load_run_bundle(tiny_bundle)


def test_duplicate_json_field_is_rejected(tiny_bundle):
    path = tiny_bundle / "manifest.json"
    path.write_text(
        path.read_text().replace(
            '"schema_version": 1', '"schema_version": 1, "schema_version": 1'
        )
    )
    with pytest.raises(ValueError, match="Duplicate JSON"):
        load_run_bundle(tiny_bundle)


@pytest.mark.parametrize(
    "path", ["../outside.json", "/tmp/outside.json", "estimates/../outside.json"]
)
def test_escaping_paths_are_rejected(tiny_bundle, path):
    manifest = json.loads((tiny_bundle / "manifest.json").read_text())
    files = [path, manifest["estimates_files"][1]]
    hashes = dict(manifest["sha256"])
    hashes[path] = hashes.pop(manifest["estimates_files"][0])
    amend_manifest(tiny_bundle, estimates_files=files, sha256=hashes)
    with pytest.raises(ValueError, match="relative paths"):
        load_run_bundle(tiny_bundle)


def test_symlink_outside_bundle_is_rejected(tiny_bundle, tmp_path):
    path = tiny_bundle / "returns.csv"
    external = tmp_path / "external.csv"
    path.rename(external)
    path.symlink_to(external)
    with pytest.raises(ValueError, match="escapes directory"):
        load_run_bundle(tiny_bundle)


@pytest.mark.parametrize("cost", [-1, 10000, True])
def test_invalid_cost_is_rejected(tiny_bundle, cost):
    amend_manifest(tiny_bundle, cost_bps_per_side=cost)
    with pytest.raises(ValueError, match="cost_bps_per_side"):
        load_run_bundle(tiny_bundle)


def test_infeasible_cap_is_rejected(tiny_bundle):
    amend_manifest(tiny_bundle, max_weight=0.4)
    with pytest.raises(ValueError, match="feasible"):
        load_run_bundle(tiny_bundle)


def test_missing_return_session_is_rejected(tiny_bundle):
    path = tiny_bundle / "returns.csv"
    path.write_text(path.read_text().replace("2024-02-01,0.1,0\n", ""))
    amend_manifest(tiny_bundle)
    with pytest.raises(ValueError, match="evaluation calendar"):
        load_run_bundle(tiny_bundle)


def test_return_header_reordering_is_rejected(tiny_bundle):
    path = tiny_bundle / "returns.csv"
    path.write_text(
        path.read_text().replace("session,ASSET_A,ASSET_B", "session,ASSET_B,ASSET_A")
    )
    amend_manifest(tiny_bundle)
    with pytest.raises(ValueError, match="header/order"):
        load_run_bundle(tiny_bundle)


@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_nonfinite_return_is_rejected(tiny_bundle, value):
    path = tiny_bundle / "returns.csv"
    path.write_text(path.read_text().replace("0.5,-0.5", f"{value},-0.5"))
    amend_manifest(tiny_bundle)
    with pytest.raises(ValueError, match="finite"):
        load_run_bundle(tiny_bundle)


def test_return_at_minus_one_is_rejected(tiny_bundle):
    path = tiny_bundle / "returns.csv"
    path.write_text(path.read_text().replace("0.5,-0.5", "-1,-0.5"))
    amend_manifest(tiny_bundle)
    with pytest.raises(ValueError, match="greater than -1"):
        load_run_bundle(tiny_bundle)


def test_incomplete_target_vector_is_rejected(tiny_bundle):
    path = tiny_bundle / "targets.csv"
    path.write_text(path.read_text().replace("2024-01-31,ASSET_B,0.5\n", ""))
    amend_manifest(tiny_bundle)
    with pytest.raises(ValueError, match="complete weight vector"):
        load_run_bundle(tiny_bundle)


def test_duplicate_target_asset_is_rejected(tiny_bundle):
    path = tiny_bundle / "targets.csv"
    path.write_text(
        path.read_text().replace("2024-01-31,ASSET_B", "2024-01-31,ASSET_A")
    )
    amend_manifest(tiny_bundle)
    with pytest.raises(ValueError, match="each asset exactly once"):
        load_run_bundle(tiny_bundle)


def test_target_budget_is_rejected(tiny_bundle):
    path = tiny_bundle / "targets.csv"
    path.write_text(
        path.read_text().replace("2024-01-31,ASSET_B,0.5", "2024-01-31,ASSET_B,0.4")
    )
    amend_manifest(tiny_bundle)
    with pytest.raises(ValueError, match="sum to 1"):
        load_run_bundle(tiny_bundle)


def test_target_exceeding_cap_is_rejected(tiny_bundle):
    # Keep every target positive and fully invested; only the common cap fails.
    amend_manifest(tiny_bundle, max_weight=0.5)
    with pytest.raises(ValueError, match="long-only bounds"):
        load_run_bundle(tiny_bundle)


def test_missing_initial_target_is_rejected(tiny_bundle):
    path = tiny_bundle / "targets.csv"
    rows = path.read_text().splitlines(keepends=True)
    path.write_text("".join([rows[0], *rows[3:]]))
    amend_manifest(tiny_bundle)
    with pytest.raises(ValueError, match="initial deployment"):
        load_run_bundle(tiny_bundle)


def test_signal_beyond_execution_range_is_rejected(tiny_bundle):
    path = tiny_bundle / "targets.csv"
    path.write_text(path.read_text().replace("2024-01-31,ASSET", "2024-02-02,ASSET"))
    amend_manifest(tiny_bundle)
    with pytest.raises(ValueError, match="no valid next-session"):
        load_run_bundle(tiny_bundle)


def test_disagreeing_execution_date_is_rejected(tiny_bundle):
    edit_estimate(tiny_bundle, execution_session="2024-02-01")
    with pytest.raises(ValueError, match="derived calendar timing"):
        load_run_bundle(tiny_bundle)


def test_fixed_target_cannot_claim_optimizer(tiny_bundle):
    edit_estimate(tiny_bundle, optimizer={"solver_status": 0})
    with pytest.raises(ValueError, match="must not claim fitted"):
        load_run_bundle(tiny_bundle)


def test_development_cannot_overlap_holdout(tiny_bundle):
    experiment = json.loads((tiny_bundle / "manifest.json").read_text())["experiment"]
    experiment["phase"] = "development"
    experiment["holdout"].update(start_session="2024-02-01", end_session="2024-12-31")
    amend_manifest(tiny_bundle, experiment=experiment)
    with pytest.raises(ValueError, match="before the holdout"):
        load_run_bundle(tiny_bundle)


def test_final_holdout_requires_frozen_procedure(tiny_bundle):
    experiment = json.loads((tiny_bundle / "manifest.json").read_text())["experiment"]
    experiment["phase"] = "final_holdout"
    experiment["holdout"].update(start_session="2024-01-31", end_session="2024-02-02")
    amend_manifest(tiny_bundle, experiment=experiment)
    with pytest.raises(ValueError, match="frozen procedure"):
        load_run_bundle(tiny_bundle)


def test_saved_objective_must_agree_with_covariance_and_targets(
    tmp_path, source_returns, schedule, settings
):
    directory = tmp_path / "sample"
    write_run_bundle(
        directory,
        returns=source_returns,
        schedule=schedule,
        strategy="sample",
        settings=settings,
    )
    path = directory / "estimates" / "2024-01-25.json"
    estimate = json.loads(path.read_text())
    estimate["optimizer"]["daily_variance"] *= 2
    path.write_bytes(json_bytes(estimate))
    amend_manifest(directory)
    with pytest.raises(ValueError, match="daily_variance disagrees"):
        load_run_bundle(directory)


def test_tiny_covariance_does_not_allow_incorrect_zero_variance(
    tmp_path, source_returns, schedule, settings
):
    tiny_returns = source_returns * 1e-50
    tiny_schedule = generate_target_schedule(
        tiny_returns,
        calendar=schedule.calendar,
        valuation_start_session=schedule.valuation_start_session.date(),
        first_evaluation_session=schedule.first_evaluation_session.date(),
        last_evaluation_session=schedule.last_evaluation_session.date(),
        max_weight=schedule.max_weight,
    )
    provenance = dict(settings.provenance)
    provenance["source_sha256"] = {
        "complete_return_panel": digest(tiny_returns.to_csv().encode())
    }
    directory = tmp_path / "tiny-variance"
    write_run_bundle(
        directory,
        returns=tiny_returns,
        schedule=tiny_schedule,
        strategy="sample",
        settings=replace(settings, provenance=provenance),
    )
    path = directory / "estimates" / "2024-01-25.json"
    estimate = json.loads(path.read_text())
    assert 0 < estimate["optimizer"]["daily_variance"] < 1e-100
    estimate["optimizer"]["daily_variance"] = 0.0
    path.write_bytes(json_bytes(estimate))
    amend_manifest(directory)

    with pytest.raises(ValueError, match="daily_variance disagrees"):
        load_run_bundle(directory)
