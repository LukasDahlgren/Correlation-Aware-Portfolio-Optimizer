"""Training-only candidate screening, frozen pilot membership and source audits."""

import hashlib
import json
import math
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.data.discovery import DirectorySnapshot, load_nasdaq_snapshot
from portfolio_lab.data.preparation import calculate_returns
from portfolio_lab.data.screening import (
    CLASSIFICATION_POLICY,
    LEGACY_CLASSIFICATION_POLICY,
    OPENFIGI_URL,
    ClassificationEvidence,
    HistoryRequest,
    ProviderMapping,
    ScreeningError,
    ScreeningHistory,
    candidate_id,
    classification_decision,
    history_ranking_value,
    screening_sessions,
    utc_label,
)

UNIVERSE_POLICY = (
    "current-directory demonstration; survivorship/selection bias accepted"
)


@dataclass(frozen=True)
class PilotConfig:
    decision_session: date
    history_provider: str
    pilot_size: int = 30
    currency: str = "USD"
    calendar: str = "XNYS"
    max_history_requests: int = 10000
    synthetic_data: bool = False


def _config_record(config: PilotConfig) -> dict[str, Any]:
    record = asdict(config)
    record["decision_session"] = config.decision_session.isoformat()
    return record


def _data_origin(config: PilotConfig) -> str:
    if config.synthetic_data:
        return "synthetic fixtures; no market evidence"
    return "caller-supplied market evidence; not independently authenticated"


def _validate_config(config: PilotConfig) -> pd.DatetimeIndex:
    if (
        not isinstance(config.history_provider, str)
        or not config.history_provider.strip()
    ):
        raise ValueError("Declare a history_provider")
    if config.currency != "USD":
        raise ValueError("Initial pilot policy supports currency USD only")
    if type(config.synthetic_data) is not bool:
        raise ValueError("synthetic_data must be a boolean")
    for name, value in (
        ("pilot_size", config.pilot_size),
        ("max_history_requests", config.max_history_requests),
    ):
        if type(value) is not int or value < 1:
            raise ValueError(f"{name} must be a positive integer")
    return screening_sessions(config.decision_session, config.calendar)


@dataclass(frozen=True)
class HistoryFailure:
    reason: str
    detail: str


@dataclass(frozen=True)
class PilotSelection:
    config: PilotConfig
    candidates: tuple[dict[str, Any], ...]
    selected_ids: tuple[str, ...]
    failure: str | None
    classification_policy: str = CLASSIFICATION_POLICY


class PilotSelectionError(ValueError):
    """No partial pilot is returned; the complete failed audit remains available."""

    def __init__(self, selection: PilotSelection, path: Path):
        super().__init__(f"{selection.failure}; audit saved at {path}")
        self.selection = selection
        self.path = path


def _request(
    record: dict,
    mapping: ProviderMapping,
    config: PilotConfig,
    sessions: pd.DatetimeIndex,
) -> HistoryRequest:
    return HistoryRequest(
        candidate_id(record),
        mapping.symbol,
        sessions[0].date(),
        config.decision_session + timedelta(days=1),
        config.currency,
        config.calendar,
    )


def _mapping_reason(mapping: ProviderMapping | None) -> list[str]:
    if mapping is None:
        return ["provider_mapping_unknown"]
    if (
        not isinstance(mapping.symbol, str)
        or not mapping.symbol
        or mapping.symbol != mapping.symbol.strip()
        or not isinstance(mapping.reference, str)
        or not mapping.reference.strip()
    ):
        return ["provider_mapping_unverified"]
    return []


def _history_requests(
    directory: DirectorySnapshot,
    classifications: dict[str, ClassificationEvidence],
    mappings: dict[str, ProviderMapping],
    config: PilotConfig,
    *,
    classification_policy: str = CLASSIFICATION_POLICY,
) -> list[HistoryRequest]:
    sessions = _validate_config(config)
    requests = []
    for record in directory.records:
        identity = candidate_id(record)
        reasons, _ = classification_decision(
            record, classifications.get(identity), policy=classification_policy
        )
        if not reasons and not _mapping_reason(mappings.get(identity)):
            requests.append(_request(record, mappings[identity], config, sessions))
    return requests


