"""Monthly historical eligibility and subset selection through unchanged replay v1.

This adapter requires a complete fixed return panel. It does not encode missing
prelisting observations, delisting settlement, or point-in-time source discovery.
"""

import hashlib
from copy import deepcopy
from dataclasses import asdict, dataclass, is_dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.replay import ReplayResult
from portfolio_lab.research.eligibility import (
    EligibilityEvent,
    EligibilityLedger,
    EligibilitySnapshot,
    validate_held_assets,
)
from portfolio_lab.research.selection import (
    EQUAL_WEIGHT_METHOD,
    EQUAL_WEIGHT_STRATEGY,
    FULL_MIN_VARIANCE_METHOD,
    FULL_MIN_VARIANCE_STRATEGY,
    SELECTION_METHOD,
    SUBSET_STRATEGY,
    StockSelection,
    select_eligible_baseline,
    select_stock_set,
)
from portfolio_lab.research.walk_forward import TRAINING_OBSERVATIONS, _validate_returns
from portfolio_lab.run_bundle import (
    RunBundle,
    RunSettings,
    _configuration_hash,
    _csv_bytes,
    _json_bytes,
    _read_json,
    _validate_contents,
    load_run_bundle,
)


@dataclass(frozen=True)
class SelectionSignal:
    signal_session: pd.Timestamp
    execution_session: pd.Timestamp
    eligibility: EligibilitySnapshot
    selection: StockSelection


@dataclass(frozen=True)
class SelectionSchedule:
    calendar: str
    assets: tuple[str, ...]
    valuation_start_session: pd.Timestamp
    first_evaluation_session: pd.Timestamp
    last_evaluation_session: pd.Timestamp
    subset_size: int | None
    candidate_score_budget: int
    max_weight: float
    ledger: EligibilityLedger
    signals: tuple[SelectionSignal, ...]
    strategy: str = SUBSET_STRATEGY


def generate_selection_schedule(
    returns: pd.DataFrame,
    *,
    ledger: EligibilityLedger,
    calendar: str,
    valuation_start_session: date,
    first_evaluation_session: date,
    last_evaluation_session: date,
    subset_size: int | None,
    candidate_score_budget: int,
    max_weight: float = 1.0,
    strategy: str = SUBSET_STRATEGY,
) -> SelectionSchedule:
    """Select at the initial close and true XNYS month ends, executing next close.

    Every fit receives the latest 252 returns ending at its decision. Eligibility
    at execution uses only events already known at that decision. The entire
    fixed panel must be finite, complete and greater than -100%; no filling or
    candidate replacement occurs on failure. Future observations never enter fits.
    Baselines use all eligible assets and require subset_size=None and a zero
    candidate-score budget; they never reuse K or greedy-search diagnostics.
    """
    if strategy not in (
        SUBSET_STRATEGY,
        EQUAL_WEIGHT_STRATEGY,
        FULL_MIN_VARIANCE_STRATEGY,
    ):
        raise ValueError(f"Unknown selection strategy: {strategy}")
    if strategy != SUBSET_STRATEGY and (
        subset_size is not None
        or type(candidate_score_budget) is not int
        or candidate_score_budget != 0
    ):
        raise ValueError(
            "Baselines require subset_size=None and candidate_score_budget=0"
        )
    _validate_returns(returns)
    if not isinstance(ledger, EligibilityLedger):
        raise ValueError("ledger must be an EligibilityLedger")
    if calendar != "XNYS" or ledger.calendar != calendar:
        raise ValueError("Selection v1 requires a matching XNYS eligibility calendar")
    boundaries = (
        valuation_start_session,
        first_evaluation_session,
        last_evaluation_session,
    )
    if any(type(boundary) is not date for boundary in boundaries):
        raise ValueError("Schedule boundaries must be Python dates")
    valuation, first, last = [pd.Timestamp(boundary) for boundary in boundaries]
    if not valuation < first <= last:
        raise ValueError(
            "Require valuation start < first evaluation <= last evaluation"
        )
    if returns.index[0] > valuation or returns.index[-1] < last:
        raise ValueError("Return panel must cover valuation through evaluation end")
    month_end = max(last, returns.index[-1]) + pd.offsets.MonthEnd(0)
    sessions = trading_sessions(
        returns.index[0].date(), month_end.date() + timedelta(days=1), calendar
    )
    expected = sessions[
        (sessions >= returns.index[0]) & (sessions <= returns.index[-1])
    ]
    if not returns.index.equals(expected):
        raise ValueError("Return panel must contain every exchange session in order")
    for boundary in (valuation, first, last):
        if boundary not in sessions:
            raise ValueError(f"Boundary {boundary.date()} is not an exchange session")
    if sessions[sessions.get_loc(valuation) + 1] != first:
        raise ValueError("First evaluation must immediately follow valuation")
    signal_sessions = [valuation]
    month_ends = sessions.to_series().groupby(sessions.to_period("M")).last()
    for session in month_ends:
        if valuation < session < last:
            signal_sessions.append(session)
    signals = []
    for session in signal_sessions:
        execution = sessions[sessions.get_loc(session) + 1]
        position = returns.index.get_loc(session) + 1
        if position < TRAINING_OBSERVATIONS:
            raise ValueError(f"Signal {session.date()} requires 252 training returns")
        training = returns.iloc[position - TRAINING_OBSERVATIONS : position]
        eligibility = ledger.query(session.date(), execution_session=execution.date())
        unknown = set(eligibility.eligible_asset_ids).difference(returns.columns)
        if unknown:
            raise ValueError(
                f"Eligible assets absent from fixed panel: {sorted(unknown)}"
            )
        if strategy == SUBSET_STRATEGY:
            selection = select_stock_set(
                training,
                decision_session=session.date(),
                eligible_assets=eligibility.eligible_asset_ids,
                subset_size=subset_size,
                candidate_score_budget=candidate_score_budget,
                max_weight=max_weight,
            )
        else:
            selection = select_eligible_baseline(
                training,
                decision_session=session.date(),
                eligible_assets=eligibility.eligible_asset_ids,
                strategy=strategy,
                max_weight=max_weight,
            )
        signals.append(SelectionSignal(session, execution, eligibility, selection))
    return SelectionSchedule(
        calendar,
        tuple(returns.columns),
        valuation,
        first,
        last,
        subset_size,
        candidate_score_budget,
        float(max_weight),
        ledger,
        tuple(signals),
        strategy,
    )


