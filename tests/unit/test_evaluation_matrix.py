"""Versioned frozen strategy matrices and pre-observation strategy gates."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime
from unittest.mock import Mock

import pytest

from portfolio_lab.research import evaluation
from portfolio_lab.research.selection import SELECTION_METHOD


@pytest.fixture
def specification():
    return evaluation.EvaluationSpec(
        asset_ids=("A", "B", "C"),
        selection_method=SELECTION_METHOD,
        subset_size=2,
        candidate_score_budget=5,
        max_weight=1.0,
        initial_capital=1000.0,
        cost_bps_per_side=(0.0, 10.0),
        development_last_session=date(2024, 1, 30),
        holdout_first_session=date(2024, 1, 31),
        holdout_last_session=date(2024, 2, 2),
        primary_metrics=("annualized_volatility",),
        universe_policy="Invented stable IDs; no historical claim",
        synthetic_data=True,
    )


def freeze(tmp_path, specification, *, name="freeze"):
    source = tmp_path / "procedure.txt"
    source.write_text("Invented procedure evidence")
    return evaluation.freeze_evaluation(
        tmp_path / name, specification=specification, artifacts={"procedure": source}
    )


def rewrite_manifest(frozen, record):
    record.pop("fingerprint")
    record["fingerprint"] = evaluation._digest(evaluation._json(record))
    (frozen.directory / "manifest.json").write_bytes(evaluation._json(record))


def bundle_metadata(tmp_path, frozen, *, strategy="equal_weight"):
    """Only policy metadata exists, so observation loading must remain mocked."""
    spec = frozen.specification
    metadata = {
        "selection": {
            "method": evaluation.COMPARISON_METHODS[strategy],
            "subset_size": None,
            "candidate_score_budget": 0,
            "training_observations": 252,
        },
        "frozen_evaluation_sha256": frozen.fingerprint,
        "synthetic_data": True,
    }
    manifest = {
        "assets": list(spec.asset_ids),
        "calendar": "XNYS",
        "initial_capital": 1000.0,
        "max_weight": 1.0,
        "cost_bps_per_side": 10.0,
        "strategy": "fixed",
        "first_evaluation_session": "2024-01-29",
        "last_evaluation_session": "2024-01-30",
        "experiment": {
            "phase": "development",
            "universe_policy": spec.universe_policy,
            "procedure_frozen": True,
            "holdout": {"start_session": "2024-01-31", "end_session": "2024-02-02"},
        },
        "provenance": {"metadata": metadata},
    }
    path = tmp_path / "bundle"
    path.mkdir()
    (path / "manifest.json").write_bytes(evaluation._json(manifest))
    return path, manifest


def test_default_subset_roundtrip_preserves_version_one_fields(tmp_path, specification):
    frozen = freeze(tmp_path, specification)
    manifest = json.loads((frozen.directory / "manifest.json").read_bytes())
    assert manifest["schema_version"] == 1
    assert "comparison_strategies" not in manifest["specification"]
    original_fields = set(evaluation.EvaluationSpec.__dataclass_fields__)
    original_fields.remove("comparison_strategies")
    original_fields.remove("accounting_contract")
    original_fields.remove("history_policy")
    assert set(manifest["specification"]) == original_fields
    assert frozen.specification == specification
    assert (
        evaluation.load_frozen_evaluation(frozen.directory).fingerprint
        == frozen.fingerprint
    )


def test_explicit_matrix_roundtrip_uses_version_two(tmp_path, specification):
    spec = replace(
        specification,
        comparison_strategies=("subset", "equal_weight", "full_min_variance"),
    )
    frozen = freeze(tmp_path, spec)
    manifest = json.loads((frozen.directory / "manifest.json").read_bytes())
    assert manifest["schema_version"] == 2
    assert manifest["specification"]["comparison_strategies"] == list(
        spec.comparison_strategies
    )
    assert evaluation.load_frozen_evaluation(frozen.directory).specification == spec


def test_matrix_changes_configuration_fingerprint(tmp_path, specification, monkeypatch):
    class FixedDeclarationTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2024, 1, 1, tzinfo=UTC)

    monkeypatch.setattr(evaluation, "datetime", FixedDeclarationTime)
    baseline_spec = replace(
        specification, comparison_strategies=("subset", "equal_weight")
    )
    original = freeze(tmp_path, specification)
    matrix = freeze(tmp_path, baseline_spec, name="matrix-freeze")
    assert original.fingerprint != matrix.fingerprint
    original_record = json.loads((original.directory / "manifest.json").read_bytes())
    matrix_record = json.loads((matrix.directory / "manifest.json").read_bytes())
    assert original_record["declared_at_utc"] == matrix_record["declared_at_utc"]
    assert original_record["artifacts"] == matrix_record["artifacts"]


@pytest.mark.parametrize(
    "strategies",
    [
        (),
        ["subset"],
        ("subset", "unknown"),
        ("subset", "subset"),
        ("equal_weight", "subset"),
        ("equal_weight",),
        (True,),
    ],
)
def test_invalid_matrix_policy_rejected(specification, strategies):
    with pytest.raises(ValueError, match="[Cc]omparison|comparison"):
        replace(specification, comparison_strategies=strategies)


def test_schema_one_rejects_matrix_field_even_if_rehashed(tmp_path, specification):
    frozen = freeze(tmp_path, specification)
    record = json.loads((frozen.directory / "manifest.json").read_bytes())
    record["specification"]["comparison_strategies"] = ["subset"]
    rewrite_manifest(frozen, record)
    with pytest.raises(ValueError, match="Frozen specification"):
        evaluation.load_frozen_evaluation(frozen.directory)


def test_schema_two_requires_matrix_field_even_if_rehashed(tmp_path, specification):
    frozen = freeze(
        tmp_path,
        replace(specification, comparison_strategies=("subset", "equal_weight")),
    )
    record = json.loads((frozen.directory / "manifest.json").read_bytes())
    record["specification"].pop("comparison_strategies")
    rewrite_manifest(frozen, record)
    with pytest.raises(ValueError, match="Frozen specification"):
        evaluation.load_frozen_evaluation(frozen.directory)


@pytest.mark.parametrize("strategy", ["equal_weight", "full_min_variance"])
def test_undeclared_baseline_rejected_before_observation_loader(
    tmp_path, specification, monkeypatch, strategy
):
    frozen = freeze(tmp_path, specification)
    bundle, _ = bundle_metadata(tmp_path, frozen, strategy=strategy)
    loader = Mock(side_effect=AssertionError("Return observations must not be read"))
    monkeypatch.setattr(evaluation, "load_run_bundle", loader)
    with pytest.raises(ValueError, match="not declared"):
        evaluation.validate_frozen_bundle(frozen.directory, bundle)
    loader.assert_not_called()


@pytest.mark.parametrize("strategy", ["equal_weight", "full_min_variance"])
def test_declared_baseline_passes_policy_gate(
    tmp_path, specification, monkeypatch, strategy
):
    frozen = freeze(
        tmp_path, replace(specification, comparison_strategies=("subset", strategy))
    )
    bundle, _ = bundle_metadata(tmp_path, frozen, strategy=strategy)
    validated_bundle = object()
    loader = Mock(return_value=validated_bundle)
    monkeypatch.setattr(evaluation, "load_run_bundle", loader)
    assert (
        evaluation.validate_frozen_bundle(frozen.directory, bundle) is validated_bundle
    )
    loader.assert_called_once_with(bundle)


@pytest.mark.parametrize(
    "field,value",
    [
        ("candidate_score_budget", False),
        ("candidate_score_budget", 0.0),
        ("subset_size", 0),
        ("training_observations", 252.0),
    ],
)
def test_baseline_metadata_requires_exact_types(
    tmp_path, specification, monkeypatch, field, value
):
    frozen = freeze(
        tmp_path,
        replace(specification, comparison_strategies=("subset", "equal_weight")),
    )
    bundle, manifest = bundle_metadata(tmp_path, frozen)
    manifest["provenance"]["metadata"]["selection"][field] = value
    (bundle / "manifest.json").write_bytes(evaluation._json(manifest))
    loader = Mock(side_effect=AssertionError("Return observations must not be read"))
    monkeypatch.setattr(evaluation, "load_run_bundle", loader)
    with pytest.raises(ValueError, match="selection settings"):
        evaluation.validate_frozen_bundle(frozen.directory, bundle)
    loader.assert_not_called()