def select_pilot(
    directory: DirectorySnapshot,
    classifications: dict[str, ClassificationEvidence],
    mappings: dict[str, ProviderMapping],
    histories: dict[str, ScreeningHistory | HistoryFailure],
    config: PilotConfig,
    *,
    classification_policy: str = CLASSIFICATION_POLICY,
) -> PilotSelection:
    """Audit every discovered candidate, then rank by descending 60-session median.

    Ties use exchange code then source symbol. Current classifications/directory
    membership are explicitly biased demonstration inputs, not historical truth.
    Any acquisition failure prevents freezing a pilot; unknown classifications
    and documented rule failures remain explicit exclusions. No fallback stocks
    are substituted after selection. This function performs no network or I/O.
    """
    sessions = _validate_config(config)
    ids = {candidate_id(record) for record in directory.records}
    if len(ids) != len(directory.records):
        raise ValueError("Directory candidate identities must be unique")
    for supplied in (classifications, mappings, histories):
        if not set(supplied).issubset(ids):
            raise ValueError(
                "Screening inputs contain identities outside the directory"
            )
    audits = []
    acquisition_failed = False
    used_symbols = set()
    used_figis = set()
    for record in directory.records:
        identity = candidate_id(record)
        reasons, figi = classification_decision(
            record, classifications.get(identity), policy=classification_policy
        )
        mapping = mappings.get(identity)
        audit = {
            "candidate_id": identity,
            "directory_record": record,
            "classification_policy": classification_policy,
            "figi": figi,
            "provider_symbol": mapping.symbol if mapping else None,
            "mapping_reference": mapping.reference if mapping else None,
            "status": "excluded",
            "reasons": reasons,
            "detail": None,
            "median_traded_value": None,
            "rank": None,
            "selected": False,
        }
        audits.append(audit)
        if reasons:
            if reasons[0] in (
                "classification_fetch_failed",
                "classification_response_invalid",
            ):
                acquisition_failed = True
                audit["status"] = "fetch_failed"
            continue
        audit["reasons"] = _mapping_reason(mapping)
        if audit["reasons"]:
            continue
        if mapping.symbol in used_symbols or figi in used_figis:
            raise ValueError(
                f"{identity}: conflicting provider symbol or classified FIGI"
            )
        used_symbols.add(mapping.symbol)
        used_figis.add(figi)
        history = histories.get(identity)
        if history is None:
            history = HistoryFailure(
                "history_fetch_failed", "No cached history response"
            )
        if isinstance(history, HistoryFailure):
            audit["status"] = "fetch_failed"
            audit["reasons"] = [history.reason]
            audit["detail"] = history.detail
            acquisition_failed = True
            continue
        expected_mic = "XNYS" if record["exchange_code"] == "N" else "XNAS"
        try:
            value = history_ranking_value(
                history,
                _request(record, mapping, config, sessions),
                provider=config.history_provider,
                exchange_mic=expected_mic,
                sessions=sessions,
            )
        except ScreeningError as error:
            audit["reasons"] = [error.reason]
            audit["detail"] = str(error)
            continue
        audit["status"] = "eligible"
        audit["median_traded_value"] = value
    ranked = []
    for audit in audits:
        if audit["status"] == "eligible":
            ranked.append(audit)
    ranked.sort(key=_ranking_order)
    for rank, audit in enumerate(ranked, start=1):
        audit["rank"] = rank
    failure = None
    if acquisition_failed:
        failure = "Acquisition failed; no pilot frozen (inspect candidate audit)"
    elif len(ranked) < config.pilot_size:
        failure = f"Need {config.pilot_size} eligible stocks; found {len(ranked)}"
    selected = []
    if failure is None:
        for audit in ranked[: config.pilot_size]:
            audit["selected"] = True
            selected.append(audit["candidate_id"])
    audits.sort(key=_candidate_order)
    return PilotSelection(
        config, tuple(audits), tuple(selected), failure, classification_policy
    )


