"""Load verified Yahoo snapshots and calculate decimal close-to-close returns."""

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import exchange_calendars
import numpy as np
import pandas as pd


@dataclass(frozen=True)
class PriceSnapshot:
    """Validated adjusted prices and the source metadata describing them."""

    prices: pd.DataFrame
    metadata: dict[str, Any]


def _trading_sessions(start: date, end: date, calendar: str) -> pd.DatetimeIndex:
    """Return expected session labels in [start, end), including holiday edges."""
    if start >= end:
        raise ValueError("Start date must be before the exclusive end date")
    try:
        market_calendar = exchange_calendars.get_calendar(
            calendar, start=start - timedelta(days=7), end=end + timedelta(days=7)
        )
    except Exception as error:
        raise ValueError(f"Cannot load calendar {calendar}: {error}") from error
    all_sessions = market_calendar.sessions
    sessions = all_sessions[(all_sessions >= str(start)) & (all_sessions < str(end))]
    if sessions.empty:
        raise ValueError("The requested range contains no trading sessions")
    return sessions


def _validate_prices(prices: pd.DataFrame) -> pd.DataFrame:
    """Check the complete price matrix and return a sorted copy."""
    if prices.empty:
        raise ValueError("Prices must contain at least one asset and one session")
    if prices.columns.has_duplicates:
        raise ValueError("Price columns must be unique")
    for symbol in prices.columns:
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("Price columns must be nonempty symbol strings")
    if not isinstance(prices.index, pd.DatetimeIndex):
        raise ValueError("Prices must have a DatetimeIndex of session dates")
    if prices.index.tz is not None:
        raise ValueError("Price sessions must be timezone-free exchange date labels")
    if prices.index.hasnans or not prices.index.equals(prices.index.normalize()):
        raise ValueError("Prices contain invalid daily session labels")
    if prices.index.has_duplicates:
        raise ValueError("Prices contain duplicate trading sessions")
    for symbol in prices.columns:
        values = prices[symbol]
        if (
            not pd.api.types.is_numeric_dtype(values)
            or pd.api.types.is_bool_dtype(values)
            or pd.api.types.is_complex_dtype(values)
        ):
            raise ValueError(f"{symbol}: prices must be real numeric values")
    numeric_values = prices.to_numpy(dtype=float)
    if not np.isfinite(numeric_values).all() or (numeric_values <= 0).any():
        raise ValueError(
            "Adjusted prices must be finite and positive; gaps are rejected"
        )
    return prices.astype(float).sort_index()


def _validate_sessions(
    prices: pd.DataFrame, expected_sessions: pd.DatetimeIndex
) -> None:
    missing = expected_sessions.difference(prices.index)
    unexpected = prices.index.difference(expected_sessions)
    if not missing.empty or not unexpected.empty:
        raise ValueError(
            "Price calendar mismatch; missing sessions "
            f"{missing.strftime('%Y-%m-%d').tolist()[:5]}, unexpected sessions "
            f"{unexpected.strftime('%Y-%m-%d').tolist()[:5]}"
        )


