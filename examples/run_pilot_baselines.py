"""Staged exploratory Phase 3 experiment using the tests-only accounting oracle.

Run from the repository root. Declare before acquiring data; run and verify are
offline. Existing outputs are never replaced. This is not a production simulator.
"""

import argparse
import hashlib
import json
import subprocess
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.request import Request

import numpy as np
import pandas as pd

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.data.market_pilot import (
    _fetch,
    _read_response,
    parse_yahoo_screening,
    yahoo_url,
)
from portfolio_lab.data.preparation import calculate_returns
from portfolio_lab.data.screening import HistoryRequest, screening_sessions
from portfolio_lab.research.comparison import baseline_metrics
from portfolio_lab.research.pilot import (
    PilotSelection,
    audit_pilot_evaluation,
    load_pilot_snapshot,
)
from portfolio_lab.research.walk_forward import generate_target_schedule
from portfolio_lab.run_bundle import RunSettings, load_run_bundle, write_run_bundle
from tests.reference_replay import ReferenceReplay, replay_bundle


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n")


def validate_protocol(protocol: dict, pilot: PilotSelection) -> None:
    """Reject altered membership, holdout overlap or different baseline settings."""
    if protocol["pilot_manifest_sha256"] != digest(
        Path(protocol["pilot"]) / "metadata.json"
    ) or protocol["selected_ids"] != list(pilot.selected_ids):
        raise ValueError("Protocol differs from the frozen pilot")
    if len(pilot.selected_ids) != 30:
        raise ValueError("Phase 3 requires the frozen 30 securities")
    decision = date.fromisoformat(protocol["valuation_session"])
    if decision != pilot.config.decision_session:
        raise ValueError("Valuation session differs from pilot decision")
    training = screening_sessions(decision, protocol["calendar"])
    if str(training[0].date()) != protocol["training_start"]:
        raise ValueError("Training start must supply exactly 252 initial returns")
    first = date.fromisoformat(protocol["first_evaluation_session"])
    last = date.fromisoformat(protocol["last_evaluation_session"])
    end = date.fromisoformat(protocol["end_exclusive"])
    sessions = trading_sessions(decision, end, protocol["calendar"])
    if first != sessions[1].date() or last != sessions[-1].date():
        raise ValueError("Evaluation boundaries must be consecutive exchange sessions")
    if end != last + timedelta(days=1):
        raise ValueError("End must immediately follow the last evaluation date")
    holdout = protocol["holdout"]
    if last >= date.fromisoformat(holdout["start_session"]) or end > date(2025, 1, 1):
        raise ValueError("Acquisition/evaluation would touch the reserved holdout")
    if (
        protocol["strategies"] != ["equal_weight", "ledoit_wolf", "sample"]
        or protocol["cost_bps_per_side"] != [0.0, 10.0]
        or protocol["max_weight"] != 1.0
        or protocol["training_returns"] != 252
        or protocol["calendar"] != "XNYS"
        or protocol["currency"] != "USD"
        or protocol["initial_capital"] != 100000.0
    ):
        raise ValueError("Protocol differs from the declared Phase 3 baselines")
    acquisition = protocol["acquisition"]
    if (
        acquisition["max_requests"] != 30
        or acquisition["automatic_retries"] != 0
        or acquisition["interval_seconds"] < 0.25
        or acquisition["timeout_seconds"] != 30
    ):
        raise ValueError("Unsupported acquisition limits")


def declare(config: Path, pilot_path: Path, run: Path) -> None:
    pilot = load_pilot_snapshot(pilot_path)
    protocol = json.loads(config.read_bytes())
    protocol.update(
        declared_at_utc=datetime.now(UTC).isoformat(),
        pilot=str(pilot_path),
        pilot_manifest_sha256=digest(pilot_path / "metadata.json"),
        selected_ids=list(pilot.selected_ids),
    )
    validate_protocol(protocol, pilot)
    run.mkdir(parents=True, exist_ok=False)
    save_json(run / "protocol.json", protocol)


