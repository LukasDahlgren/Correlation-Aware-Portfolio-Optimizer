"""Frozen lifecycle experiments, whole matrices and retained-source verification."""

import hashlib
import json
import shutil
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from examples.prepare_lifecycle_experiment_demo import prepare_demo
from portfolio_lab import experiment, lifecycle_experiment
from portfolio_lab.research.evaluation import freeze_evaluation, load_frozen_evaluation
from portfolio_lab.run_bundle import RunSettings
from tests.integration.test_cpp_replay import engine as native_engine
from tests.integration.test_lifecycle_replay import assert_parity
from tests.lifecycle_reference import replay_lifecycle_bundle


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    return native_engine.__wrapped__(tmp_path_factory)


@pytest.fixture(scope="module")
def completed(tmp_path_factory, engine):
    root = tmp_path_factory.mktemp("lifecycle-experiment")
    config = prepare_demo(root / "inputs", executable=engine)
    output = root / "results"
    result = experiment.run_experiment(config, executable=engine, output=output)
    return config, engine, output, result


@pytest.fixture
def demo(tmp_path, engine):
    config = prepare_demo(tmp_path / "inputs", executable=engine)
    return config, engine, tmp_path / "results"


def save(path: Path, record: dict) -> None:
    path.write_text(
        json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n"
    )


def request(config: Path, **changes) -> Path:
    record = json.loads(config.read_bytes())
    record.update(changes)
    output = config.parent / "request.json"
    save(output, record)
    return output


def refreeze(config: Path, *, specification=None) -> None:
    record = json.loads(config.read_bytes())
    frozen = load_frozen_evaluation(config.parent / record["frozen_evaluation"])
    record["frozen_evaluation"] = "redeclared"
    save(config, record)
    freeze_evaluation(
        config.parent / "redeclared",
        specification=specification or frozen.specification,
        artifacts={
            label: Path(item["source_path"]) for label, item in frozen.artifacts.items()
        },
    )


def rehash(output: Path) -> None:
    path = output / "status.json"
    record = json.loads(path.read_bytes())
    record["sha256"] = {}
    for file in output.rglob("*"):
        if file.is_file() and file != path:
            record["sha256"][file.relative_to(output).as_posix()] = hashlib.sha256(
                file.read_bytes()
            ).hexdigest()
    save(path, record)


def test_public_api_revalidates_all_lifecycle_strategies_and_complete_ledgers(
    completed,
):
    config, _, output, result = completed
    loaded = experiment.load_experiment_result(output)
    assert loaded.summary == result.summary
    assert loaded.summary["schema_version"] == 3
    assert loaded.summary["accounting_contract"] == "lifecycle_v2"
    assert loaded.summary["history_policy"] == "ordinary_252_session_close_v1"
    assert loaded.summary["comparison_strategies"] == [
        "subset",
        "equal_weight",
        "full_min_variance",
    ]
    assert len(loaded.summary["metrics"]) == 6
    for row in loaded.summary["metrics"]:
        source = output / row["run"] / "bundle"
        native = lifecycle_experiment.load_lifecycle_result(
            output / row["run"] / "replay"
        )
        assert_parity(native, replay_lifecycle_bundle(source))
        audit = json.loads((source / "selection-audit.json").read_bytes())
        first = audit["signals"][0]
        last = audit["signals"][-1]
        assert first["selection"]["eligible_assets"] == ["OLD", "CORE_A", "CORE_B"]
        assert last["selection"]["eligible_assets"] == ["CORE_A", "CORE_B", "IPO"]
        known_first = {item["asset_id"]: item for item in first["history_audits"]}
        known_last = {item["asset_id"]: item for item in last["history_audits"]}
        assert "NEW" not in known_first
        assert known_first["IPO"]["training_observations"] == 248
        assert known_last["IPO"]["training_observations"] == 252
        assert known_last["NEW"]["eligible"] is False
        assert len(native.settlements) == 1
        assert native.settlements.asset_id.tolist() == ["OLD"]
        if row["strategy"] == "equal_weight":
            assert native.settlements.entering_exposure.iloc[0] > 0
            assert native.settlements.cash_proceeds.iloc[0] > 0
    assert not (config.parent / "frozen/holdout-claim").exists()


