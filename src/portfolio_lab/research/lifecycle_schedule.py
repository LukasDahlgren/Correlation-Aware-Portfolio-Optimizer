"""Decision-known research on explicit ragged histories, exported to replay v2.

Null lifecycle intervals stay unavailable. The complete source history and the
research audit remain outside the native accounting snapshot and must be retained.
"""

import math
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.lifecycle import (
    BANKRUPTCY_POLICY,
    STATES,
    LifecycleBundle,
    LifecycleResult,
    _observations,
    load_lifecycle_bundle,
    load_lifecycle_result,
    write_lifecycle_bundle,
)
from portfolio_lab.replay import _inside
from portfolio_lab.research.eligibility import (
    EligibilityEvent,
    EligibilityLedger,
    EligibilitySnapshot,
    HeldAssetSafetyError,
)
from portfolio_lab.research.selection import (
    EQUAL_WEIGHT_STRATEGY,
    FULL_MIN_VARIANCE_STRATEGY,
    SUBSET_STRATEGY,
    TRAINING_OBSERVATIONS,
    StockSelection,
    select_eligible_baseline,
    select_stock_set,
)
from portfolio_lab.research.selection_schedule import _method, _record
from portfolio_lab.run_bundle import (
    RunSettings,
    _checksum,
    _fields,
    _hash,
    _json_bytes,
    _read_json,
    _session,
    _text,
    _validate_records,
)

HISTORY_POLICY = "ordinary_252_session_close_v1"
ACCOUNTING_CONTRACT = "lifecycle_v2"
STRATEGIES = (SUBSET_STRATEGY, EQUAL_WEIGHT_STRATEGY, FULL_MIN_VARIANCE_STRATEGY)
HISTORY_FIELDS = {
    "schema_version",
    "kind",
    "calendar",
    "assets",
    "sessions",
    "initial_states",
    "observations",
    "availability_policy",
}
RESEARCH_FIELDS = {
    "schema_version",
    "kind",
    "strategy",
    "assets",
    "calendar",
    "valuation_start_session",
    "first_evaluation_session",
    "last_evaluation_session",
    "max_weight",
    "run_id",
    "currency",
    "initial_capital",
    "cost_bps_per_side",
    "provenance",
    "software",
    "experiment",
    "sha256",
}
SOURCE_FILES = ("manifest.json", "selection-audit.json", "lifecycle-history.json")


@dataclass(frozen=True)
class LifecycleHistory:
    """Validated source record; nulls are NaN only in the derived in-memory panel.

    The initial session has no preceding observation and therefore a NaN row.
    States include that initial close. Source records, not mutable pandas caches,
    are authoritative when generating and reproducing schedules.
    """

    record: dict
    sessions: pd.DatetimeIndex
    returns: pd.DataFrame
    states: tuple[tuple[str, ...], ...]
    assets: tuple[str, ...]


@dataclass(frozen=True)
class CandidateHistory:
    asset_id: str
    decision_state: str
    training_observations: int
    consecutive_observations: int
    required_observations: int
    eligible: bool
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class LifecycleSelectionSignal:
    signal_session: pd.Timestamp
    execution_session: pd.Timestamp
    eligibility: EligibilitySnapshot
    selection: StockSelection
    history_audits: tuple[CandidateHistory, ...]


@dataclass(frozen=True)
class LifecycleSelectionSchedule:
    calendar: str
    assets: tuple[str, ...]
    valuation_start_session: pd.Timestamp
    first_evaluation_session: pd.Timestamp
    last_evaluation_session: pd.Timestamp
    subset_size: int | None
    candidate_score_budget: int
    max_weight: float
    ledger: EligibilityLedger
    signals: tuple[LifecycleSelectionSignal, ...]
    strategy: str = SUBSET_STRATEGY


