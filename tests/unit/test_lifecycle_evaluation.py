"""Lifecycle freezes are explicit and gate research before observation loading."""

import json
from dataclasses import replace
from datetime import date
from unittest.mock import Mock

import pandas as pd
import pytest

from portfolio_lab.lifecycle import BANKRUPTCY_POLICY, write_lifecycle_bundle
from portfolio_lab.research import evaluation
from portfolio_lab.research.selection import SELECTION_METHOD


@pytest.fixture
def specification():
    return evaluation.EvaluationSpec(
        asset_ids=("A", "B"),
        selection_method=SELECTION_METHOD,
        subset_size=1,
        candidate_score_budget=2,
        max_weight=1.0,
        initial_capital=100.0,
        cost_bps_per_side=(0.0, 10.0),
        development_last_session=date(2024, 1, 30),
        holdout_first_session=date(2024, 1, 31),
        holdout_last_session=date(2024, 2, 2),
        primary_metrics=("annualized_volatility",),
        universe_policy="Invented source evidence",
        synthetic_data=True,
        comparison_strategies=("subset", "equal_weight", "full_min_variance"),
        accounting_contract="lifecycle_v2",
        history_policy="ordinary_252_session_close_v1",
    )


def freeze(tmp_path, specification):
    source = tmp_path / "procedure.txt"
    source.write_text("Invented procedure; no actual reserved observations")
    return evaluation.freeze_evaluation(
        tmp_path / "freeze",
        specification=specification,
        artifacts={"procedure": source},
    )


def save(path, record):
    path.write_bytes(evaluation._json(record))


def rehash_freeze(frozen, record):
    record.pop("fingerprint")
    record["fingerprint"] = evaluation._digest(evaluation._json(record))
    save(frozen.directory / "manifest.json", record)


def research_bundle(tmp_path, frozen, *, phase="development", strategy="subset"):
    if phase == "development":
        labels = ["2024-01-25", "2024-01-26", "2024-01-29", "2024-01-30"]
    else:
        labels = ["2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02"]
    manifest = {
        "schema_version": 2,
        "kind": "portfolio-lifecycle-bundle",
        "run_id": "invented-research",
        "assets": ["A", "B"],
        "calendar": "XNYS",
        "currency": "USD",
        "sessions": labels,
        "initial_states": ["active", "active"],
        "initial_capital": 100.0,
        "cost_bps_per_side": 10.0,
        "max_weight": 1.0,
        "bankruptcy_policy": BANKRUPTCY_POLICY,
        "synthetic_data": True,
        "description": "Invented lifecycle source",
        "observations_file": "observations.json",
        "targets_file": "targets.csv",
    }
    observations = {"schema_version": 2, "assets": ["A", "B"], "observations": []}
    for session in labels[1:]:
        values = []
        for _ in range(2):
            values.append(
                {
                    "state": "active",
                    "total_return": 0.01,
                    "settlement_factor": None,
                    "source_ref": "invented-mark",
                }
            )
        observations["observations"].append({"session": session, "values": values})
    path = tmp_path / "bundle"
    targets = pd.DataFrame(
        [[1.0, 0.0]], index=pd.to_datetime([labels[0]]), columns=["A", "B"]
    )
    write_lifecycle_bundle(
        path, manifest=manifest, observations=observations, targets=targets
    )
    (path / "selection-audit.json").write_text(
        '{"invented": "audit; regeneration belongs to its own validator"}\n'
    )
    (path / "lifecycle-history.json").write_text('{"invented": "retained history"}\n')
    hashes = {}
    for name in ("manifest.json", "selection-audit.json", "lifecycle-history.json"):
        hashes[name] = evaluation._digest((path / name).read_bytes())
    selection = {
        "method": frozen.specification.selection_method,
        "subset_size": 1,
        "candidate_score_budget": 2,
        "training_observations": 252,
    }
    if strategy != "subset":
        selection.update(
            method=evaluation.COMPARISON_METHODS[strategy],
            subset_size=None,
            candidate_score_budget=0,
        )
    research = {
        "schema_version": 1,
        "kind": "portfolio-lifecycle-research",
        "strategy": strategy,
        "assets": ["A", "B"],
        "calendar": "XNYS",
        "valuation_start_session": labels[0],
        "first_evaluation_session": labels[1],
        "last_evaluation_session": labels[-1],
        "max_weight": 1.0,
        "run_id": manifest["run_id"],
        "currency": "USD",
        "initial_capital": 100.0,
        "cost_bps_per_side": 10.0,
        "provenance": {
            "description": manifest["description"],
            "source_sha256": {
                name: hashes[name]
                for name in ("selection-audit.json", "lifecycle-history.json")
            },
            "metadata": {
                "selection": selection,
                "frozen_evaluation_sha256": frozen.fingerprint,
                "synthetic_data": True,
                "accounting_contract": "lifecycle_v2",
                "history_policy": "ordinary_252_session_close_v1",
            },
        },
        "software": {
            "revision": "invented",
            "working_tree_dirty": False,
            "source_sha256": "0" * 64,
            "lockfile_sha256": "1" * 64,
        },
        "experiment": {
            "phase": phase,
            "universe_policy": frozen.specification.universe_policy,
            "procedure_frozen": True,
            "holdout": {
                "start_session": "2024-01-31",
                "end_session": "2024-02-02",
                "policy": "Synthetic complete period only",
            },
        },
        "sha256": hashes,
    }
    save(path / "research.json", research)
    return path, research


