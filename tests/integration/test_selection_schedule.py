"""Training-only subset schedules exported unchanged through the native engine."""

import hashlib
import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.replay import run_cpp
from portfolio_lab.research.eligibility import (
    EligibilityEvent,
    EligibilityLedger,
    HeldAssetSafetyError,
)
from portfolio_lab.research.selection_schedule import (
    generate_selection_schedule,
    validate_selection_bundle,
    validate_selection_replay,
    write_selection_bundle,
)
from portfolio_lab.run_bundle import RunSettings
from tests.integration.test_cpp_replay import assert_parity
from tests.integration.test_cpp_replay import engine as native_engine
from tests.reference_replay import replay_bundle


@pytest.fixture(scope="session")
def engine(tmp_path_factory):
    return native_engine.__wrapped__(tmp_path_factory)


@pytest.fixture
def panel():
    sessions = trading_sessions(date(2022, 12, 1), date(2024, 2, 3), "XNYS")
    rng = np.random.default_rng(7759)
    return pd.DataFrame(
        rng.normal(0.0003, 0.01, (len(sessions), 3)),
        index=sessions,
        columns=["A", "B", "C"],
    )


@pytest.fixture
def ledger():
    events = []
    initial = date(2022, 12, 1)
    change = date(2024, 1, 31)
    for asset in ("A", "B", "C"):
        values = {
            "listed": True,
            "member": asset != "C",
            "symbol": asset,
            "tradable": True,
        }
        for kind, value in values.items():
            events.append(
                EligibilityEvent(
                    asset, kind, initial, initial, value, "synthetic-initial"
                )
            )
    events.append(
        EligibilityEvent("A", "member", change, change, False, "synthetic-remove")
    )
    events.append(
        EligibilityEvent("C", "member", change, change, True, "synthetic-add")
    )
    return EligibilityLedger(tuple(events))


def schedule_for(panel, ledger):
    return generate_selection_schedule(
        panel,
        ledger=ledger,
        calendar="XNYS",
        valuation_start_session=date(2024, 1, 25),
        first_evaluation_session=date(2024, 1, 26),
        last_evaluation_session=date(2024, 2, 2),
        subset_size=2,
        candidate_score_budget=3,
        max_weight=0.6,
    )


def settings():
    digest = hashlib.sha256(b"synthetic").hexdigest()
    return RunSettings(
        run_id="subset-synthetic",
        currency="USD",
        initial_capital=1000,
        cost_bps_per_side=10,
        provenance={
            "description": "Invented complete panel and membership",
            "source_sha256": {"fixture": digest},
            "metadata": {},
        },
        software={
            "revision": "test",
            "working_tree_dirty": True,
            "source_sha256": digest,
            "lockfile_sha256": digest,
        },
        experiment={
            "phase": "demonstration",
            "universe_policy": "Synthetic membership changes",
            "procedure_frozen": False,
            "holdout": {
                "start_session": None,
                "end_session": None,
                "policy": "Synthetic only",
            },
        },
    )


def test_initial_and_true_month_end_change_selected_set(panel, ledger):
    schedule = schedule_for(panel, ledger)
    assert [signal.signal_session.date() for signal in schedule.signals] == [
        date(2024, 1, 25),
        date(2024, 1, 31),
    ]
    initial, monthly = schedule.signals
    assert initial.selection.selected_assets == ("A", "B")
    assert monthly.selection.selected_assets == ("B", "C")
    assert initial.selection.weights["C"] == 0
    assert monthly.selection.weights["A"] == 0
    assert monthly.execution_session.date() == date(2024, 2, 1)
    assert len(initial.selection.statistics.correlation) == 2
    assert initial.selection.training_end_session == initial.signal_session


def test_future_values_cannot_change_an_earlier_selection(panel, ledger):
    original = schedule_for(panel, ledger)
    changed = panel.copy()
    changed.loc[changed.index > original.signals[0].signal_session] *= 1.5
    mutated = schedule_for(changed, ledger)
    pd.testing.assert_series_equal(
        original.signals[0].selection.weights, mutated.signals[0].selection.weights
    )
    assert original.signals[0].selection.audit == mutated.signals[0].selection.audit


def test_fixed_bundle_retains_selected_diagnostics_separately(panel, ledger, tmp_path):
    schedule = schedule_for(panel, ledger)
    bundle = write_selection_bundle(
        schedule, panel, tmp_path / "bundle", settings=settings()
    )
    loaded = validate_selection_bundle(tmp_path / "bundle")
    pd.testing.assert_frame_equal(bundle.targets, loaded.targets)
    assert loaded.manifest["strategy"] == "fixed"
    assert loaded.manifest["training_observations"] is None
    assert all(estimate["covariance"] is None for estimate in loaded.estimates)
    audit = json.loads((tmp_path / "bundle" / "selection-audit.json").read_bytes())
    assert audit["signals"][0]["selection"]["statistics"]["correlation"]["assets"] == [
        "A",
        "B",
    ]
    assert "selection-audit.json" not in loaded.manifest["sha256"]


