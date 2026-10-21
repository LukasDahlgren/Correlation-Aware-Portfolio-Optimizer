"""Version-1 research inputs shared with the future portfolio replay engine.

The loader validates saved inputs; it never estimates weights or simulates a run.
See contracts/run-bundle-v1.md for the normative file and validation contract.
"""

import csv
import hashlib
import io
import json
import re
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from numbers import Real
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np
import pandas as pd

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.research.optimization import WEIGHT_TOLERANCE
from portfolio_lab.research.statistics import validate_covariance
from portfolio_lab.research.walk_forward import (
    TRAINING_OBSERVATIONS,
    TargetSchedule,
    _validate_returns,
)

STRATEGIES = ("ledoit_wolf", "sample", "equal_weight", "fixed")


@dataclass(frozen=True)
class RunSettings:
    """Explicit experiment records; source/software identities come from the caller.

    Nested records follow the version-1 contract. Nothing is inferred from the
    current checkout, network or caller's working directory.
    """

    run_id: str
    currency: str
    initial_capital: float
    cost_bps_per_side: float
    provenance: dict[str, Any]
    software: dict[str, Any]
    experiment: dict[str, Any]


@dataclass(frozen=True)
class RunBundle:
    """Validated evaluation returns and wide targets in manifest asset order.

    execution_sessions corresponds one-to-one to targets.index. The pandas and
    JSON members are mutable; consumers should treat this result as read-only.
    """

    manifest: dict[str, Any]
    returns: pd.DataFrame
    targets: pd.DataFrame
    execution_sessions: pd.DatetimeIndex
    estimates: tuple[dict[str, Any], ...]