def load_lifecycle_history(contents: bytes) -> LifecycleHistory:
    """Validate complete XNYS source cells without fabricating return intervals."""
    if not isinstance(contents, bytes) or len(contents) > 64 * 1024 * 1024:
        raise ValueError("Lifecycle history must be bytes within 64 MiB")
    record = _read_json(contents)
    _fields(record, HISTORY_FIELDS, "Lifecycle history")
    if type(record["schema_version"]) is not int or record["schema_version"] != 1:
        raise ValueError("Lifecycle history requires schema_version 1")
    if record["kind"] != "portfolio-lifecycle-history" or record["calendar"] != "XNYS":
        raise ValueError("Lifecycle history requires its declared kind and XNYS")
    if record["availability_policy"] != HISTORY_POLICY:
        raise ValueError("Unsupported lifecycle history availability policy")
    assets = record["assets"]
    if not isinstance(assets, list) or not assets:
        raise ValueError("Lifecycle history assets must be a nonempty ordered list")
    for asset in assets:
        _text(asset, "asset ID")
        if asset == "session" or any(ord(character) < 32 for character in asset):
            raise ValueError("Invalid lifecycle history asset ID")
    if len(set(assets)) != len(assets):
        raise ValueError("Duplicate lifecycle history asset ID")
    labels = record["sessions"]
    if not isinstance(labels, list) or len(labels) < 2:
        raise ValueError("Lifecycle history requires initial and observation sessions")
    sessions = pd.DatetimeIndex(
        [_session(label, "history session") for label in labels]
    )
    expected = trading_sessions(
        sessions[0].date(), sessions[-1].date() + timedelta(days=1), "XNYS"
    )
    if not sessions.equals(expected):
        raise ValueError("Lifecycle history must contain consecutive XNYS sessions")
    initial = record["initial_states"]
    if not isinstance(initial, list) or len(initial) != len(assets):
        raise ValueError("Lifecycle history requires all ordered initial states")
    for state in initial:
        if state not in STATES:
            raise ValueError("Unknown lifecycle history initial state")
    payload = {
        "schema_version": 2,
        "assets": assets,
        "observations": record["observations"],
    }
    # This shared validator only uses sessions, assets and initial states. It
    # validates realized cells without creating cash, targets or a replay bundle.
    states = _observations(payload, record)
    values = np.full((len(sessions), len(assets)), np.nan)
    for position, observation in enumerate(record["observations"], start=1):
        for index, cell in enumerate(observation["values"]):
            if cell["total_return"] is not None:
                values[position, index] = cell["total_return"]
    returns = pd.DataFrame(values, index=sessions, columns=assets)
    return LifecycleHistory(
        record, sessions, returns, tuple(tuple(row) for row in states), tuple(assets)
    )


def _boundaries(
    history: LifecycleHistory,
    calendar: str,
    ledger: EligibilityLedger,
    valuation_start_session: date,
    first_evaluation_session: date,
    last_evaluation_session: date,
) -> tuple[pd.Timestamp, pd.Timestamp, pd.Timestamp]:
    if (
        not isinstance(ledger, EligibilityLedger)
        or ledger.calendar != calendar
        or calendar != "XNYS"
    ):
        raise ValueError(
            "Lifecycle research requires a matching XNYS eligibility ledger"
        )
    boundaries = (
        valuation_start_session,
        first_evaluation_session,
        last_evaluation_session,
    )
    if any(type(value) is not date for value in boundaries):
        raise ValueError("Lifecycle schedule boundaries must be Python dates")
    valuation, first, last = [pd.Timestamp(value) for value in boundaries]
    if not valuation < first <= last:
        raise ValueError(
            "Require valuation start < first evaluation <= last evaluation"
        )
    for boundary in (valuation, first, last):
        if boundary not in history.sessions:
            raise ValueError("Lifecycle history must cover every boundary session")
    if history.sessions[history.sessions.get_loc(valuation) + 1] != first:
        raise ValueError("First evaluation must immediately follow valuation")
    return valuation, first, last