@pytest.mark.parametrize("cost_bps", [0, 10])
def test_changing_selection_replays_match_every_reference_field(
    engine, panel, ledger, tmp_path, cost_bps
):
    from dataclasses import replace

    schedule = schedule_for(panel, ledger)
    directory = tmp_path / "bundle"
    write_selection_bundle(
        schedule,
        panel,
        directory,
        settings=replace(settings(), cost_bps_per_side=cost_bps),
    )
    actual = run_cpp(directory, executable=engine, output=tmp_path / "cpp")
    assert_parity(actual, replay_bundle(directory))
    validate_selection_replay(schedule, actual)
    exit_row = actual.trades[
        (actual.trades.asset_id == "A")
        & (actual.trades.execution_session == pd.Timestamp("2024-02-01"))
    ].iloc[0]
    assert exit_row.pre_exposure > 0
    assert exit_row.post_exposure == 0
    assert exit_row.signed_traded_notional < 0


def test_held_exit_cannot_hide_behind_zero_posttrade_weight(
    engine, panel, ledger, tmp_path
):
    exit_session = date(2024, 2, 1)
    ledger = EligibilityLedger(
        (
            *ledger.events,
            EligibilityEvent(
                "A", "exit", exit_session, exit_session, True, "synthetic-exit"
            ),
        )
    )
    schedule = schedule_for(panel, ledger)
    directory = tmp_path / "bundle"
    write_selection_bundle(schedule, panel, directory, settings=settings())
    actual = run_cpp(directory, executable=engine, output=tmp_path / "cpp")
    assert (
        actual.holdings[
            (actual.holdings.asset_id == "A")
            & (actual.holdings.session == pd.Timestamp(exit_session))
        ]
        .iloc[0]
        .exposure
        == 0
    )
    with pytest.raises(HeldAssetSafetyError, match="held exit/delisting"):
        validate_selection_replay(schedule, actual)


def test_mutated_schedule_is_rejected_before_export(panel, ledger, tmp_path):
    schedule = schedule_for(panel, ledger)
    schedule.signals[0].selection.weights.loc["A"] = 0.1
    with pytest.raises(ValueError, match="does not reproduce"):
        write_selection_bundle(
            schedule, panel, tmp_path / "bundle", settings=settings()
        )
    assert not (tmp_path / "bundle").exists()


def test_tampered_external_audit_is_rejected(panel, ledger, tmp_path):
    schedule = schedule_for(panel, ledger)
    directory = tmp_path / "bundle"
    write_selection_bundle(schedule, panel, directory, settings=settings())
    (directory / "selection-audit.json").write_text("{}")
    with pytest.raises(ValueError, match="checksum"):
        validate_selection_bundle(directory)


def test_ragged_prelisting_history_is_not_filled(panel, ledger):
    panel.loc[panel.index[0], "C"] = np.nan
    with pytest.raises(ValueError, match="finite"):
        schedule_for(panel, ledger)


def test_total_loss_requires_a_new_settlement_contract(panel, ledger):
    panel.iloc[-1, 0] = -1
    with pytest.raises(ValueError, match="greater than -1"):
        schedule_for(panel, ledger)


def test_missing_training_session_is_rejected(panel, ledger):
    with pytest.raises(ValueError, match="every exchange session"):
        schedule_for(panel.drop(panel.index[100]), ledger)


def test_rehashed_estimator_tampering_fails_source_reproduction(
    panel, ledger, tmp_path
):
    from portfolio_lab.run_bundle import _configuration_hash, _json_bytes

    schedule = schedule_for(panel, ledger)
    directory = tmp_path / "bundle"
    write_selection_bundle(schedule, panel, directory, settings=settings())
    audit_path = directory / "selection-audit.json"
    audit = json.loads(audit_path.read_bytes())
    audit["signals"][0]["selection"]["optimization"]["daily_variance"] *= 2
    audit_path.write_bytes(_json_bytes(audit))
    manifest_path = directory / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["provenance"]["source_sha256"]["selection-audit.json"] = hashlib.sha256(
        audit_path.read_bytes()
    ).hexdigest()
    manifest["configuration_sha256"] = _configuration_hash(manifest)
    manifest_path.write_bytes(_json_bytes(manifest))
    with pytest.raises(ValueError, match="does not reproduce"):
        validate_selection_bundle(directory)
