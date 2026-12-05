"""Explicit lifecycle inputs, native invocation and algebraic ledger validation.

The native engine owns rebalancing and its fee root. Python validates state and
source evidence, snapshots inputs, and checks accounting identities afterward.
"""

import csv
import io
import math
import subprocess
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.replay import TABLE_COLUMNS as REPLAY_COLUMNS
from portfolio_lab.replay import _close, _digest, _inside, _json
from portfolio_lab.run_bundle import (
    _checksum,
    _fields,
    _number,
    _read_json,
    _session,
    _text,
)

STATES = ("prelisting", "active", "suspended", "settled")
BANKRUPTCY_POLICY = "absorbing_zero_cancel_targets"
PAYLOADS = ("observations.json", "targets.csv")
MANIFEST_FIELDS = {
    "schema_version",
    "kind",
    "run_id",
    "assets",
    "calendar",
    "currency",
    "sessions",
    "initial_states",
    "initial_capital",
    "cost_bps_per_side",
    "max_weight",
    "bankruptcy_policy",
    "synthetic_data",
    "description",
    "observations_file",
    "targets_file",
    "sha256",
    "configuration_sha256",
}
TABLE_COLUMNS = {
    "equity.csv": REPLAY_COLUMNS["equity.csv"],
    "holdings.csv": REPLAY_COLUMNS["holdings.csv"],
    "trades.csv": [*REPLAY_COLUMNS["trades.csv"], "execution_status"],
    "settlements.csv": [
        "session",
        "asset_id",
        "entering_exposure",
        "settlement_factor",
        "cash_proceeds",
        "source_ref",
    ],
}


@dataclass(frozen=True)
class LifecycleBundle:
    directory: Path
    manifest: dict
    observations: dict
    targets: pd.DataFrame
    execution_sessions: pd.DatetimeIndex


@dataclass(frozen=True)
class LifecycleResult:
    directory: Path
    status: dict
    equity: pd.DataFrame
    holdings: pd.DataFrame
    trades: pd.DataFrame
    settlements: pd.DataFrame


def _configuration_digest(manifest: dict) -> str:
    configuration = dict(manifest)
    configuration.pop("sha256", None)
    configuration.pop("configuration_sha256", None)
    return _digest(_json(configuration))


