"""Ragged research histories connect audited decisions to native lifecycle replay."""

import json
from dataclasses import replace
from datetime import date

import numpy as np
import pandas as pd
import pytest

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.lifecycle import run_lifecycle_cpp
from portfolio_lab.research.eligibility import (
    EligibilityEvent,
    EligibilityLedger,
    HeldAssetSafetyError,
)
from portfolio_lab.research.lifecycle_schedule import (
    HISTORY_POLICY,
    _audit,
    generate_lifecycle_schedule,
    load_lifecycle_history,
    validate_lifecycle_selection_bundle,
    validate_lifecycle_selection_replay,
    write_lifecycle_selection_bundle,
)
from portfolio_lab.research.selection import (
    EQUAL_WEIGHT_STRATEGY,
    FULL_MIN_VARIANCE_STRATEGY,
    SUBSET_STRATEGY,
)
from portfolio_lab.run_bundle import _hash, _json_bytes
from tests.integration.test_cpp_replay import engine as native_engine
from tests.integration.test_lifecycle_replay import assert_parity
from tests.integration.test_selection_schedule import settings
from tests.lifecycle_reference import replay_lifecycle_bundle

STRATEGIES = (SUBSET_STRATEGY, EQUAL_WEIGHT_STRATEGY, FULL_MIN_VARIANCE_STRATEGY)


@pytest.fixture(scope="session")
def engine(tmp_path_factory):
    return native_engine.__wrapped__(tmp_path_factory)


def cell(state, total_return=None, factor=None):
    return {
        "state": state,
        "total_return": total_return,
        "settlement_factor": factor,
        "source_ref": 'invented, "source"',
    }


@pytest.fixture
def record():
    sessions = trading_sessions(date(2022, 12, 1), date(2024, 2, 3), "XNYS")
    decision = sessions.get_loc(pd.Timestamp("2024-01-25"))
    listing_position = decision - 251
    rng = np.random.default_rng(8453)
    values = rng.normal(0.0001, 0.01, (len(sessions), 4))
    values[:, 1] *= 2
    observations = []
    for position in range(1, len(sessions)):
        session = sessions[position]
        row = []
        for asset in range(4):
            if asset == 2 and position <= listing_position:
                row.append(
                    cell("active" if position == listing_position else "prelisting")
                )
            elif asset == 0 and session >= pd.Timestamp("2024-02-01"):
                row.append(
                    cell(
                        "settled",
                        factor=0.4 if session == pd.Timestamp("2024-02-01") else None,
                    )
                )
            else:
                state = (
                    "suspended"
                    if asset == 0 and session == pd.Timestamp("2024-01-29")
                    else "active"
                )
                row.append(cell(state, float(values[position, asset])))
        observations.append({"session": str(session.date()), "values": row})
    return {
        "schema_version": 1,
        "kind": "portfolio-lifecycle-history",
        "calendar": "XNYS",
        "assets": ["A", "B", "C", "D"],
        "sessions": [str(session.date()) for session in sessions],
        "initial_states": ["active", "active", "prelisting", "active"],
        "observations": observations,
        "availability_policy": HISTORY_POLICY,
    }


@pytest.fixture
def ledger(record):
    events = []
    initial = date(2022, 12, 1)
    change = date(2024, 1, 31)
    c_listing = next(
        date.fromisoformat(row["session"])
        for row in record["observations"]
        if row["values"][2]["state"] == "active"
    )
    for asset in record["assets"]:
        effective = c_listing if asset == "C" else initial
        known = change if asset == "D" else effective
        for kind, value in {
            "listed": True,
            "member": True,
            "tradable": True,
            "symbol": asset,
        }.items():
            events.append(
                EligibilityEvent(
                    asset, kind, effective, known, value, "invented-initial"
                )
            )
    events.append(
        EligibilityEvent("A", "member", change, change, False, "removed-member")
    )
    exit_day = date(2024, 2, 1)
    events.append(EligibilityEvent("A", "exit", exit_day, exit_day, True, "known-exit"))
    return EligibilityLedger(tuple(events))


