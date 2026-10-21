"""Explicit classification evidence and decision-window activity validation."""

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from numbers import Real
from typing import Any

import numpy as np
import pandas as pd

from portfolio_lab.data.calendar import trading_sessions

OPENFIGI_URL = "https://api.openfigi.com/v3/mapping"
LEGACY_CLASSIFICATION_POLICY = "openfigi-explicit-common-stock-v1"
CLASSIFICATION_POLICY = "openfigi-explicit-common-stock-v2"
NASDAQ_SEGMENT_MICS = {"Q": "XNGS", "G": "XNMS", "S": "XNCM"}
ACTIVITY_CONVENTIONS = (
    "provider_daily_traded_value",
    "as_traded_close_times_as_traded_volume",
    "split_adjusted_close_times_inverse_split_adjusted_volume",
)


@dataclass(frozen=True)
class ClassificationEvidence:
    """One retained OpenFIGI job and its original one-job JSON array response.

    The caller must establish the source-symbol/exchange mapping. No ticker
    punctuation conversion, name inference or point-in-time identity is implied.
    """

    request: dict[str, Any]
    response: bytes
    retrieved_at_utc: datetime
    error: str | None = None
    response_index: int | None = None


@dataclass(frozen=True)
class ProviderMapping:
    """An explicit history-provider identifier and the evidence for that mapping."""

    symbol: str
    reference: str


@dataclass(frozen=True)
class HistoryRequest:
    candidate_id: str
    provider_symbol: str
    start_inclusive: date
    end_exclusive: date
    currency: str
    calendar: str
    timeout_seconds: int = 30


@dataclass(frozen=True)
class ScreeningHistory:
    """Provider-normalized data plus retained response bytes and conventions.

    Observations contain adjusted_close and either traded_value, or close and
    volume in actual session shares/prices (no dividend or split adjustment).
    A provider adapter must verify the declared activity convention and cite it
    in activity_reference. The existing Yahoo adapter cannot supply this contract.
    """

    observations: pd.DataFrame
    raw_response: bytes
    provider: str
    provider_symbol: str
    currency: str | None
    calendar: str
    exchange_mic: str
    activity_convention: str
    activity_reference: str
    retrieved_at_utc: datetime
    unavailable_reason: str | None = None


class ScreeningError(ValueError):
    """A rule rejection whose machine-readable reason is retained in the audit."""

    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason


def utc_label(value: datetime) -> str:
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise ValueError("Source retrieval time must be an aware UTC datetime")
    return value.isoformat()


def candidate_id(record: dict[str, Any]) -> str:
    """Snapshot-local ID, deliberately distinct from provider or permanent IDs."""
    return (
        f"{record['source_file']}:{record['exchange_code']}:{record['source_symbol']}"
    )


def classification_decision(
    record: dict[str, Any],
    evidence: ClassificationEvidence | None,
    *,
    policy: str = CLASSIFICATION_POLICY,
) -> tuple[list[str], str | None]:
    """Require an unambiguous, exact exchange-symbol common-stock classification."""
    if policy not in (CLASSIFICATION_POLICY, LEGACY_CLASSIFICATION_POLICY):
        raise ValueError(f"Unsupported classification policy: {policy}")
    reasons = []
    if record["is_test"]:
        reasons.append("test_security")
    if record["is_etf"]:
        reasons.append("etf")
    if record["is_nextshares"]:
        reasons.append("nextshares")
    if record["exchange_code"] not in ("N", "Q"):
        reasons.append("unsupported_exchange")
    if reasons:
        return reasons, None
    if evidence is None:
        return ["classification_unknown"], None
    utc_label(evidence.retrieved_at_utc)
    expected_mic = "XNYS"
    expected_id_type = "TICKER"
    if record["exchange_code"] == "Q":
        expected_mic = NASDAQ_SEGMENT_MICS.get(record["market_category"])
    if policy == LEGACY_CLASSIFICATION_POLICY:
        expected_id_type = "ID_EXCH_SYMBOL"
        expected_mic = "XNYS" if record["exchange_code"] == "N" else "XNAS"
    if expected_mic is None:
        return ["classification_identity_unverified"], None
    request = evidence.request
    if not isinstance(request, dict):
        return ["classification_response_invalid"], None
    if (
        request.get("idType") != expected_id_type
        or request.get("idValue") != record["source_symbol"]
        or request.get("micCode") != expected_mic
        or request.get("includeUnlistedEquities") is not False
        or set(request) != {"idType", "idValue", "micCode", "includeUnlistedEquities"}
    ):
        return ["classification_identity_unverified"], None
    if evidence.error is not None:
        return ["classification_fetch_failed"], None
    try:
        response = json.loads(evidence.response)
    except (ValueError, UnicodeDecodeError):
        return ["classification_response_invalid"], None
    if not isinstance(response, list):
        return ["classification_response_invalid"], None
    index = evidence.response_index
    if index is None:
        if len(response) != 1:
            return ["classification_response_invalid"], None
        index = 0
    if type(index) is not int or index < 0 or index >= len(response):
        return ["classification_response_invalid"], None
    job = response[index]
    if not isinstance(job, dict):
        return ["classification_response_invalid"], None
    if "error" in job:
        return ["classification_fetch_failed"], None
    matches = job.get("data")
    if not isinstance(matches, list) or not matches:
        return ["classification_unknown"], None
    if len(matches) != 1:
        return ["classification_ambiguous"], None
    match = matches[0]
    if not isinstance(match, dict):
        return ["classification_response_invalid"], None
    if match.get("ticker") != record["source_symbol"]:
        return ["classification_identity_unverified"], None
    fields = ("marketSector", "securityType", "securityType2", "figi")
    if any(
        not isinstance(match.get(field), str) or not match[field].strip()
        for field in fields
    ):
        return ["classification_unknown"], None
    if (
        match["marketSector"] != "Equity"
        or match["securityType"] != "Common Stock"
        or match["securityType2"] != "Common Stock"
    ):
        return ["unsupported_security_type"], None
    return [], match["figi"]