def _candidate_order(audit: dict) -> tuple[str, str]:
    record = audit["directory_record"]
    return record["exchange_code"], record["source_symbol"]


def _ranking_order(audit: dict) -> tuple[float, str, str]:
    exchange, symbol = _candidate_order(audit)
    return -audit["median_traded_value"], exchange, symbol


def _json_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode()


def _selection_record(selection: PilotSelection) -> dict:
    return {
        "status": "failed" if selection.failure else "complete",
        "failure": selection.failure,
        "config": _config_record(selection.config),
        "data_origin": _data_origin(selection.config),
        "universe_policy": UNIVERSE_POLICY,
        "classification_policy": selection.classification_policy,
        "training_price_count": 253,
        "training_return_count": 252,
        "activity_sessions": 60,
        "ranking": (
            "descending median daily traded value; ties exchange_code/source_symbol"
        ),
        "minimum_liquidity_threshold": None,
        "selected_ids": list(selection.selected_ids),
        "candidates": list(selection.candidates),
    }


def _encode_value(value: Any) -> Any:
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return {"nonfinite_float": str(value)}
    if value is None or type(value) in (str, int, float, bool):
        return value
    raise ValueError(f"Unsupported observation scalar {type(value).__name__}")


def _frame_record(frame: pd.DataFrame) -> dict:
    if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.hasnans:
        raise ValueError("Cached observations require DatetimeIndex labels without NaT")
    rows = []
    for row in frame.itertuples(index=False, name=None):
        rows.append([_encode_value(value) for value in row])
    return {
        "columns": frame.columns.tolist(),
        "sessions": [session.isoformat() for session in frame.index],
        "timezone_aware": frame.index.tz is not None,
        "values": rows,
    }


def _load_frame(record: dict) -> pd.DataFrame:
    rows = []
    for row in record["values"]:
        values = []
        for value in row:
            if isinstance(value, dict) and set(value) == {"nonfinite_float"}:
                value = float(value["nonfinite_float"])
            values.append(value)
        rows.append(values)
    if record["timezone_aware"]:
        sessions = pd.to_datetime(record["sessions"], utc=True)
    else:
        sessions = pd.DatetimeIndex(record["sessions"])
    # Object dtype preserves invalid boolean/string inputs for rule validation.
    # A timezone-aware index remains aware (and ineligible), including DST rows.
    return pd.DataFrame(
        rows,
        columns=record["columns"],
        index=sessions,
        dtype=object,
    )


_HISTORY_FIELDS = (
    "provider",
    "provider_symbol",
    "currency",
    "calendar",
    "exchange_mic",
    "activity_convention",
    "activity_reference",
    "unavailable_reason",
)


def _store_history(history: ScreeningHistory, prefix: str, output: Path) -> dict:
    raw_file = prefix + ".bin"
    (output / raw_file).write_bytes(history.raw_response)
    record = {}
    for field in _HISTORY_FIELDS:
        record[field] = getattr(history, field)
    record["retrieved_at_utc"] = utc_label(history.retrieved_at_utc)
    record["observations"] = _frame_record(history.observations)
    record["raw_file"] = raw_file
    return record


def _restore_history(
    record: dict, directory: Path
) -> ScreeningHistory | HistoryFailure:
    if "failure" in record:
        return HistoryFailure(**record["failure"])
    fields = {}
    for field in _HISTORY_FIELDS:
        fields[field] = (
            record.get(field) if field == "unavailable_reason" else record[field]
        )
    retrieved_at = datetime.fromisoformat(record["retrieved_at_utc"])
    utc_label(retrieved_at)
    return ScreeningHistory(
        observations=_load_frame(record["observations"]),
        raw_response=_read_inside(directory, record["raw_file"]),
        retrieved_at_utc=retrieved_at,
        **fields,
    )


