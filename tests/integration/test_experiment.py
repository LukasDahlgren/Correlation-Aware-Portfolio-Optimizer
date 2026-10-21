"""One-command synthetic experiments and mandatory failure boundaries."""

import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest

from examples.prepare_experiment_demo import prepare_demo
from portfolio_lab import experiment
from portfolio_lab.cli import main
from portfolio_lab.research.evaluation import freeze_evaluation, load_frozen_evaluation
from tests.integration.test_cpp_replay import assert_parity
from tests.integration.test_cpp_replay import engine as native_engine
from tests.reference_replay import replay_bundle


@pytest.fixture(scope="session")
def engine(tmp_path_factory):
    return native_engine.__wrapped__(tmp_path_factory)


@pytest.fixture
def demo(tmp_path, engine):
    config = prepare_demo(tmp_path / "inputs", executable=engine)
    return config, engine, tmp_path / "results"


def save(path, record):
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")


def request_copy(config, **changes):
    record = json.loads(config.read_bytes())
    record.update(changes)
    destination = config.parent / "request.json"
    save(destination, record)
    return destination


def refreeze(config, *, omit=None):
    """Declare deliberately changed synthetic inputs before running their tests."""
    record = json.loads(config.read_bytes())
    frozen = load_frozen_evaluation(config.parent / record["frozen_evaluation"])
    artifacts = {}
    for label, artifact in frozen.artifacts.items():
        path = Path(artifact["source_path"])
        if path != omit:
            artifacts[label] = path
    record["frozen_evaluation"] = "redeclared"
    save(config, record)
    freeze_evaluation(
        config.parent / "redeclared",
        specification=frozen.specification,
        artifacts=artifacts,
    )


def test_command_runs_and_revalidates_complete_matrix_from_another_directory(
    demo, monkeypatch, tmp_path, capsys
):
    config, engine, output = demo
    monkeypatch.chdir(tmp_path)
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
    assert "Verified experiment: 2 runs" in capsys.readouterr().out
    loaded = experiment.load_experiment_result(output)
    assert loaded.summary["asset_count"] == 3
    assert loaded.summary["subset_size"] == 2
    assert loaded.summary["signal_count"] == 2
    assert loaded.summary["evaluation_sessions"] == 6
    assert [row["cost_bps_per_side"] for row in loaded.summary["metrics"]] == [
        0.0,
        10.0,
    ]
    assert loaded.summary["metrics"][0]["fees"] == 0
    assert loaded.summary["metrics"][1]["fees"] > 0
    assert not (config.parent / "frozen/holdout-claim").exists()
    for index in range(2):
        folder = output / f"cost-{index:03d}"
        native = experiment.load_cpp_result(folder / "replay")
        assert_parity(native, replay_bundle(folder / "bundle"))
        audit = json.loads((folder / "bundle/selection-audit.json").read_bytes())
        assert audit["signals"][0]["selection"]["selected_assets"] == ["A", "B"]
        assert audit["signals"][1]["selection"]["selected_assets"] == ["B", "C"]


def test_development_overlap_rejected_before_return_file_read(demo, monkeypatch):
    config, engine, output = demo
    request = request_copy(config, last_evaluation_session="2024-02-06")
    original_read = experiment._read
    returns_path = (config.parent / "returns.csv").resolve()
    observed = []

    def read(path):
        observed.append(path.resolve())
        if path.resolve() == returns_path:
            raise AssertionError("Forbidden return observations opened")
        return original_read(path)

    monkeypatch.setattr(experiment, "_read", read)
    with pytest.raises(ValueError, match="development boundary"):
        experiment.run_experiment(request, executable=engine, output=output)
    assert returns_path not in observed
    assert not output.exists()


def test_unknown_settings_cannot_override_the_frozen_procedure(demo):
    config, engine, output = demo
    request = request_copy(config, subset_size=1)
    with pytest.raises(ValueError, match="fields"):
        experiment.run_experiment(request, executable=engine, output=output)
    assert not output.exists()


def test_unfrozen_runtime_code_is_rejected_before_inputs(demo, monkeypatch):
    config, engine, output = demo
    refreeze(config, omit=Path(experiment.__file__).resolve())
    reader = Mock(side_effect=AssertionError("Input parser called"))
    monkeypatch.setattr(experiment, "_returns", reader)
    with pytest.raises(ValueError, match="absent from the freeze"):
        experiment.run_experiment(config, executable=engine, output=output)
    reader.assert_not_called()


def test_unfrozen_engine_is_rejected(demo):
    config, engine, output = demo
    with pytest.raises(ValueError, match="absent from the freeze"):
        experiment.run_experiment(config, executable=Path(__file__), output=output)


def test_development_data_drift_is_rejected(demo):
    config, engine, output = demo
    path = config.parent / "returns.csv"
    path.write_bytes(path.read_bytes() + b"tampered")
    with pytest.raises(ValueError, match="changed after freeze"):
        experiment.run_experiment(config, executable=engine, output=output)


