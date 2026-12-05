"""Offline experiment orchestration with mandatory research and native guards."""

import csv
import hashlib
import io
import json
import subprocess
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.replay import load_cpp_result, run_cpp
from portfolio_lab.research.comparison import baseline_metrics
from portfolio_lab.research.eligibility import EligibilityEvent, EligibilityLedger
from portfolio_lab.research.evaluation import (
    EvaluationSpec,
    FrozenEvaluation,
    claim_holdout,
    guard_development_range,
    load_frozen_evaluation,
    validate_frozen_bundle,
)
from portfolio_lab.research.selection import SELECTION_METHOD
from portfolio_lab.research.selection_schedule import (
    SelectionSchedule,
    generate_selection_schedule,
    validate_selection_bundle,
    validate_selection_replay,
    write_selection_bundle,
)
from portfolio_lab.run_bundle import (
    RunSettings,
    _checksum,
    _fields,
    _number,
    _read_json,
    _text,
)

CONFIG_FIELDS = {
    "schema_version",
    "run_id",
    "phase",
    "frozen_evaluation",
    "returns_file",
    "eligibility_file",
    "issuer_groups_file",
    "valuation_start_session",
    "first_evaluation_session",
    "last_evaluation_session",
    "data_description",
    "timeout_seconds",
}


@dataclass(frozen=True)
class ExperimentConfig:
    run_id: str
    phase: str
    frozen_evaluation: Path
    returns_file: Path
    eligibility_file: Path
    issuer_groups_file: Path
    valuation_start_session: date
    first_evaluation_session: date
    last_evaluation_session: date
    data_description: str
    timeout_seconds: float


@dataclass(frozen=True)
class ExperimentResult:
    directory: Path
    summary: dict