def test_lifecycle_schema_three_roundtrip_keeps_explicit_policy_and_subset_array(
    tmp_path, specification
):
    spec = replace(specification, comparison_strategies=("subset",))
    frozen = freeze(tmp_path, spec)
    record = json.loads((frozen.directory / "manifest.json").read_bytes())
    assert record["schema_version"] == 3
    assert record["specification"]["comparison_strategies"] == ["subset"]
    assert record["specification"]["accounting_contract"] == "lifecycle_v2"
    assert record["specification"]["history_policy"] == "ordinary_252_session_close_v1"
    assert evaluation.load_frozen_evaluation(frozen.directory).specification == spec


@pytest.mark.parametrize(
    "strategies,version", [(("subset",), 1), (("subset", "equal_weight"), 2)]
)
def test_complete_panel_freezes_retain_original_serialized_fields(
    tmp_path, specification, strategies, version
):
    spec = replace(
        specification,
        comparison_strategies=strategies,
        accounting_contract="complete_panel_v1",
        history_policy="complete_panel_252_v1",
    )
    frozen = freeze(tmp_path, spec)
    record = json.loads((frozen.directory / "manifest.json").read_bytes())
    assert record["schema_version"] == version
    assert "accounting_contract" not in record["specification"]
    assert "history_policy" not in record["specification"]
    assert ("comparison_strategies" in record["specification"]) == (version == 2)
    assert evaluation.load_frozen_evaluation(frozen.directory).specification == spec


@pytest.mark.parametrize(
    "accounting,history",
    [
        ("lifecycle_v2", "complete_panel_252_v1"),
        ("complete_panel_v1", "ordinary_252_session_close_v1"),
        ("unknown", "ordinary_252_session_close_v1"),
        (True, "ordinary_252_session_close_v1"),
    ],
)
def test_mixed_or_unknown_accounting_history_pair_rejected(
    specification, accounting, history
):
    with pytest.raises(ValueError, match="supported pair"):
        replace(specification, accounting_contract=accounting, history_policy=history)


@pytest.mark.parametrize(
    "missing", ["comparison_strategies", "accounting_contract", "history_policy"]
)
def test_schema_three_cannot_omit_explicit_policy_fields(
    tmp_path, specification, missing
):
    frozen = freeze(tmp_path, specification)
    record = json.loads((frozen.directory / "manifest.json").read_bytes())
    record["specification"].pop(missing)
    rehash_freeze(frozen, record)
    with pytest.raises(ValueError, match="Frozen specification"):
        evaluation.load_frozen_evaluation(frozen.directory)


def test_schema_three_cannot_silently_downgrade_accounting(tmp_path, specification):
    frozen = freeze(tmp_path, specification)
    record = json.loads((frozen.directory / "manifest.json").read_bytes())
    record["specification"].update(
        accounting_contract="complete_panel_v1", history_policy="complete_panel_252_v1"
    )
    rehash_freeze(frozen, record)
    with pytest.raises(ValueError, match="Schema-3"):
        evaluation.load_frozen_evaluation(frozen.directory)


@pytest.mark.parametrize("version", [1, 2])
def test_old_schema_rejects_new_policy_fields_even_if_rehashed(
    tmp_path, specification, version
):
    frozen = freeze(tmp_path, specification)
    record = json.loads((frozen.directory / "manifest.json").read_bytes())
    record["schema_version"] = version
    if version == 1:
        record["specification"].pop("comparison_strategies")
    rehash_freeze(frozen, record)
    with pytest.raises(ValueError, match="Frozen specification"):
        evaluation.load_frozen_evaluation(frozen.directory)


