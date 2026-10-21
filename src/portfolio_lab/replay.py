"""Validated run bundle -> native replay request -> reconciled C++ ledgers.

Calendar, schedule and estimator validation stay in run_bundle. C++ owns replay;
this module checks the resulting ledgers algebraically without solving fees or
substituting Python simulation output.
"""

import csv
import hashlib
import io
import json
import math
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from portfolio_lab.run_bundle import (
    RunBundle,
    _checksum,
    _fields,
    _number,
    _read_json,
    _text,
    load_run_bundle,
)

TABLE_COLUMNS = {
    "equity.csv": [
        "session",
        "equity_before_trades",
        "costs",
        "equity_after_trades",
        "net_daily_return",
        "gross_traded_notional",
        "cash",
    ],
    "holdings.csv": ["session", "asset_id", "exposure", "weight"],
    "trades.csv": [
        "signal_session",
        "execution_session",
        "asset_id",
        "pre_exposure",
        "post_exposure",
        "signed_traded_notional",
        "allocated_cost",
    ],
}


@dataclass(frozen=True)
class ReplayResult:
    directory: Path
    status: dict
    equity: pd.DataFrame
    holdings: pd.DataFrame
    trades: pd.DataFrame


def _digest(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def _json(value: dict) -> bytes:
    return (
        json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode()


def _inside(root: Path, name: str) -> bytes:
    path = root / name
    if not path.resolve().is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError(f"Missing or escaping replay file: {name}")
    if path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError(f"Replay file exceeds 64 MiB: {name}")
    return path.read_bytes()


def prepare_request(bundle_path: Path, output: Path) -> tuple[RunBundle, Path]:
    """Snapshot a fully validated bundle and generate a new native request.

    The snapshot is validated again to reject changes while copying. Its full
    estimator/provenance inputs remain available for subsequent result loading.
    """
    original = load_run_bundle(bundle_path)
    output.mkdir(parents=True, exist_ok=False)
    snapshot = output / "bundle"
    snapshot.mkdir()
    files = ["manifest.json", *original.manifest["sha256"]]
    for name in files:
        destination = snapshot / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(_inside(bundle_path, name))
    bundle = load_run_bundle(snapshot)
    if bundle.manifest != original.manifest:
        raise ValueError("Bundle changed during replay preparation")
    native = output / "input"
    native.mkdir()
    hashes = {}
    for name, source in (
        ("returns.csv", snapshot / "returns.csv"),
        ("targets.csv", snapshot / "targets.csv"),
        ("bundle-manifest.json", snapshot / "manifest.json"),
    ):
        contents = source.read_bytes()
        (native / name).write_bytes(contents)
        hashes[name] = _digest(contents)
    manifest = bundle.manifest
    sessions = [manifest["valuation_start_session"]]
    for session in bundle.returns.index:
        sessions.append(str(session.date()))
    request = {
        "schema_version": 1,
        "kind": "portfolio-replay-request",
        "run_id": manifest["run_id"],
        "assets": manifest["assets"],
        "sessions": sessions,
        "calendar": manifest["calendar"],
        "initial_capital": manifest["initial_capital"],
        "cost_bps_per_side": manifest["cost_bps_per_side"],
        "max_weight": manifest["max_weight"],
        "source_manifest_sha256": hashes["bundle-manifest.json"],
        "source_configuration_sha256": manifest["configuration_sha256"],
        "sha256": hashes,
    }
    path = native / "replay-request.json"
    path.write_bytes(_json(request))
    return bundle, path


def run_cpp(
    bundle_path: Path, *, executable: Path, output: Path, timeout: float = 60
) -> ReplayResult:
    """Run the native engine and reject any failed, partial or invalid output."""
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Replay timeout must be finite and positive")
    executable = executable.resolve(strict=True)
    executable_hash = _digest(executable.read_bytes())
    _, request = prepare_request(bundle_path, output)
    invocation = {
        "schema_version": 1,
        "executable": str(executable),
        "executable_sha256": executable_hash,
        "request_sha256": _digest(request.read_bytes()),
        "timeout_seconds": timeout,
        "returncode": None,
    }
    (output / "invocation.json").write_bytes(_json(invocation))
    try:
        process = subprocess.run(
            [
                str(executable),
                "--request",
                str(request.resolve()),
                "--output",
                str((output / "results").resolve()),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=timeout,
        )
        (output / "stdout.txt").write_text(process.stdout)
        (output / "stderr.txt").write_text(process.stderr)
        invocation["returncode"] = process.returncode
        (output / "invocation.json").write_bytes(_json(invocation))
        if _digest(executable.read_bytes()) != executable_hash:
            raise ValueError("Engine executable changed during replay")
        return load_cpp_result(output)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        (output / "failure.json").write_bytes(
            _json(
                {
                    "error": f"{type(error).__name__}: {error}",
                }
            )
        )
        if isinstance(error, subprocess.CalledProcessError):
            (output / "stdout.txt").write_text(error.stdout or "")
            (output / "stderr.txt").write_text(error.stderr or "")
        raise ValueError(
            f"C++ replay failed; diagnostics retained at {output}: {error}"
        ) from error


def _table(contents: bytes, columns: list[str]) -> pd.DataFrame:
    rows = list(
        csv.reader(io.StringIO(contents.decode("utf-8"), newline=""), strict=True)
    )
    if not rows or rows[0] != columns:
        raise ValueError("Unexpected replay CSV header")
    restored = []
    for row in rows[1:]:
        if len(row) != len(columns):
            raise ValueError("Incomplete replay CSV row")
        record = {}
        for column, value in zip(columns, row, strict=True):
            if column.endswith("session"):
                session = pd.Timestamp(value)
                if (
                    pd.isna(session)
                    or str(session.date()) != value
                    or session.tz is not None
                ):
                    raise ValueError("Invalid replay session label")
                record[column] = session
            elif column == "asset_id":
                record[column] = value
            else:
                parsed = float(value)
                if not math.isfinite(parsed):
                    raise ValueError("Nonfinite replay output")
                record[column] = parsed
        restored.append(record)
    return pd.DataFrame(restored, columns=columns)


def _close(actual: float, expected: float, description: str) -> None:
    tolerance = 1e-8 + 1e-10 * max(abs(actual), abs(expected))
    if (
        not math.isfinite(actual)
        or not math.isfinite(expected)
        or abs(actual - expected) > tolerance
    ):
        raise ValueError(f"Replay reconciliation failed: {description}")


def _reconcile(bundle: RunBundle, result: ReplayResult) -> None:
    assets = bundle.manifest["assets"]
    sessions = bundle.returns.index
    if result.equity["session"].tolist() != sessions.tolist():
        raise ValueError("Replay equity sessions differ from the complete input")
    holding_order = []
    for session in sessions:
        for asset in assets:
            holding_order.append((session, asset))
    if (
        list(zip(result.holdings["session"], result.holdings["asset_id"], strict=True))
        != holding_order
    ):
        raise ValueError("Replay holdings asset/session order is incomplete")
    trade_order = []
    for signal, execution in zip(
        bundle.targets.index, bundle.execution_sessions, strict=True
    ):
        for asset in assets:
            trade_order.append((signal, execution, asset))
    actual_order = list(
        zip(
            result.trades["signal_session"],
            result.trades["execution_session"],
            result.trades["asset_id"],
            strict=True,
        )
    )
    if actual_order != trade_order:
        raise ValueError("Replay trade signal/execution/asset order is incomplete")
    executions = {}
    for index, execution in enumerate(bundle.execution_sessions):
        executions[execution] = index
    previous_exposures = np.zeros(len(assets))
    previous_cash = float(bundle.manifest["initial_capital"])
    previous_equity = previous_cash
    rate = bundle.manifest["cost_bps_per_side"] / 10000
    for position, session in enumerate(sessions):
        row = result.equity.iloc[position]
        held = result.holdings.iloc[
            position * len(assets) : (position + 1) * len(assets)
        ]
        exposures = held["exposure"].to_numpy(dtype=float)
        before = previous_exposures * (1 + bundle.returns.iloc[position].to_numpy())
        pre_equity = math.fsum([previous_cash, *before])
        _close(row["equity_before_trades"], pre_equity, f"{session}: pre-equity")
        post_equity = row["equity_after_trades"]
        if pre_equity <= 0 or post_equity <= 0:
            raise ValueError("Replay equity must remain positive")
        fees = 0.0
        gross = 0.0
        cash = previous_cash
        if session in executions:
            signal_index = executions[session]
            trades = result.trades.iloc[
                signal_index * len(assets) : (signal_index + 1) * len(assets)
            ]
            amounts = []
            allocated = []
            targets = bundle.targets.iloc[signal_index].to_numpy()
            for index in range(len(assets)):
                trade = trades.iloc[index]
                amount = exposures[index] - before[index]
                fee = abs(amount) * rate
                _close(trade["pre_exposure"], before[index], "pre-trade exposure")
                _close(trade["post_exposure"], exposures[index], "post-trade exposure")
                _close(trade["signed_traded_notional"], amount, "signed notional")
                _close(trade["allocated_cost"], fee, "allocated fee")
                if abs(exposures[index] / post_equity - targets[index]) > 1e-8:
                    raise ValueError("Replay post-trade weight differs from target")
                amounts.append(amount)
                allocated.append(fee)
            fees = math.fsum(allocated)
            gross = math.fsum(abs(amount) for amount in amounts)
            cash = math.fsum(
                [
                    previous_cash,
                    *(-value for value in amounts),
                    *(-value for value in allocated),
                ]
            )
        else:
            for actual, expected in zip(exposures, before, strict=True):
                _close(actual, expected, "Unscheduled exposure change")
        _close(row["costs"], fees, "daily fees")
        _close(row["gross_traded_notional"], gross, "daily gross notional")
        _close(row["cash"], cash, "cash continuity")
        _close(post_equity, pre_equity - fees, "equity less fees")
        _close(post_equity, math.fsum([cash, *exposures]), "cash plus exposures")
        _close(row["net_daily_return"], post_equity / previous_equity - 1, "net return")
        for actual, expected in zip(
            held["weight"], exposures / post_equity, strict=True
        ):
            if abs(actual - expected) > 1e-8:
                raise ValueError("Replay realized weight differs from exposure")
        allowance = 1e-8 + 1e-8 * post_equity
        if (exposures < -allowance).any() or cash < -allowance:
            raise ValueError("Material negative replay exposure/cash")
        previous_exposures = exposures
        previous_cash = cash
        previous_equity = post_equity


def load_cpp_result(directory: Path) -> ReplayResult:
    """Verify request/bundle/result hashes, complete status and accounting."""
    try:
        if (directory / "failure.json").exists():
            raise ValueError("Replay invocation previously failed")
        bundle = load_run_bundle(directory / "bundle")
        native = directory / "input"
        request_bytes = _inside(native, "replay-request.json")
        request = _read_json(request_bytes)
        invocation = _read_json(_inside(directory, "invocation.json"))
        _fields(
            invocation,
            {
                "schema_version",
                "executable",
                "executable_sha256",
                "request_sha256",
                "timeout_seconds",
                "returncode",
            },
            "Replay invocation",
        )
        if (
            type(invocation["schema_version"]) is not int
            or invocation["schema_version"] != 1
        ):
            raise ValueError("Unsupported replay invocation schema")
        _text(invocation["executable"], "executable identity")
        _checksum(invocation["executable_sha256"], "executable_sha256")
        _checksum(invocation["request_sha256"], "request_sha256")
        if _number(invocation["timeout_seconds"], "timeout_seconds") <= 0:
            raise ValueError("Invalid invocation timeout")
        if (
            type(invocation.get("returncode")) is not int
            or invocation["returncode"] != 0
        ):
            raise ValueError("Replay invocation did not complete successfully")
        if invocation["request_sha256"] != _digest(request_bytes):
            raise ValueError("Invocation request checksum mismatch")
        expected_request = {
            "schema_version": 1,
            "kind": "portfolio-replay-request",
            "run_id": bundle.manifest["run_id"],
            "assets": bundle.manifest["assets"],
            "sessions": [bundle.manifest["valuation_start_session"]],
            "calendar": bundle.manifest["calendar"],
            "initial_capital": bundle.manifest["initial_capital"],
            "cost_bps_per_side": bundle.manifest["cost_bps_per_side"],
            "max_weight": bundle.manifest["max_weight"],
            "source_manifest_sha256": _digest(
                _inside(directory / "bundle", "manifest.json")
            ),
            "source_configuration_sha256": bundle.manifest["configuration_sha256"],
            "sha256": {},
        }
        for session in bundle.returns.index:
            expected_request["sessions"].append(str(session.date()))
        for name, original in (
            ("returns.csv", "returns.csv"),
            ("targets.csv", "targets.csv"),
            ("bundle-manifest.json", "manifest.json"),
        ):
            contents = _inside(native, name)
            if contents != _inside(directory / "bundle", original):
                raise ValueError(
                    "Native request differs from validated bundle snapshot"
                )
            expected_request["sha256"][name] = _digest(contents)
        if request != expected_request:
            raise ValueError(
                "Native request configuration differs from validated bundle"
            )
        results = directory / "results"
        status = _read_json(_inside(results, "status.json"))
        fields = {
            "schema_version",
            "kind",
            "success",
            "error",
            "error_code",
            "processed_sessions",
            "request_sha256",
            "run_id",
            "source_manifest_sha256",
            "sha256",
            "engine_version",
            "compiler",
            "build_type",
            "engine_source_sha256",
        }
        if (
            set(status) != fields
            or type(status["schema_version"]) is not int
            or status["schema_version"] != 1
        ):
            raise ValueError("Unsupported replay result schema/fields")
        if (
            status["kind"] != "portfolio-replay-result"
            or status["success"] is not True
            or status["error"] is not None
            or status["error_code"] is not None
        ):
            raise ValueError("C++ result is failed or incomplete")
        if (
            status["request_sha256"] != _digest(request_bytes)
            or status["run_id"] != bundle.manifest["run_id"]
            or status["source_manifest_sha256"]
            != expected_request["source_manifest_sha256"]
            or type(status["processed_sessions"]) is not int
            or status["processed_sessions"] != len(bundle.returns)
        ):
            raise ValueError("Replay status identity/count mismatch")
        for field in (
            "engine_version",
            "compiler",
            "build_type",
            "engine_source_sha256",
        ):
            if not isinstance(status[field], str) or not status[field]:
                raise ValueError("Missing engine build identity")
        _checksum(status["engine_source_sha256"], "engine_source_sha256")
        if set(status["sha256"]) != set(TABLE_COLUMNS):
            raise ValueError("Incomplete output checksum inventory")
        tables = {}
        for name, columns in TABLE_COLUMNS.items():
            contents = _inside(results, name)
            if _digest(contents) != status["sha256"][name]:
                raise ValueError(f"Replay checksum mismatch: {name}")
            tables[name] = _table(contents, columns)
        result = ReplayResult(
            directory,
            status,
            tables["equity.csv"],
            tables["holdings.csv"],
            tables["trades.csv"],
        )
        _reconcile(bundle, result)
        return result
    except (
        KeyError,
        TypeError,
        OSError,
        csv.Error,
        UnicodeError,
        OverflowError,
    ) as error:
        raise ValueError(f"Invalid C++ replay result: {error}") from error