def _record(value: Any) -> Any:
    """Convert labelled numerical diagnostics to finite, deterministic JSON."""
    if isinstance(value, pd.DataFrame):
        return {
            "assets": list(value.columns),
            "values": _record(value.to_numpy().tolist()),
        }
    if isinstance(value, pd.Series):
        return {"assets": list(value.index), "values": _record(value.tolist())}
    if isinstance(value, (pd.Timestamp, date)):
        return (
            str(value.date()) if isinstance(value, pd.Timestamp) else value.isoformat()
        )
    if is_dataclass(value):
        return _record(asdict(value))
    if isinstance(value, dict):
        return {key: _record(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_record(item) for item in value]
    if isinstance(value, (float, np.floating)) and np.isinf(value):
        return "infinite" if value > 0 else "negative_infinite"
    if isinstance(value, np.generic):
        return value.item()
    return value


def _method(strategy: str) -> str:
    methods = {
        SUBSET_STRATEGY: SELECTION_METHOD,
        EQUAL_WEIGHT_STRATEGY: EQUAL_WEIGHT_METHOD,
        FULL_MIN_VARIANCE_STRATEGY: FULL_MIN_VARIANCE_METHOD,
    }
    if strategy not in methods:
        raise ValueError(f"Unknown selection strategy: {strategy}")
    return methods[strategy]


def _strategy(method: str) -> str:
    for strategy in (
        SUBSET_STRATEGY,
        EQUAL_WEIGHT_STRATEGY,
        FULL_MIN_VARIANCE_STRATEGY,
    ):
        if _method(strategy) == method:
            return strategy
    raise ValueError(f"Unknown selection method: {method}")


def _audit(schedule: SelectionSchedule) -> dict:
    return {
        "schema_version": 1,
        "method": _method(schedule.strategy),
        "calendar": schedule.calendar,
        "assets": list(schedule.assets),
        "valuation_start_session": str(schedule.valuation_start_session.date()),
        "first_evaluation_session": str(schedule.first_evaluation_session.date()),
        "last_evaluation_session": str(schedule.last_evaluation_session.date()),
        "subset_size": schedule.subset_size,
        "candidate_score_budget": schedule.candidate_score_budget,
        "max_weight": schedule.max_weight,
        "training_observations": TRAINING_OBSERVATIONS,
        "eligibility_events": _record(schedule.ledger.events),
        "signals": _record(schedule.signals),
    }


def _hash(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def write_selection_bundle(
    schedule: SelectionSchedule,
    returns: pd.DataFrame,
    directory: Path,
    *,
    settings: RunSettings,
) -> RunBundle:
    """Reproduce selections, retain research audit, and export fixed replay v1.

    The caller supplies phase/holdout/software declarations through RunSettings.
    Selected-only covariance diagnostics stay in selection-audit.json; v1 fixed
    estimates are null, since they describe full-universe explicit targets.
    Native replay snapshots exclude this external audit: retain the source bundle.
    """
    regenerated = generate_selection_schedule(
        returns,
        ledger=schedule.ledger,
        calendar=schedule.calendar,
        valuation_start_session=schedule.valuation_start_session.date(),
        first_evaluation_session=schedule.first_evaluation_session.date(),
        last_evaluation_session=schedule.last_evaluation_session.date(),
        subset_size=schedule.subset_size,
        candidate_score_budget=schedule.candidate_score_budget,
        max_weight=schedule.max_weight,
        strategy=schedule.strategy,
    )
    audit = _json_bytes(_audit(schedule))
    if audit != _json_bytes(_audit(regenerated)):
        raise ValueError("Selection schedule does not reproduce from supplied inputs")
    evaluation = returns.loc[
        schedule.first_evaluation_session : schedule.last_evaluation_session
    ]
    return_rows = [["session", *schedule.assets]]
    for session, row in evaluation.iterrows():
        return_rows.append(
            [str(session.date()), *[format(value, ".17g") for value in row]]
        )
    contents = {"returns.csv": _csv_bytes(return_rows)}
    target_rows = [["signal_session", "asset_id", "target_weight"]]
    estimate_files = []
    for signal in schedule.signals:
        signal_date = str(signal.signal_session.date())
        for asset, weight in signal.selection.weights.items():
            target_rows.append([signal_date, asset, format(weight, ".17g")])
        filename = f"estimates/{signal_date}.json"
        estimate_files.append(filename)
        contents[filename] = _json_bytes(
            {
                "signal_session": signal_date,
                "execution_session": str(signal.execution_session.date()),
                "training_start_session": None,
                "training_observations": None,
                "covariance": None,
                "condition_number": None,
                "shrinkage": None,
                "optimizer": None,
            }
        )
    contents["targets.csv"] = _csv_bytes(target_rows)
    provenance = deepcopy(settings.provenance)
    provenance["source_sha256"]["selection-audit.json"] = _hash(audit)
    source_csv = returns.to_csv(float_format="%.17g").encode()
    provenance["source_sha256"]["selection-training-panel.csv"] = _hash(source_csv)
    provenance["metadata"]["selection"] = {
        "method": _method(schedule.strategy),
        "subset_size": schedule.subset_size,
        "candidate_score_budget": schedule.candidate_score_budget,
        "training_observations": TRAINING_OBSERVATIONS,
    }
    resolved_settings = replace(settings, provenance=provenance)
    manifest = {
        "schema_version": 1,
        **asdict(resolved_settings),
        "assets": list(schedule.assets),
        "calendar": schedule.calendar,
        "valuation_start_session": str(schedule.valuation_start_session.date()),
        "first_evaluation_session": str(schedule.first_evaluation_session.date()),
        "last_evaluation_session": str(schedule.last_evaluation_session.date()),
        "execution_lag_sessions": 1,
        "cash_daily_return": 0.0,
        "max_weight": schedule.max_weight,
        "strategy": "fixed",
        "training_observations": None,
        "signal_rule": "explicit",
        "returns_file": "returns.csv",
        "targets_file": "targets.csv",
        "estimates_files": estimate_files,
        "sha256": {name: _hash(value) for name, value in contents.items()},
    }
    manifest["configuration_sha256"] = _configuration_hash(manifest)
    bundle = _validate_contents(manifest, contents)
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "estimates").mkdir()
    for name, content in contents.items():
        (directory / name).write_bytes(content)
    (directory / "selection-audit.json").write_bytes(audit)
    (directory / "selection-training-panel.csv").write_bytes(source_csv)
    (directory / "manifest.json").write_bytes(_json_bytes(manifest))
    return bundle


def validate_selection_bundle(directory: Path) -> RunBundle:
    """Validate replay v1 plus retained research audit/panel hashes and targets."""
    bundle = load_run_bundle(directory)
    if bundle.manifest["strategy"] != "fixed":
        raise ValueError("Selection adapter requires fixed v1 explicit targets")
    provenance = bundle.manifest["provenance"]
    for name in ("selection-audit.json", "selection-training-panel.csv"):
        if _hash((directory / name).read_bytes()) != provenance["source_sha256"].get(
            name
        ):
            raise ValueError(f"Selection source checksum mismatch: {name}")
    audit = _read_json((directory / "selection-audit.json").read_bytes())
    events = []
    for record in audit["eligibility_events"]:
        event = dict(record)
        event["effective_session"] = date.fromisoformat(event["effective_session"])
        event["known_at_session"] = date.fromisoformat(event["known_at_session"])
        events.append(EligibilityEvent(**event))
    panel = pd.read_csv(
        directory / "selection-training-panel.csv",
        index_col=0,
        parse_dates=True,
        float_precision="round_trip",
    )
    regenerated = generate_selection_schedule(
        panel,
        ledger=EligibilityLedger(tuple(events), calendar=audit["calendar"]),
        calendar=audit["calendar"],
        valuation_start_session=date.fromisoformat(audit["valuation_start_session"]),
        first_evaluation_session=date.fromisoformat(audit["first_evaluation_session"]),
        last_evaluation_session=date.fromisoformat(audit["last_evaluation_session"]),
        subset_size=audit["subset_size"],
        candidate_score_budget=audit["candidate_score_budget"],
        max_weight=audit["max_weight"],
        strategy=_strategy(audit["method"]),
    )
    if _json_bytes(audit) != _json_bytes(_audit(regenerated)):
        raise ValueError("Selection audit does not reproduce from retained sources")
    expected_selection = {
        "method": audit["method"],
        "subset_size": audit["subset_size"],
        "candidate_score_budget": audit["candidate_score_budget"],
        "training_observations": audit["training_observations"],
    }
    if provenance["metadata"].get("selection") != expected_selection:
        raise ValueError("Selection procedure disagrees with bundle provenance")
    for field in (
        "calendar",
        "valuation_start_session",
        "first_evaluation_session",
        "last_evaluation_session",
        "max_weight",
    ):
        if audit[field] != bundle.manifest[field]:
            raise ValueError(f"Selection audit disagrees with bundle {field}")
    expected_returns = panel.loc[bundle.returns.index]
    if not np.array_equal(expected_returns.to_numpy(), bundle.returns.to_numpy()):
        raise ValueError("Selection retained panel disagrees with evaluation returns")
    if audit["assets"] != bundle.manifest["assets"]:
        raise ValueError("Selection audit assets disagree with bundle")
    if len(audit["signals"]) != len(bundle.targets):
        raise ValueError("Selection audit signal count disagrees with bundle")
    for signal, (session, target) in zip(
        audit["signals"], bundle.targets.iterrows(), strict=True
    ):
        weights = signal["selection"]["weights"]
        if signal["signal_session"] != str(session.date()) or weights["assets"] != list(
            target.index
        ):
            raise ValueError("Selection audit target labels disagree with bundle")
        if not np.array_equal(weights["values"], target.to_numpy()):
            raise ValueError("Selection audit targets disagree with bundle")
    return bundle


def validate_selection_replay(
    schedule: SelectionSchedule, result: ReplayResult
) -> None:
    """Reject unsupported held exits using exposures entering each interval.

    Checking only post-trade holdings could hide an impossible/free exit. The
    existing native reconciliation must succeed before this additional research
    check. Any unsafe held asset blocks accepting the experiment as valid.
    """
    previous = dict.fromkeys(schedule.assets, 0.0)
    bundle = load_run_bundle(result.directory / "bundle")
    expected_audit_hash = _hash(_json_bytes(_audit(schedule)))
    actual_audit_hash = bundle.manifest["provenance"]["source_sha256"].get(
        "selection-audit.json"
    )
    if actual_audit_hash != expected_audit_hash:
        raise ValueError("Replay bundle does not identify this selection schedule")
    returns = bundle.returns
    for session, row in returns.iterrows():
        trades = result.trades[result.trades["execution_session"] == session]
        trading_assets = []
        for trade in trades.itertuples():
            if trade.signed_traded_notional != 0:
                trading_assets.append(trade.asset_id)
        validate_held_assets(
            schedule.ledger,
            previous,
            row.to_dict(),
            session=session.date(),
            trading_asset_ids=trading_assets,
        )
        holdings = result.holdings[result.holdings["session"] == session]
        previous = dict(zip(holdings["asset_id"], holdings["exposure"], strict=True))