def test_old_freeze_cannot_authorize_lifecycle_before_history_loading(
    demo, monkeypatch
):
    config, engine, output = demo
    frozen = load_frozen_evaluation(config.parent / "frozen")
    old = replace(
        frozen.specification,
        accounting_contract="complete_panel_v1",
        history_policy="complete_panel_252_v1",
    )
    refreeze(config, specification=old)
    parser = Mock(side_effect=AssertionError("History must not be loaded"))
    monkeypatch.setattr(lifecycle_experiment, "_history", parser)
    with pytest.raises(ValueError, match="explicit frozen accounting/history"):
        experiment.run_experiment(config, executable=engine, output=output)
    parser.assert_not_called()
    assert not output.exists()


def test_schema_one_request_cannot_silently_change_accounting_contract(demo):
    config, engine, output = demo
    record = json.loads(config.read_bytes())
    record["schema_version"] = 1
    record["returns_file"] = record.pop("lifecycle_file")
    path = config.parent / "old-request.json"
    save(path, record)
    with pytest.raises(ValueError, match="request schema 2"):
        experiment.run_experiment(path, executable=engine, output=output)
    assert not output.exists()


def test_development_overlap_fails_before_requested_lifecycle_file_is_read(
    demo, monkeypatch
):
    config, engine, output = demo
    path = request(config, last_evaluation_session="2024-02-06")
    source = (config.parent / "lifecycle-history.json").resolve()
    original = lifecycle_experiment._read

    def read(candidate):
        if candidate.resolve() == source:
            raise AssertionError("Forbidden observations opened")
        return original(candidate)

    monkeypatch.setattr(lifecycle_experiment, "_read", read)
    with pytest.raises(ValueError, match="development boundary"):
        experiment.run_experiment(path, executable=engine, output=output)
    assert not output.exists()


def test_development_history_drift_is_rejected(demo):
    config, engine, output = demo
    path = config.parent / "lifecycle-history.json"
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="changed after freeze"):
        experiment.run_experiment(config, executable=engine, output=output)


def test_source_audit_validation_is_required_before_any_native_run(demo, monkeypatch):
    config, engine, output = demo
    audit = Mock(side_effect=ValueError("required lifecycle audit rejected"))
    native = Mock(side_effect=AssertionError("Native run must not start"))
    monkeypatch.setattr(
        lifecycle_experiment, "validate_lifecycle_selection_bundle", audit
    )
    monkeypatch.setattr(lifecycle_experiment, "run_lifecycle_cpp", native)
    with pytest.raises(ValueError, match="required lifecycle audit rejected"):
        experiment.run_experiment(config, executable=engine, output=output)
    native.assert_not_called()
    assert not (output / "summary.json").exists()


def test_last_lifecycle_cost_failure_cannot_publish_partial_results(demo, monkeypatch):
    config, engine, output = demo
    original = lifecycle_experiment.run_lifecycle_cpp
    calls = []

    def native(*args, **kwargs):
        calls.append(kwargs["output"])
        if len(calls) == 6:
            raise ValueError("last lifecycle cost failed")
        return original(*args, **kwargs)

    monkeypatch.setattr(lifecycle_experiment, "run_lifecycle_cpp", native)
    with pytest.raises(ValueError, match="last lifecycle cost failed"):
        experiment.run_experiment(config, executable=engine, output=output)
    status = json.loads((output / "status.json").read_bytes())
    assert status["success"] is False
    assert status["processed_runs"] == 5
    assert status["expected_runs"] == 6
    assert not (output / "summary.json").exists()