def _digest(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def _json(value: dict) -> bytes:
    return (
        json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode()


def _read(path: Path) -> bytes:
    if not path.is_file() or path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError(f"Missing, nonregular or oversized experiment file: {path}")
    return path.read_bytes()


def _date(value: str) -> date:
    if not isinstance(value, str):
        raise ValueError("Experiment session labels must be ISO date strings")
    parsed = date.fromisoformat(value)
    if str(parsed) != value:
        raise ValueError("Experiment session labels must be exact ISO dates")
    return parsed


def _config(contents: bytes, base: Path) -> ExperimentConfig:
    record = _read_json(contents)
    _fields(record, CONFIG_FIELDS, "Experiment configuration")
    if type(record["schema_version"]) is not int or record["schema_version"] != 1:
        raise ValueError("Unsupported experiment schema_version")
    if record["phase"] not in ("development", "final_holdout"):
        raise ValueError("Experiment phase must be development or final_holdout")
    for field in ("run_id", "data_description"):
        _text(record[field], field)
    fields = dict(record)
    fields.pop("schema_version")
    for field in (
        "frozen_evaluation",
        "returns_file",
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
    return ExperimentConfig(**fields)


def _config_record(config: ExperimentConfig) -> dict:
    record = {"schema_version": 1}
    for name, value in vars(config).items():
        record[name] = str(value) if isinstance(value, (Path, date)) else value
    return record


def _check_range(config: ExperimentConfig, frozen: FrozenEvaluation) -> None:
    spec = frozen.specification
    if spec.calendar != "XNYS" or spec.selection_method != SELECTION_METHOD:
        raise ValueError("Unsupported frozen selection method/calendar")
    if (
        not config.valuation_start_session
        < config.first_evaluation_session
        <= config.last_evaluation_session
    ):
        raise ValueError("Require valuation < first evaluation <= last evaluation")
    sessions = trading_sessions(
        config.valuation_start_session,
        config.last_evaluation_session + timedelta(days=1),
        spec.calendar,
    )
    if len(sessions) < 3:
        raise ValueError(
            "Experiment summaries require at least two evaluation sessions"
        )
    if (
        sessions[0].date() != config.valuation_start_session
        or sessions[1].date() != config.first_evaluation_session
        or sessions[-1].date() != config.last_evaluation_session
    ):
        raise ValueError("Experiment boundaries must be consecutive exchange sessions")
    if config.phase == "development":
        guard_development_range(
            frozen,
            first_session=config.first_evaluation_session,
            last_session=config.last_evaluation_session,
        )
    elif (
        config.first_evaluation_session != spec.holdout_first_session
        or config.last_evaluation_session != spec.holdout_last_session
    ):
        raise ValueError("Final experiment must cover the entire frozen holdout")


def _bound_file(path: Path, frozen: FrozenEvaluation) -> str:
    """Require an exact declared file identity, regardless of artifact label."""
    for record in frozen.artifacts.values():
        if Path(record["source_path"]).resolve() == path.resolve():
            if _digest(_read(path)) != record["sha256"]:
                raise ValueError(f"Experiment artifact changed after freeze: {path}")
            return record["sha256"]
    raise ValueError(f"Required experiment artifact is absent from the freeze: {path}")


def _runtime_inventory(executable: Path, frozen: FrozenEvaluation) -> dict[str, str]:
    hashes = {}
    package = Path(__file__).resolve().parent
    for path in sorted(package.rglob("*.py")):
        hashes[path.relative_to(package).as_posix()] = _bound_file(path, frozen)
    _bound_file(executable, frozen)
    if "lockfile" not in frozen.artifacts:
        raise ValueError("Experiment freeze must include an explicit lockfile artifact")
    return hashes


def _returns(
    contents: bytes, config: ExperimentConfig, assets: tuple[str, ...]
) -> pd.DataFrame:
    rows = csv.reader(io.StringIO(contents.decode("utf-8"), newline=""), strict=True)
    if next(rows, None) != ["session", *assets]:
        raise ValueError("Return CSV header must match frozen stable IDs in order")
    sessions = []
    values = []
    for row in rows:
        if len(row) != len(assets) + 1:
            raise ValueError("Incomplete experiment return vector")
        session = _date(row[0])
        if session > config.last_evaluation_session:
            raise ValueError(
                "Return file contains observations beyond the declared phase"
            )
        sessions.append(pd.Timestamp(session))
        values.append([float(value) for value in row[1:]])
    return pd.DataFrame(values, index=pd.DatetimeIndex(sessions), columns=list(assets))


def _ledger(contents: bytes, frozen: FrozenEvaluation) -> EligibilityLedger:
    record = _read_json(contents)
    _fields(record, {"schema_version", "calendar", "events"}, "Eligibility file")
    if (
        type(record["schema_version"]) is not int
        or record["schema_version"] != 1
        or record["calendar"] != frozen.specification.calendar
    ):
        raise ValueError("Unsupported eligibility schema/calendar")
    if not isinstance(record["events"], list):
        raise ValueError("Eligibility events must be an array")
    events = []
    for raw in record["events"]:
        _fields(
            raw,
            {
                "asset_id",
                "kind",
                "effective_session",
                "known_at_session",
                "value",
                "source_ref",
            },
            "Eligibility event",
        )
        event = dict(raw)
        event["effective_session"] = _date(raw["effective_session"])
        event["known_at_session"] = _date(raw["known_at_session"])
        if raw["asset_id"] not in frozen.specification.asset_ids:
            raise ValueError("Eligibility evidence contains an unfrozen stable ID")
        events.append(EligibilityEvent(**event))
    return EligibilityLedger(tuple(events), calendar=record["calendar"])


def _groups(contents: bytes, assets: tuple[str, ...]) -> dict[str, str]:
    record = _read_json(contents)
    _fields(record, {"schema_version", "groups"}, "Issuer groups")
    if type(record["schema_version"]) is not int or record["schema_version"] != 1:
        raise ValueError("Unsupported issuer-group schema")
    groups = record["groups"]
    if not isinstance(groups, dict) or set(groups) != set(assets):
        raise ValueError("Issuer groups must cover the frozen securities exactly")
    for issuer in groups.values():
        _text(issuer, "issuer identity")
    return groups


def _schedule(
    config: ExperimentConfig,
    frozen: FrozenEvaluation,
    panel: pd.DataFrame,
    ledger: EligibilityLedger,
    strategy: str = "subset",
) -> SelectionSchedule:
    spec = frozen.specification
    return generate_selection_schedule(
        panel,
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


def _matrix(spec: EvaluationSpec) -> list[tuple[str, float, str]]:
    """Keep legacy cost-only paths; a declared strategy matrix gets explicit names."""
    rows = []
    for strategy in spec.comparison_strategies:
        for index, cost in enumerate(spec.cost_bps_per_side):
            name = f"cost-{index:03d}"
            if len(spec.comparison_strategies) > 1:
                name = f"{strategy}-{name}"
            rows.append((strategy, cost, name))
    return rows


def _schedules(
    config: ExperimentConfig,
    frozen: FrozenEvaluation,
    panel: pd.DataFrame,
    ledger: EligibilityLedger,
) -> dict[str, SelectionSchedule]:
    schedules = {}
    for strategy in frozen.specification.comparison_strategies:
        schedule = _schedule(config, frozen, panel, ledger, strategy)
        # Comparisons share decision dates and candidate eligibility, not the
        # subset's chosen securities. Fail instead of silently comparing dates.
        if schedules:
            reference = next(iter(schedules.values()))
            if len(schedule.signals) != len(reference.signals):
                raise ValueError("Comparison schedules have different signal counts")
            for actual, expected in zip(
                schedule.signals, reference.signals, strict=True
            ):
                if (
                    actual.signal_session != expected.signal_session
                    or actual.execution_session != expected.execution_session
                    or actual.eligibility != expected.eligibility
                    or actual.selection.training_start_session
                    != expected.selection.training_start_session
                    or actual.selection.training_end_session
                    != expected.selection.training_end_session
                ):
                    raise ValueError("Comparison schedules are not matched")
        schedules[strategy] = schedule
    return schedules


def _metric_row(
    spec: EvaluationSpec, strategy: str, cost: float, name: str, values: dict
) -> dict:
    row = {"run": name, "cost_bps_per_side": float(cost), **values}
    if len(spec.comparison_strategies) > 1:
        row = {"strategy": strategy, **row}
    return row


def _panel_identity(source: Path, panel: pd.DataFrame) -> None:
    """Bind each cell's entire retained history to the frozen root input.

    Matching decision audits alone cannot detect changed evaluation returns
    after the last signal. Require identical canonical source-panel bytes too.
    """
    expected = panel.to_csv(float_format="%.17g").encode()
    if _read(source / "selection-training-panel.csv") != expected:
        raise ValueError("Selection panel differs from frozen experiment input")


def _result_version(spec: EvaluationSpec) -> int:
    return 2 if len(spec.comparison_strategies) > 1 else 1


def _summary(
    config: ExperimentConfig,
    frozen: FrozenEvaluation,
    rows: list[dict],
    schedule: SelectionSchedule,
    evaluation_sessions: int,
) -> dict:
    spec = frozen.specification
    record = {
        "schema_version": _result_version(spec),
        "run_id": config.run_id,
        "phase": config.phase,
        "frozen_evaluation_sha256": frozen.fingerprint,
        "synthetic_data": spec.synthetic_data,
        "universe_policy": spec.universe_policy,
        "primary_metrics": list(spec.primary_metrics),
        "metrics": rows,
        "asset_count": len(spec.asset_ids),
        "subset_size": spec.subset_size,
        "signal_count": len(schedule.signals),
        "evaluation_sessions": evaluation_sessions,
    }
    if _result_version(spec) == 2:
        record["comparison_strategies"] = list(spec.comparison_strategies)
    return record


def _software(frozen: FrozenEvaluation, inventory: dict[str, str]) -> dict:
    repository = Path(__file__).resolve().parents[2]
    revision = subprocess.run(
        ["git", "-C", str(repository), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    state = subprocess.run(
        ["git", "-C", str(repository), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    return {
        "revision": revision.stdout.strip()
        if revision.returncode == 0
        else f"frozen:{frozen.fingerprint}",
        "working_tree_dirty": state.returncode != 0 or bool(state.stdout.strip()),
        "source_sha256": _digest(_json(inventory)),
        "lockfile_sha256": frozen.artifacts["lockfile"]["sha256"],
    }


def run_experiment(
    config_path: Path, *, executable: Path, output: Path
) -> ExperimentResult:
    """Run every frozen cost setting; publish success only after every guard."""
    config_bytes = _read(config_path)
    request = _read_json(config_bytes)
    if (
        isinstance(request, dict)
        and type(request.get("schema_version")) is int
        and request["schema_version"] == 2
    ):
        # The explicit request version selects its accounting contract. Keep
        # the original complete-panel path and result formats unchanged.
        from portfolio_lab.lifecycle_experiment import run_lifecycle_experiment

        return run_lifecycle_experiment(
            config_path, executable=executable, output=output
        )
    config = _config(config_bytes, config_path.resolve().parent)
    frozen = load_frozen_evaluation(config.frozen_evaluation)
    if frozen.specification.accounting_contract != "complete_panel_v1":
        raise ValueError("Lifecycle accounting requires experiment request schema 2")
    _check_range(config, frozen)  # Before current artifacts or input observations.
    executable = executable.resolve(strict=True)
    inventory = _runtime_inventory(executable, frozen)
    _bound_file(config.eligibility_file, frozen)
    _bound_file(config.issuer_groups_file, frozen)
    if config.phase == "development":
        _bound_file(config.returns_file, frozen)
    output.mkdir(parents=True, exist_ok=False)
    status = {
        "schema_version": _result_version(frozen.specification),
        "kind": "portfolio-experiment-result",
        "success": False,
        "error": None,
        "stage": "gating",
        "processed_runs": 0,
        "expected_runs": len(_matrix(frozen.specification)),
        "config_sha256": _digest(config_bytes),
        "frozen_evaluation_sha256": frozen.fingerprint,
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
            "returns.csv": _read(config.returns_file),
            "eligibility.json": _read(config.eligibility_file),
            "issuer-groups.json": _read(config.issuer_groups_file),
        }
        for name, contents in snapshots.items():
            (inputs / name).write_bytes(contents)
        spec = frozen.specification
        panel = _returns(snapshots["returns.csv"], config, spec.asset_ids)
        ledger = _ledger(snapshots["eligibility.json"], frozen)
        groups = _groups(snapshots["issuer-groups.json"], spec.asset_ids)
        status["stage"] = "selection"
        schedules = _schedules(config, frozen, panel, ledger)
        software = _software(frozen, inventory)
        sources = {}
        for path in sorted(inputs.iterdir()):
            sources[str(path.resolve())] = _digest(path.read_bytes())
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
                        "source_hash_recipe": (
                            "Sorted package hash JSON, indent=2, LF; SHA-256"
                        ),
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
            bundle_path = directory / "bundle"
            write_selection_bundle(schedule, panel, bundle_path, settings=settings)
            validate_frozen_bundle(frozen.directory, bundle_path)
            validate_selection_bundle(bundle_path)
            _panel_identity(bundle_path, panel)
            status["stage"] = f"{name}:native_replay"
            result = run_cpp(
                bundle_path,
                executable=executable,
                output=directory / "replay",
                timeout=config.timeout_seconds,
            )
            status["stage"] = f"{name}:held_safety"
            validate_selection_replay(schedule, result)
            values = baseline_metrics(
                result.equity,
                result.holdings,
                initial_capital=spec.initial_capital,
                issuer_groups=groups,
            )
            rows.append(_metric_row(spec, strategy, cost, name, values))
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
                    path.read_bytes()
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


def load_experiment_result(directory: Path) -> ExperimentResult:
    """Revalidate saved research/native outputs and recompute every metric row.

    Does not create another claim or invoke C++. Keep the original frozen
    procedure and its declared artifacts available for this verification.
    """
    status = _read_json(_read(directory / "status.json"))
    if (
        isinstance(status, dict)
        and type(status.get("schema_version")) is int
        and status["schema_version"] == 3
    ):
        from portfolio_lab.lifecycle_experiment import load_lifecycle_experiment_result

        return load_lifecycle_experiment_result(directory)
    _fields(
        status,
        {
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
        },
        "Experiment result",
    )
    if (
        type(status["schema_version"]) is not int
        or status["schema_version"] not in (1, 2)
        or status["kind"] != "portfolio-experiment-result"
        or status["success"] is not True
        or status["error"] is not None
        or status["stage"] != "complete"
    ):
        raise ValueError("Experiment is failed, incomplete or unsupported")
    actual_files = set()
    for path in directory.rglob("*"):
        if path.is_file() and path != directory / "status.json":
            actual_files.add(path.relative_to(directory).as_posix())
    if not isinstance(status["sha256"], dict) or set(status["sha256"]) != actual_files:
        raise ValueError("Incomplete experiment checksum inventory")
    for name, expected in status["sha256"].items():
        path = directory / name
        if not path.resolve().is_relative_to(directory.resolve()):
            raise ValueError("Experiment result path escapes directory")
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
    _check_range(config, frozen)
    if frozen.fingerprint != status["frozen_evaluation_sha256"] or _read(
        inputs / "frozen-manifest.json"
    ) != _read(frozen.directory / "manifest.json"):
        raise ValueError("Experiment frozen procedure identity mismatch")
    spec = frozen.specification
    if status["schema_version"] != _result_version(spec):
        raise ValueError(
            "Experiment result version differs from frozen strategy matrix"
        )
    for name, path in (
        ("eligibility.json", config.eligibility_file),
        ("issuer-groups.json", config.issuer_groups_file),
    ):
        if _digest(_read(inputs / name)) != _bound_file(path, frozen):
            raise ValueError(f"Experiment input snapshot differs from freeze: {name}")
    if config.phase == "development":
        if _digest(_read(inputs / "returns.csv")) != _bound_file(
            config.returns_file, frozen
        ):
            raise ValueError("Development snapshot differs from frozen source")
    elif _read(inputs / "holdout-claim.json") != _read(
        frozen.directory / "holdout-claim/claim.json"
    ):
        raise ValueError("Experiment holdout claim identity mismatch")
    if (
        type(status["expected_runs"]) is not int
        or type(status["processed_runs"]) is not int
        or status["expected_runs"] != len(_matrix(spec))
        or status["processed_runs"] != status["expected_runs"]
    ):
        raise ValueError("Incomplete frozen experiment matrix")
    panel = _returns(_read(inputs / "returns.csv"), config, spec.asset_ids)
    ledger = _ledger(_read(inputs / "eligibility.json"), frozen)
    groups = _groups(_read(inputs / "issuer-groups.json"), spec.asset_ids)
    schedules = _schedules(config, frozen, panel, ledger)
    rows = []
    for strategy, cost, name in _matrix(spec):
        schedule = schedules[strategy]
        source = directory / name / "bundle"
        bundle = validate_frozen_bundle(frozen.directory, source)
        validate_selection_bundle(source)
        _panel_identity(source, panel)
        if bundle.manifest["cost_bps_per_side"] != cost:
            raise ValueError("Experiment matrix cost/order mismatch")
        result = load_cpp_result(directory / name / "replay")
        invocation = _read_json(_read(directory / name / "replay/invocation.json"))
        if invocation["executable_sha256"] != _bound_file(
            Path(invocation["executable"]), frozen
        ):
            raise ValueError("Experiment native engine differs from frozen identity")
        if result.status["source_manifest_sha256"] != _digest(
            _read(source / "manifest.json")
        ):
            raise ValueError("Native replay belongs to another experiment bundle")
        validate_selection_replay(schedule, result)
        values = baseline_metrics(
            result.equity,
            result.holdings,
            initial_capital=spec.initial_capital,
            issuer_groups=groups,
        )
        rows.append(_metric_row(spec, strategy, cost, name, values))
    summary = _read_json(_read(directory / "summary.json"))
    expected_summary = _summary(
        config, frozen, rows, schedules["subset"], len(result.equity)
    )
    if _json(summary) != _json(expected_summary):
        raise ValueError("Experiment summary does not reproduce from validated outputs")
    expected_csv = pd.DataFrame(rows).to_csv(index=False, float_format="%.17g").encode()
    if _read(directory / "comparison.csv") != expected_csv:
        raise ValueError("Experiment comparison does not reproduce")
    return ExperimentResult(directory, summary)
