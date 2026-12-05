"""Matched baselines use the subset schedule's dates and historical eligibility."""

import hashlib
import json
from dataclasses import replace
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
from portfolio_lab.research.optimization import minimum_variance
from portfolio_lab.research.selection import (
    EQUAL_WEIGHT_METHOD,
    EQUAL_WEIGHT_STRATEGY,
    FULL_MIN_VARIANCE_METHOD,
    FULL_MIN_VARIANCE_STRATEGY,
    SUBSET_STRATEGY,
    select_eligible_baseline,
)
from portfolio_lab.research.selection_schedule import (
    generate_selection_schedule,
    validate_selection_bundle,
    validate_selection_replay,
    write_selection_bundle,
)
from portfolio_lab.research.statistics import estimate_statistics
from portfolio_lab.run_bundle import _configuration_hash, _json_bytes
from tests.integration.test_cpp_replay import assert_parity
from tests.integration.test_cpp_replay import engine as native_engine
from tests.integration.test_selection_schedule import settings
from tests.reference_replay import replay_bundle

BASELINES = (EQUAL_WEIGHT_STRATEGY, FULL_MIN_VARIANCE_STRATEGY)


@pytest.fixture(scope="session")
def engine(tmp_path_factory):
    return native_engine.__wrapped__(tmp_path_factory)


@pytest.fixture
def panel():
    sessions = trading_sessions(date(2022, 12, 1), date(2024, 2, 3), "XNYS")
    rng = np.random.default_rng(7759)
    values = rng.normal(0.0003, 0.01, (len(sessions), 4))
    values[:, 0] *= 0.5
    values[:, 1] *= 3
    return pd.DataFrame(values, index=sessions, columns=["D", "A", "C", "B"])


@pytest.fixture
def ledger():
    events = []
    initial = date(2022, 12, 1)
    change = date(2024, 1, 31)
    for asset in ("A", "B", "C", "D"):
        for kind, value in {
            "listed": True,
            "member": asset != "C",
            "symbol": asset,
            "tradable": True,
        }.items():
            events.append(
                EligibilityEvent(asset, kind, initial, initial, value, "invented")
            )
    events.append(EligibilityEvent("A", "member", change, change, False, "remove"))
    events.append(EligibilityEvent("C", "member", change, change, True, "add"))
    return EligibilityLedger(tuple(events))


def schedule_for(panel, ledger, strategy):
    return generate_selection_schedule(
        panel,
        ledger=ledger,
        calendar="XNYS",
        valuation_start_session=date(2024, 1, 25),
        first_evaluation_session=date(2024, 1, 26),
        last_evaluation_session=date(2024, 2, 2),
        subset_size=2 if strategy == SUBSET_STRATEGY else None,
        candidate_score_budget=5 if strategy == SUBSET_STRATEGY else 0,
        max_weight=0.6,
        strategy=strategy,
    )


@pytest.mark.parametrize("strategy", BASELINES)
def test_baselines_use_all_same_eligible_assets_and_calendar(panel, ledger, strategy):
    subset = schedule_for(panel, ledger, SUBSET_STRATEGY)
    baseline = schedule_for(panel, ledger, strategy)
    assert baseline.strategy == strategy
    assert baseline.subset_size is None
    assert baseline.candidate_score_budget == 0
    for chosen, full in zip(subset.signals, baseline.signals, strict=True):
        assert chosen.signal_session == full.signal_session
        assert chosen.execution_session == full.execution_session
        assert chosen.eligibility == full.eligibility
        assert full.selection.eligible_assets == chosen.selection.eligible_assets
        assert full.selection.selected_assets == full.selection.eligible_assets
        assert len(full.selection.selected_assets) == 3
        assert len(chosen.selection.selected_assets) == 2
        assert (
            full.selection.training_start_session
            == chosen.selection.training_start_session
        )
        assert full.selection.training_end_session == chosen.signal_session
        assert full.selection.subset_size is None
        assert full.selection.audit == ()
        assert full.selection.score_evaluations == 0
    initial, monthly = baseline.signals
    assert initial.selection.selected_assets == ("D", "A", "B")
    assert monthly.selection.selected_assets == ("D", "C", "B")
    assert initial.selection.weights["C"] == 0
    assert monthly.selection.weights["A"] == 0


