"""Synthetic freeze, drift and pre-observation holdout gating checks."""

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import Mock

import pytest

from portfolio_lab.replay import run_cpp
from portfolio_lab.research.evaluation import (
    EvaluationSpec,
    claim_holdout,
    freeze_evaluation,
    guard_development_range,
    load_frozen_evaluation,
    validate_frozen_bundle,
)
from portfolio_lab.research.selection import SELECTION_METHOD
from portfolio_lab.research.selection_schedule import (
    generate_selection_schedule,
    validate_selection_bundle,
    validate_selection_replay,
    write_selection_bundle,
)
from tests.integration import test_selection_schedule as selection_cases
from tests.integration.test_cpp_replay import engine as native_engine
from tests.test_reference_replay import _digest, _fixed_bundle, _json_bytes


@pytest.fixture
def specification():
    return EvaluationSpec(
        asset_ids=("ASSET_0", "ASSET_1"),
        selection_method=SELECTION_METHOD,
        subset_size=2,
        candidate_score_budget=3,
        max_weight=1.0,
        initial_capital=1000,
        cost_bps_per_side=(0.0, 100.0),
        development_last_session=date(2024, 1, 30),
        holdout_first_session=date(2024, 1, 31),
        holdout_last_session=date(2024, 2, 2),
        primary_metrics=("annualized_volatility", "max_drawdown"),
        universe_policy="Two invented stable IDs; synthetic mechanics only",
        synthetic_data=True,
    )


def frozen_record(tmp_path, specification):
    source = tmp_path / "invented-procedure.txt"
    source.write_text("Synthetic algorithm/configuration evidence; no market data")
    return freeze_evaluation(
        tmp_path / "freeze",
        specification=specification,
        artifacts={"procedure": source},
    )


def bundle_for(tmp_path, frozen, *, phase="final_holdout", days=3):
    source = _fixed_bundle(tmp_path / "bundle", [[0.01, -0.01]] * days, [[0.5, 0.5]])
    path = source / "manifest.json"
    manifest = json.loads(path.read_bytes())
    spec = frozen.specification
    manifest["experiment"] = {
        "phase": phase,
        "universe_policy": spec.universe_policy,
        "procedure_frozen": True,
        "holdout": {
            "start_session": str(spec.holdout_first_session),
            "end_session": str(spec.holdout_last_session),
            "policy": "Entirely synthetic reserved test period",
        },
    }
    manifest["provenance"]["metadata"].update(
        {
            "frozen_evaluation_sha256": frozen.fingerprint,
            "synthetic_data": True,
            "selection": {
                "method": spec.selection_method,
                "subset_size": spec.subset_size,
                "candidate_score_budget": spec.candidate_score_budget,
                "training_observations": 252,
            },
        }
    )
    save_manifest(path, manifest)
    return source


def save_manifest(path: Path, manifest: dict) -> None:
    configuration = dict(manifest)
    configuration.pop("sha256")
    configuration.pop("configuration_sha256")
    manifest["configuration_sha256"] = _digest(_json_bytes(configuration))
    path.write_bytes(_json_bytes(manifest))


def test_freeze_retains_exact_bytes_and_explicit_settings(tmp_path, specification):
    frozen = frozen_record(tmp_path, specification)
    loaded = load_frozen_evaluation(frozen.directory, verify_current_artifacts=True)
    assert loaded.specification == specification
    assert loaded.fingerprint == frozen.fingerprint
    record = loaded.artifacts["procedure"]
    assert (loaded.directory / record["snapshot"]).read_bytes() == Path(
        record["source_path"]
    ).read_bytes()
    assert not (loaded.directory / "holdout-claim").exists()


def test_freeze_never_overwrites_existing_protocol(tmp_path, specification):
    frozen = frozen_record(tmp_path, specification)
    with pytest.raises(FileExistsError):
        freeze_evaluation(
            frozen.directory,
            specification=specification,
            artifacts={"procedure": tmp_path / "invented-procedure.txt"},
        )


def test_changed_snapshot_rejected(tmp_path, specification):
    frozen = frozen_record(tmp_path, specification)
    (frozen.directory / frozen.artifacts["procedure"]["snapshot"]).write_text("changed")
    with pytest.raises(ValueError, match="artifact checksum"):
        load_frozen_evaluation(frozen.directory)


def test_changed_settings_rejected(tmp_path, specification):
    frozen = frozen_record(tmp_path, specification)
    path = frozen.directory / "manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["specification"]["subset_size"] = 1
    path.write_bytes(_json_bytes(manifest))
    with pytest.raises(ValueError, match="configuration checksum"):
        load_frozen_evaluation(frozen.directory)