def _json_bytes(value: Any) -> bytes:
    try:
        text = json.dumps(value, sort_keys=True, indent=2, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise ValueError(
            f"Bundle records must be finite JSON values: {error}"
        ) from error
    return (text + "\n").encode("utf-8")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON field: {key}")
        result[key] = value
    return result


def _read_json(contents: bytes) -> Any:
    try:
        value = json.loads(contents, object_pairs_hook=_unique_object)
        # Also reject Python's permissive parsing of NaN/Infinity.
        _json_bytes(value)
        return value
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Invalid UTF-8 JSON: {error}") from error


def _fields(record: Any, fields: set[str], name: str) -> None:
    if not isinstance(record, dict) or set(record) != fields:
        raise ValueError(f"{name} requires exactly these fields: {sorted(fields)}")


def _text(value: Any, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{name} must be a finite real number")
    try:
        number = float(value)
    except OverflowError as error:
        raise ValueError(f"{name} exceeds binary64 range") from error
    if not np.isfinite(number):
        raise ValueError(f"{name} must be a finite real number")
    return number


def _session(value: Any, name: str) -> pd.Timestamp:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(f"{name} must be an ISO YYYY-MM-DD date")
    try:
        return pd.Timestamp(date.fromisoformat(value)).as_unit("ns")
    except (ValueError, OverflowError) as error:
        raise ValueError(f"{name} must be a valid ISO date") from error


def _checksum(value: Any, name: str) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError(f"{name} must be a lowercase SHA-256 digest")


def _hash(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def _configuration_hash(manifest: dict[str, Any]) -> str:
    configuration = dict(manifest)
    configuration.pop("sha256", None)
    configuration.pop("configuration_sha256", None)
    return _hash(_json_bytes(configuration))


def _validate_manifest(manifest: Any) -> pd.DatetimeIndex:
    _fields(
        manifest,
        {
            "schema_version",
            "run_id",
            "assets",
            "currency",
            "calendar",
            "valuation_start_session",
            "first_evaluation_session",
            "last_evaluation_session",
            "initial_capital",
            "execution_lag_sessions",
            "cost_bps_per_side",
            "cash_daily_return",
            "max_weight",
            "strategy",
            "training_observations",
            "signal_rule",
            "returns_file",
            "targets_file",
            "estimates_files",
            "provenance",
            "software",
            "experiment",
            "configuration_sha256",
            "sha256",
        },
        "Manifest",
    )
    if type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1:
        raise ValueError("Unsupported schema_version; expected 1")
    _text(manifest["run_id"], "run_id")
    _text(manifest["calendar"], "calendar")
    if not isinstance(manifest["currency"], str) or not re.fullmatch(
        r"[A-Z]{3}", manifest["currency"]
    ):
        raise ValueError("currency must be a three-letter uppercase code")
    assets = manifest["assets"]
    if not isinstance(assets, list) or not assets:
        raise ValueError("assets must be a nonempty ordered list")
    for asset in assets:
        _text(asset, "asset ID")
        if asset == "session" or any(ord(character) < 32 for character in asset):
            raise ValueError(
                "Asset IDs cannot be 'session' or contain control characters"
            )
    if len(set(assets)) != len(assets):
        raise ValueError("assets must be unique")
    capital = _number(manifest["initial_capital"], "initial_capital")
    cost = _number(manifest["cost_bps_per_side"], "cost_bps_per_side")
    cap = _number(manifest["max_weight"], "max_weight")
    if capital <= 0:
        raise ValueError("initial_capital must be positive")
    if not 0 <= cost < 10000:
        raise ValueError("cost_bps_per_side must be in [0, 10000)")
    if not 0 < cap <= 1 or len(assets) * cap < 1:
        raise ValueError("max_weight must be in (0, 1] and feasible for the universe")
    if (
        type(manifest["execution_lag_sessions"]) is not int
        or manifest["execution_lag_sessions"] != 1
    ):
        raise ValueError("execution_lag_sessions must be integer 1")
    if _number(manifest["cash_daily_return"], "cash_daily_return") != 0:
        raise ValueError("cash_daily_return must be zero in version 1")
    strategy = manifest["strategy"]
    if strategy not in STRATEGIES:
        raise ValueError(f"strategy must be one of {STRATEGIES}")
    if strategy == "fixed":
        if (
            manifest["training_observations"] is not None
            or manifest["signal_rule"] != "explicit"
        ):
            raise ValueError(
                "fixed targets require null training_observations "
                "and explicit signal_rule"
            )
    elif (
        type(manifest["training_observations"]) is not int
        or manifest["training_observations"] != TRAINING_OBSERVATIONS
        or manifest["signal_rule"] != "initial_then_exchange_month_end"
    ):
        raise ValueError(
            "Scheduled strategies require 252 observations and monthly signal_rule"
        )
    valuation = _session(manifest["valuation_start_session"], "valuation_start_session")
    first = _session(manifest["first_evaluation_session"], "first_evaluation_session")
    last = _session(manifest["last_evaluation_session"], "last_evaluation_session")
    if not valuation < first <= last:
        raise ValueError(
            "Require valuation_start < first_evaluation <= last_evaluation"
        )
    sessions = trading_sessions(
        valuation.date(), last.date() + timedelta(days=1), manifest["calendar"]
    )
    if (
        len(sessions) < 2
        or sessions[0] != valuation
        or sessions[1] != first
        or sessions[-1] != last
    ):
        raise ValueError(
            "Boundaries must be exchange sessions; "
            "first evaluation must follow valuation"
        )
    _validate_records(manifest)
    if (
        manifest["returns_file"] != "returns.csv"
        or manifest["targets_file"] != "targets.csv"
    ):
        raise ValueError("Version 1 requires returns.csv and targets.csv")
    files = manifest["estimates_files"]
    if (
        not isinstance(files, list)
        or not files
        or not all(isinstance(path, str) for path in files)
    ):
        raise ValueError("estimates_files must be a nonempty ordered list of paths")
    if len(set(files)) != len(files):
        raise ValueError("estimates_files must be unique")
    expected_files = {"returns.csv", "targets.csv", *files}
    if (
        not isinstance(manifest["sha256"], dict)
        or set(manifest["sha256"]) != expected_files
    ):
        raise ValueError(
            "sha256 must cover exactly returns, targets and estimates files"
        )
    for filename, checksum in manifest["sha256"].items():
        path = PurePosixPath(filename)
        if (
            path.is_absolute()
            or ".." in path.parts
            or "\\" in filename
            or str(path) != filename
        ):
            raise ValueError(
                f"Bundle paths must be normalized relative paths: {filename}"
            )
        _checksum(checksum, f"sha256[{filename}]")
    _checksum(manifest["configuration_sha256"], "configuration_sha256")
    if manifest["configuration_sha256"] != _configuration_hash(manifest):
        raise ValueError("Configuration checksum mismatch")
    return sessions


def _validate_records(manifest: dict[str, Any]) -> None:
    provenance = manifest["provenance"]
    _fields(provenance, {"description", "source_sha256", "metadata"}, "provenance")
    _text(provenance["description"], "provenance.description")
    hashes = provenance["source_sha256"]
    if not isinstance(hashes, dict) or not hashes:
        raise ValueError("provenance.source_sha256 must identify at least one source")
    for label, checksum in hashes.items():
        _text(label, "source checksum label")
        _checksum(checksum, f"source_sha256[{label}]")
    if not isinstance(provenance["metadata"], dict):
        raise ValueError("provenance.metadata must be an object")
    software = manifest["software"]
    _fields(
        software,
        {"revision", "working_tree_dirty", "source_sha256", "lockfile_sha256"},
        "software",
    )
    _text(software["revision"], "software.revision")
    if type(software["working_tree_dirty"]) is not bool:
        raise ValueError("software.working_tree_dirty must be boolean")
    _checksum(software["source_sha256"], "software.source_sha256")
    _checksum(software["lockfile_sha256"], "software.lockfile_sha256")
    experiment = manifest["experiment"]
    _fields(
        experiment,
        {"phase", "universe_policy", "procedure_frozen", "holdout"},
        "experiment",
    )
    _text(experiment["universe_policy"], "experiment.universe_policy")
    if experiment["phase"] not in ("demonstration", "development", "final_holdout"):
        raise ValueError("Invalid experiment phase")
    if type(experiment["procedure_frozen"]) is not bool:
        raise ValueError("experiment.procedure_frozen must be boolean")
    holdout = experiment["holdout"]
    _fields(holdout, {"start_session", "end_session", "policy"}, "holdout")
    _text(holdout["policy"], "holdout.policy")
    start, end = holdout["start_session"], holdout["end_session"]
    if start is None and end is None:
        if experiment["phase"] != "demonstration":
            raise ValueError("Research phases require explicit holdout boundaries")
        return
    start_date = _session(start, "holdout.start_session")
    end_date = _session(end, "holdout.end_session")
    if start_date > end_date:
        raise ValueError("Holdout start must not follow its end")
    first = _session(manifest["first_evaluation_session"], "first_evaluation_session")
    last = _session(manifest["last_evaluation_session"], "last_evaluation_session")
    if experiment["phase"] == "development" and last >= start_date:
        raise ValueError("Development evaluation must end before the holdout")
    if experiment["phase"] == "final_holdout" and (
        not experiment["procedure_frozen"] or first < start_date or last > end_date
    ):
        raise ValueError(
            "Final holdout requires a frozen procedure "
            "and evaluation inside holdout boundaries"
        )


def _csv_rows(contents: bytes, header: list[str], name: str) -> list[list[str]]:
    try:
        rows = list(
            csv.reader(io.StringIO(contents.decode("utf-8"), newline=""), strict=True)
        )
    except (UnicodeError, csv.Error) as error:
        raise ValueError(f"Invalid {name} UTF-8 CSV: {error}") from error
    if not rows or rows[0] != header:
        raise ValueError(f"{name} header/order must be {header}")
    if len(rows) < 2 or any(len(row) != len(header) for row in rows[1:]):
        raise ValueError(f"{name} must contain complete rows")
    return rows[1:]


def _csv_number(value: str, name: str) -> float:
    try:
        number = float(value)
    except ValueError as error:
        raise ValueError(f"{name} must be numeric") from error
    number = _number(number, name)
    if not re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", value):
        raise ValueError(f"{name} must use decimal or scientific notation")
    return number


def _validate_contents(
    manifest: dict[str, Any], contents: dict[str, bytes]
) -> RunBundle:
    sessions = _validate_manifest(manifest)
    for filename, checksum in manifest["sha256"].items():
        if filename not in contents or _hash(contents[filename]) != checksum:
            raise ValueError(f"Checksum mismatch or missing file: {filename}")
    assets = manifest["assets"]
    return_rows = _csv_rows(
        contents["returns.csv"], ["session", *assets], "returns.csv"
    )
    dates = []
    values = []
    for row in return_rows:
        dates.append(_session(row[0], "return session"))
        numbers = []
        for value in row[1:]:
            number = _csv_number(value, "return")
            if number <= -1:
                raise ValueError("Simple returns must be greater than -1")
            numbers.append(number)
        values.append(numbers)
    if not pd.DatetimeIndex(dates).equals(sessions[1:]):
        raise ValueError(
            "Return sessions must exactly match the ordered "
            "inclusive evaluation calendar"
        )
    returns = pd.DataFrame(
        values, index=pd.DatetimeIndex(dates, name="session"), columns=assets
    )
    target_rows = _csv_rows(
        contents["targets.csv"],
        ["signal_session", "asset_id", "target_weight"],
        "targets.csv",
    )
    if len(target_rows) % len(assets):
        raise ValueError(
            "Targets must contain a complete weight vector for each signal"
        )
    signal_dates = []
    executions = []
    weights = []
    for offset in range(0, len(target_rows), len(assets)):
        group = target_rows[offset : offset + len(assets)]
        signal = _session(group[0][0], "signal_session")
        if signal not in sessions[:-1]:
            raise ValueError(
                f"Signal {signal.date()} has no valid next-session "
                "execution inside the run"
            )
        if signal_dates and signal <= signal_dates[-1]:
            raise ValueError("Signal sessions must be unique and chronological")
        allocation = []
        for row, asset in zip(group, assets, strict=True):
            if row[0] != group[0][0] or row[1] != asset:
                raise ValueError(
                    "Targets must contain each asset exactly once "
                    "in manifest order per signal"
                )
            allocation.append(_csv_number(row[2], "target_weight"))
        numbers = np.asarray(allocation)
        cap = manifest["max_weight"]
        if abs(numbers.sum() - 1) > WEIGHT_TOLERANCE:
            raise ValueError("Target weights must sum to 1 within absolute 1e-8")
        if (numbers < -WEIGHT_TOLERANCE).any() or (
            numbers > cap + WEIGHT_TOLERANCE
        ).any():
            raise ValueError("Target weights violate long-only bounds or max_weight")
        if manifest["strategy"] == "equal_weight" and not np.allclose(
            numbers, 1 / len(assets), atol=WEIGHT_TOLERANCE, rtol=0
        ):
            raise ValueError("equal_weight targets must be 1/N")
        signal_dates.append(signal)
        executions.append(sessions[sessions.get_loc(signal) + 1])
        weights.append(allocation)
    _validate_signal_dates(manifest, sessions, signal_dates)
    targets = pd.DataFrame(
        weights,
        index=pd.DatetimeIndex(signal_dates, name="signal_session"),
        columns=assets,
    )
    expected_files = []
    estimates = []
    for index, signal in enumerate(signal_dates):
        filename = f"estimates/{signal.date()}.json"
        expected_files.append(filename)
        if filename not in contents:
            raise ValueError(f"Missing signal diagnostics: {filename}")
        estimate = _read_json(contents[filename])
        _validate_estimate(
            estimate, manifest, signal, executions[index], targets.iloc[index]
        )
        estimates.append(estimate)
    if manifest["estimates_files"] != expected_files:
        raise ValueError("estimates_files must match the ordered signal dates")
    return RunBundle(
        manifest,
        returns,
        targets,
        pd.DatetimeIndex(executions, name="execution_session"),
        tuple(estimates),
    )


def _validate_signal_dates(
    manifest: dict[str, Any], sessions: pd.DatetimeIndex, signals: list[pd.Timestamp]
) -> None:
    if signals[0] != sessions[0]:
        raise ValueError(
            "Targets must include initial deployment at valuation_start_session"
        )
    if manifest["signal_rule"] == "explicit":
        return
    last = sessions[-1]
    month_end = last.to_period("M").end_time.date()
    complete_months = trading_sessions(
        sessions[0].date(), month_end + timedelta(days=1), manifest["calendar"]
    )
    month_ends = (
        complete_months.to_series().groupby(complete_months.to_period("M")).last()
    )
    expected = [sessions[0]]
    for signal in month_ends:
        if sessions[0] < signal < last:
            expected.append(signal)
    if signals != expected:
        raise ValueError(
            "Scheduled targets must include exactly the initial "
            "and executable exchange month-end signals"
        )


def _validate_estimate(
    estimate: Any,
    manifest: dict[str, Any],
    signal: pd.Timestamp,
    execution: pd.Timestamp,
    weights: pd.Series,
) -> None:
    _fields(
        estimate,
        {
            "signal_session",
            "execution_session",
            "training_start_session",
            "training_observations",
            "covariance",
            "condition_number",
            "shrinkage",
            "optimizer",
        },
        "Signal estimate",
    )
    if estimate["signal_session"] != str(signal.date()) or estimate[
        "execution_session"
    ] != str(execution.date()):
        raise ValueError(
            "Estimate signal/execution dates disagree with derived calendar timing"
        )
    if estimate["training_observations"] != manifest["training_observations"] or type(
        estimate["training_observations"]
    ) is not type(manifest["training_observations"]):
        raise ValueError("Estimate training_observations must match manifest")
    if manifest["strategy"] == "fixed":
        for field in (
            "training_start_session",
            "covariance",
            "condition_number",
            "shrinkage",
            "optimizer",
        ):
            if estimate[field] is not None:
                raise ValueError("Fixed targets must not claim fitted estimates")
        return
    start = _session(estimate["training_start_session"], "training_start_session")
    training_sessions = trading_sessions(
        start.date(), signal.date() + timedelta(days=1), manifest["calendar"]
    )
    if (
        training_sessions[0] != start
        or training_sessions[-1] != signal
        or len(training_sessions) != TRAINING_OBSERVATIONS
    ):
        raise ValueError(
            "Estimate training window must span exactly 252 "
            "exchange sessions through signal"
        )
    if manifest["strategy"] == "equal_weight":
        if any(
            estimate[field] is not None
            for field in ("covariance", "condition_number", "shrinkage", "optimizer")
        ):
            raise ValueError("Equal weights must not claim optimizer diagnostics")
        return
    assets = manifest["assets"]
    try:
        covariance = pd.DataFrame(estimate["covariance"], index=assets, columns=assets)
        validate_covariance(covariance)
    except (TypeError, ValueError) as error:
        raise ValueError(f"Invalid estimate covariance: {error}") from error
    condition = estimate["condition_number"]
    if condition != "infinite" and _number(condition, "condition_number") < 1:
        raise ValueError("condition_number must be >= 1 or 'infinite'")
    if manifest["strategy"] == "ledoit_wolf":
        shrinkage = _number(estimate["shrinkage"], "shrinkage")
        if not 0 <= shrinkage <= 1:
            raise ValueError("shrinkage must be in [0, 1]")
    elif estimate["shrinkage"] is not None:
        raise ValueError("Sample covariance must have null shrinkage")
    optimizer = estimate["optimizer"]
    _fields(
        optimizer,
        {
            "daily_variance",
            "solver_status",
            "solver_message",
            "iterations",
            "scaled_objective",
            "objective_scale",
            "covariance_condition_number",
            "budget_residual",
            "lower_bound_violation",
            "upper_bound_violation",
        },
        "optimizer",
    )
    if type(optimizer["solver_status"]) is not int or optimizer["solver_status"] != 0:
        raise ValueError("Saved optimizer must report successful SLSQP status 0")
    if type(optimizer["iterations"]) is not int or optimizer["iterations"] < 0:
        raise ValueError("optimizer.iterations must be a nonnegative integer")
    _text(optimizer["solver_message"], "optimizer.solver_message")
    if optimizer["covariance_condition_number"] != condition:
        raise ValueError("Optimizer and estimate condition numbers disagree")
    expected = {
        "daily_variance": float(weights @ covariance @ weights),
        "objective_scale": float(np.diag(covariance).max()),
        "budget_residual": float(weights.sum() - 1),
        "lower_bound_violation": max(0.0, float(-weights.min())),
        "upper_bound_violation": max(
            0.0, float(weights.max() - manifest["max_weight"])
        ),
    }
    expected["scaled_objective"] = (
        expected["daily_variance"] / expected["objective_scale"]
    )
    for field, value in expected.items():
        stored = _number(optimizer[field], f"optimizer.{field}")
        # Variance units can be arbitrarily small. An absolute floor would let
        # an incorrect zero objective pass for a tiny but positive covariance.
        absolute_tolerance = 1e-14
        if field in ("daily_variance", "objective_scale"):
            absolute_tolerance = 1e-10 * expected["objective_scale"]
        if not np.isclose(stored, value, atol=absolute_tolerance, rtol=1e-8):
            raise ValueError(
                f"Optimizer {field} disagrees with saved covariance/targets"
            )


def load_run_bundle(directory: Path) -> RunBundle:
    """Load a complete bundle; validate hashes, dates, targets and diagnostics.

    Paths resolve against this directory. An absent manifest denotes an
    incomplete bundle. Hashes detect accidental changes, not authenticity.
    """
    directory = Path(directory)
    try:
        root = directory.resolve()
        manifest_path = (directory / "manifest.json").resolve()
        if not manifest_path.is_relative_to(root):
            raise ValueError("Bundle manifest escapes directory")
        manifest = _read_json(manifest_path.read_bytes())
        _validate_manifest(manifest)
        contents = {}
        for filename in manifest["sha256"]:
            path = (directory / filename).resolve()
            if not path.is_relative_to(root):
                raise ValueError(f"Bundle file escapes directory: {filename}")
            contents[filename] = path.read_bytes()
        return _validate_contents(manifest, contents)
    except OSError as error:
        raise ValueError(f"Incomplete or unreadable run bundle: {error}") from error


def _csv_bytes(rows: list[list[Any]]) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def write_run_bundle(
    directory: Path,
    *,
    returns: pd.DataFrame,
    schedule: TargetSchedule,
    strategy: str,
    settings: RunSettings,
) -> RunBundle:
    """Save one scheduled strategy to a new directory, validating before writing.

    Only evaluation returns are copied. Provenance must identify the complete
    source snapshot (including training data). Never overwrite an existing path;
    the manifest is written last so interrupted writes are not complete bundles.
    """
    if strategy not in STRATEGIES[:-1]:
        raise ValueError("Writer strategy must be ledoit_wolf, sample or equal_weight")
    _validate_returns(returns)
    schedule_dates = [
        schedule.valuation_start_session,
        schedule.first_evaluation_session,
        schedule.last_evaluation_session,
    ]
    for signal in schedule.signals:
        schedule_dates.extend(
            [
                signal.signal_session,
                signal.execution_session,
                signal.training_start_session,
            ]
        )
    for session in schedule_dates:
        if (
            not isinstance(session, pd.Timestamp)
            or pd.isna(session)
            or session.tz is not None
            or session != session.normalize()
        ):
            raise ValueError(
                "Schedule dates must be timezone-free daily session labels"
            )
    if list(returns.columns) != list(schedule.assets):
        raise ValueError("Return assets must match schedule order exactly")
    evaluation = returns.loc[
        schedule.first_evaluation_session : schedule.last_evaluation_session
    ]
    return_rows = [["session", *schedule.assets]]
    for session, row in evaluation.iterrows():
        return_rows.append(
            [str(session.date()), *[format(value, ".17g") for value in row]]
        )
    target_rows = [["signal_session", "asset_id", "target_weight"]]
    contents = {"returns.csv": _csv_bytes(return_rows)}
    estimates_files = []
    for signal in schedule.signals:
        result = getattr(signal, strategy)
        weights = result if strategy == "equal_weight" else result.weights
        if list(weights.index) != list(schedule.assets):
            raise ValueError("Target assets must match schedule order exactly")
        for asset, weight in weights.items():
            target_rows.append(
                [str(signal.signal_session.date()), asset, format(weight, ".17g")]
            )
        covariance = None
        condition = None
        shrinkage = None
        optimizer = None
        if strategy != "equal_weight":
            covariance = getattr(signal.statistics, f"{strategy}_covariance")
            if list(covariance.columns) != list(schedule.assets) or list(
                covariance.index
            ) != list(schedule.assets):
                raise ValueError("Covariance assets must match schedule order exactly")
            covariance = covariance.to_numpy().tolist()
            condition = result.covariance_condition_number
            if np.isinf(condition):
                condition = "infinite"
            if strategy == "ledoit_wolf":
                shrinkage = signal.statistics.shrinkage
            optimizer = asdict(result)
            del optimizer["weights"]
            optimizer["covariance_condition_number"] = condition
        estimate = {
            "signal_session": str(signal.signal_session.date()),
            "execution_session": str(signal.execution_session.date()),
            "training_start_session": str(signal.training_start_session.date()),
            "training_observations": TRAINING_OBSERVATIONS,
            "covariance": covariance,
            "condition_number": condition,
            "shrinkage": shrinkage,
            "optimizer": optimizer,
        }
        filename = f"estimates/{signal.signal_session.date()}.json"
        estimates_files.append(filename)
        contents[filename] = _json_bytes(estimate)
    contents["targets.csv"] = _csv_bytes(target_rows)
    manifest = {
        "schema_version": 1,
        **asdict(settings),
        "assets": list(schedule.assets),
        "calendar": schedule.calendar,
        "valuation_start_session": str(schedule.valuation_start_session.date()),
        "first_evaluation_session": str(schedule.first_evaluation_session.date()),
        "last_evaluation_session": str(schedule.last_evaluation_session.date()),
        "execution_lag_sessions": 1,
        "cash_daily_return": 0.0,
        "max_weight": schedule.max_weight,
        "strategy": strategy,
        "training_observations": TRAINING_OBSERVATIONS,
        "signal_rule": "initial_then_exchange_month_end",
        "returns_file": "returns.csv",
        "targets_file": "targets.csv",
        "estimates_files": estimates_files,
        "sha256": {},
    }
    for filename, data in contents.items():
        manifest["sha256"][filename] = _hash(data)
    manifest["configuration_sha256"] = _configuration_hash(manifest)
    bundle = _validate_contents(manifest, contents)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "estimates").mkdir()
    for filename, data in contents.items():
        (directory / filename).write_bytes(data)
    (directory / "manifest.json").write_bytes(_json_bytes(manifest))
    return bundle