def schedule_for(record, ledger, strategy=SUBSET_STRATEGY):
    return generate_lifecycle_schedule(
        load_lifecycle_history(_json_bytes(record)),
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


def research_settings(cost=10):
    original = settings()
    provenance = dict(original.provenance)
    provenance["metadata"] = {"synthetic_data": True}
    return replace(original, provenance=provenance, cost_bps_per_side=cost)


def test_history_preserves_null_intervals_and_all_initial_states(record):
    history = load_lifecycle_history(_json_bytes(record))
    assert history.assets == ("A", "B", "C", "D")
    assert len(history.states) == len(history.sessions)
    assert history.states[0] == ("active", "active", "prelisting", "active")
    assert history.returns.iloc[0].isna().all()
    listing = next(
        row for row in record["observations"] if row["values"][2]["state"] == "active"
    )
    assert pd.isna(history.returns.loc[listing["session"], "C"])
    assert (
        history.returns.loc["2024-01-29", "A"]
        == record["observations"][-5]["values"][0]["total_return"]
    )
    assert pd.isna(history.returns.loc["2024-02-01", "A"])


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_training_history_audits_recent_listing_then_becomes_eligible(
    record, ledger, strategy
):
    schedule = schedule_for(record, ledger, strategy)
    initial, monthly = schedule.signals
    assert initial.selection.eligible_assets == ("A", "B")
    assert monthly.selection.eligible_assets == ("B", "C", "D")
    assert [signal.signal_session.date() for signal in schedule.signals] == [
        date(2024, 1, 25),
        date(2024, 1, 31),
    ]
    audits = {candidate.asset_id: candidate for candidate in initial.history_audits}
    assert set(audits) == {"A", "B", "C"}
    assert audits["C"].training_observations == 251
    assert audits["C"].consecutive_observations == 251
    assert audits["C"].reasons == ("insufficient_ordinary_training_history",)
    assert audits["A"].training_observations == 252
    monthly_audits = {
        candidate.asset_id: candidate for candidate in monthly.history_audits
    }
    assert monthly_audits["C"].training_observations == 252
    assert monthly_audits["C"].eligible
    assert monthly_audits["A"].reasons == ("member_false",)
    assert monthly.selection.weights["A"] == 0
    if strategy == EQUAL_WEIGHT_STRATEGY:
        assert monthly.selection.weights["B"] == 1 / 3
        assert monthly.selection.statistics is None
    elif strategy == FULL_MIN_VARIANCE_STRATEGY:
        assert tuple(monthly.selection.statistics.ledoit_wolf_covariance.columns) == (
            "B",
            "C",
            "D",
        )


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_future_realizations_and_unseen_ids_do_not_change_earlier_fits(
    record, ledger, strategy
):
    original = schedule_for(record, ledger, strategy)
    changed = json.loads(json.dumps(record))
    for row in changed["observations"]:
        if row["session"] > "2024-01-25":
            for value in row["values"]:
                if value["total_return"] is not None:
                    value["total_return"] *= 2
                if value["settlement_factor"] is not None:
                    value["settlement_factor"] = 1.7
    mutated = schedule_for(changed, ledger, strategy)
    assert _json_bytes(_audit(original)["signals"][0]) == _json_bytes(
        _audit(mutated)["signals"][0]
    )
    assert "D" not in [
        candidate.asset_id for candidate in original.signals[0].history_audits
    ]


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_current_suspension_excludes_candidate_despite_complete_marks(
    record, ledger, strategy
):
    row = next(row for row in record["observations"] if row["session"] == "2024-01-31")
    row["values"][1]["state"] = "suspended"
    schedule = schedule_for(record, ledger, strategy)
    monthly = schedule.signals[1]
    candidate = next(audit for audit in monthly.history_audits if audit.asset_id == "B")
    assert candidate.training_observations == 252
    assert candidate.reasons == ("decision_state_suspended",)
    assert monthly.selection.eligible_assets == ("C", "D")


@pytest.mark.parametrize(
    "mutation,match",
    [
        ("missing_row", "Observations must cover"),
        ("missing_mark", "finite real number"),
        ("listing_return", "Prelisting/listing"),
        ("return_and_settlement", "Settlement requires"),
        ("calendar_gap", "consecutive XNYS"),
        ("unknown_field", "exactly these fields"),
    ],
)
def test_history_rejects_missing_and_malformed_source_instead_of_excluding(
    record, mutation, match
):
    if mutation == "missing_row":
        record["observations"].pop(2)
    elif mutation == "missing_mark":
        record["observations"][3]["values"][0]["total_return"] = None
    elif mutation == "listing_return":
        record["observations"][0]["values"][2]["total_return"] = 0.0
    elif mutation == "return_and_settlement":
        record["observations"][-2]["values"][0]["total_return"] = 0.2
    elif mutation == "calendar_gap":
        record["sessions"].pop(2)
        record["observations"].pop(1)
    else:
        record["extra"] = True
    with pytest.raises(ValueError, match=match):
        load_lifecycle_history(_json_bytes(record))


def test_insufficient_pool_fails_without_changing_declared_k(record, ledger):
    changed = load_lifecycle_history(_json_bytes(record))
    with pytest.raises(ValueError, match="subset_size"):
        generate_lifecycle_schedule(
            changed,
            ledger=ledger,
            calendar="XNYS",
            valuation_start_session=date(2024, 1, 25),
            first_evaluation_session=date(2024, 1, 26),
            last_evaluation_session=date(2024, 2, 2),
            subset_size=3,
            candidate_score_budget=20,
            max_weight=0.6,
        )


def test_known_candidate_absent_from_canonical_history_is_not_silently_dropped(
    record, ledger
):
    day = date(2024, 1, 25)
    event = EligibilityEvent("MISSING", "member", day, day, True, "known-id")
    with pytest.raises(ValueError, match="Known candidate absent"):
        schedule_for(record, EligibilityLedger((*ledger.events, event)))


@pytest.mark.parametrize("strategy", STRATEGIES)
@pytest.mark.parametrize("cost", [0, 10])
def test_all_strategies_export_regenerate_and_match_native_four_ledgers(
    record, ledger, strategy, cost, engine, tmp_path
):
    history = load_lifecycle_history(_json_bytes(record))
    schedule = schedule_for(record, ledger, strategy)
    source = tmp_path / "source"
    bundle = write_lifecycle_selection_bundle(
        schedule, history, source, settings=research_settings(cost)
    )
    loaded = validate_lifecycle_selection_bundle(source)
    pd.testing.assert_frame_equal(bundle.targets, loaded.targets)
    assert bundle.manifest["initial_states"] == ["active"] * 4
    assert bundle.manifest["sessions"] == [
        "2024-01-25",
        "2024-01-26",
        "2024-01-29",
        "2024-01-30",
        "2024-01-31",
        "2024-02-01",
        "2024-02-02",
    ]
    research = json.loads((source / "research.json").read_bytes())
    assert set(research["sha256"]) == {
        "manifest.json",
        "selection-audit.json",
        "lifecycle-history.json",
    }
    assert research["provenance"]["metadata"]["history_policy"] == HISTORY_POLICY
    assert (source / "lifecycle-history.json").read_bytes() == _json_bytes(record)
    actual = run_lifecycle_cpp(source, executable=engine, output=tmp_path / "native")
    assert_parity(actual, replay_lifecycle_bundle(source))
    validate_lifecycle_selection_replay(schedule, actual, source)
    settlement = actual.settlements.iloc[0]
    assert settlement.asset_id == "A"
    assert settlement.entering_exposure > 0
    assert settlement.cash_proceeds == pytest.approx(settlement.entering_exposure * 0.4)


def rehash(source, name):
    research_path = source / "research.json"
    research = json.loads(research_path.read_bytes())
    research["sha256"][name] = _hash((source / name).read_bytes())
    if name in ("selection-audit.json", "lifecycle-history.json"):
        research["provenance"]["source_sha256"][name] = research["sha256"][name]
    research_path.write_bytes(_json_bytes(research))


def test_rehashed_candidate_audit_tampering_fails_regeneration(
    record, ledger, tmp_path
):
    source = tmp_path / "source"
    write_lifecycle_selection_bundle(
        schedule_for(record, ledger),
        load_lifecycle_history(_json_bytes(record)),
        source,
        settings=research_settings(),
    )
    audit_file = source / "selection-audit.json"
    audit = json.loads(audit_file.read_bytes())
    audit["signals"][0]["history_audits"][2]["training_observations"] = 252
    audit_file.write_bytes(_json_bytes(audit))
    rehash(source, "selection-audit.json")
    with pytest.raises(ValueError, match="does not reproduce"):
        validate_lifecycle_selection_bundle(source)


def test_rehashed_post_signal_history_change_fails_native_observation_binding(
    record, ledger, tmp_path
):
    source = tmp_path / "source"
    write_lifecycle_selection_bundle(
        schedule_for(record, ledger),
        load_lifecycle_history(_json_bytes(record)),
        source,
        settings=research_settings(),
    )
    history_file = source / "lifecycle-history.json"
    record["observations"][-1]["values"][1]["total_return"] += 0.02
    history_file.write_bytes(_json_bytes(record))
    rehash(source, "lifecycle-history.json")
    with pytest.raises(ValueError, match="native observations disagree"):
        validate_lifecycle_selection_bundle(source)


def test_known_held_exit_without_terminal_outcome_fails_after_native_sale(
    record, ledger, engine, tmp_path
):
    for row in record["observations"]:
        if row["session"] >= "2024-02-01":
            row["values"][0] = cell("active", 0.0)
    schedule = schedule_for(record, ledger)
    source = tmp_path / "source"
    write_lifecycle_selection_bundle(
        schedule,
        load_lifecycle_history(_json_bytes(record)),
        source,
        settings=research_settings(),
    )
    actual = run_lifecycle_cpp(source, executable=engine, output=tmp_path / "native")
    assert (
        actual.holdings[
            (actual.holdings.session == pd.Timestamp("2024-02-01"))
            & (actual.holdings.asset_id == "A")
        ]
        .iloc[0]
        .exposure
        == 0
    )
    with pytest.raises(HeldAssetSafetyError, match="unsupported held exit"):
        validate_lifecycle_selection_replay(schedule, actual, source)


def test_member_removal_permits_ordinary_sale_without_exit(
    record, ledger, engine, tmp_path
):
    for row in record["observations"]:
        if row["session"] >= "2024-02-01":
            row["values"][0] = cell("active", 0.0)
    ledger = EligibilityLedger(
        tuple(event for event in ledger.events if event.kind != "exit")
    )
    schedule = schedule_for(record, ledger)
    source = tmp_path / "source"
    write_lifecycle_selection_bundle(
        schedule,
        load_lifecycle_history(_json_bytes(record)),
        source,
        settings=research_settings(),
    )
    actual = run_lifecycle_cpp(source, executable=engine, output=tmp_path / "native")
    validate_lifecycle_selection_replay(schedule, actual, source)


def test_actual_trade_without_known_tradability_fails_research_acceptance(
    record, ledger, engine, tmp_path
):
    change = date(2024, 2, 1)
    event = EligibilityEvent("C", "tradable", change, change, False, "unexpected-close")
    ledger = EligibilityLedger((*ledger.events, event))
    schedule = schedule_for(record, ledger, EQUAL_WEIGHT_STRATEGY)
    source = tmp_path / "source"
    write_lifecycle_selection_bundle(
        schedule,
        load_lifecycle_history(_json_bytes(record)),
        source,
        settings=research_settings(),
    )
    actual = run_lifecycle_cpp(source, executable=engine, output=tmp_path / "native")
    with pytest.raises(HeldAssetSafetyError, match="trading unavailable"):
        validate_lifecycle_selection_replay(schedule, actual, source)


def test_replay_cannot_be_reused_with_another_research_source(
    record, ledger, engine, tmp_path
):
    history = load_lifecycle_history(_json_bytes(record))
    schedule = schedule_for(record, ledger)
    first, second = tmp_path / "first", tmp_path / "second"
    write_lifecycle_selection_bundle(
        schedule, history, first, settings=research_settings()
    )
    write_lifecycle_selection_bundle(
        schedule,
        history,
        second,
        settings=replace(research_settings(), run_id="another-source"),
    )
    actual = run_lifecycle_cpp(first, executable=engine, output=tmp_path / "native")
    with pytest.raises(ValueError, match="another research source"):
        validate_lifecycle_selection_replay(schedule, actual, second)