def _manifest(manifest: dict) -> pd.DatetimeIndex:
    _fields(manifest, MANIFEST_FIELDS, "Lifecycle manifest")
    if type(manifest["schema_version"]) is not int or manifest["schema_version"] != 2:
        raise ValueError("Lifecycle bundle requires schema_version 2")
    if manifest["kind"] != "portfolio-lifecycle-bundle":
        raise ValueError("Unsupported lifecycle bundle kind")
    _text(manifest["run_id"], "run_id")
    _text(manifest["description"], "description")
    if type(manifest["synthetic_data"]) is not bool:
        raise ValueError("synthetic_data must explicitly be boolean")
    if manifest["calendar"] != "XNYS" or manifest["currency"] != "USD":
        raise ValueError("Lifecycle v2 requires XNYS and USD")
    if manifest["bankruptcy_policy"] != BANKRUPTCY_POLICY:
        raise ValueError("Unsupported bankruptcy policy")
    assets = manifest["assets"]
    if not isinstance(assets, list) or not assets:
        raise ValueError("Lifecycle assets must be a nonempty ordered list")
    for asset in assets:
        _text(asset, "asset ID")
        if asset == "session" or any(ord(character) < 32 for character in asset):
            raise ValueError("Invalid lifecycle asset ID")
    if len(set(assets)) != len(assets):
        raise ValueError("Duplicate lifecycle asset ID")
    initial_states = manifest["initial_states"]
    if not isinstance(initial_states, list) or len(initial_states) != len(assets):
        raise ValueError("Initial states must cover every ordered asset")
    for state in initial_states:
        if state not in STATES:
            raise ValueError("Unknown initial lifecycle state")
    if (
        type(manifest["initial_capital"]) is int
        and manifest["initial_capital"] > 2**64 - 1
    ):
        raise ValueError(
            "Integer capital exceeds native uint64 range; use a finite float"
        )
    capital = _number(manifest["initial_capital"], "initial_capital")
    costs = _number(manifest["cost_bps_per_side"], "cost_bps_per_side")
    cap = _number(manifest["max_weight"], "max_weight")
    if capital <= 0 or not 0 <= costs < 10000:
        raise ValueError("Invalid lifecycle capital or cost rate")
    if not 0 < cap <= 1 or len(assets) * cap < 1:
        raise ValueError("Lifecycle cap is infeasible")
    labels = manifest["sessions"]
    if not isinstance(labels, list) or len(labels) < 2:
        raise ValueError("Lifecycle sessions require valuation and evaluation")
    sessions = pd.DatetimeIndex([_session(label, "session") for label in labels])
    expected = trading_sessions(
        sessions[0].date(), sessions[-1].date() + timedelta(days=1), "XNYS"
    )
    if not sessions.equals(expected):
        raise ValueError("Lifecycle sessions must be consecutive XNYS sessions")
    if (
        manifest["observations_file"] != PAYLOADS[0]
        or manifest["targets_file"] != PAYLOADS[1]
    ):
        raise ValueError("Unexpected lifecycle payload paths")
    _fields(manifest["sha256"], set(PAYLOADS), "Lifecycle payload checksums")
    for name, digest in manifest["sha256"].items():
        _checksum(digest, name)
    _checksum(manifest["configuration_sha256"], "configuration_sha256")
    if manifest["configuration_sha256"] != _configuration_digest(manifest):
        raise ValueError("Lifecycle configuration checksum mismatch")
    return sessions


def _observations(record: dict, manifest: dict) -> list[list[str]]:
    _fields(
        record, {"schema_version", "assets", "observations"}, "Lifecycle observations"
    )
    if type(record["schema_version"]) is not int or record["schema_version"] != 2:
        raise ValueError("Lifecycle observations require schema_version 2")
    if record["assets"] != manifest["assets"]:
        raise ValueError("Observation assets must match manifest order")
    rows = record["observations"]
    if not isinstance(rows, list) or len(rows) != len(manifest["sessions"]) - 1:
        raise ValueError("Observations must cover every evaluation session")
    states = [manifest["initial_states"]]
    for position, row in enumerate(rows):
        _fields(row, {"session", "values"}, "Observation row")
        if row["session"] != manifest["sessions"][position + 1]:
            raise ValueError("Observation sessions must match manifest order")
        values = row["values"]
        if not isinstance(values, list) or len(values) != len(manifest["assets"]):
            raise ValueError("Observation values must cover every ordered asset")
        current_states = []
        for index, cell in enumerate(values):
            _fields(
                cell,
                {"state", "total_return", "settlement_factor", "source_ref"},
                "Observation cell",
            )
            _text(cell["source_ref"], "source_ref")
            if any(ord(character) < 32 for character in cell["source_ref"]):
                raise ValueError(
                    "Lifecycle source_ref must be single-line without controls"
                )
            prior = states[-1][index]
            state = cell["state"]
            ordinary = cell["total_return"]
            settlement = cell["settlement_factor"]
            if state not in STATES:
                raise ValueError("Unknown lifecycle state")
            if prior == "prelisting" and state in ("prelisting", "active"):
                if ordinary is not None or settlement is not None:
                    raise ValueError(
                        "Prelisting/listing requires null return and settlement"
                    )
            elif prior in ("active", "suspended") and state in ("active", "suspended"):
                if _number(ordinary, "total_return") <= -1 or settlement is not None:
                    raise ValueError(
                        "Ordinary lifecycle return must exceed -1 with null settlement"
                    )
            elif prior in ("active", "suspended") and state == "settled":
                if ordinary is not None or _number(settlement, "settlement_factor") < 0:
                    raise ValueError(
                        "Settlement requires null return and nonnegative factor"
                    )
            elif prior == "settled" and state == "settled":
                if ordinary is not None or settlement is not None:
                    raise ValueError(
                        "Retired lifecycle ID cannot repeat settlement or returns"
                    )
            else:
                raise ValueError(
                    f"Unsupported lifecycle transition: {prior} -> {state}"
                )
            current_states.append(state)
        states.append(current_states)
    return states