def screening_sessions(decision_session: date, calendar: str) -> pd.DatetimeIndex:
    """Exactly 253 consecutive prices through an actual decision session."""
    if type(decision_session) is not date:
        raise ValueError("decision_session must be a Python date")
    if calendar != "XNYS":
        raise ValueError("The initial screening policy supports calendar XNYS only")
    sessions = trading_sessions(
        decision_session - timedelta(days=550),
        decision_session + timedelta(days=1),
        calendar,
    )
    if sessions[-1] != pd.Timestamp(decision_session) or len(sessions) < 253:
        raise ValueError(
            "Decision must be a trading session with 253 available calendar labels"
        )
    return sessions[-253:]


def _real_values(frame: pd.DataFrame, column: str) -> np.ndarray:
    if column not in frame:
        raise ScreeningError("missing_history_field", f"Missing {column}")
    # Check values after slicing, so future object/string/NaN observations cannot
    # change training validation just by changing the full column's pandas dtype.
    values = []
    for value in frame[column]:
        if not isinstance(value, Real) or isinstance(value, (bool, np.bool_)):
            raise ScreeningError(
                "invalid_history_values", f"{column} must be real numeric values"
            )
        try:
            values.append(float(value))
        except OverflowError as error:
            raise ScreeningError(
                "invalid_history_values", f"{column} must be finite"
            ) from error
    numeric = np.array(values, dtype=float)
    if not np.isfinite(numeric).all():
        raise ScreeningError("invalid_history_values", f"{column} must be finite")
    return numeric


def history_ranking_value(
    history: ScreeningHistory,
    request: HistoryRequest,
    *,
    provider: str,
    exchange_mic: str,
    sessions: pd.DatetimeIndex,
) -> float:
    """Return the trailing 60-session median activity value, in currency/day.

    Prices must cover all 253 sessions; activity must cover the final 60. Earlier
    or future observations are not used. No prices, volumes or gaps are repaired.
    """
    if (
        history.provider != provider
        or history.provider_symbol != request.provider_symbol
    ):
        raise ScreeningError(
            "provider_identity_mismatch",
            "History provider/symbol does not match request",
        )
    if history.unavailable_reason is not None:
        raise ScreeningError("history_unavailable", history.unavailable_reason)
    if history.currency != request.currency:
        raise ScreeningError(
            "currency_mismatch", f"Expected {request.currency}, got {history.currency}"
        )
    if history.calendar != request.calendar or history.exchange_mic != exchange_mic:
        raise ScreeningError(
            "calendar_mismatch", "History calendar/listing exchange does not match"
        )
    listing_sessions = trading_sessions(
        request.start_inclusive, request.end_exclusive, exchange_mic
    )
    if not listing_sessions.equals(sessions):
        raise ScreeningError(
            "calendar_mismatch",
            "Listing calendar is incompatible with the pilot window",
        )
    if (
        history.activity_convention not in ACTIVITY_CONVENTIONS
        or not isinstance(history.activity_reference, str)
        or not history.activity_reference.strip()
    ):
        raise ScreeningError(
            "activity_convention_unknown",
            "A supported verified activity convention and reference are required",
        )
    frame = history.observations
    if not isinstance(frame, pd.DataFrame) or not isinstance(
        frame.index, pd.DatetimeIndex
    ):
        raise ScreeningError(
            "invalid_history_sessions", "History requires daily DatetimeIndex labels"
        )
    if (
        frame.columns.has_duplicates
        or frame.index.tz is not None
        or frame.index.hasnans
    ):
        raise ScreeningError(
            "invalid_history_sessions",
            "History has duplicate columns or invalid session labels",
        )
    training = frame.loc[(frame.index >= sessions[0]) & (frame.index <= sessions[-1])]
    if not training.index.equals(sessions):
        raise ScreeningError(
            "insufficient_consecutive_history",
            "Require exactly the 253 chronological decision-window price sessions",
        )
    adjusted = _real_values(training, "adjusted_close")
    if (adjusted <= 0).any():
        raise ScreeningError(
            "invalid_adjusted_prices", "Adjusted prices must be positive"
        )
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        returns = adjusted[1:] / adjusted[:-1] - 1
    if not np.isfinite(returns).all() or (returns <= -1).any():
        raise ScreeningError(
            "invalid_training_returns",
            "Training returns must be finite and greater than -1",
        )
    activity = training.iloc[-60:]
    if history.activity_convention == "provider_daily_traded_value":
        values = _real_values(activity, "traded_value")
    else:
        close = _real_values(activity, "close")
        volume = _real_values(activity, "volume")
        if (close <= 0).any() or (volume < 0).any():
            raise ScreeningError(
                "invalid_activity_values",
                "Activity close must be positive and volume nonnegative",
            )
        with np.errstate(over="ignore", invalid="ignore"):
            values = close * volume
    if not np.isfinite(values).all() or (values < 0).any():
        raise ScreeningError(
            "invalid_activity_values", "Daily activity must be finite and nonnegative"
        )
    # Nonnegative ordered values allow a midpoint without adding two large
    # values or halving a positive subnormal value to zero.
    ordered = np.sort(values)
    lower_middle = ordered[29]
    upper_middle = ordered[30]
    median = float(lower_middle + (upper_middle - lower_middle) / 2)
    if not np.isfinite(median) or median <= 0:
        raise ScreeningError(
            "invalid_ranking_value", "Median activity must be finite and positive"
        )
    return median
