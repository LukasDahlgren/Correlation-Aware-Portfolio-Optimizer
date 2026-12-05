"""Frozen lifecycle research -> audited native replay -> complete metric matrix."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

from portfolio_lab.experiment import (
    CONFIG_FIELDS,
    ExperimentResult,
    _bound_file,
    _check_range,
    _date,
    _digest,
    _groups,
    _json,
    _ledger,
    _matrix,
    _read,
    _runtime_inventory,
    _software,
)
from portfolio_lab.lifecycle import (
    BANKRUPTCY_POLICY,
    LifecycleResult,
    load_lifecycle_result,
    run_lifecycle_cpp,
)
from portfolio_lab.research.comparison import baseline_metrics
from portfolio_lab.research.eligibility import EligibilityLedger
from portfolio_lab.research.evaluation import (
    EvaluationSpec,
    FrozenEvaluation,
    _verify_claim,
    claim_holdout,
    load_frozen_evaluation,
    validate_frozen_lifecycle_bundle,
)
from portfolio_lab.research.lifecycle_schedule import (
    LifecycleHistory,
    LifecycleSelectionSchedule,
    generate_lifecycle_schedule,
    load_lifecycle_history,
    validate_lifecycle_selection_bundle,
    validate_lifecycle_selection_replay,
    write_lifecycle_selection_bundle,
)
from portfolio_lab.run_bundle import (
    RunSettings,
    _checksum,
    _fields,
    _number,
    _read_json,
    _text,
)

ACCOUNTING_CONTRACT = "lifecycle_v2"
HISTORY_POLICY = "ordinary_252_session_close_v1"
STATUS_FIELDS = {
    "schema_version",
    "kind",
    "success",
    "error",
    "stage",
    "processed_runs",
    "expected_runs",
    "config_sha256",
    "frozen_evaluation_sha256",
    "sha256",
    "accounting_contract",
    "history_policy",
}


@dataclass(frozen=True)
class LifecycleExperimentConfig:
    run_id: str
    phase: str
    frozen_evaluation: Path
    lifecycle_file: Path
    eligibility_file: Path
    issuer_groups_file: Path
    valuation_start_session: date
    first_evaluation_session: date
    last_evaluation_session: date
    data_description: str
    timeout_seconds: float


def _config(contents: bytes, base: Path) -> LifecycleExperimentConfig:
    record = _read_json(contents)
    expected = (CONFIG_FIELDS - {"returns_file"}) | {"lifecycle_file"}
    _fields(record, expected, "Lifecycle experiment configuration")
    if type(record["schema_version"]) is not int or record["schema_version"] != 2:
        raise ValueError("Lifecycle experiments require request schema 2")
    if record["phase"] not in ("development", "final_holdout"):
        raise ValueError("Experiment phase must be development or final_holdout")
    for field in ("run_id", "data_description"):
        _text(record[field], field)
    fields = dict(record)
    fields.pop("schema_version")
    for field in (
        "frozen_evaluation",
        "lifecycle_file",
        "eligibility_file",
        "issuer_groups_file",
    ):
        _text(record[field], field)
        fields[field] = (base / record[field]).resolve()
    for field in (
        "valuation_start_session",
        "first_evaluation_session",
        "last_evaluation_session",
    ):
        fields[field] = _date(record[field])
    timeout = _number(record["timeout_seconds"], "timeout_seconds")
    if timeout <= 0:
        raise ValueError("Experiment timeout must be positive")
    fields["timeout_seconds"] = timeout
    return LifecycleExperimentConfig(**fields)


def _config_record(config: LifecycleExperimentConfig) -> dict:
    record = {"schema_version": 2}
    for name, value in vars(config).items():
        record[name] = str(value) if isinstance(value, (Path, date)) else value
    return record


def _policy(config: LifecycleExperimentConfig, frozen: FrozenEvaluation) -> None:
    spec = frozen.specification
    if (
        spec.accounting_contract != ACCOUNTING_CONTRACT
        or spec.history_policy != HISTORY_POLICY
    ):
        raise ValueError(
            "Lifecycle request requires its explicit frozen accounting/history policy"
        )
    _check_range(config, frozen)


def _history(
    contents: bytes, config: LifecycleExperimentConfig, frozen: FrozenEvaluation
) -> LifecycleHistory:
    history = load_lifecycle_history(contents)
    if history.assets != frozen.specification.asset_ids:
        raise ValueError("Lifecycle history assets differ from frozen stable ID order")
    if history.sessions[-1].date() > config.last_evaluation_session:
        raise ValueError(
            "Lifecycle history contains observations beyond the declared phase"
        )
    return history


def _schedules(
    config: LifecycleExperimentConfig,
    frozen: FrozenEvaluation,
    history: LifecycleHistory,
    ledger: EligibilityLedger,
) -> dict[str, LifecycleSelectionSchedule]:
    schedules = {}
    spec = frozen.specification
    for strategy in spec.comparison_strategies:
        schedule = generate_lifecycle_schedule(
            history,
            ledger=ledger,
            calendar=spec.calendar,
            valuation_start_session=config.valuation_start_session,
            first_evaluation_session=config.first_evaluation_session,
            last_evaluation_session=config.last_evaluation_session,
            subset_size=spec.subset_size if strategy == "subset" else None,
            candidate_score_budget=spec.candidate_score_budget
            if strategy == "subset"
            else 0,
            max_weight=spec.max_weight,
            strategy=strategy,
        )
        if schedules:
            reference = next(iter(schedules.values()))
            if len(schedule.signals) != len(reference.signals):
                raise ValueError("Lifecycle comparison signal counts are not matched")
            for actual, expected in zip(
                schedule.signals, reference.signals, strict=True
            ):
                if (
                    actual.signal_session != expected.signal_session
                    or actual.execution_session != expected.execution_session
                    or actual.eligibility != expected.eligibility
                    or actual.history_audits != expected.history_audits
                    or actual.selection.eligible_assets
                    != expected.selection.eligible_assets
                    or actual.selection.training_start_session
                    != expected.selection.training_start_session
                    or actual.selection.training_end_session
                    != expected.selection.training_end_session
                ):
                    raise ValueError(
                        "Lifecycle comparison histories/eligibility are not matched"
                    )
        schedules[strategy] = schedule
    return schedules


def _history_identity(source: Path, history: LifecycleHistory) -> None:
    if _read(source / "lifecycle-history.json") != _json(history.record):
        raise ValueError("Lifecycle history differs from frozen experiment input")


def _root_sources(inputs: Path, phase: str) -> dict[str, str]:
    """Reconstruct input provenance while permitting a complete result to move.

    Recorded absolute source keys identify the original execution directory.
    Their hashes must still describe every current retained input byte.
    """
    names = {
        "config.json",
        "config-origin.json",
        "resolved-config.json",
        "execution-origin.json",
        "frozen-manifest.json",
        "lifecycle-history.json",
        "eligibility.json",
        "issuer-groups.json",
    }
    if phase == "final_holdout":
        names.add("holdout-claim.json")
    if {path.name for path in inputs.iterdir()} != names:
        raise ValueError("Incomplete lifecycle root input provenance inventory")
    origin = _read_json(_read(inputs / "execution-origin.json"))
    _fields(origin, {"input_directory"}, "Execution origin")
    _text(origin["input_directory"], "execution input directory")
    original = Path(origin["input_directory"])
    if not original.is_absolute() or original.name != "input":
        raise ValueError("Invalid lifecycle root input provenance origin")
    sources = {}
    for name in sorted(names):
        sources[str(original / name)] = _digest(_read(inputs / name))
    return sources


def _check_provenance(
    source: Path, research: dict, root_sources: dict[str, str]
) -> None:
    expected = dict(root_sources)
    for name in ("selection-audit.json", "lifecycle-history.json"):
        expected[name] = _digest(_read(source / name))
    if research["provenance"]["source_sha256"] != expected:
        raise ValueError(
            "Lifecycle research root input provenance differs from retained inputs"
        )


def _metric_row(
    strategy: str,
    cost: float,
    name: str,
    result: LifecycleResult,
    spec: EvaluationSpec,
    groups: dict[str, str],
) -> dict:
    metrics = baseline_metrics(
        result.equity,
        result.holdings,
        initial_capital=spec.initial_capital,
        issuer_groups=groups,
        bankruptcy_policy=BANKRUPTCY_POLICY,
    )
    return {
        "strategy": strategy,
        "run": name,
        "cost_bps_per_side": float(cost),
        **metrics,
    }


def _summary(
    config: LifecycleExperimentConfig,
    frozen: FrozenEvaluation,
    rows: list[dict],
    schedule: LifecycleSelectionSchedule,
    session_count: int,
) -> dict:
    spec = frozen.specification
    return {
        "schema_version": 3,
        "run_id": config.run_id,
        "phase": config.phase,
        "frozen_evaluation_sha256": frozen.fingerprint,
        "synthetic_data": spec.synthetic_data,
        "universe_policy": spec.universe_policy,
        "primary_metrics": list(spec.primary_metrics),
        "comparison_strategies": list(spec.comparison_strategies),
        "accounting_contract": ACCOUNTING_CONTRACT,
        "history_policy": HISTORY_POLICY,
        "metrics": rows,
        "asset_count": len(spec.asset_ids),
        "subset_size": spec.subset_size,
        "signal_count": len(schedule.signals),
        "evaluation_sessions": session_count,
    }


def run_lifecycle_experiment(
    config_path: Path, *, executable: Path, output: Path
) -> ExperimentResult:
    """Gate before source access; accept only a complete audited strategy matrix."""
    config_bytes = _read(config_path)
    config = _config(config_bytes, config_path.resolve().parent)
    frozen = load_frozen_evaluation(config.frozen_evaluation)
    _policy(config, frozen)
    executable = executable.resolve(strict=True)
    inventory = _runtime_inventory(executable, frozen)
    _bound_file(config.eligibility_file, frozen)
    _bound_file(config.issuer_groups_file, frozen)
    if config.phase == "development":
        _bound_file(config.lifecycle_file, frozen)
    output.mkdir(parents=True, exist_ok=False)
    spec = frozen.specification
    status = {
        "schema_version": 3,
        "kind": "portfolio-experiment-result",
        "success": False,
        "error": None,
        "stage": "gating",
        "processed_runs": 0,
        "expected_runs": len(_matrix(spec)),
        "config_sha256": _digest(config_bytes),
        "frozen_evaluation_sha256": frozen.fingerprint,
        "accounting_contract": ACCOUNTING_CONTRACT,
        "history_policy": HISTORY_POLICY,
        "sha256": {},
    }
    status_path = output / "status.json"
    status_path.write_bytes(_json(status))
    try:
        inputs = output / "input"
        inputs.mkdir()
        (inputs / "config.json").write_bytes(config_bytes)
        (inputs / "config-origin.json").write_bytes(
            _json({"base_directory": str(config_path.resolve().parent)})
        )
        (inputs / "resolved-config.json").write_bytes(_json(_config_record(config)))
        (inputs / "execution-origin.json").write_bytes(
            _json({"input_directory": str(inputs.resolve())})
        )
        (inputs / "frozen-manifest.json").write_bytes(
            _read(frozen.directory / "manifest.json")
        )
        if config.phase == "final_holdout":
            claim = claim_holdout(frozen.directory)
            (inputs / "holdout-claim.json").write_bytes(_read(claim / "claim.json"))
        else:
            load_frozen_evaluation(frozen.directory, verify_current_artifacts=True)
        status["stage"] = "input_validation"
        snapshots = {
            "lifecycle-history.json": _read(config.lifecycle_file),
            "eligibility.json": _read(config.eligibility_file),
            "issuer-groups.json": _read(config.issuer_groups_file),
        }
        for name, contents in snapshots.items():
            (inputs / name).write_bytes(contents)
        history = _history(snapshots["lifecycle-history.json"], config, frozen)
        ledger = _ledger(snapshots["eligibility.json"], frozen)
        groups = _groups(snapshots["issuer-groups.json"], spec.asset_ids)
        status["stage"] = "selection"
        schedules = _schedules(config, frozen, history, ledger)
        software = _software(frozen, inventory)
        sources = _root_sources(inputs, config.phase)
        rows = []
        for strategy, cost, name in _matrix(spec):
            schedule = schedules[strategy]
            directory = output / name
            directory.mkdir()
            status["stage"] = f"{name}:bundle"
            settings = RunSettings(
                run_id=f"{config.run_id}-{name}",
                currency="USD",
                initial_capital=spec.initial_capital,
                cost_bps_per_side=cost,
                provenance={
                    "description": config.data_description,
                    "source_sha256": sources,
                    "metadata": {
                        "frozen_evaluation_sha256": frozen.fingerprint,
                        "synthetic_data": spec.synthetic_data,
                        "accounting_contract": ACCOUNTING_CONTRACT,
                        "history_policy": HISTORY_POLICY,
                    },
                },
                software=software,
                experiment={
                    "phase": config.phase,
                    "procedure_frozen": True,
                    "universe_policy": spec.universe_policy,
                    "holdout": {
                        "start_session": str(spec.holdout_first_session),
                        "end_session": str(spec.holdout_last_session),
                        "policy": "Whole frozen period; no tuning or partial peeks",
                    },
                },
            )
            source = directory / "bundle"
            write_lifecycle_selection_bundle(
                schedule, history, source, settings=settings
            )
            validate_frozen_lifecycle_bundle(frozen.directory, source)
            validate_lifecycle_selection_bundle(source)
            _history_identity(source, history)
            _check_provenance(
                source, _read_json(_read(source / "research.json")), sources
            )
            status["stage"] = f"{name}:native_replay"
            result = run_lifecycle_cpp(
                source,
                executable=executable,
                output=directory / "replay",
                timeout=config.timeout_seconds,
            )
            status["stage"] = f"{name}:held_safety"
            validate_lifecycle_selection_replay(schedule, result, source)
            rows.append(_metric_row(strategy, cost, name, result, spec, groups))
            status["processed_runs"] += 1
        summary = _summary(
            config, frozen, rows, schedules["subset"], len(result.equity)
        )
        (output / "summary.json").write_bytes(_json(summary))
        pd.DataFrame(rows).to_csv(
            output / "comparison.csv", index=False, float_format="%.17g"
        )
        for path in sorted(output.rglob("*")):
            if path.is_file() and path != status_path:
                status["sha256"][path.relative_to(output).as_posix()] = _digest(
                    _read(path)
                )
        status.update(success=True, stage="complete")
        status_path.write_bytes(_json(status))
        return ExperimentResult(output, summary)
    except Exception as error:
        status.update(
            success=False, error=f"{type(error).__name__}: {error}", sha256={}
        )
        status_path.write_bytes(_json(status))
        raise ValueError(
            f"Experiment failed at {status['stage']}; retained {output}: {error}"
        ) from error


def load_lifecycle_experiment_result(directory: Path) -> ExperimentResult:
    """Reproduce saved policy/source/audit/accounting/metrics without another claim."""
    status_path = directory / "status.json"
    status = _read_json(_read(status_path))
    _fields(status, STATUS_FIELDS, "Lifecycle experiment result")
    if (
        type(status["schema_version"]) is not int
        or status["schema_version"] != 3
        or status["kind"] != "portfolio-experiment-result"
        or status["success"] is not True
        or status["error"] is not None
        or status["stage"] != "complete"
        or status["accounting_contract"] != ACCOUNTING_CONTRACT
        or status["history_policy"] != HISTORY_POLICY
    ):
        raise ValueError("Lifecycle experiment is failed, incomplete or unsupported")
    actual_files = set()
    for path in directory.rglob("*"):
        if path.is_file() and path != status_path:
            actual_files.add(path.relative_to(directory).as_posix())
    if not isinstance(status["sha256"], dict) or set(status["sha256"]) != actual_files:
        raise ValueError("Incomplete lifecycle experiment checksum inventory")
    for name, expected in status["sha256"].items():
        path = directory / name
        if not path.resolve().is_relative_to(directory.resolve()):
            raise ValueError("Lifecycle result path escapes directory")
        _checksum(expected, "experiment file checksum")
        if _digest(_read(path)) != expected:
            raise ValueError(f"Experiment checksum mismatch: {name}")
    inputs = directory / "input"
    if _digest(_read(inputs / "config.json")) != status["config_sha256"]:
        raise ValueError("Experiment configuration checksum mismatch")
    origin = _read_json(_read(inputs / "config-origin.json"))
    _fields(origin, {"base_directory"}, "Configuration origin")
    _text(origin["base_directory"], "configuration base directory")
    base = Path(origin["base_directory"])
    if not base.is_absolute():
        raise ValueError("Saved configuration base must be absolute")
    original = _config(_read(inputs / "config.json"), base)
    config = _config(_read(inputs / "resolved-config.json"), inputs)
    if _config_record(config) != _config_record(original):
        raise ValueError("Resolved experiment configuration differs from its source")
    frozen = load_frozen_evaluation(
        config.frozen_evaluation, verify_current_artifacts=True
    )
    _policy(config, frozen)
    if frozen.fingerprint != status["frozen_evaluation_sha256"] or _read(
        inputs / "frozen-manifest.json"
    ) != _read(frozen.directory / "manifest.json"):
        raise ValueError("Experiment frozen procedure identity mismatch")
    spec = frozen.specification
    for name, path in (
        ("eligibility.json", config.eligibility_file),
        ("issuer-groups.json", config.issuer_groups_file),
    ):
        if _digest(_read(inputs / name)) != _bound_file(path, frozen):
            raise ValueError(f"Experiment input snapshot differs from freeze: {name}")
    if config.phase == "development":
        if _digest(_read(inputs / "lifecycle-history.json")) != _bound_file(
            config.lifecycle_file, frozen
        ):
            raise ValueError(
                "Development lifecycle snapshot differs from frozen source"
            )
    else:
        _verify_claim(frozen)
        if _read(inputs / "holdout-claim.json") != _read(
            frozen.directory / "holdout-claim/claim.json"
        ):
            raise ValueError("Experiment holdout claim identity mismatch")
    if (
        type(status["expected_runs"]) is not int
        or type(status["processed_runs"]) is not int
        or status["expected_runs"] != len(_matrix(spec))
        or status["processed_runs"] != status["expected_runs"]
    ):
        raise ValueError("Incomplete frozen lifecycle experiment matrix")
    history = _history(_read(inputs / "lifecycle-history.json"), config, frozen)
    ledger = _ledger(_read(inputs / "eligibility.json"), frozen)
    groups = _groups(_read(inputs / "issuer-groups.json"), spec.asset_ids)
    schedules = _schedules(config, frozen, history, ledger)
    root_sources = _root_sources(inputs, config.phase)
    rows = []
    for strategy, cost, name in _matrix(spec):
        source = directory / name / "bundle"
        bundle = validate_frozen_lifecycle_bundle(frozen.directory, source)
        validate_lifecycle_selection_bundle(source)
        _history_identity(source, history)
        research = _read_json(_read(source / "research.json"))
        _check_provenance(source, research, root_sources)
        if bundle.manifest["cost_bps_per_side"] != cost:
            raise ValueError("Lifecycle experiment matrix cost/order mismatch")
        result = load_lifecycle_result(directory / name / "replay")
        invocation = _read_json(_read(directory / name / "replay/invocation.json"))
        executable = Path(invocation["executable"])
        inventory = _runtime_inventory(executable, frozen)
        if invocation["executable_sha256"] != _bound_file(executable, frozen):
            raise ValueError("Lifecycle native engine differs from frozen identity")
        if research["software"]["source_sha256"] != _digest(_json(inventory)):
            raise ValueError("Lifecycle research source inventory differs from freeze")
        if result.status["source_manifest_sha256"] != _digest(
            _read(source / "manifest.json")
        ):
            raise ValueError("Native replay belongs to another lifecycle source bundle")
        validate_lifecycle_selection_replay(schedules[strategy], result, source)
        rows.append(_metric_row(strategy, cost, name, result, spec, groups))
    summary = _read_json(_read(directory / "summary.json"))
    expected = _summary(config, frozen, rows, schedules["subset"], len(result.equity))
    if _json(summary) != _json(expected):
        raise ValueError("Lifecycle experiment summary does not reproduce")
    expected_csv = pd.DataFrame(rows).to_csv(index=False, float_format="%.17g").encode()
    if _read(directory / "comparison.csv") != expected_csv:
        raise ValueError("Lifecycle experiment comparison does not reproduce")
    return ExperimentResult(directory, summary)
