"""Matched dynamic-universe strategies must all pass research/native checks."""

import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest

from examples.prepare_experiment_demo import prepare_demo
from portfolio_lab import experiment
from portfolio_lab.cli import main
from tests.integration.test_cpp_replay import assert_parity
from tests.integration.test_cpp_replay import engine as native_engine
from tests.integration.test_experiment import refreeze, request_copy, save
from tests.reference_replay import replay_bundle

STRATEGIES = ("subset", "equal_weight", "full_min_variance")


@pytest.fixture(scope="session")
def engine(tmp_path_factory):
    return native_engine.__wrapped__(tmp_path_factory)


@pytest.fixture
def demo(tmp_path, engine):
    config = prepare_demo(
        tmp_path / "inputs", executable=engine, matched_baselines=True
    )
    return config, engine, tmp_path / "results"


def rehash(output: Path) -> None:
    """Exercise semantic verification even after a caller rewrites outer hashes."""
    path = output / "status.json"
    status = json.loads(path.read_bytes())
    status["sha256"] = {}
    for file in sorted(output.rglob("*")):
        if file.is_file() and file != path:
            status["sha256"][file.relative_to(output).as_posix()] = hashlib.sha256(
                file.read_bytes()
            ).hexdigest()
    save(path, status)


def test_cli_runs_complete_matched_strategies_and_costs_with_independent_parity(
    demo, capsys
):
    config, engine, output = demo
    assert (
        main(
            [
                "experiment",
                "--config",
                str(config),
                "--engine",
                str(engine),
                "--output",
                str(output),
            ]
        )
        == 0
    )
    assert "Verified experiment: 6 runs" in capsys.readouterr().out
    loaded = experiment.load_experiment_result(output)
    summary = loaded.summary
    assert summary["schema_version"] == 2
    assert summary["comparison_strategies"] == list(STRATEGIES)
    assert summary["signal_count"] == 2
    assert summary["evaluation_sessions"] == 6
    assert [
        (row["strategy"], row["cost_bps_per_side"]) for row in summary["metrics"]
    ] == [(strategy, cost) for strategy in STRATEGIES for cost in (0.0, 10.0)]
    decisions = {}
    for strategy in STRATEGIES:
        for cost_index in range(2):
            folder = output / f"{strategy}-cost-{cost_index:03d}"
            native = experiment.load_cpp_result(folder / "replay")
            assert_parity(native, replay_bundle(folder / "bundle"))
            audit = json.loads((folder / "bundle/selection-audit.json").read_bytes())
            current = []
            for signal in audit["signals"]:
                decision = signal["selection"]
                current.append(decision)
                if strategy == "subset":
                    assert len(decision["selected_assets"]) == 2
                else:
                    assert decision["selected_assets"] == decision["eligible_assets"]
                    assert len(decision["selected_assets"]) == 3
                if strategy == "equal_weight":
                    assert decision["statistics"] is None
                    assert decision["optimization"] is None
                    weights = dict(
                        zip(
                            decision["weights"]["assets"],
                            decision["weights"]["values"],
                            strict=True,
                        )
                    )
                    for asset in decision["eligible_assets"]:
                        assert weights[asset] == 1 / 3
                if strategy == "full_min_variance":
                    assert (
                        len(decision["statistics"]["ledoit_wolf_covariance"]["assets"])
                        == 3
                    )
            if cost_index == 0:
                decisions[strategy] = current
            else:
                assert decisions[strategy] == current
    for index in range(2):
        reference = decisions["subset"][index]
        for strategy in STRATEGIES[1:]:
            decision = decisions[strategy][index]
            for field in (
                "decision_session",
                "training_start_session",
                "training_end_session",
                "eligible_assets",
            ):
                assert decision[field] == reference[field]
    assert not (config.parent / "frozen/holdout-claim").exists()


def test_last_strategy_cost_failure_cannot_publish_partial_comparison(
    demo, monkeypatch
):
    config, engine, output = demo
    original = experiment.run_cpp
    calls = []

    def native(*args, **kwargs):
        calls.append(kwargs["output"])
        if len(calls) == 6:
            raise ValueError("last baseline cost failed")
        return original(*args, **kwargs)

    monkeypatch.setattr(experiment, "run_cpp", native)
    with pytest.raises(ValueError, match="last baseline cost failed"):
        experiment.run_experiment(config, executable=engine, output=output)
    status = json.loads((output / "status.json").read_bytes())
    assert status["expected_runs"] == 6
    assert status["processed_runs"] == 5
    assert status["success"] is False
    assert not (output / "summary.json").exists()