def load_yahoo_snapshot(directory: Path) -> PriceSnapshot:
    """Verify metadata and every source checksum before loading adjusted prices.

    Checksums detect changed files relative to the saved manifest; they do not
    authenticate Yahoo data or eliminate the accepted universe selection bias.
    """
    metadata_path = directory / "metadata.json"
    if not metadata_path.is_file():
        raise ValueError(f"Incomplete snapshot: missing {metadata_path}")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if not isinstance(metadata, dict):
        raise ValueError("Snapshot metadata must be a JSON object")
    if (
        type(metadata.get("schema_version")) is not int
        or metadata["schema_version"] != 1
    ):
        raise ValueError("Unsupported snapshot schema_version; expected 1")
    expected_fields = {
        "provider": "Yahoo Finance via yfinance",
        "interval": "1d",
        "adjustment": "Yahoo Adj Close: split- and dividend-adjusted closing prices",
    }
    for field, expected in expected_fields.items():
        if metadata.get(field) != expected:
            raise ValueError(f"Snapshot {field} must be {expected!r}")
    for field in ("currency", "calendar"):
        value = metadata.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Snapshot metadata requires a nonempty {field}")

    request = metadata.get("request")
    if not isinstance(request, dict):
        raise ValueError("Snapshot metadata requires a request date range")
    try:
        start = date.fromisoformat(request["start_inclusive"])
        end = date.fromisoformat(request["end_exclusive"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("Snapshot request dates must be valid ISO dates") from error
    sessions = _trading_sessions(start, end, metadata["calendar"])

    assets = metadata.get("assets")
    if not isinstance(assets, list) or not assets:
        raise ValueError("Snapshot metadata requires a nonempty assets list")
    symbols = []
    expected_files = {"adjusted_close.csv"}
    for asset in assets:
        if not isinstance(asset, dict):
            raise ValueError("Each snapshot asset must be a metadata object")
        symbol = asset.get("symbol")
        history_file = asset.get("history_file")
        if not isinstance(symbol, str) or not symbol.strip() or symbol in symbols:
            raise ValueError("Snapshot asset symbols must be nonempty and unique")
        if not isinstance(history_file, str) or history_file in expected_files:
            raise ValueError("Each snapshot asset requires a distinct history_file")
        symbols.append(symbol)
        expected_files.add(history_file)

    checksums = metadata.get("sha256")
    if not isinstance(checksums, dict) or set(checksums) != expected_files:
        raise ValueError(
            "Snapshot checksums must cover the price panel and all histories"
        )
    panel_bytes = b""
    root = directory.resolve()
    for filename, expected_checksum in checksums.items():
        file_path = (directory / filename).resolve()
        if not file_path.is_relative_to(root):
            raise ValueError(f"Snapshot file escapes its directory: {filename}")
        if not isinstance(expected_checksum, str) or not re.fullmatch(
            r"[0-9a-f]{64}", expected_checksum
        ):
            raise ValueError(f"Invalid SHA-256 checksum for {filename}")
        contents = file_path.read_bytes()
        if hashlib.sha256(contents).hexdigest() != expected_checksum:
            raise ValueError(f"Checksum mismatch for {filename}")
        if filename == "adjusted_close.csv":
            panel_bytes = contents

    # Check the literal header before pandas can rename duplicate CSV columns.
    header = next(csv.reader(io.StringIO(panel_bytes.decode("utf-8"))), [])
    if header != ["session", *symbols]:
        raise ValueError("Adjusted-price columns must match metadata symbols in order")
    prices = pd.read_csv(
        io.BytesIO(panel_bytes), index_col="session", float_precision="round_trip"
    )
    labels = prices.index
    try:
        prices.index = pd.to_datetime(labels, format="%Y-%m-%d", errors="raise")
    except (TypeError, ValueError) as error:
        raise ValueError("Snapshot sessions must be ISO dates, YYYY-MM-DD") from error
    if prices.index.strftime("%Y-%m-%d").tolist() != labels.tolist():
        raise ValueError("Snapshot sessions must be ISO dates, YYYY-MM-DD")
    prices = _validate_prices(prices)
    _validate_sessions(prices, sessions)
    count = metadata.get("session_count")
    if type(count) is not int or count != len(prices):
        raise ValueError("Snapshot session_count does not match its price panel")
    return PriceSnapshot(prices=prices, metadata=metadata)


def calculate_returns(prices: pd.DataFrame, *, calendar: str) -> pd.DataFrame:
    """Calculate decimal simple returns on a complete adjusted-price matrix.

    Row d is the change from the preceding session's close to close d. The first
    price establishes the initial valuation and has no return row. Dividends are
    already represented by the adjusted prices and must not be added again.
    """
    prices = _validate_prices(prices)
    start = prices.index[0].date()
    end = prices.index[-1].date() + timedelta(days=1)
    _validate_sessions(prices, _trading_sessions(start, end, calendar))
    if len(prices) < 2:
        raise ValueError(
            "At least two price sessions are required to calculate returns"
        )
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        returns = (prices / prices.shift(1) - 1).iloc[1:]
    values = returns.to_numpy()
    if not np.isfinite(values).all() or (values <= -1).any():
        raise ValueError("Calculated returns must be finite and greater than -1")
    return returns