def test_saved_lifecycle_strategy_cannot_be_swapped(completed, tmp_path):
    _, _, original, _ = completed
    output = tmp_path / "results"
    shutil.copytree(original, output)
    equal = output / "equal_weight-cost-000"
    full = output / "full_min_variance-cost-000"
    temporary = output / "swap"
    equal.rename(temporary)
    full.rename(equal)
    temporary.rename(full)
    rehash(output)
    with pytest.raises(ValueError, match="does not identify this research schedule"):
        experiment.load_experiment_result(output)


def test_rehashed_lifecycle_summary_still_requires_metric_reproduction(
    completed, tmp_path
):
    _, _, original, _ = completed
    output = tmp_path / "results"
    shutil.copytree(original, output)
    path = output / "summary.json"
    summary = json.loads(path.read_bytes())
    summary["metrics"][0]["max_drawdown"] = 0.99
    save(path, summary)
    rehash(output)
    with pytest.raises(ValueError, match="summary does not reproduce"):
        experiment.load_experiment_result(output)


def test_rebuilt_native_cell_cannot_change_post_signal_history(completed, tmp_path):
    config_path, engine, original, _ = completed
    output = tmp_path / "results"
    shutil.copytree(original, output)
    config = lifecycle_experiment._config(config_path.read_bytes(), config_path.parent)
    frozen = load_frozen_evaluation(config.frozen_evaluation)
    record = json.loads((output / "input/lifecycle-history.json").read_bytes())
    record["observations"][-1]["values"][1]["total_return"] += 0.10
    changed = lifecycle_experiment._history(experiment._json(record), config, frozen)
    ledger = experiment._ledger(
        (output / "input/eligibility.json").read_bytes(), frozen
    )
    schedules = lifecycle_experiment._schedules(config, frozen, changed, ledger)
    cell = output / "subset-cost-000"
    cell.rename(tmp_path / "original-cell")
    cell.mkdir()
    research = json.loads(
        (tmp_path / "original-cell/bundle/research.json").read_bytes()
    )
    settings = RunSettings(
        **{name: research[name] for name in RunSettings.__dataclass_fields__}
    )
    lifecycle_experiment.write_lifecycle_selection_bundle(
        schedules["subset"], changed, cell / "bundle", settings=settings
    )
    assert (cell / "bundle/selection-audit.json").read_bytes() == (
        tmp_path / "original-cell/bundle/selection-audit.json"
    ).read_bytes()
    lifecycle_experiment.validate_frozen_lifecycle_bundle(
        frozen.directory, cell / "bundle"
    )
    lifecycle_experiment.run_lifecycle_cpp(
        cell / "bundle", executable=engine, output=cell / "replay"
    )
    rehash(output)
    with pytest.raises(
        ValueError, match="history differs from frozen experiment input"
    ):
        experiment.load_experiment_result(output)


def test_whole_synthetic_lifecycle_holdout_claim_precedes_history_and_cannot_repeat(
    demo, monkeypatch
):
    config, engine, output = demo
    history = json.loads((config.parent / "lifecycle-history.json").read_bytes())
    for session in ("2024-02-05", "2024-02-06"):
        history["sessions"].append(session)
        cells = []
        for asset in history["assets"]:
            cells.append(
                {
                    "state": "settled" if asset == "OLD" else "active",
                    "total_return": None if asset == "OLD" else 0.001,
                    "settlement_factor": None,
                    "source_ref": "invented-final-close",
                }
            )
        history["observations"].append({"session": session, "values": cells})
    save(config.parent / "invented-final.json", history)
    path = request(
        config,
        phase="final_holdout",
        lifecycle_file="invented-final.json",
        valuation_start_session="2024-02-02",
        first_evaluation_session="2024-02-05",
        last_evaluation_session="2024-02-06",
    )
    original = lifecycle_experiment._history
    claims = []
    claim = lifecycle_experiment.claim_holdout

    def claim_once(directory):
        claims.append(directory)
        return claim(directory)

    def parse(*args):
        assert (config.parent / "frozen/holdout-claim/claim.json").is_file()
        return original(*args)

    monkeypatch.setattr(lifecycle_experiment, "claim_holdout", claim_once)
    monkeypatch.setattr(lifecycle_experiment, "_history", parse)
    result = experiment.run_experiment(path, executable=engine, output=output)
    assert len(result.summary["metrics"]) == 6
    assert claims == [config.parent / "frozen"]
    assert experiment.load_experiment_result(output).summary == result.summary
    with pytest.raises(ValueError, match="File exists"):
        experiment.run_experiment(
            path, executable=engine, output=output.parent / "repeat"
        )