def test_baseline_only_held_exit_blocks_entire_comparison(demo):
    config, engine, output = demo
    frozen = experiment.load_frozen_evaluation(config.parent / "frozen")
    request = experiment._config(config.read_bytes(), config.parent)
    panel = experiment._returns(
        (config.parent / "returns.csv").read_bytes(),
        request,
        frozen.specification.asset_ids,
    )
    ledger = experiment._ledger(
        (config.parent / "eligibility.json").read_bytes(), frozen
    )
    schedule = experiment._schedule(request, frozen, panel, ledger)
    first = schedule.signals[0].selection
    omitted = next(
        asset for asset in first.eligible_assets if asset not in first.selected_assets
    )
    path = config.parent / "eligibility.json"
    evidence = json.loads(path.read_bytes())
    evidence["events"].append(
        {
            "asset_id": omitted,
            "kind": "exit",
            "effective_session": "2024-01-29",
            "known_at_session": "2024-01-29",
            "value": True,
            "source_ref": "invented-baseline-only-exit",
        }
    )
    save(path, evidence)
    refreeze(config)
    with pytest.raises(ValueError, match="unsupported held exit"):
        experiment.run_experiment(config, executable=engine, output=output)
    status = json.loads((output / "status.json").read_bytes())
    assert status["processed_runs"] == 2
    assert status["stage"] == "equal_weight-cost-000:held_safety"
    assert not (output / "summary.json").exists()


def test_saved_baseline_cannot_be_replaced_by_another_declared_strategy(demo):
    config, engine, output = demo
    experiment.run_experiment(config, executable=engine, output=output)
    equal = output / "equal_weight-cost-000"
    full = output / "full_min_variance-cost-000"
    temporary = output / "swap"
    equal.rename(temporary)
    full.rename(equal)
    temporary.rename(full)
    rehash(output)
    with pytest.raises(ValueError, match="does not identify this selection schedule"):
        experiment.load_experiment_result(output)


def test_rehashed_strategy_labels_must_reproduce_from_the_frozen_matrix(demo):
    config, engine, output = demo
    experiment.run_experiment(config, executable=engine, output=output)
    path = output / "summary.json"
    summary = json.loads(path.read_bytes())
    summary["metrics"][2]["strategy"] = "subset"
    save(path, summary)
    rehash(output)
    with pytest.raises(ValueError, match="summary does not reproduce"):
        experiment.load_experiment_result(output)


def test_incomplete_matrix_cannot_be_accepted_by_rewriting_counts(demo):
    config, engine, output = demo
    experiment.run_experiment(config, executable=engine, output=output)
    path = output / "status.json"
    status = json.loads(path.read_bytes())
    status["processed_runs"] = status["expected_runs"] = 2
    save(path, status)
    with pytest.raises(ValueError, match="Incomplete frozen experiment matrix"):
        experiment.load_experiment_result(output)


def test_synthetic_final_matrix_uses_one_claim_for_all_strategies(demo, monkeypatch):
    config, engine, output = demo
    # Four invented securities; no real reserved observations are accessed.
    panel = pd.read_csv(config.parent / "returns.csv", index_col=0)
    panel.loc["2024-02-05"] = [0.02, -0.01, 0.03, 0.01]
    panel.loc["2024-02-06"] = [-0.01, 0.02, 0.0, -0.02]
    panel.to_csv(config.parent / "invented-final.csv", float_format="%.17g")
    request = request_copy(
        config,
        phase="final_holdout",
        returns_file="invented-final.csv",
        valuation_start_session="2024-02-02",
        first_evaluation_session="2024-02-05",
        last_evaluation_session="2024-02-06",
    )
    original = experiment.claim_holdout
    claims = []

    def claim(path):
        claims.append(path)
        return original(path)

    monkeypatch.setattr(experiment, "claim_holdout", claim)
    result = experiment.run_experiment(request, executable=engine, output=output)
    assert len(result.summary["metrics"]) == 6
    assert claims == [config.parent / "frozen"]
    assert experiment.load_experiment_result(output).summary == result.summary
    with pytest.raises(ValueError, match="File exists"):
        experiment.run_experiment(
            request, executable=engine, output=output.parent / "repeat"
        )