def test_incomplete_history_has_failed_status_and_no_summary(demo):
    config, engine, output = demo
    path = config.parent / "returns.csv"
    panel = pd.read_csv(path, index_col=0)
    panel.drop(index="2024-01-29").to_csv(path, float_format="%.17g")
    refreeze(config)
    with pytest.raises(ValueError, match="every exchange session"):
        experiment.run_experiment(config, executable=engine, output=output)
    status = json.loads((output / "status.json").read_bytes())
    assert status["success"] is False
    assert status["processed_runs"] == 0
    assert not (output / "summary.json").exists()
    with pytest.raises(ValueError, match="failed, incomplete"):
        experiment.load_experiment_result(output)


def test_observations_after_requested_end_are_not_silently_sliced(demo):
    config, engine, output = demo
    path = config.parent / "returns.csv"
    with path.open("a") as stream:
        stream.write("2024-02-05,0.5,0.5,0.5\n")
    refreeze(config)
    with pytest.raises(ValueError, match="beyond the declared phase"):
        experiment.run_experiment(config, executable=engine, output=output)
    assert not (output / "summary.json").exists()


def test_selection_audit_validation_is_mandatory_before_native_replay(
    demo, monkeypatch
):
    config, engine, output = demo
    validate = Mock(side_effect=ValueError("selection audit rejected"))
    native = Mock(side_effect=AssertionError("Native run should not start"))
    monkeypatch.setattr(experiment, "validate_selection_bundle", validate)
    monkeypatch.setattr(experiment, "run_cpp", native)
    with pytest.raises(ValueError, match="selection audit rejected"):
        experiment.run_experiment(config, executable=engine, output=output)
    native.assert_not_called()
    assert json.loads((output / "status.json").read_bytes())["success"] is False


def test_held_exit_prevents_research_success_after_native_success(demo):
    config, engine, output = demo
    path = config.parent / "eligibility.json"
    evidence = json.loads(path.read_bytes())
    evidence["events"].append(
        {
            "asset_id": "A",
            "kind": "exit",
            "effective_session": "2024-01-29",
            "known_at_session": "2024-01-29",
            "value": True,
            "source_ref": "invented-unsafe-exit",
        }
    )
    save(path, evidence)
    refreeze(config)
    with pytest.raises(ValueError, match="unsupported held exit"):
        experiment.run_experiment(config, executable=engine, output=output)
    status = json.loads((output / "status.json").read_bytes())
    native = json.loads((output / "cost-000/replay/results/status.json").read_bytes())
    assert native["success"] is True
    assert status["success"] is False
    assert status["stage"] == "cost-000:held_safety"
    assert not (output / "summary.json").exists()


def test_later_cost_failure_cannot_publish_a_partial_matrix(demo, monkeypatch):
    config, engine, output = demo
    original = experiment.run_cpp
    calls = []

    def native(*args, **kwargs):
        calls.append(kwargs["output"])
        if len(calls) == 2:
            raise ValueError("second cost run failed")
        return original(*args, **kwargs)

    monkeypatch.setattr(experiment, "run_cpp", native)
    with pytest.raises(ValueError, match="second cost run failed"):
        experiment.run_experiment(config, executable=engine, output=output)
    status = json.loads((output / "status.json").read_bytes())
    assert status["success"] is False
    assert status["processed_runs"] == 1
    assert status["expected_runs"] == 2
    assert not (output / "summary.json").exists()


def test_existing_destination_is_never_overwritten(demo):
    config, engine, output = demo
    output.mkdir()
    (output / "sentinel").write_text("preserve")
    with pytest.raises(FileExistsError):
        experiment.run_experiment(config, executable=engine, output=output)
    assert (output / "sentinel").read_text() == "preserve"


def test_saved_result_tampering_is_rejected(demo):
    config, engine, output = demo
    experiment.run_experiment(config, executable=engine, output=output)
    path = output / "cost-000/replay/results/equity.csv"
    path.write_bytes(path.read_bytes() + b"bad")
    with pytest.raises(ValueError, match="checksum mismatch"):
        experiment.load_experiment_result(output)


def test_rehashed_summary_is_still_checked_against_native_ledgers(demo):
    config, engine, output = demo
    experiment.run_experiment(config, executable=engine, output=output)
    path = output / "summary.json"
    summary = json.loads(path.read_bytes())
    summary["metrics"][0]["net_growth"] = 999
    save(path, summary)
    status_path = output / "status.json"
    status = json.loads(status_path.read_bytes())
    status["sha256"]["summary.json"] = hashlib.sha256(path.read_bytes()).hexdigest()
    save(status_path, status)
    with pytest.raises(ValueError, match="summary does not reproduce"):
        experiment.load_experiment_result(output)