def test_lifecycle_freeze_cannot_authorize_old_bundle_before_read(
    tmp_path, specification, monkeypatch
):
    frozen = freeze(tmp_path, specification)
    loader = Mock(side_effect=AssertionError("No observations may load"))
    monkeypatch.setattr(evaluation, "load_run_bundle", loader)
    with pytest.raises(ValueError, match="complete-panel v1"):
        evaluation.validate_frozen_bundle(frozen.directory, tmp_path / "nonexistent")
    loader.assert_not_called()


def test_complete_panel_freeze_cannot_authorize_lifecycle_before_read(
    tmp_path, specification
):
    spec = replace(
        specification,
        accounting_contract="complete_panel_v1",
        history_policy="complete_panel_252_v1",
    )
    frozen = freeze(tmp_path, spec)
    with pytest.raises(ValueError, match="cannot authorize lifecycle"):
        evaluation.validate_frozen_lifecycle_bundle(
            frozen.directory, tmp_path / "nonexistent"
        )


@pytest.mark.parametrize("strategy", ["subset", "equal_weight", "full_min_variance"])
def test_declared_lifecycle_strategy_validates_native_settings(
    tmp_path, specification, strategy
):
    frozen = freeze(tmp_path, specification)
    path, research = research_bundle(tmp_path, frozen, strategy=strategy)
    bundle = evaluation.validate_frozen_lifecycle_bundle(frozen.directory, path)
    assert bundle.manifest["run_id"] == research["run_id"]
    assert bundle.manifest["schema_version"] == 2


def test_unclaimed_final_research_rejected_before_history_or_observations(
    tmp_path, specification, monkeypatch
):
    frozen = freeze(tmp_path, specification)
    path, _ = research_bundle(tmp_path, frozen, phase="final_holdout")
    original = evaluation._inside
    opened = []

    def read(root, name):
        opened.append(name)
        if name != "research.json":
            raise AssertionError("History must not open before claim")
        return original(root, name)

    monkeypatch.setattr(evaluation, "_inside", read)
    loader = Mock(side_effect=AssertionError("Observations must not open"))
    monkeypatch.setattr(evaluation, "load_lifecycle_bundle", loader)
    with pytest.raises(FileNotFoundError):
        evaluation.validate_frozen_lifecycle_bundle(frozen.directory, path)
    assert opened == ["research.json"]
    loader.assert_not_called()


def test_claimed_whole_synthetic_final_research_validates(tmp_path, specification):
    frozen = freeze(tmp_path, specification)
    path, _ = research_bundle(tmp_path, frozen, phase="final_holdout")
    evaluation.claim_holdout(frozen.directory)
    assert (
        evaluation.validate_frozen_lifecycle_bundle(frozen.directory, path).manifest[
            "sessions"
        ][-1]
        == "2024-02-02"
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("accounting_contract", "complete_panel_v1"),
        ("history_policy", "complete_panel_252_v1"),
        ("synthetic_data", False),
        ("frozen_evaluation_sha256", "f" * 64),
    ],
)
def test_research_policy_drift_rejected_before_observation_loader(
    tmp_path, specification, monkeypatch, field, value
):
    frozen = freeze(tmp_path, specification)
    path, research = research_bundle(tmp_path, frozen)
    research["provenance"]["metadata"][field] = value
    save(path / "research.json", research)
    loader = Mock(side_effect=AssertionError("Observations must not load"))
    monkeypatch.setattr(evaluation, "load_lifecycle_bundle", loader)
    with pytest.raises(ValueError, match="policy differs"):
        evaluation.validate_frozen_lifecycle_bundle(frozen.directory, path)
    loader.assert_not_called()


@pytest.mark.parametrize(
    "field,value",
    [
        ("initial_capital", 101),
        ("cost_bps_per_side", 25),
        ("max_weight", 0.9),
        ("currency", "EUR"),
        ("assets", ["B", "A"]),
    ],
)
def test_frozen_research_settings_drift_rejected(tmp_path, specification, field, value):
    frozen = freeze(tmp_path, specification)
    path, research = research_bundle(tmp_path, frozen)
    research[field] = value
    save(path / "research.json", research)
    with pytest.raises(ValueError, match="settings differ"):
        evaluation.validate_frozen_lifecycle_bundle(frozen.directory, path)