def _target_csv(targets: pd.DataFrame, assets: list[str]) -> bytes:
    if not isinstance(targets, pd.DataFrame) or list(targets.columns) != assets:
        raise ValueError("Lifecycle target columns must match ordered assets")
    if not isinstance(targets.index, pd.DatetimeIndex) or targets.index.tz is not None:
        raise ValueError("Lifecycle targets require a timezone-naive DatetimeIndex")
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(["signal_session", "asset_id", "target_weight"])
    for signal, row in targets.iterrows():
        if pd.isna(signal) or signal != signal.normalize():
            raise ValueError("Target signals must be date-only sessions")
        for asset in assets:
            weight = _number(row[asset], "target_weight")
            writer.writerow([str(signal.date()), asset, format(weight, ".17g")])
    return stream.getvalue().encode()


def _targets(
    contents: bytes, manifest: dict, sessions: pd.DatetimeIndex, states: list[list[str]]
) -> tuple[pd.DataFrame, pd.DatetimeIndex]:
    rows = list(
        csv.reader(io.StringIO(contents.decode("utf-8"), newline=""), strict=True)
    )
    if not rows or rows[0] != ["signal_session", "asset_id", "target_weight"]:
        raise ValueError("Unexpected lifecycle target header")
    assets = manifest["assets"]
    rows = rows[1:]
    if not rows or len(rows) % len(assets):
        raise ValueError("Lifecycle targets require complete vectors")
    signals = []
    executions = []
    allocations = []
    for offset in range(0, len(rows), len(assets)):
        group = rows[offset : offset + len(assets)]
        if any(len(row) != 3 for row in group):
            raise ValueError("Incomplete lifecycle target row")
        signal = _session(group[0][0], "signal_session")
        if signal not in sessions[:-1] or (signals and signal <= signals[-1]):
            raise ValueError(
                "Signals must be chronological with next-session execution"
            )
        position = sessions.get_loc(signal)
        weights = []
        for index, row in enumerate(group):
            if row[0] != str(signal.date()) or row[1] != assets[index]:
                raise ValueError(
                    "Target vectors must match signal and canonical asset order"
                )
            weight = float(row[2])
            if (
                not math.isfinite(weight)
                or weight < 0
                or weight > manifest["max_weight"] + 1e-8
            ):
                raise ValueError("Invalid lifecycle target weight")
            if weight != 0 and states[position][index] != "active":
                raise ValueError("Positive targets require active assets at the signal")
            weights.append(weight)
        if abs(math.fsum(weights) - 1) > 1e-8:
            raise ValueError("Lifecycle target weights must sum to one")
        signals.append(signal)
        executions.append(sessions[position + 1])
        allocations.append(weights)
    if signals[0] != sessions[0]:
        raise ValueError("Initial deployment target is required at valuation")
    targets = pd.DataFrame(
        allocations,
        index=pd.DatetimeIndex(signals, name="signal_session"),
        columns=assets,
    )
    return targets, pd.DatetimeIndex(executions, name="execution_session")


def _validate(
    directory: Path, manifest: dict, observations: dict, target_bytes: bytes
) -> LifecycleBundle:
    sessions = _manifest(manifest)
    states = _observations(observations, manifest)
    targets, executions = _targets(target_bytes, manifest, sessions, states)
    return LifecycleBundle(directory, manifest, observations, targets, executions)