def test_partial_final_lifecycle_period_does_not_consume_claim(demo):
    config, engine, output = demo
    path = request(
        config,
        phase="final_holdout",
        valuation_start_session="2024-02-01",
        first_evaluation_session="2024-02-02",
        last_evaluation_session="2024-02-05",
    )
    with pytest.raises(ValueError, match="entire frozen holdout"):
        experiment.run_experiment(path, executable=engine, output=output)
    assert not (config.parent / "frozen/holdout-claim").exists()


def test_bankruptcy_metrics_keep_total_loss_in_the_complete_matrix(demo):
    config, engine, output = demo
    path = config.parent / "lifecycle-history.json"
    history = json.loads(path.read_bytes())
    history["sessions"] = history["sessions"][:-3]
    history["observations"] = history["observations"][:-3]
    for row in history["observations"]:
        for index, asset in enumerate(history["assets"]):
            cell = row["values"][index]
            if asset in ("OLD", "CORE_A", "CORE_B"):
                cell["total_return"] = 0.01 if row["session"] < "2024-01-29" else None
                if row["session"] >= "2024-01-29":
                    cell["state"] = "settled"
                    cell["settlement_factor"] = (
                        0.0 if row["session"] == "2024-01-29" else None
                    )
            # Avoid zero-variance fits without changing relative asset paths.
            if cell["total_return"] == 0.01:
                cell["total_return"] = 0.01 if int(row["session"][-2:]) % 2 else -0.01
    save(path, history)
    eligibility_path = config.parent / "eligibility.json"
    evidence = json.loads(eligibility_path.read_bytes())
    evidence["events"] = [
        item
        for item in evidence["events"]
        if not (
            item["asset_id"] == "CORE_A"
            and item["kind"] == "tradable"
            and item["effective_session"] >= "2024-01-30"
        )
    ]
    for asset in ("CORE_A", "CORE_B"):
        evidence["events"].append(
            {
                "asset_id": asset,
                "kind": "exit",
                "effective_session": "2024-01-29",
                "known_at_session": "2024-01-29",
                "value": True,
                "source_ref": "invented-total-loss",
            }
        )
    save(eligibility_path, evidence)
    record = json.loads(config.read_bytes())
    record["last_evaluation_session"] = "2024-01-30"
    save(config, record)
    refreeze(config)
    result = experiment.run_experiment(config, executable=engine, output=output)
    for row in result.summary["metrics"]:
        assert row["net_growth"] == -1
        assert row["max_drawdown"] == -1
        assert row["annualized_growth"] == -1
        assert row["mean_hhi"] > 0
    assert experiment.load_experiment_result(output).summary == result.summary


def test_saved_lifecycle_cell_requires_complete_root_input_provenance(
    completed, tmp_path
):
    _, _, original, _ = completed
    output = tmp_path / "results"
    shutil.copytree(original, output)
    path = output / "subset-cost-000/bundle/research.json"
    research = json.loads(path.read_bytes())
    sources = research["provenance"]["source_sha256"]
    removed = False
    for name in sorted(sources):
        if Path(name).is_absolute():
            del sources[name]
            removed = True
            break
    assert removed, "The experiment must declare its root input sources"
    save(path, research)
    rehash(output)
    with pytest.raises(ValueError, match="root input provenance"):
        experiment.load_experiment_result(output)