def test_equal_weight_has_exact_weights_without_fitted_diagnostics(
    panel, ledger, monkeypatch
):
    def forbidden(*args, **kwargs):
        raise AssertionError("Equal weighting must not estimate or optimize")

    monkeypatch.setattr(
        "portfolio_lab.research.selection.estimate_statistics", forbidden
    )
    monkeypatch.setattr("portfolio_lab.research.selection.minimum_variance", forbidden)
    schedule = schedule_for(panel, ledger, EQUAL_WEIGHT_STRATEGY)
    for signal in schedule.signals:
        selection = signal.selection
        assert selection.method == EQUAL_WEIGHT_METHOD
        assert selection.statistics is None
        assert selection.optimization is None
        for asset in selection.eligible_assets:
            assert selection.weights[asset] == 1 / 3


def test_full_minimum_variance_matches_independent_all_eligible_fit(panel, ledger):
    schedule = schedule_for(panel, ledger, FULL_MIN_VARIANCE_STRATEGY)
    for signal in schedule.signals:
        selection = signal.selection
        training = panel.loc[
            selection.training_start_session : selection.training_end_session,
            list(selection.eligible_assets),
        ]
        assert len(training) == 252
        statistics = estimate_statistics(training)
        expected = minimum_variance(statistics.ledoit_wolf_covariance, max_weight=0.6)
        assert selection.method == FULL_MIN_VARIANCE_METHOD
        pd.testing.assert_frame_equal(
            selection.statistics.ledoit_wolf_covariance,
            statistics.ledoit_wolf_covariance,
        )
        pd.testing.assert_series_equal(
            selection.weights.loc[list(selection.eligible_assets)], expected.weights
        )
        assert selection.optimization.daily_variance == expected.daily_variance
        assert not np.allclose(expected.weights, 1 / 3)


@pytest.mark.parametrize("strategy", BASELINES)
def test_future_returns_and_unknown_membership_cannot_change_initial_fit(
    panel, ledger, strategy
):
    original = schedule_for(panel, ledger, strategy)
    initial = original.signals[0]
    changed = panel.copy()
    changed.loc[changed.index > initial.signal_session] *= 2
    unknown_event = EligibilityEvent(
        "C", "member", date(2024, 1, 25), date(2024, 1, 30), True, "late-record"
    )
    changed_ledger = EligibilityLedger((*ledger.events, unknown_event))
    mutated = schedule_for(changed, changed_ledger, strategy)
    pd.testing.assert_series_equal(
        initial.selection.weights, mutated.signals[0].selection.weights
    )
    assert initial.eligibility == mutated.signals[0].eligibility
    if initial.selection.statistics is not None:
        pd.testing.assert_frame_equal(
            initial.selection.statistics.ledoit_wolf_covariance,
            mutated.signals[0].selection.statistics.ledoit_wolf_covariance,
        )


@pytest.mark.parametrize("strategy", BASELINES)
def test_baseline_cap_failure_does_not_replace_or_reduce_assets(
    panel, ledger, strategy
):
    with pytest.raises(ValueError, match="Infeasible cap"):
        generate_selection_schedule(
            panel,
            ledger=ledger,
            calendar="XNYS",
            valuation_start_session=date(2024, 1, 25),
            first_evaluation_session=date(2024, 1, 26),
            last_evaluation_session=date(2024, 2, 2),
            subset_size=None,
            candidate_score_budget=0,
            max_weight=0.3,
            strategy=strategy,
        )


@pytest.mark.parametrize("strategy", BASELINES)
@pytest.mark.parametrize(
    "field,value", [("subset_size", 2), ("candidate_score_budget", 5)]
)
def test_baselines_reject_subset_search_parameters(
    panel, ledger, strategy, field, value
):
    arguments = {"subset_size": None, "candidate_score_budget": 0}
    arguments[field] = value
    with pytest.raises(ValueError, match="Baselines require"):
        generate_selection_schedule(
            panel,
            ledger=ledger,
            calendar="XNYS",
            valuation_start_session=date(2024, 1, 25),
            first_evaluation_session=date(2024, 1, 26),
            last_evaluation_session=date(2024, 2, 2),
            strategy=strategy,
            **arguments,
        )