def build_pilot_snapshot(
    directory_path: Path,
    classifications: dict[str, ClassificationEvidence],
    mappings: dict[str, ProviderMapping],
    fetch_history: Callable[[HistoryRequest], ScreeningHistory],
    config: PilotConfig,
    output: Path,
) -> Path:
    """Collect bounded training-only requests and save successes AND failures.

    The supplied adapter must honor provider, date bounds and 30-second timeout.
    Calls are sequential, one candidate per call, with zero retries/fallbacks.
    Evidence is supplied from retained OpenFIGI requests/responses; this function
    never guesses mappings or automatically downloads a classification universe.
    Completed inputs are reusable through load_pilot_snapshot, without requests.
    Failed audits have a manifest too, but can never supply frozen selected IDs.
    """
    if output.exists():
        raise FileExistsError(f"Pilot snapshot already exists: {output}")
    directory = load_nasdaq_snapshot(directory_path)
    _validate_config(config)
    # Validate all input identities/mapping conflicts before network or file writes.
    select_pilot(directory, classifications, mappings, {}, config)
    for evidence in classifications.values():
        utc_label(evidence.retrieved_at_utc)
    output.mkdir(parents=True, exist_ok=False)
    source_files = set(directory.metadata["sha256"])
    source_files.add("metadata.json")
    for filename in sorted(source_files):
        destination = output / "directory" / filename
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes((directory_path / filename).read_bytes())
    (output / "raw").mkdir()
    inputs: dict[str, Any] = {"classifications": {}, "mappings": {}, "histories": {}}
    for index, identity in enumerate(sorted(classifications)):
        evidence = classifications[identity]
        raw_file = f"raw/classification-{index:05d}.json"
        (output / raw_file).write_bytes(evidence.response)
        inputs["classifications"][identity] = {
            "request": evidence.request,
            "raw_file": raw_file,
            "url": OPENFIGI_URL,
            "retrieved_at_utc": utc_label(evidence.retrieved_at_utc),
            "error": evidence.error,
            "response_index": evidence.response_index,
        }
    for identity, mapping in mappings.items():
        inputs["mappings"][identity] = asdict(mapping)
    requests = _history_requests(directory, classifications, mappings, config)
    histories: dict[str, ScreeningHistory | HistoryFailure] = {}
    over_budget = len(requests) > config.max_history_requests
    for index, request in enumerate(requests):
        identity = request.candidate_id
        if over_budget:
            failure = HistoryFailure(
                "request_limit_exceeded",
                f"Need {len(requests)} requests; limit is "
                f"{config.max_history_requests}; none issued",
            )
            histories[identity] = failure
            inputs["histories"][identity] = {"failure": asdict(failure)}
            continue
        try:
            history = fetch_history(request)
            if not isinstance(history, ScreeningHistory):
                raise ValueError("Adapter did not return ScreeningHistory")
        except Exception as error:
            failure = HistoryFailure(
                "history_fetch_failed", f"{type(error).__name__}: {error}"
            )
            histories[identity] = failure
            inputs["histories"][identity] = {"failure": asdict(failure)}
            continue
        try:
            cached = _store_history(history, f"raw/history-{index:05d}", output)
        except (AttributeError, TypeError, ValueError) as error:
            failure = HistoryFailure(
                "history_fetch_failed", f"Invalid adapter response: {error}"
            )
            histories[identity] = failure
            inputs["histories"][identity] = {"failure": asdict(failure)}
            raw_file = f"raw/history-{index:05d}.bin"
            if (output / raw_file).is_file():
                inputs["histories"][identity]["raw_file"] = raw_file
            continue
        histories[identity] = history
        inputs["histories"][identity] = cached
    selection = select_pilot(directory, classifications, mappings, histories, config)
    (output / "inputs.json").write_bytes(_json_bytes(inputs))
    (output / "audit.json").write_bytes(_json_bytes(_selection_record(selection)))
    checksums = {}
    for path in sorted(output.rglob("*")):
        if path.is_file():
            checksums[path.relative_to(output).as_posix()] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    metadata = {
        "schema_version": 1,
        "kind": "training-only-pilot",
        "config": _config_record(config),
        "config_sha256": hashlib.sha256(
            _json_bytes(_config_record(config))
        ).hexdigest(),
        "data_origin": _data_origin(config),
        "classification_policy": CLASSIFICATION_POLICY,
        "universe_policy": UNIVERSE_POLICY,
        "acquisition": {
            "batch_size": 1,
            "concurrency": 1,
            "retries": 0,
            "timeout_seconds": 30,
            "max_history_requests": config.max_history_requests,
            "attempted_requests": 0 if over_budget else len(requests),
        },
        "status": "failed" if selection.failure else "complete",
        "sha256": checksums,
    }
    (output / "metadata.json").write_bytes(_json_bytes(metadata))
    # Verify the persisted inputs and derived audit before exposing membership.
    load_pilot_snapshot(output, allow_failed=True)
    if selection.failure:
        raise PilotSelectionError(selection, output)
    return output