def test_rehashed_resolved_config_must_still_match_original_request(demo):
    config, engine, output = demo
    experiment.run_experiment(config, executable=engine, output=output)
    path = output / "input/resolved-config.json"
    record = json.loads(path.read_bytes())
    record["run_id"] = "changed-after-run"
    save(path, record)
    status_path = output / "status.json"
    status = json.loads(status_path.read_bytes())
    status["sha256"]["input/resolved-config.json"] = hashlib.sha256(
        path.read_bytes()
    ).hexdigest()
    save(status_path, status)
    with pytest.raises(ValueError, match="differs from its source"):
        experiment.load_experiment_result(output)


def test_rehashed_issuer_snapshot_cannot_change_frozen_group_policy(demo):
    config, engine, output = demo
    experiment.run_experiment(config, executable=engine, output=output)
    path = output / "input/issuer-groups.json"
    record = json.loads(path.read_bytes())
    record["groups"]["A"] = "another-issuer-label"
    save(path, record)
    status_path = output / "status.json"
    status = json.loads(status_path.read_bytes())
    status["sha256"]["input/issuer-groups.json"] = hashlib.sha256(
        path.read_bytes()
    ).hexdigest()
    save(status_path, status)
    with pytest.raises(ValueError, match="input snapshot differs from freeze"):
        experiment.load_experiment_result(output)


def test_explicit_issuer_groups_are_used_in_concentration(demo):
    config, engine, output = demo
    path = config.parent / "issuer-groups.json"
    save(
        path,
        {
            "schema_version": 1,
            "groups": {"A": "same-company", "B": "same-company", "C": "other"},
        },
    )
    refreeze(config)
    result = experiment.run_experiment(config, executable=engine, output=output)
    metric = result.summary["metrics"][0]
    assert metric["max_issuer_weight"] > metric["max_realized_weight"]


def final_request(config):
    """Write invented 2024 observations; these are not the real reserved dataset."""
    panel = pd.read_csv(config.parent / "returns.csv", index_col=0)
    panel.loc["2024-02-05"] = [0.02, -0.01, 0.03]
    panel.loc["2024-02-06"] = [-0.01, 0.02, 0.0]
    panel.to_csv(config.parent / "invented-final.csv", float_format="%.17g")
    return request_copy(
        config,
        phase="final_holdout",
        returns_file="invented-final.csv",
        valuation_start_session="2024-02-02",
        first_evaluation_session="2024-02-05",
        last_evaluation_session="2024-02-06",
    )


def test_whole_synthetic_holdout_claim_precedes_observation_parsing_and_cannot_repeat(
    demo, monkeypatch
):
    config, engine, output = demo
    request = final_request(config)
    original = experiment._returns
    claim = config.parent / "frozen/holdout-claim/claim.json"

    def parse(*args):
        assert claim.exists()
        return original(*args)

    monkeypatch.setattr(experiment, "_returns", parse)
    result = experiment.run_experiment(request, executable=engine, output=output)
    assert result.summary["phase"] == "final_holdout"
    assert result.summary["evaluation_sessions"] == 2
    assert experiment.load_experiment_result(output).summary == result.summary
    with pytest.raises(ValueError, match="File exists"):
        experiment.run_experiment(
            request, executable=engine, output=output.parent / "repeat"
        )
    assert (
        json.loads((output.parent / "repeat/status.json").read_bytes())["success"]
        is False
    )


def test_failed_synthetic_holdout_still_consumes_its_claim(demo, monkeypatch):
    config, engine, output = demo
    request = final_request(config)
    parser = Mock(side_effect=ValueError("invented data unavailable"))
    monkeypatch.setattr(experiment, "_returns", parser)
    with pytest.raises(ValueError, match="invented data unavailable"):
        experiment.run_experiment(request, executable=engine, output=output)
    assert (config.parent / "frozen/holdout-claim/claim.json").is_file()
    with pytest.raises(ValueError, match="File exists"):
        experiment.run_experiment(
            request, executable=engine, output=output.parent / "repeat"
        )


def test_partial_final_period_is_rejected_without_consuming_claim(demo):
    config, engine, output = demo
    request = request_copy(
        config,
        phase="final_holdout",
        valuation_start_session="2024-02-01",
        first_evaluation_session="2024-02-02",
        last_evaluation_session="2024-02-05",
    )
    with pytest.raises(ValueError, match="entire frozen holdout"):
        experiment.run_experiment(request, executable=engine, output=output)
    assert not (config.parent / "frozen/holdout-claim").exists()


def test_cli_failure_has_no_success_message(demo, capsys):
    config, engine, output = demo
    request = request_copy(config, last_evaluation_session="2024-02-06")
    with pytest.raises(SystemExit) as error:
        main(
            [
                "experiment",
                "--config",
                str(request),
                "--engine",
                str(engine),
                "--output",
                str(output),
            ]
        )
    assert error.value.code == 1
    captured = capsys.readouterr()
    assert "Experiment failed" in captured.err
    assert not captured.out