def records_by_id(pilot: PilotSelection) -> dict:
    records = {}
    for row in pilot.candidates:
        if row["selected"]:
            records[row["candidate_id"]] = row
    return records


def request_for(protocol: dict, row: dict) -> HistoryRequest:
    return HistoryRequest(
        row["candidate_id"],
        row["provider_symbol"],
        date.fromisoformat(protocol["training_start"]),
        date.fromisoformat(protocol["end_exclusive"]),
        protocol["currency"],
        protocol["calendar"],
    )


def read_history(protocol: dict, row: dict, path: Path) -> pd.Series:
    request = request_for(protocol, row)
    raw, metadata = _read_response(path)
    if metadata["error"] or metadata["url"] != yahoo_url(request):
        raise ValueError(f"Unsuccessful or mismatched request: {path}")
    exchange = row["directory_record"]["exchange_code"]
    history = parse_yahoo_screening(
        raw,
        request,
        datetime.fromisoformat(metadata["retrieved_at_utc"]),
        exchange_mic="XNYS" if exchange == "N" else "XNAS",
    )
    if history.currency != protocol["currency"]:
        raise ValueError("History currency differs from declared USD")
    prices = history.observations["adjusted_close"]
    expected = trading_sessions(
        request.start_inclusive, request.end_exclusive, request.calendar
    )
    if not prices.index.equals(expected):
        raise ValueError("Incomplete training/evaluation history; no substitutions")
    calculate_returns(prices.to_frame(), calendar=request.calendar)
    return prices


def acquire(protocol_path: Path, cache: Path, pilot: PilotSelection) -> None:
    protocol = json.loads(protocol_path.read_bytes())
    validate_protocol(protocol, pilot)
    cache.mkdir(parents=True, exist_ok=True)
    plan = {"protocol_sha256": digest(protocol_path)}
    plan_path = cache / "plan.json"
    if plan_path.exists() and json.loads(plan_path.read_bytes()) != plan:
        raise ValueError("Cache belongs to a different protocol")
    if not plan_path.exists():
        save_json(plan_path, plan)
    if (cache / "acquisition-audit.json").exists():
        raise FileExistsError(
            "Acquisition already finalized; retained responses unchanged"
        )
    records = records_by_id(pilot)
    audits = []
    last_started = None
    for index, identity in enumerate(protocol["selected_ids"]):
        row = records[identity]
        request = request_for(protocol, row)
        path = cache / f"{index:03d}"
        if not path.exists():
            if last_started is not None:
                delay = protocol["acquisition"]["interval_seconds"] - (
                    time.monotonic() - last_started
                )
                if delay > 0:
                    time.sleep(delay)
            last_started = time.monotonic()
            _fetch(
                Request(yahoo_url(request), headers={"User-Agent": "Mozilla/5.0"}), path
            )
        error = None
        try:
            read_history(protocol, row, path)
        except (KeyError, TypeError, ValueError, OSError) as failure:
            error = f"{type(failure).__name__}: {failure}"
        audits.append({"candidate_id": identity, "error": error})
        print(
            f"{index + 1}/30 {request.provider_symbol}: {error or 'verified'}",
            flush=True,
        )
    save_json(cache / "acquisition-audit.json", {"candidates": audits})
    if any(row["error"] for row in audits):
        raise ValueError(
            "Acquisition failed; all failures retained; no partial experiment"
        )


def read_panel(protocol_path: Path, cache: Path, pilot: PilotSelection) -> pd.DataFrame:
    protocol = json.loads(protocol_path.read_bytes())
    validate_protocol(protocol, pilot)
    plan = json.loads((cache / "plan.json").read_bytes())
    if plan != {"protocol_sha256": digest(protocol_path)}:
        raise ValueError("Cache protocol hash mismatch")
    audit = json.loads((cache / "acquisition-audit.json").read_bytes())
    if [row["candidate_id"] for row in audit["candidates"]] != protocol[
        "selected_ids"
    ] or any(row["error"] for row in audit["candidates"]):
        raise ValueError("Incomplete or failed acquisition audit")
    records = records_by_id(pilot)
    panel = pd.DataFrame()
    for index, identity in enumerate(protocol["selected_ids"]):
        panel[identity] = read_history(
            protocol, records[identity], cache / f"{index:03d}"
        )
    return panel