def _read_inside(directory: Path, filename: str) -> bytes:
    if not isinstance(filename, str) or not (
        directory / filename
    ).resolve().is_relative_to(directory.resolve()):
        raise ValueError("Pilot source path must stay inside snapshot")
    path = directory / filename
    if not path.is_file():
        raise ValueError(f"Incomplete pilot snapshot: missing {filename}")
    return path.read_bytes()


def load_pilot_snapshot(
    directory: Path, *, allow_failed: bool = False
) -> PilotSelection:
    """Verify every cached byte and reproduce the selection without network I/O."""
    try:
        metadata = json.loads(_read_inside(directory, "metadata.json"))
        if not isinstance(metadata, dict):
            raise ValueError("Pilot metadata must be a JSON object")
        if (
            type(metadata.get("schema_version")) is not int
            or metadata["schema_version"] != 1
            or metadata.get("kind") != "training-only-pilot"
        ):
            raise ValueError("Unsupported pilot snapshot schema/kind")
        if (
            metadata.get("classification_policy")
            not in (CLASSIFICATION_POLICY, LEGACY_CLASSIFICATION_POLICY)
            or metadata.get("universe_policy") != UNIVERSE_POLICY
        ):
            raise ValueError("Unsupported pilot snapshot policy")
        checksums = metadata["sha256"]
        if not isinstance(checksums, dict) or not {
            "inputs.json",
            "audit.json",
            "directory/metadata.json",
        }.issubset(checksums):
            raise ValueError("Incomplete pilot checksum set")
        actual_files = set()
        for path in directory.rglob("*"):
            if path.is_file() and path != directory / "metadata.json":
                actual_files.add(path.relative_to(directory).as_posix())
        if set(checksums) != actual_files:
            raise ValueError("Pilot checksum file set differs from snapshot")
        for filename, checksum in checksums.items():
            if (
                hashlib.sha256(_read_inside(directory, filename)).hexdigest()
                != checksum
            ):
                raise ValueError(f"{filename}: SHA-256 checksum mismatch")
        config_values = dict(metadata["config"])
        config_values["decision_session"] = date.fromisoformat(
            config_values["decision_session"]
        )
        config = PilotConfig(**config_values)
        if metadata["data_origin"] != _data_origin(config):
            raise ValueError("Pilot data origin differs from configuration")
        if (
            metadata["config_sha256"]
            != hashlib.sha256(_json_bytes(_config_record(config))).hexdigest()
        ):
            raise ValueError("Pilot configuration digest mismatch")
        inputs = json.loads(_read_inside(directory, "inputs.json"))
        classifications = {}
        for identity, evidence in inputs["classifications"].items():
            if evidence["url"] != OPENFIGI_URL or evidence["raw_file"] not in checksums:
                raise ValueError("Unverified classification source reference")
            classifications[identity] = ClassificationEvidence(
                evidence["request"],
                _read_inside(directory, evidence["raw_file"]),
                datetime.fromisoformat(evidence["retrieved_at_utc"]),
                error=evidence["error"],
                response_index=evidence.get("response_index"),
            )
        mappings = {}
        for identity, mapping in inputs["mappings"].items():
            mappings[identity] = ProviderMapping(**mapping)
        histories = {}
        for identity, history in inputs["histories"].items():
            if "raw_file" in history and history["raw_file"] not in checksums:
                raise ValueError("Unverified history source reference")
            histories[identity] = _restore_history(history, directory)
        discovery = load_nasdaq_snapshot(directory / "directory")
        requests = _history_requests(
            discovery,
            classifications,
            mappings,
            config,
            classification_policy=metadata["classification_policy"],
        )
        if set(histories) != {request.candidate_id for request in requests}:
            raise ValueError(
                "Cached history set differs from classified/mapped requests"
            )
        result = select_pilot(
            discovery,
            classifications,
            mappings,
            histories,
            config,
            classification_policy=metadata["classification_policy"],
        )
        expected = _selection_record(result)
        if (
            _read_inside(directory, "audit.json") != _json_bytes(expected)
            or metadata["status"] != expected["status"]
        ):
            raise ValueError("Pilot audit differs from cached screening inputs")
        acquisition = metadata["acquisition"]
        request_count = len(histories)
        attempted = request_count if request_count <= config.max_history_requests else 0
        expected_acquisition = {
            "batch_size": 1,
            "concurrency": 1,
            "retries": 0,
            "timeout_seconds": 30,
            "max_history_requests": config.max_history_requests,
            "attempted_requests": attempted,
        }
        if _json_bytes(acquisition) != _json_bytes(expected_acquisition):
            raise ValueError("Pilot acquisition settings differ from cached inputs")
    except (AttributeError, KeyError, TypeError, UnicodeDecodeError) as error:
        raise ValueError(f"Malformed pilot snapshot: {error}") from error
    if result.failure and not allow_failed:
        raise PilotSelectionError(result, directory)
    return result