def test_live_code_drift_prevents_claim_without_discarding_snapshot(
    tmp_path, specification
):
    frozen = frozen_record(tmp_path, specification)
    Path(frozen.artifacts["procedure"]["source_path"]).write_text("revised algorithm")
    assert load_frozen_evaluation(frozen.directory).fingerprint == frozen.fingerprint
    with pytest.raises(ValueError, match="changed after freeze"):
        claim_holdout(frozen.directory)
    assert not (frozen.directory / "holdout-claim").exists()


def test_development_cannot_reach_holdout(tmp_path, specification):
    frozen = frozen_record(tmp_path, specification)
    guard_development_range(
        frozen, first_session=date(2024, 1, 29), last_session=date(2024, 1, 30)
    )
    with pytest.raises(ValueError, match="development boundary"):
        guard_development_range(
            frozen, first_session=date(2024, 1, 29), last_session=date(2024, 1, 31)
        )


def test_repeated_holdout_claim_is_refused(tmp_path, specification):
    frozen = frozen_record(tmp_path, specification)
    claim = claim_holdout(frozen.directory)
    assert (claim / "claim.json").is_file()
    with pytest.raises(FileExistsError):
        claim_holdout(frozen.directory)


def test_parallel_claims_have_only_one_winner(tmp_path, specification):
    frozen = frozen_record(tmp_path, specification)

    def attempt():
        try:
            claim_holdout(frozen.directory)
            return True
        except FileExistsError:
            return False

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(lambda _: attempt(), range(2)))
    assert outcomes.count(True) == 1


def test_unclaimed_final_bundle_rejected_before_observations_are_opened(
    tmp_path, specification, monkeypatch
):
    frozen = frozen_record(tmp_path, specification)
    source = bundle_for(tmp_path, frozen)
    reader = Mock(side_effect=AssertionError("Reserved observations opened too soon"))
    monkeypatch.setattr("portfolio_lab.research.evaluation.load_run_bundle", reader)
    with pytest.raises(FileNotFoundError):
        validate_frozen_bundle(frozen.directory, source)
    reader.assert_not_called()


def test_claimed_complete_synthetic_final_bundle_validates(tmp_path, specification):
    frozen = frozen_record(tmp_path, specification)
    source = bundle_for(tmp_path, frozen)
    claim_holdout(frozen.directory)
    loaded = validate_frozen_bundle(frozen.directory, source)
    assert len(loaded.returns) == 3
    assert loaded.manifest["experiment"]["phase"] == "final_holdout"


def test_partial_holdout_bundle_is_rejected(tmp_path, specification):
    frozen = frozen_record(tmp_path, specification)
    source = bundle_for(tmp_path, frozen, days=2)
    claim_holdout(frozen.directory)
    with pytest.raises(ValueError, match="entire predeclared holdout"):
        validate_frozen_bundle(frozen.directory, source)


def test_cost_drift_is_rejected(tmp_path, specification):
    frozen = frozen_record(tmp_path, specification)
    source = bundle_for(tmp_path, frozen)
    claim_holdout(frozen.directory)
    path = source / "manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["cost_bps_per_side"] = 200
    save_manifest(path, manifest)
    with pytest.raises(ValueError, match="Run settings"):
        validate_frozen_bundle(frozen.directory, source)


def test_selector_drift_is_rejected(tmp_path, specification):
    frozen = frozen_record(tmp_path, specification)
    source = bundle_for(tmp_path, frozen)
    claim_holdout(frozen.directory)
    path = source / "manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["provenance"]["metadata"]["selection"]["method"] = "different-method"
    save_manifest(path, manifest)
    with pytest.raises(ValueError, match="selection settings"):
        validate_frozen_bundle(frozen.directory, source)


def test_development_bundle_is_valid_before_the_reserved_boundary(
    tmp_path, specification
):
    spec = replace(
        specification,
        development_last_session=date(2024, 1, 31),
        holdout_first_session=date(2024, 2, 1),
    )
    frozen = frozen_record(tmp_path, spec)
    source = bundle_for(tmp_path, frozen, phase="development", days=1)
    loaded = validate_frozen_bundle(frozen.directory, source)
    assert loaded.manifest["last_evaluation_session"] == "2024-01-31"
    assert not (frozen.directory / "holdout-claim").exists()


def test_historical_data_origin_cannot_be_claimed_from_synthetic_freeze(
    tmp_path, specification
):
    frozen = frozen_record(tmp_path, specification)
    source = bundle_for(tmp_path, frozen)
    claim_holdout(frozen.directory)
    path = source / "manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["provenance"]["metadata"]["synthetic_data"] = False
    save_manifest(path, manifest)
    with pytest.raises(ValueError, match="data-origin"):
        validate_frozen_bundle(frozen.directory, source)


def test_overlapping_development_and_holdout_specification_rejected(specification):
    with pytest.raises(ValueError, match="chronological and disjoint"):
        replace(specification, development_last_session=date(2024, 1, 31))