@pytest.mark.parametrize("strategy", BASELINES)
def test_baseline_audit_retains_actual_diagnostics_and_reproduces(
    panel, ledger, strategy, tmp_path
):
    schedule = schedule_for(panel, ledger, strategy)
    directory = tmp_path / "bundle"
    written = write_selection_bundle(schedule, panel, directory, settings=settings())
    loaded = validate_selection_bundle(directory)
    pd.testing.assert_frame_equal(written.targets, loaded.targets)
    method = (
        EQUAL_WEIGHT_METHOD
        if strategy == EQUAL_WEIGHT_STRATEGY
        else FULL_MIN_VARIANCE_METHOD
    )
    assert loaded.manifest["provenance"]["metadata"]["selection"] == {
        "method": method,
        "subset_size": None,
        "candidate_score_budget": 0,
        "training_observations": 252,
    }
    audit = json.loads((directory / "selection-audit.json").read_bytes())
    assert audit["method"] == method
    for signal in audit["signals"]:
        selection = signal["selection"]
        assert selection["audit"] == []
        assert selection["score_evaluations"] == 0
        if strategy == EQUAL_WEIGHT_STRATEGY:
            assert selection["statistics"] is None
            assert selection["optimization"] is None
        else:
            assert (
                selection["statistics"]["ledoit_wolf_covariance"]["assets"]
                == selection["eligible_assets"]
            )
            assert (
                selection["optimization"]["weights"]["assets"]
                == selection["eligible_assets"]
            )
    assert all(estimate["covariance"] is None for estimate in loaded.estimates)


@pytest.mark.parametrize("strategy", BASELINES)
def test_rehashed_baseline_audit_tampering_still_fails_regeneration(
    panel, ledger, strategy, tmp_path
):
    directory = tmp_path / "bundle"
    write_selection_bundle(
        schedule_for(panel, ledger, strategy), panel, directory, settings=settings()
    )
    audit_file = directory / "selection-audit.json"
    audit = json.loads(audit_file.read_bytes())
    audit["signals"][0]["selection"]["selected_assets"] = ["D", "A"]
    audit_bytes = _json_bytes(audit)
    audit_file.write_bytes(audit_bytes)
    manifest_file = directory / "manifest.json"
    manifest = json.loads(manifest_file.read_bytes())
    manifest["provenance"]["source_sha256"]["selection-audit.json"] = hashlib.sha256(
        audit_bytes
    ).hexdigest()
    manifest["configuration_sha256"] = _configuration_hash(manifest)
    manifest_file.write_bytes(_json_bytes(manifest))
    with pytest.raises(ValueError, match="does not reproduce"):
        validate_selection_bundle(directory)


@pytest.mark.parametrize("strategy", BASELINES)
@pytest.mark.parametrize("cost", [0, 10])
def test_matched_baseline_native_replay_matches_reference(
    engine, panel, ledger, strategy, cost, tmp_path
):
    schedule = schedule_for(panel, ledger, strategy)
    directory = tmp_path / "bundle"
    write_selection_bundle(
        schedule, panel, directory, settings=replace(settings(), cost_bps_per_side=cost)
    )
    result = run_cpp(directory, executable=engine, output=tmp_path / "replay")
    assert_parity(result, replay_bundle(directory))
    validate_selection_replay(schedule, result)
    sale = result.trades[
        (result.trades.asset_id == "A")
        & (result.trades.execution_session == pd.Timestamp("2024-02-01"))
    ].iloc[0]
    assert sale.pre_exposure > 0
    assert sale.post_exposure == 0


@pytest.mark.parametrize("strategy", BASELINES)
def test_baseline_held_exit_fails_even_after_native_sale(
    engine, panel, ledger, strategy, tmp_path
):
    exit_day = date(2024, 2, 1)
    ledger = EligibilityLedger(
        (
            *ledger.events,
            EligibilityEvent("A", "exit", exit_day, exit_day, True, "invented-exit"),
        )
    )
    schedule = schedule_for(panel, ledger, strategy)
    directory = tmp_path / "bundle"
    write_selection_bundle(schedule, panel, directory, settings=settings())
    result = run_cpp(directory, executable=engine, output=tmp_path / "replay")
    with pytest.raises(HeldAssetSafetyError):
        validate_selection_replay(schedule, result)


def test_equal_weight_validates_window_without_requiring_sample_variance(panel):
    panel.loc[:, "D"] = 0.0
    selection = select_eligible_baseline(
        panel,
        decision_session=date(2024, 1, 25),
        eligible_assets=("D", "A", "B"),
        strategy=EQUAL_WEIGHT_STRATEGY,
    )
    assert selection.weights["D"] == 1 / 3
    panel.loc[pd.Timestamp("2024-01-24"), "D"] = np.nan
    with pytest.raises(ValueError, match="finite"):
        select_eligible_baseline(
            panel,
            decision_session=date(2024, 1, 25),
            eligible_assets=("D", "A", "B"),
            strategy=EQUAL_WEIGHT_STRATEGY,
        )