def test_undeclared_baseline_rejected_before_observation_loader(
    tmp_path, specification, monkeypatch
):
    frozen = freeze(tmp_path, replace(specification, comparison_strategies=("subset",)))
    path, _ = research_bundle(tmp_path, frozen, strategy="equal_weight")
    loader = Mock(side_effect=AssertionError("No observations"))
    monkeypatch.setattr(evaluation, "load_lifecycle_bundle", loader)
    with pytest.raises(ValueError, match="not declared"):
        evaluation.validate_frozen_lifecycle_bundle(frozen.directory, path)
    loader.assert_not_called()


def test_selection_boolean_budget_is_not_integer_zero(tmp_path, specification):
    frozen = freeze(tmp_path, specification)
    path, research = research_bundle(tmp_path, frozen, strategy="equal_weight")
    research["provenance"]["metadata"]["selection"]["candidate_score_budget"] = False
    save(path / "research.json", research)
    with pytest.raises(ValueError, match="policy differs"):
        evaluation.validate_frozen_lifecycle_bundle(frozen.directory, path)


def test_research_payload_hash_drift_rejected(tmp_path, specification):
    frozen = freeze(tmp_path, specification)
    path, _ = research_bundle(tmp_path, frozen)
    (path / "lifecycle-history.json").write_text("changed source")
    with pytest.raises(ValueError, match="research checksum mismatch"):
        evaluation.validate_frozen_lifecycle_bundle(frozen.directory, path)


def test_provenance_cannot_identify_another_retained_history(tmp_path, specification):
    frozen = freeze(tmp_path, specification)
    path, research = research_bundle(tmp_path, frozen)
    research["provenance"]["source_sha256"]["lifecycle-history.json"] = "f" * 64
    save(path / "research.json", research)
    with pytest.raises(ValueError, match="source hashes differ"):
        evaluation.validate_frozen_lifecycle_bundle(frozen.directory, path)


def test_native_research_run_identity_must_match(tmp_path, specification):
    frozen = freeze(tmp_path, specification)
    path, research = research_bundle(tmp_path, frozen)
    research["run_id"] = "another-run"
    save(path / "research.json", research)
    with pytest.raises(ValueError, match="run_id mismatch"):
        evaluation.validate_frozen_lifecycle_bundle(frozen.directory, path)


def test_partial_final_range_rejected_before_retained_history_reads(
    tmp_path, specification, monkeypatch
):
    frozen = freeze(tmp_path, specification)
    path, research = research_bundle(tmp_path, frozen, phase="final_holdout")
    evaluation.claim_holdout(frozen.directory)
    research["last_evaluation_session"] = "2024-02-01"
    save(path / "research.json", research)
    original = evaluation._inside

    def read(root, name):
        if name != "research.json":
            raise AssertionError("Partial final must fail before history reads")
        return original(root, name)

    monkeypatch.setattr(evaluation, "_inside", read)
    with pytest.raises(ValueError, match="entire frozen holdout"):
        evaluation.validate_frozen_lifecycle_bundle(frozen.directory, path)


def test_development_overlap_rejected_before_observations(
    tmp_path, specification, monkeypatch
):
    frozen = freeze(tmp_path, specification)
    path, research = research_bundle(tmp_path, frozen)
    research["last_evaluation_session"] = "2024-01-31"
    save(path / "research.json", research)
    loader = Mock(side_effect=AssertionError("No observations"))
    monkeypatch.setattr(evaluation, "load_lifecycle_bundle", loader)
    with pytest.raises(ValueError, match="before the holdout"):
        evaluation.validate_frozen_lifecycle_bundle(frozen.directory, path)
    loader.assert_not_called()


def test_research_checksum_inventory_rejects_unknown_files(tmp_path, specification):
    frozen = freeze(tmp_path, specification)
    path, research = research_bundle(tmp_path, frozen)
    research["sha256"]["unbound.json"] = "f" * 64
    save(path / "research.json", research)
    with pytest.raises(ValueError, match="checksum inventory"):
        evaluation.validate_frozen_lifecycle_bundle(frozen.directory, path)


def test_software_dirty_flag_cannot_be_integer(tmp_path, specification):
    frozen = freeze(tmp_path, specification)
    path, research = research_bundle(tmp_path, frozen)
    research["software"]["working_tree_dirty"] = 0
    save(path / "research.json", research)
    with pytest.raises(ValueError, match="working_tree_dirty"):
        evaluation.validate_frozen_lifecycle_bundle(frozen.directory, path)