def test_unbudgeted_search_specification_rejected(specification):
    with pytest.raises(ValueError, match="budget cannot cover"):
        replace(specification, candidate_score_budget=2)


def test_infeasible_subset_cap_rejected(specification):
    with pytest.raises(ValueError, match="infeasible"):
        replace(specification, max_weight=0.4)


def test_primary_metric_must_be_declared_from_supported_set(specification):
    with pytest.raises(ValueError, match="Unsupported primary metric"):
        replace(specification, primary_metrics=("select-best-looking-result",))


@pytest.fixture(scope="session")
def evaluation_engine(tmp_path_factory):
    return native_engine.__wrapped__(tmp_path_factory)


def test_frozen_eligibility_selection_and_native_replay_work_together(
    tmp_path, evaluation_engine
):
    """All reserved observations here are invented 2024 values, never real 2025."""
    panel = selection_cases.panel.__wrapped__()
    ledger = selection_cases.ledger.__wrapped__()
    development = panel.loc[:"2024-01-30"]
    development_path = tmp_path / "invented-development.csv"
    development.to_csv(development_path, float_format="%.17g")
    spec = EvaluationSpec(
        asset_ids=("A", "B", "C"),
        selection_method=SELECTION_METHOD,
        subset_size=2,
        candidate_score_budget=5,
        max_weight=0.6,
        initial_capital=1000,
        cost_bps_per_side=(0.0, 10.0),
        development_last_session=date(2024, 1, 30),
        holdout_first_session=date(2024, 1, 31),
        holdout_last_session=date(2024, 2, 2),
        primary_metrics=("annualized_volatility", "max_drawdown"),
        universe_policy="Invented membership changes; no historical market claim",
        synthetic_data=True,
    )
    artifacts = {
        "synthetic-development": development_path,
        "native-engine": evaluation_engine,
    }
    for name in ("eligibility", "selection", "selection_schedule", "evaluation"):
        artifacts[name] = Path("src/portfolio_lab/research") / f"{name}.py"
    artifacts["input-contract"] = Path("src/portfolio_lab/run_bundle.py")
    artifacts["native-boundary"] = Path("src/portfolio_lab/replay.py")
    artifacts["lockfile"] = Path("uv.lock")
    frozen = freeze_evaluation(
        tmp_path / "freeze", specification=spec, artifacts=artifacts
    )
    guard_development_range(
        frozen, first_session=date(2024, 1, 26), last_session=date(2024, 1, 30)
    )
    for phase in ("development", "final_holdout"):
        if phase == "final_holdout":
            claim_holdout(frozen.directory)
            source = panel
            valuation, first, last = (
                date(2024, 1, 30),
                date(2024, 1, 31),
                date(2024, 2, 2),
            )
        else:
            source = development
            valuation, first, last = (
                date(2024, 1, 25),
                date(2024, 1, 26),
                date(2024, 1, 30),
            )
        schedule = generate_selection_schedule(
            source,
            ledger=ledger,
            calendar="XNYS",
            valuation_start_session=valuation,
            first_evaluation_session=first,
            last_evaluation_session=last,
            subset_size=spec.subset_size,
            candidate_score_budget=spec.candidate_score_budget,
            max_weight=spec.max_weight,
        )
        for cost in spec.cost_bps_per_side:
            base = selection_cases.settings()
            metadata = dict(base.provenance["metadata"])
            metadata.update(
                frozen_evaluation_sha256=frozen.fingerprint, synthetic_data=True
            )
            provenance = dict(base.provenance)
            provenance["metadata"] = metadata
            settings = replace(
                base,
                run_id=f"{phase}-{int(cost)}bps",
                cost_bps_per_side=cost,
                provenance=provenance,
                experiment={
                    "phase": phase,
                    "procedure_frozen": True,
                    "universe_policy": spec.universe_policy,
                    "holdout": {
                        "start_session": str(spec.holdout_first_session),
                        "end_session": str(spec.holdout_last_session),
                        "policy": "Synthetic holdout for implementation testing",
                    },
                },
            )
            bundle_path = tmp_path / settings.run_id
            write_selection_bundle(schedule, source, bundle_path, settings=settings)
            validate_frozen_bundle(frozen.directory, bundle_path)
            validate_selection_bundle(bundle_path)
            result = run_cpp(
                bundle_path,
                executable=evaluation_engine,
                output=tmp_path / f"cpp-{settings.run_id}",
            )
            validate_selection_replay(schedule, result)
            assert len(result.equity) == 3
        if phase == "final_holdout":
            assert schedule.signals[0].selection.selected_assets == ("A", "B")
            assert schedule.signals[1].selection.selected_assets == ("B", "C")
    assert load_frozen_evaluation(frozen.directory).fingerprint == frozen.fingerprint
    with pytest.raises(FileExistsError):
        claim_holdout(frozen.directory)