def software_record() -> tuple[dict, dict]:
    paths = list(Path("src").rglob("*.py"))
    paths.extend([Path(__file__), Path("tests/reference_replay.py"), Path("uv.lock")])
    hashes = {}
    for path in sorted(paths):
        hashes[path.as_posix()] = digest(path)
    inventory = json.dumps(hashes, sort_keys=True).encode()
    software = {
        "revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip(),
        "working_tree_dirty": bool(
            subprocess.check_output(["git", "status", "--porcelain"], text=True).strip()
        ),
        "source_sha256": hashlib.sha256(inventory).hexdigest(),
        "lockfile_sha256": digest(Path("uv.lock")),
    }
    return software, hashes


def issuer_groups(pilot: PilotSelection) -> dict[str, str]:
    groups = {}
    for identity, row in records_by_id(pilot).items():
        symbol = row["provider_symbol"]
        groups[identity] = "Alphabet" if symbol in ("GOOG", "GOOGL") else identity
    return groups


def metric_row(
    result: ReferenceReplay, pilot: PilotSelection, strategy: str, cost: float
) -> dict:
    values = baseline_metrics(
        result.equity,
        result.holdings,
        initial_capital=result.initial_capital,
        issuer_groups=issuer_groups(pilot),
    )
    return {"strategy": strategy, "cost_bps_per_side": cost, **values}