def write_lifecycle_bundle(
    directory: Path, *, manifest: dict, observations: dict, targets: pd.DataFrame
) -> LifecycleBundle:
    """Validate complete explicit inputs, then create a new version-2 bundle."""
    _fields(
        manifest,
        MANIFEST_FIELDS - {"sha256", "configuration_sha256"},
        "Caller lifecycle manifest",
    )
    # Round-trip JSON to detach mutable caller records and reject NaN/duplicates.
    saved = _read_json(_json(manifest))
    observation_bytes = _json(observations)
    observed = _read_json(observation_bytes)
    target_bytes = _target_csv(targets, saved["assets"])
    contents = {"observations.json": observation_bytes, "targets.csv": target_bytes}
    saved["sha256"] = {name: _digest(value) for name, value in contents.items()}
    saved["configuration_sha256"] = _configuration_digest(saved)
    _validate(directory, saved, observed, target_bytes)
    for content in (*contents.values(), _json(saved)):
        if len(content) > 64 * 1024 * 1024:
            raise ValueError("Lifecycle input exceeds 64 MiB")
    directory.mkdir(parents=True, exist_ok=False)
    for name, content in contents.items():
        (directory / name).write_bytes(content)
    (directory / "manifest.json").write_bytes(_json(saved))
    return load_lifecycle_bundle(directory)


def load_lifecycle_bundle(directory: Path) -> LifecycleBundle:
    """Load strict state transitions, complete targets and verified source bytes."""
    try:
        manifest = _read_json(_inside(directory, "manifest.json"))
        _manifest(manifest)
        contents = {}
        for name in PAYLOADS:
            content = _inside(directory, name)
            if _digest(content) != manifest["sha256"][name]:
                raise ValueError(f"Lifecycle checksum mismatch: {name}")
            contents[name] = content
        observations = _read_json(contents["observations.json"])
        return _validate(directory, manifest, observations, contents["targets.csv"])
    except (
        KeyError,
        TypeError,
        OSError,
        csv.Error,
        UnicodeError,
        OverflowError,
    ) as error:
        raise ValueError(f"Invalid lifecycle bundle: {error}") from error


def _request(bundle: LifecycleBundle, hashes: dict[str, str]) -> dict:
    manifest = bundle.manifest
    return {
        "schema_version": 2,
        "kind": "portfolio-replay-request",
        "run_id": manifest["run_id"],
        "assets": manifest["assets"],
        "sessions": manifest["sessions"],
        "calendar": manifest["calendar"],
        "initial_capital": manifest["initial_capital"],
        "cost_bps_per_side": manifest["cost_bps_per_side"],
        "max_weight": manifest["max_weight"],
        "initial_states": manifest["initial_states"],
        "bankruptcy_policy": manifest["bankruptcy_policy"],
        "source_manifest_sha256": hashes["bundle-manifest.json"],
        "source_configuration_sha256": manifest["configuration_sha256"],
        "sha256": hashes,
    }


def prepare_lifecycle_request(
    bundle_path: Path, output: Path
) -> tuple[LifecycleBundle, Path]:
    """Snapshot a validated lifecycle bundle and publish its native request."""
    original = load_lifecycle_bundle(bundle_path)
    output.mkdir(parents=True, exist_ok=False)
    snapshot = output / "bundle"
    snapshot.mkdir()
    for name in ("manifest.json", *PAYLOADS):
        (snapshot / name).write_bytes(_inside(bundle_path, name))
    bundle = load_lifecycle_bundle(snapshot)
    if bundle.manifest != original.manifest:
        raise ValueError("Lifecycle bundle changed during replay preparation")
    native = output / "input"
    native.mkdir()
    hashes = {}
    for name, source in (
        ("observations.json", "observations.json"),
        ("targets.csv", "targets.csv"),
        ("bundle-manifest.json", "manifest.json"),
    ):
        content = _inside(snapshot, source)
        (native / name).write_bytes(content)
        hashes[name] = _digest(content)
    path = native / "replay-request.json"
    path.write_bytes(_json(_request(bundle, hashes)))
    return bundle, path