def audit_pilot_evaluation(
    pilot_path: Path, prices: pd.DataFrame, *, end_session: date, output: Path
) -> pd.DataFrame:
    """Validate later data against already frozen membership; save failures too.

    Prices must have exactly the selected IDs in frozen ranking order, beginning
    at the decision close and ending at end_session. Missing later observations
    fail without a replacement or return fabrication. No download or replay.
    """
    if output.exists():
        raise FileExistsError(f"Evaluation audit already exists: {output}")
    pilot = load_pilot_snapshot(pilot_path)
    config = pilot.config
    failure = None
    returns = None
    try:
        if type(end_session) is not date or end_session <= config.decision_session:
            raise ValueError("Evaluation end must be after the frozen decision session")
        if prices.columns.tolist() != list(pilot.selected_ids):
            raise ValueError(
                "Evaluation columns must equal frozen selected IDs in order"
            )
        sessions = trading_sessions(
            config.decision_session, end_session + timedelta(days=1), config.calendar
        )
        if not prices.index.equals(sessions) or sessions[-1].date() != end_session:
            raise ValueError(
                "Evaluation prices must cover every decision/end session without gaps"
            )
        returns = calculate_returns(prices, calendar=config.calendar)
    except (AttributeError, TypeError, ValueError) as error:
        failure = str(error)
    try:
        observations = _json_bytes(_frame_record(prices))
    except (AttributeError, TypeError, ValueError) as error:
        if failure is None:
            failure = str(error)
        observations = _json_bytes({"unserializable_input": str(error)})
    output.mkdir(parents=True, exist_ok=False)
    (output / "prices.json").write_bytes(observations)
    audit = {
        "schema_version": 1,
        "status": "failed" if failure else "complete",
        "failure": failure,
        "pilot_manifest_sha256": hashlib.sha256(
            (pilot_path / "metadata.json").read_bytes()
        ).hexdigest(),
        "selected_ids": list(pilot.selected_ids),
        "end_session": str(end_session),
        "prices_sha256": hashlib.sha256(observations).hexdigest(),
    }
    (output / "audit.json").write_bytes(_json_bytes(audit))
    if failure:
        raise ValueError(f"{failure}; evaluation failure saved at {output}")
    return returns
