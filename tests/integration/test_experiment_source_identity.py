"""Coherent bundle/native outputs must still use the frozen experiment panel."""

import json
from unittest.mock import Mock

import pandas as pd
import pytest

from examples.prepare_experiment_demo import prepare_demo
from portfolio_lab import experiment
from portfolio_lab.run_bundle import RunSettings
from tests.integration.test_cpp_replay import engine as native_engine
from tests.integration.test_experiment_matrix import rehash


@pytest.fixture(scope="session")
def engine(tmp_path_factory):
    return native_engine.__wrapped__(tmp_path_factory)


def test_coherent_saved_replay_cannot_change_post_signal_returns(tmp_path, engine):
    config_path = prepare_demo(tmp_path / "inputs", executable=engine)
    output = tmp_path / "results"
    experiment.run_experiment(config_path, executable=engine, output=output)
    config = experiment._config(config_path.read_bytes(), config_path.parent)
    frozen = experiment.load_frozen_evaluation(config.frozen_evaluation)
    root_input = (output / "input/returns.csv").read_bytes()
    panel = experiment._returns(root_input, config, frozen.specification.asset_ids)
    ledger = experiment._ledger(config.eligibility_file.read_bytes(), frozen)
    schedule = experiment._schedule(config, frozen, panel, ledger)
    assert panel.index[-1] > schedule.signals[-1].signal_session
    changed = panel.copy()
    changed.iloc[-1, 0] += 0.10

    # Move the original cell outside the immutable result inventory. Recreate
    # both source and native output with internally consistent altered returns.
    cell = output / "cost-000"
    original_cell = tmp_path / "original-cell"
    cell.rename(original_cell)
    cell.mkdir()
    manifest = json.loads((original_cell / "bundle/manifest.json").read_bytes())
    settings = RunSettings(
        run_id=manifest["run_id"],
        currency=manifest["currency"],
        initial_capital=manifest["initial_capital"],
        cost_bps_per_side=manifest["cost_bps_per_side"],
        provenance=manifest["provenance"],
        software=manifest["software"],
        experiment=manifest["experiment"],
    )
    experiment.write_selection_bundle(
        schedule, changed, cell / "bundle", settings=settings
    )
    # The alteration comes after every signal: all fitted choices and audit
    # bytes remain valid, even though the evaluated observations changed.
    assert (cell / "bundle/selection-audit.json").read_bytes() == (
        original_cell / "bundle/selection-audit.json"
    ).read_bytes()
    experiment.validate_selection_bundle(cell / "bundle")
    native = experiment.run_cpp(
        cell / "bundle", executable=engine, output=cell / "replay", timeout=60
    )
    experiment.validate_selection_replay(schedule, native)

    # Recompute honest metrics from the alternate native ledgers and refresh
    # all outer hashes. Only binding to the root input can reject this result.
    spec = frozen.specification
    groups = experiment._groups(config.issuer_groups_file.read_bytes(), spec.asset_ids)
    rows = []
    for strategy, cost, name in experiment._matrix(spec):
        replay = experiment.load_cpp_result(output / name / "replay")
        values = experiment.baseline_metrics(
            replay.equity,
            replay.holdings,
            initial_capital=spec.initial_capital,
            issuer_groups=groups,
        )
        rows.append(experiment._metric_row(spec, strategy, cost, name, values))
    summary = experiment._summary(config, frozen, rows, schedule, len(native.equity))
    (output / "summary.json").write_bytes(experiment._json(summary))
    pd.DataFrame(rows).to_csv(
        output / "comparison.csv", index=False, float_format="%.17g"
    )
    rehash(output)
    assert (output / "input/returns.csv").read_bytes() == root_input
    assert config.returns_file.read_bytes() == root_input
    with pytest.raises(ValueError, match="frozen experiment input"):
        experiment.load_experiment_result(output)


def test_altered_bundle_panel_is_rejected_before_native_run(
    tmp_path, engine, monkeypatch
):
    config = prepare_demo(tmp_path / "inputs", executable=engine)
    output = tmp_path / "results"
    original_writer = experiment.write_selection_bundle

    def changed_writer(schedule, panel, directory, *, settings):
        changed = panel.copy()
        changed.iloc[-1, 0] += 0.10
        return original_writer(schedule, changed, directory, settings=settings)

    monkeypatch.setattr(experiment, "write_selection_bundle", changed_writer)
    native = Mock(
        side_effect=AssertionError("Changed observations must not be replayed")
    )
    monkeypatch.setattr(experiment, "run_cpp", native)
    with pytest.raises(ValueError, match="frozen experiment input"):
        experiment.run_experiment(config, executable=engine, output=output)
    native.assert_not_called()
    status = json.loads((output / "status.json").read_bytes())
    assert status["success"] is False
    assert status["processed_runs"] == 0
    assert not (output / "summary.json").exists()