def run_lifecycle_cpp(
    bundle_path: Path, *, executable: Path, output: Path, timeout: float = 60
) -> LifecycleResult:
    """Run native lifecycle accounting; retain failures without a Python fallback."""
    if _number(timeout, "timeout") <= 0:
        raise ValueError("Lifecycle timeout must be positive")
    executable = executable.resolve(strict=True)
    executable_hash = _digest(executable.read_bytes())
    _, request = prepare_lifecycle_request(bundle_path, output)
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
            raise ValueError("Engine executable changed during lifecycle replay")
        return load_lifecycle_result(output)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        (output / "failure.json").write_bytes(
            _json({"error": f"{type(error).__name__}: {error}"})
        )
        if isinstance(error, subprocess.CalledProcessError):
            (output / "stdout.txt").write_text(error.stdout or "")
            (output / "stderr.txt").write_text(error.stderr or "")
        raise ValueError(
            f"C++ lifecycle replay failed; diagnostics retained at {output}: {error}"
        ) from error


def _table(contents: bytes, columns: list[str]) -> pd.DataFrame:
    rows = list(
        csv.reader(io.StringIO(contents.decode("utf-8"), newline=""), strict=True)
    )
    if not rows or rows[0] != columns:
        raise ValueError("Unexpected lifecycle replay CSV header")
    records = []
    for row in rows[1:]:
        if len(row) != len(columns):
            raise ValueError("Incomplete lifecycle replay CSV row")
        record = {}
        for column, value in zip(columns, row, strict=True):
            if column.endswith("session"):
                record[column] = _session(value, column)
            elif column in ("asset_id", "execution_status", "source_ref"):
                _text(value, column)
                record[column] = value
            else:
                number = float(value)
                if not math.isfinite(number):
                    raise ValueError("Nonfinite lifecycle replay output")
                record[column] = number
        records.append(record)
    return pd.DataFrame(records, columns=columns)