def write_report(output: Path, metrics: list[dict]) -> None:
    lines = [
        "# Phase 3: 2024 development comparison",
        "",
        "Frozen 30 securities / 29 companies; 252 sessions; 12 signals; USD100,000.",
        "Current-directory survivorship/selection bias is accepted. The tests-only",
        "Python accounting reference supplies these exploratory results. No 2025",
        "daily observations, universe changes, cap tuning or subset search were used.",
        "",
        "| Strategy | Cost bps/side | Net growth | Volatility | Max drawdown | "
        "Fees USD | Gross turnover | Max security | Max issuer |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in metrics:
        lines.append(
            f"| {row['strategy']} | {row['cost_bps_per_side']:g} | "
            f"{row['net_growth']:.2%} | {row['annualized_volatility']:.2%} | "
            f"{row['max_drawdown']:.2%} | {row['fees']:.2f} | "
            f"{row['gross_turnover']:.3f} | {row['max_realized_weight']:.2%} | "
            f"{row['max_issuer_weight']:.2%} |"
        )
    lines.extend(
        [
            "",
            "Volatility uses sample daily net returns and sqrt(252). Drawdown includes",
            "initial capital. Turnover counts purchases plus sales, including entry,",
            "without halving. Concentration uses end-of-session weights; Alphabet's",
            "two classes are combined for issuer concentration. Full HHI/effective",
            "asset metrics are in comparison.csv. No terminal liquidation is assumed.",
            "",
            "One biased development year cannot establish future performance or",
            "justify selecting a winner. Production claims still require C++ parity.",
        ]
    )
    (output / "report.md").write_text("\n".join(lines) + "\n")


def run_experiment(protocol_path: Path, cache: Path, pilot: PilotSelection) -> None:
    panel = read_panel(protocol_path, cache, pilot)
    output = protocol_path.parent / "results"
    output.mkdir(exist_ok=False)
    try:
        _run_comparison(protocol_path, cache, pilot, panel, output)
    except Exception as failure:
        save_json(
            output / "failure.json", {"error": f"{type(failure).__name__}: {failure}"}
        )
        raise


def _run_comparison(
    protocol_path: Path,
    cache: Path,
    pilot: PilotSelection,
    panel: pd.DataFrame,
    output: Path,
) -> None:
    protocol = json.loads(protocol_path.read_bytes())
    decision = protocol["valuation_session"]
    audit_pilot_evaluation(
        Path(protocol["pilot"]),
        panel.loc[decision:],
        end_session=date.fromisoformat(protocol["last_evaluation_session"]),
        output=output / "evaluation-audit",
    )
    panel.to_csv(output / "prices-with-training.csv", float_format="%.17g")
    returns = calculate_returns(panel, calendar=protocol["calendar"])
    returns.to_csv(output / "returns-with-training.csv", float_format="%.17g")
    schedule = generate_target_schedule(
        returns,
        calendar=protocol["calendar"],
        valuation_start_session=date.fromisoformat(decision),
        first_evaluation_session=date.fromisoformat(
            protocol["first_evaluation_session"]
        ),
        last_evaluation_session=date.fromisoformat(protocol["last_evaluation_session"]),
        max_weight=protocol["max_weight"],
    )
    software, source_code = software_record()
    sources = {str(protocol_path): digest(protocol_path)}
    sources[str(Path(protocol["pilot"]) / "metadata.json")] = protocol[
        "pilot_manifest_sha256"
    ]
    for path in sorted(cache.rglob("*")):
        if path.is_file():
            sources[str(path)] = digest(path)
    save_json(output / "sources.json", {"data": sources, "software": source_code})
    metrics = []
    evaluation_returns = None
    for strategy in protocol["strategies"]:
        for cost in protocol["cost_bps_per_side"]:
            name = f"{strategy}-{int(cost)}bps"
            settings = RunSettings(
                run_id=name,
                currency=protocol["currency"],
                initial_capital=protocol["initial_capital"],
                cost_bps_per_side=cost,
                provenance={
                    "description": "Frozen Phase 3 current-list development comparison",
                    "source_sha256": sources,
                    "metadata": {"protocol": protocol, "no_separate_dividends": True},
                },
                software=software,
                experiment={
                    "phase": "development",
                    "universe_policy": protocol["universe_policy"],
                    "procedure_frozen": True,
                    "holdout": protocol["holdout"],
                },
            )
            directory = output / name
            bundle = write_run_bundle(
                directory,
                returns=returns,
                schedule=schedule,
                strategy=strategy,
                settings=settings,
            )
            if evaluation_returns is None:
                evaluation_returns = bundle.returns
            else:
                pd.testing.assert_frame_equal(bundle.returns, evaluation_returns)
            result = replay_bundle(directory)
            for table in ("equity", "holdings", "trades"):
                getattr(result, table).to_csv(
                    directory / f"{table}.csv", index=False, float_format="%.17g"
                )
            metrics.append(metric_row(result, pilot, strategy, cost))
            print(f"Replayed {name}: {len(result.equity)} sessions", flush=True)
    pd.DataFrame(metrics).to_csv(
        output / "comparison.csv", index=False, float_format="%.17g"
    )
    save_json(
        output / "summary.json",
        {
            "metrics": metrics,
            "sessions": len(evaluation_returns),
            "signal_count": len(schedule.signals),
            "asset_count": len(schedule.assets),
            "limitations": protocol["limitations"],
            "universe_policy": protocol["universe_policy"],
        },
    )
    write_report(output, metrics)
    hashes = {}
    for path in sorted(output.rglob("*")):
        if path.is_file():
            hashes[path.relative_to(output).as_posix()] = digest(path)
    save_json(
        output / "result-manifest.json",
        {
            "protocol_sha256": digest(protocol_path),
            "sha256": hashes,
        },
    )


def verify(protocol_path: Path, cache: Path, pilot: PilotSelection) -> None:
    """Reparse sources, regenerate targets and replay all six saved bundles."""
    output = protocol_path.parent / "results"
    protocol = json.loads(protocol_path.read_bytes())
    manifest = json.loads((output / "result-manifest.json").read_bytes())
    if manifest["protocol_sha256"] != digest(protocol_path):
        raise ValueError("Result protocol hash mismatch")
    for filename, expected in manifest["sha256"].items():
        if digest(output / filename) != expected:
            raise ValueError(f"Result checksum mismatch: {filename}")
    sources = json.loads((output / "sources.json").read_bytes())
    for filename, expected in sources["data"].items():
        if digest(Path(filename)) != expected:
            raise ValueError(f"Source checksum mismatch: {filename}")
    for filename, expected in sources["software"].items():
        if digest(Path(filename)) != expected:
            raise ValueError(f"Software checksum mismatch: {filename}")
    panel = read_panel(protocol_path, cache, pilot)
    returns = calculate_returns(panel, calendar=protocol["calendar"])
    schedule = generate_target_schedule(
        returns,
        calendar=protocol["calendar"],
        valuation_start_session=date.fromisoformat(protocol["valuation_session"]),
        first_evaluation_session=date.fromisoformat(
            protocol["first_evaluation_session"]
        ),
        last_evaluation_session=date.fromisoformat(protocol["last_evaluation_session"]),
        max_weight=protocol["max_weight"],
    )
    expected_metrics = json.loads((output / "summary.json").read_bytes())["metrics"]
    for metric in expected_metrics:
        strategy = metric["strategy"]
        cost = metric["cost_bps_per_side"]
        directory = output / f"{strategy}-{int(cost)}bps"
        bundle = load_run_bundle(directory)
        expected_returns = returns.loc[
            protocol["first_evaluation_session"] : protocol["last_evaluation_session"]
        ].copy()
        expected_returns.index = expected_returns.index.as_unit("ns").rename("session")
        pd.testing.assert_frame_equal(
            bundle.returns, expected_returns, check_freq=False
        )
        expected_targets = []
        for signal in schedule.signals:
            if strategy == "equal_weight":
                weights = signal.equal_weight
            else:
                weights = getattr(signal, strategy).weights
            expected_targets.append(weights.to_numpy())
        np.testing.assert_allclose(
            bundle.targets, expected_targets, atol=1e-12, rtol=1e-12
        )
        assert bundle.targets.index.tolist() == [
            signal.signal_session for signal in schedule.signals
        ]
        assert bundle.execution_sessions.tolist() == [
            signal.execution_session for signal in schedule.signals
        ]
        result = replay_bundle(directory)
        for table in ("equity", "holdings", "trades"):
            expected_table = getattr(result, table)
            saved = pd.read_csv(
                directory / f"{table}.csv", float_precision="round_trip"
            )
            for column in saved:
                if column.endswith("session"):
                    saved[column] = pd.to_datetime(saved[column])
            # CSV has no dtype schema: restore the oracle's declared column
            # types, including float zero costs and nanosecond session labels.
            saved = saved.astype(expected_table.dtypes.to_dict())
            pd.testing.assert_frame_equal(saved, expected_table, check_exact=True)
        actual = metric_row(result, pilot, strategy, cost)
        if actual != metric:
            raise ValueError(f"Replayed metrics differ: {directory}")
    save_json(
        protocol_path.parent / "verification.json",
        {
            "protocol_sha256": digest(protocol_path),
            "result_manifest_sha256": digest(output / "result-manifest.json"),
            "raw_sources_reparsed": True,
            "targets_regenerated": True,
            "six_ledgers_and_metrics_reproduced": True,
        },
    )
    print("Verified sources, targets and all six complete ledgers/metrics", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stage", choices=("declare", "acquire", "run", "verify"), required=True
    )
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--pilot", type=Path)
    parser.add_argument(
        "--config", type=Path, default=Path("configs/pilot-baselines-2024.json")
    )
    arguments = parser.parse_args()
    if arguments.stage == "declare":
        if arguments.pilot is None:
            parser.error("--pilot is required for declaration")
        declare(arguments.config, arguments.pilot, arguments.run)
        return
    if arguments.cache is None:
        parser.error("--cache is required for acquire/run/verify")
    protocol_path = arguments.run / "protocol.json"
    protocol = json.loads(protocol_path.read_bytes())
    pilot = load_pilot_snapshot(Path(protocol["pilot"]))
    stages = {"acquire": acquire, "run": run_experiment, "verify": verify}
    stages[arguments.stage](protocol_path, arguments.cache, pilot)


if __name__ == "__main__":
    main()