def generate_lifecycle_schedule(
    history: LifecycleHistory,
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
) -> LifecycleSelectionSchedule:
    """Fit only active, decision-known candidates with 252 ordinary daily returns.

    Known candidates retain explicit history counts and reasons. Future-discovered
    IDs are absent from earlier candidate audits. Whole-history validation rejects
    malformed observations; unavailable intervals are never filled or repaired.
    """
    if not isinstance(history, LifecycleHistory):
        raise ValueError("history must be a validated LifecycleHistory")
    history = load_lifecycle_history(_json_bytes(history.record))
    if strategy not in STRATEGIES:
        raise ValueError(f"Unknown lifecycle selection strategy: {strategy}")
    if strategy != SUBSET_STRATEGY and (
        subset_size is not None
        or type(candidate_score_budget) is not int
        or candidate_score_budget != 0
    ):
        raise ValueError(
            "Baselines require subset_size=None and candidate_score_budget=0"
        )
    valuation, first, last = _boundaries(
        history,
        calendar,
        ledger,
        valuation_start_session,
        first_evaluation_session,
        last_evaluation_session,
    )
    calendar_end = last + pd.offsets.MonthEnd(0)
    sessions = trading_sessions(
        valuation.date(), calendar_end.date() + timedelta(days=1), calendar
    )
    month_ends = sessions.to_series().groupby(sessions.to_period("M")).last()
    decisions = [valuation]
    for session in month_ends:
        if valuation < session < last:
            decisions.append(session)
    signals = []
    for session in decisions:
        position = history.sessions.get_loc(session)
        execution = history.sessions[position + 1]
        training = history.returns.iloc[
            max(0, position - TRAINING_OBSERVATIONS + 1) : position + 1
        ]
        eligibility = ledger.query(session.date(), execution_session=execution.date())
        history_audits = []
        eligible = []
        for candidate in eligibility.audits:
            asset = candidate.asset_id
            if asset not in history.assets:
                raise ValueError(
                    f"Known candidate absent from lifecycle history: {asset}"
                )
            asset_position = history.assets.index(asset)
            state = history.states[position][asset_position]
            values = training[asset].to_numpy()
            observations = int(np.isfinite(values).sum())
            consecutive = 0
            for value in reversed(values):
                if not np.isfinite(value):
                    break
                consecutive += 1
            reasons = list(candidate.reasons)
            if state != "active":
                reasons.append(f"decision_state_{state}")
            if observations != TRAINING_OBSERVATIONS:
                reasons.append("insufficient_ordinary_training_history")
            accepted = not reasons
            if accepted:
                eligible.append(asset)
            history_audits.append(
                CandidateHistory(
                    asset,
                    state,
                    observations,
                    consecutive,
                    TRAINING_OBSERVATIONS,
                    accepted,
                    tuple(reasons),
                )
            )
        if strategy == SUBSET_STRATEGY:
            selection = select_stock_set(
                training,
                decision_session=session.date(),
                eligible_assets=tuple(eligible),
                subset_size=subset_size,
                candidate_score_budget=candidate_score_budget,
                max_weight=max_weight,
            )
        else:
            selection = select_eligible_baseline(
                training,
                decision_session=session.date(),
                eligible_assets=tuple(eligible),
                strategy=strategy,
                max_weight=max_weight,
            )
        signals.append(
            LifecycleSelectionSignal(
                session, execution, eligibility, selection, tuple(history_audits)
            )
        )
    return LifecycleSelectionSchedule(
        calendar,
        history.assets,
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


def _audit(schedule: LifecycleSelectionSchedule) -> dict:
    return {
        "schema_version": 1,
        "kind": "portfolio-lifecycle-selection",
        "method": _method(schedule.strategy),
        "strategy": schedule.strategy,
        "calendar": schedule.calendar,
        "assets": list(schedule.assets),
        "valuation_start_session": str(schedule.valuation_start_session.date()),
        "first_evaluation_session": str(schedule.first_evaluation_session.date()),
        "last_evaluation_session": str(schedule.last_evaluation_session.date()),
        "subset_size": schedule.subset_size,
        "candidate_score_budget": schedule.candidate_score_budget,
        "max_weight": schedule.max_weight,
        "training_observations": TRAINING_OBSERVATIONS,
        "accounting_contract": ACCOUNTING_CONTRACT,
        "history_policy": HISTORY_POLICY,
        "eligibility_events": _record(schedule.ledger.events),
        "signals": _record(schedule.signals),
    }


def _regenerate(
    schedule: LifecycleSelectionSchedule, history: LifecycleHistory
) -> LifecycleSelectionSchedule:
    return generate_lifecycle_schedule(
        history,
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


def _native_inputs(
    schedule: LifecycleSelectionSchedule,
    history: LifecycleHistory,
    settings: RunSettings,
) -> tuple[dict, dict, pd.DataFrame]:
    first_position = history.sessions.get_loc(schedule.valuation_start_session)
    last_position = history.sessions.get_loc(schedule.last_evaluation_session)
    metadata = settings.provenance["metadata"]
    if type(metadata.get("synthetic_data")) is not bool:
        raise ValueError("Lifecycle provenance must explicitly declare synthetic_data")
    manifest = {
        "schema_version": 2,
        "kind": "portfolio-lifecycle-bundle",
        "run_id": settings.run_id,
        "assets": list(schedule.assets),
        "calendar": schedule.calendar,
        "currency": settings.currency,
        "sessions": [
            str(session.date())
            for session in history.sessions[first_position : last_position + 1]
        ],
        "initial_states": list(history.states[first_position]),
        "initial_capital": settings.initial_capital,
        "cost_bps_per_side": settings.cost_bps_per_side,
        "max_weight": schedule.max_weight,
        "bankruptcy_policy": BANKRUPTCY_POLICY,
        "synthetic_data": metadata["synthetic_data"],
        "description": settings.provenance["description"],
        "observations_file": "observations.json",
        "targets_file": "targets.csv",
    }
    observations = {
        "schema_version": 2,
        "assets": list(schedule.assets),
        "observations": history.record["observations"][first_position:last_position],
    }
    targets = pd.DataFrame(
        [signal.selection.weights.to_numpy() for signal in schedule.signals],
        index=pd.DatetimeIndex(
            [signal.signal_session for signal in schedule.signals],
            name="signal_session",
        ),
        columns=list(schedule.assets),
    )
    return manifest, observations, targets


def write_lifecycle_selection_bundle(
    schedule: LifecycleSelectionSchedule,
    history: LifecycleHistory,
    directory: Path,
    *,
    settings: RunSettings,
) -> LifecycleBundle:
    """Reproduce research decisions and retain complete history beside native v2."""
    history = load_lifecycle_history(_json_bytes(history.record))
    if _json_bytes(_audit(schedule)) != _json_bytes(
        _audit(_regenerate(schedule, history))
    ):
        raise ValueError(
            "Lifecycle selection schedule does not reproduce from source history"
        )
    audit_bytes = _json_bytes(_audit(schedule))
    history_bytes = _json_bytes(history.record)
    saved_settings = asdict(settings)
    provenance = deepcopy(saved_settings["provenance"])
    for key, expected in (
        ("accounting_contract", ACCOUNTING_CONTRACT),
        ("history_policy", HISTORY_POLICY),
    ):
        current = provenance["metadata"].get(key, expected)
        if current != expected:
            raise ValueError(f"Lifecycle provenance disagrees with {key}")
        provenance["metadata"][key] = expected
    provenance["metadata"]["selection"] = {
        "method": _method(schedule.strategy),
        "subset_size": schedule.subset_size,
        "candidate_score_budget": schedule.candidate_score_budget,
        "training_observations": TRAINING_OBSERVATIONS,
    }
    provenance["source_sha256"]["selection-audit.json"] = _hash(audit_bytes)
    provenance["source_sha256"]["lifecycle-history.json"] = _hash(history_bytes)
    saved_settings["provenance"] = provenance
    research = {
        "schema_version": 1,
        "kind": "portfolio-lifecycle-research",
        "strategy": schedule.strategy,
        "assets": list(schedule.assets),
        "calendar": schedule.calendar,
        "valuation_start_session": str(schedule.valuation_start_session.date()),
        "first_evaluation_session": str(schedule.first_evaluation_session.date()),
        "last_evaluation_session": str(schedule.last_evaluation_session.date()),
        "max_weight": schedule.max_weight,
        **saved_settings,
    }
    _validate_records(research)
    resolved = RunSettings(**saved_settings)
    manifest, observations, targets = _native_inputs(schedule, history, resolved)
    if len(audit_bytes) > 64 * 1024 * 1024 or len(history_bytes) > 64 * 1024 * 1024:
        raise ValueError("Lifecycle research source exceeds 64 MiB")
    bundle = write_lifecycle_bundle(
        directory, manifest=manifest, observations=observations, targets=targets
    )
    (directory / "selection-audit.json").write_bytes(audit_bytes)
    (directory / "lifecycle-history.json").write_bytes(history_bytes)
    research["sha256"] = {
        "manifest.json": _hash((directory / "manifest.json").read_bytes()),
        "selection-audit.json": _hash(audit_bytes),
        "lifecycle-history.json": _hash(history_bytes),
    }
    research_bytes = _json_bytes(research)
    if len(research_bytes) > 64 * 1024 * 1024:
        raise ValueError("Lifecycle research record exceeds 64 MiB")
    (directory / "research.json").write_bytes(research_bytes)
    return bundle


def _validate_lifecycle_selection_bundle(directory: Path) -> LifecycleBundle:
    """Regenerate every decision, retained source and native evaluation slice."""
    research = _read_json(_inside(directory, "research.json"))
    _fields(research, RESEARCH_FIELDS, "Lifecycle research")
    if (
        type(research["schema_version"]) is not int
        or research["schema_version"] != 1
        or research["kind"] != "portfolio-lifecycle-research"
    ):
        raise ValueError("Unsupported lifecycle research schema/kind")
    _fields(
        research["sha256"], set(SOURCE_FILES), "Lifecycle research source checksums"
    )
    contents = {}
    for name in SOURCE_FILES:
        _checksum(research["sha256"][name], name)
        contents[name] = _inside(directory, name)
        if _hash(contents[name]) != research["sha256"][name]:
            raise ValueError(f"Lifecycle research checksum mismatch: {name}")
    _validate_records(research)
    history = load_lifecycle_history(contents["lifecycle-history.json"])
    if contents["lifecycle-history.json"] != _json_bytes(history.record):
        raise ValueError("Retained lifecycle history must use canonical JSON")
    audit = _read_json(contents["selection-audit.json"])
    events = []
    for record in audit["eligibility_events"]:
        event = dict(record)
        event["effective_session"] = date.fromisoformat(event["effective_session"])
        event["known_at_session"] = date.fromisoformat(event["known_at_session"])
        events.append(EligibilityEvent(**event))
    schedule = generate_lifecycle_schedule(
        history,
        ledger=EligibilityLedger(tuple(events), calendar=audit["calendar"]),
        calendar=audit["calendar"],
        valuation_start_session=date.fromisoformat(audit["valuation_start_session"]),
        first_evaluation_session=date.fromisoformat(audit["first_evaluation_session"]),
        last_evaluation_session=date.fromisoformat(audit["last_evaluation_session"]),
        subset_size=audit["subset_size"],
        candidate_score_budget=audit["candidate_score_budget"],
        max_weight=audit["max_weight"],
        strategy=audit["strategy"],
    )
    if contents["selection-audit.json"] != _json_bytes(_audit(schedule)):
        raise ValueError("Lifecycle selection audit does not reproduce from sources")
    for field in (
        "strategy",
        "assets",
        "calendar",
        "valuation_start_session",
        "first_evaluation_session",
        "last_evaluation_session",
        "max_weight",
    ):
        if research[field] != _audit(schedule)[field]:
            raise ValueError(f"Lifecycle research disagrees with schedule {field}")
    metadata = research["provenance"]["metadata"]
    expected_selection = {
        "method": _method(schedule.strategy),
        "subset_size": schedule.subset_size,
        "candidate_score_budget": schedule.candidate_score_budget,
        "training_observations": TRAINING_OBSERVATIONS,
    }
    if (
        metadata.get("selection") != expected_selection
        or metadata.get("accounting_contract") != ACCOUNTING_CONTRACT
        or metadata.get("history_policy") != HISTORY_POLICY
    ):
        raise ValueError("Lifecycle research provenance disagrees with procedure")
    for name in ("selection-audit.json", "lifecycle-history.json"):
        if (
            research["provenance"]["source_sha256"].get(name)
            != research["sha256"][name]
        ):
            raise ValueError(f"Lifecycle source provenance disagrees with {name}")
    settings = RunSettings(
        **{field: research[field] for field in RunSettings.__dataclass_fields__}
    )
    manifest, observations, targets = _native_inputs(schedule, history, settings)
    bundle = load_lifecycle_bundle(directory)
    for field, expected in manifest.items():
        if bundle.manifest[field] != expected:
            raise ValueError(
                f"Lifecycle native manifest disagrees with research {field}"
            )
    if _json_bytes(bundle.observations) != _json_bytes(observations):
        raise ValueError("Lifecycle native observations disagree with retained history")
    if not targets.equals(bundle.targets):
        raise ValueError("Lifecycle native targets disagree with regenerated research")
    return bundle


def validate_lifecycle_selection_bundle(directory: Path) -> LifecycleBundle:
    """Reject malformed research records as well as non-reproducing exports."""
    try:
        return _validate_lifecycle_selection_bundle(directory)
    except (KeyError, TypeError, OSError, OverflowError) as error:
        raise ValueError(f"Invalid lifecycle research bundle: {error}") from error


def validate_lifecycle_selection_replay(
    schedule: LifecycleSelectionSchedule, result: LifecycleResult, source: Path
) -> None:
    """Bind native accounting to research and verify known entering-held safety."""
    validate_lifecycle_selection_bundle(source)
    if _inside(source, "selection-audit.json") != _json_bytes(_audit(schedule)):
        raise ValueError("Lifecycle replay does not identify this research schedule")
    result = load_lifecycle_result(result.directory)
    if result.status["source_manifest_sha256"] != _hash(
        _inside(source, "manifest.json")
    ):
        raise ValueError("Lifecycle native replay identifies another research source")
    history = load_lifecycle_history(_inside(source, "lifecycle-history.json"))
    previous = dict.fromkeys(schedule.assets, 0.0)
    for session in result.equity["session"]:
        snapshot = schedule.ledger.query(session.date())
        known = {audit.asset_id: audit for audit in snapshot.audits}
        position = history.sessions.get_loc(session)
        cells = history.record["observations"][position - 1]["values"]
        for index, asset in enumerate(schedule.assets):
            exposure = previous[asset]
            if not math.isfinite(exposure) or exposure < 0:
                raise HeldAssetSafetyError(f"{asset}: invalid entering exposure")
            if exposure == 0:
                continue
            evidence = known.get(asset)
            if evidence is None or evidence.listed is None or evidence.symbol is None:
                raise HeldAssetSafetyError(
                    f"{asset}: held identity/listing evidence unavailable"
                )
            settlement = cells[index]["settlement_factor"]
            if (evidence.exited or evidence.listed is False) and settlement is None:
                raise HeldAssetSafetyError(
                    f"{asset}: unsupported held exit without terminal outcome"
                )
        trades = result.trades[result.trades["execution_session"] == session]
        for trade in trades.itertuples():
            if trade.signed_traded_notional == 0:
                continue
            evidence = known.get(trade.asset_id)
            if (
                evidence is None
                or evidence.symbol is None
                or evidence.listed is not True
                or evidence.tradable is not True
                or evidence.exited
            ):
                raise HeldAssetSafetyError(
                    f"{trade.asset_id}: trading unavailable at {session.date()}"
                )
        holdings = result.holdings[result.holdings["session"] == session]
        previous = dict(zip(holdings["asset_id"], holdings["exposure"], strict=True))