def _reconcile(bundle: LifecycleBundle, result: LifecycleResult) -> None:
    """Check every lifecycle accounting identity using the native solved equity."""
    manifest = bundle.manifest
    assets = manifest["assets"]
    sessions = pd.DatetimeIndex(
        [_session(label, "session") for label in manifest["sessions"]]
    )
    evaluation = sessions[1:]
    if result.equity["session"].tolist() != evaluation.tolist():
        raise ValueError("Lifecycle equity sessions differ from complete input")
    expected_holdings = []
    for session in evaluation:
        for asset in assets:
            expected_holdings.append((session, asset))
    if (
        list(zip(result.holdings["session"], result.holdings["asset_id"], strict=True))
        != expected_holdings
    ):
        raise ValueError("Lifecycle holdings order is incomplete")
    expected_trades = []
    for signal, execution in zip(
        bundle.targets.index, bundle.execution_sessions, strict=True
    ):
        for asset in assets:
            expected_trades.append((signal, execution, asset))
    if (
        list(
            zip(
                result.trades["signal_session"],
                result.trades["execution_session"],
                result.trades["asset_id"],
                strict=True,
            )
        )
        != expected_trades
    ):
        raise ValueError("Lifecycle trade order is incomplete")
    states = _observations(bundle.observations, manifest)
    expected_settlements = []
    for position, session in enumerate(evaluation):
        for index, asset in enumerate(assets):
            if (
                states[position][index] != "settled"
                and states[position + 1][index] == "settled"
            ):
                expected_settlements.append((session, asset))
    if (
        list(
            zip(
                result.settlements["session"],
                result.settlements["asset_id"],
                strict=True,
            )
        )
        != expected_settlements
    ):
        raise ValueError("Lifecycle settlement order is incomplete")
    executions = {}
    for index, session in enumerate(bundle.execution_sessions):
        executions[session] = index
    previous_exposures = np.zeros(len(assets))
    previous_cash = float(manifest["initial_capital"])
    previous_equity = previous_cash
    rate = manifest["cost_bps_per_side"] / 10000
    settlement_position = 0
    for position, session in enumerate(evaluation):
        row = result.equity.iloc[position]
        held = result.holdings.iloc[
            position * len(assets) : (position + 1) * len(assets)
        ]
        exposures = held["exposure"].to_numpy(dtype=float)
        before = np.zeros(len(assets))
        proceeds = []
        cells = bundle.observations["observations"][position]["values"]
        for index, cell in enumerate(cells):
            prior = states[position][index]
            state = cell["state"]
            entering = previous_exposures[index]
            if prior in ("prelisting", "settled") and entering != 0:
                raise ValueError(
                    "Inactive lifecycle asset has nonzero entering exposure"
                )
            if prior in ("active", "suspended") and state == "settled":
                factor = cell["settlement_factor"]
                payout = entering * factor
                settlement = result.settlements.iloc[settlement_position]
                settlement_position += 1
                _close(
                    settlement["entering_exposure"],
                    entering,
                    "settlement entering exposure",
                )
                if settlement["settlement_factor"] != factor:
                    raise ValueError(
                        "Lifecycle settlement factor differs from observation"
                    )
                _close(settlement["cash_proceeds"], payout, "settlement cash proceeds")
                if settlement["source_ref"] != cell["source_ref"]:
                    raise ValueError(
                        "Lifecycle settlement source differs from observation"
                    )
                if (
                    settlement["entering_exposure"] < 0
                    or settlement["cash_proceeds"] < 0
                ):
                    raise ValueError("Negative lifecycle settlement exposure/proceeds")
                # A zero payout or zero entering exposure is an exact event,
                # not permission to retain a positive rounded residual.
                if payout == 0 and settlement["cash_proceeds"] != 0:
                    raise ValueError("Zero settlement must have exactly zero proceeds")
                proceeds.append(payout)
            elif prior in ("active", "suspended"):
                before[index] = entering * (1 + cell["total_return"])
            if state in ("prelisting", "settled") and exposures[index] != 0:
                raise ValueError("Inactive lifecycle asset has nonzero exposure")
        marked_cash = math.fsum([previous_cash, *proceeds])
        pre_equity = math.fsum([marked_cash, *before])
        if not math.isfinite(pre_equity) or pre_equity < 0:
            raise ValueError("Lifecycle equity must be finite and nonnegative")
        if row["equity_before_trades"] < 0 or (
            pre_equity > 0 and row["equity_before_trades"] == 0
        ):
            raise ValueError(
                "Lifecycle reported pre-equity must match funded/zero state"
            )
        _close(row["equity_before_trades"], pre_equity, "lifecycle pre-equity")
        post_equity = row["equity_after_trades"]
        if post_equity < 0:
            raise ValueError("Negative lifecycle post-equity")
        fees = 0.0
        gross = 0.0
        cash = marked_cash
        bankrupt = pre_equity == 0
        if previous_equity == 0 and not bankrupt:
            raise ValueError("Absorbing bankruptcy cannot receive new capital")
        if bankrupt:
            if (
                post_equity != 0
                or row["equity_before_trades"] != 0
                or row["cash"] != 0
                or any(exposures != 0)
                or any(held["weight"] != 0)
            ):
                raise ValueError(
                    "Bankrupt lifecycle balances and weights must be exactly zero"
                )
        elif post_equity <= 0:
            raise ValueError("Funded lifecycle rebalance must retain positive equity")
        if session in executions:
            signal_index = executions[session]
            trades = result.trades.iloc[
                signal_index * len(assets) : (signal_index + 1) * len(assets)
            ]
            targets = bundle.targets.iloc[signal_index].to_numpy(dtype=float)
            amounts = []
            allocated = []
            for index, trade in enumerate(trades.itertuples(index=False)):
                expected_status = "bankrupt_cancelled" if bankrupt else "filled"
                if trade.execution_status != expected_status:
                    raise ValueError(
                        "Lifecycle execution status disagrees with bankruptcy"
                    )
                amount = exposures[index] - before[index]
                fee = abs(amount) * rate
                if (
                    not bankrupt
                    and targets[index] > 0
                    and states[position + 1][index] != "active"
                ):
                    raise ValueError(
                        "Funded positive target requires active execution state"
                    )
                if states[position + 1][index] == "suspended" and (
                    amount != 0 or trade.signed_traded_notional != 0
                ):
                    raise ValueError("Lifecycle replay cannot trade a suspended asset")
                _close(
                    trade.pre_exposure, before[index], "lifecycle pre-trade exposure"
                )
                _close(
                    trade.post_exposure,
                    exposures[index],
                    "lifecycle post-trade exposure",
                )
                _close(
                    trade.signed_traded_notional, amount, "lifecycle signed notional"
                )
                _close(trade.allocated_cost, fee, "lifecycle allocated fee")
                if trade.allocated_cost < 0:
                    raise ValueError("Negative lifecycle allocated fee")
                if bankrupt and any(
                    value != 0
                    for value in (
                        trade.pre_exposure,
                        trade.post_exposure,
                        trade.signed_traded_notional,
                        trade.allocated_cost,
                    )
                ):
                    raise ValueError("Cancelled bankrupt trades must be exactly zero")
                if (
                    not bankrupt
                    and abs(exposures[index] / post_equity - targets[index]) > 1e-8
                ):
                    raise ValueError("Lifecycle post-trade weights differ from targets")
                amounts.append(amount)
                allocated.append(fee)
            fees = math.fsum(allocated)
            gross = math.fsum(abs(amount) for amount in amounts)
            cashflow_cash = math.fsum(
                [
                    marked_cash,
                    *(-amount for amount in amounts),
                    *(-fee for fee in allocated),
                ]
            )
            # An exactly invested target has exactly zero budget cash. This is
            # not clipping a fee-root residual or adding roundoff capital.
            cash = (1 - math.fsum(targets)) * post_equity
            # Only this subtraction-heavy cashflow/root check includes the
            # declared pre-equity root-error allowance. Other ledger checks
            # retain the ordinary currency tolerance.
            cashflow_tolerance = (
                1e-8 + 1e-10 * max(abs(cash), abs(cashflow_cash)) + 2e-14 * pre_equity
            )
            if (
                not math.isfinite(cashflow_cash)
                or abs(cash - cashflow_cash) > cashflow_tolerance
            ):
                raise ValueError("Lifecycle budget cash differs from actual cashflows")
            if math.fsum(targets) == 1 and row["cash"] != 0:
                raise ValueError(
                    "Fully invested lifecycle targets require exactly zero cash"
                )
        else:
            for actual, expected in zip(exposures, before, strict=True):
                _close(actual, expected, "Unscheduled lifecycle exposure change")
        if row["costs"] < 0 or row["gross_traded_notional"] < 0:
            raise ValueError("Negative lifecycle fee or traded notional")
        if bankrupt and (row["costs"] != 0 or row["gross_traded_notional"] != 0):
            raise ValueError("Bankruptcy cannot produce fees or traded notional")
        _close(row["costs"], fees, "lifecycle daily fees")
        _close(row["gross_traded_notional"], gross, "lifecycle daily gross notional")
        _close(row["cash"], cash, "lifecycle cash continuity")
        _close(post_equity, pre_equity - fees, "lifecycle equity less fees")
        _close(
            post_equity,
            math.fsum([row["cash"], *exposures]),
            "lifecycle cash plus exposures",
        )
        expected_return = (
            post_equity / previous_equity - 1 if previous_equity > 0 else 0.0
        )
        _close(row["net_daily_return"], expected_return, "lifecycle net return")
        if bankrupt and row["net_daily_return"] != expected_return:
            raise ValueError("Bankrupt lifecycle return must use the exact convention")
        if not bankrupt:
            for actual, expected in zip(
                held["weight"], exposures / post_equity, strict=True
            ):
                if abs(actual - expected) > 1e-8:
                    raise ValueError("Lifecycle realized weight differs from exposure")
        allowance = 1e-8 + 1e-8 * post_equity
        if any(exposures < -allowance) or row["cash"] < -allowance:
            raise ValueError("Material negative lifecycle exposure/cash")
        previous_exposures = exposures
        previous_cash = row["cash"]
        previous_equity = post_equity


def load_lifecycle_result(directory: Path) -> LifecycleResult:
    """Verify saved native identities and all four ledgers without a simulation."""
    try:
        if (directory / "failure.json").exists():
            raise ValueError("Lifecycle replay invocation previously failed")
        bundle = load_lifecycle_bundle(directory / "bundle")
        native = directory / "input"
        request_bytes = _inside(native, "replay-request.json")
        request = _read_json(request_bytes)
        hashes = {}
        for name, original in (
            ("observations.json", "observations.json"),
            ("targets.csv", "targets.csv"),
            ("bundle-manifest.json", "manifest.json"),
        ):
            content = _inside(native, name)
            if content != _inside(directory / "bundle", original):
                raise ValueError(
                    "Lifecycle native input differs from validated bundle snapshot"
                )
            hashes[name] = _digest(content)
        expected_request = _request(bundle, hashes)
        if _json(request) != _json(expected_request):
            raise ValueError("Lifecycle native request differs from validated bundle")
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
            "Lifecycle invocation",
        )
        if (
            type(invocation["schema_version"]) is not int
            or invocation["schema_version"] != 1
        ):
            raise ValueError("Unsupported lifecycle invocation schema")
        _text(invocation["executable"], "executable identity")
        _checksum(invocation["executable_sha256"], "executable_sha256")
        if invocation["request_sha256"] != _digest(request_bytes):
            raise ValueError("Lifecycle invocation request checksum mismatch")
        if _number(invocation["timeout_seconds"], "timeout_seconds") <= 0:
            raise ValueError("Invalid lifecycle invocation timeout")
        if type(invocation["returncode"]) is not int or invocation["returncode"] != 0:
            raise ValueError("Lifecycle invocation did not complete successfully")
        results = directory / "results"
        status = _read_json(_inside(results, "status.json"))
        _fields(
            status,
            {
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
            },
            "Lifecycle result status",
        )
        if type(status["schema_version"]) is not int or status["schema_version"] != 2:
            raise ValueError("Unsupported lifecycle result schema")
        if (
            status["kind"] != "portfolio-replay-result"
            or status["success"] is not True
            or status["error"] is not None
            or status["error_code"] is not None
        ):
            raise ValueError("Lifecycle result is failed or incomplete")
        if (
            status["request_sha256"] != _digest(request_bytes)
            or status["run_id"] != bundle.manifest["run_id"]
            or status["source_manifest_sha256"] != hashes["bundle-manifest.json"]
            or type(status["processed_sessions"]) is not int
            or status["processed_sessions"] != len(bundle.manifest["sessions"]) - 1
        ):
            raise ValueError("Lifecycle result identity/count mismatch")
        for field in (
            "engine_version",
            "compiler",
            "build_type",
            "engine_source_sha256",
        ):
            _text(status[field], field)
        _checksum(status["engine_source_sha256"], "engine_source_sha256")
        _fields(
            status["sha256"], set(TABLE_COLUMNS), "Lifecycle output checksum inventory"
        )
        tables = {}
        for name, columns in TABLE_COLUMNS.items():
            content = _inside(results, name)
            _checksum(status["sha256"][name], name)
            if _digest(content) != status["sha256"][name]:
                raise ValueError(f"Lifecycle replay checksum mismatch: {name}")
            tables[name] = _table(content, columns)
        result = LifecycleResult(
            directory,
            status,
            tables["equity.csv"],
            tables["holdings.csv"],
            tables["trades.csv"],
            tables["settlements.csv"],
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
        raise ValueError(f"Invalid lifecycle replay result: {error}") from error
