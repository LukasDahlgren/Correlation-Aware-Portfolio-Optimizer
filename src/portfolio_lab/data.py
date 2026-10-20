"""Download Yahoo Finance daily prices into reproducible local snapshots."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from importlib.metadata import version
from pathlib import Path

import exchange_calendars
import numpy as np
import pandas as pd
import yfinance as yf


def _adjusted_close(
    history: pd.DataFrame, symbol: str, sessions: pd.DatetimeIndex
) -> pd.Series:
    """Validate prices against every requested session, without filling gaps."""
    if history.empty or "Adj Close" not in history.columns:
        raise ValueError(f"{symbol}: Yahoo returned no adjusted closing prices")
    if not isinstance(history.index, pd.DatetimeIndex):
        raise ValueError(f"{symbol}: expected trading dates in the Yahoo response")

    # Strip the timezone without converting: dates label local exchange sessions.
    prices = history["Adj Close"].copy()
    prices.index = history.index.tz_localize(None)
    if prices.index.hasnans or not prices.index.equals(prices.index.normalize()):
        raise ValueError(f"{symbol}: invalid daily session labels")
    if prices.index.has_duplicates:
        raise ValueError(f"{symbol}: duplicate trading sessions")
    prices = prices.sort_index()

    missing = sessions.difference(prices.index)
    unexpected = prices.index.difference(sessions)
    if not missing.empty or not unexpected.empty:
        raise ValueError(
            f"{symbol}: calendar mismatch; missing sessions "
            f"{missing.strftime('%Y-%m-%d').tolist()[:5]}, unexpected sessions "
            f"{unexpected.strftime('%Y-%m-%d').tolist()[:5]}"
        )
    if not pd.api.types.is_numeric_dtype(prices):
        raise ValueError(f"{symbol}: adjusted prices must be numeric")
    if not np.isfinite(prices.to_numpy()).all() or (prices <= 0).any():
        raise ValueError(f"{symbol}: adjusted prices must be finite and positive")
    return prices.rename(symbol)


def download_yahoo_snapshot(
    symbols: list[str],
    start: date,
    end: date,
    output: Path,
    *,
    currency: str,
    calendar: str,
) -> Path:
    """Save daily history, adjusted prices and provenance; end is exclusive.

    Symbols identify columns in this provider snapshot, not permanent security
    IDs. This development source accepts survivorship bias in a fixed universe.
    """
    symbols = [symbol.strip().upper() for symbol in symbols]
    if not symbols or any(not symbol for symbol in symbols):
        raise ValueError("Specify at least one nonempty Yahoo symbol")
    if len(set(symbols)) != len(symbols):
        raise ValueError("Yahoo symbols must be unique")
    if start >= end:
        raise ValueError("Start date must be before the exclusive end date")
    if output.exists():
        raise FileExistsError(f"Snapshot already exists: {output}")
    currency = currency.strip().upper()
    if not currency:
        raise ValueError("Specify the expected price currency")

    try:
        # Include padding so holiday/weekend boundaries are valid calendar bounds.
        market_calendar = exchange_calendars.get_calendar(
            calendar, start=start - timedelta(days=7), end=end + timedelta(days=7)
        )
    except Exception as error:
        raise ValueError(f"Cannot load calendar {calendar}: {error}") from error
    all_sessions = market_calendar.sessions
    sessions = all_sessions[(all_sessions >= str(start)) & (all_sessions < str(end))]
    if sessions.empty:
        raise ValueError("The requested range contains no trading sessions")

    retrieved_at = datetime.now(UTC).isoformat()
    histories: list[pd.DataFrame] = []
    provider_metadata: list[dict] = []
    adjusted_prices: list[pd.Series] = []
    for symbol in symbols:
        try:
            ticker = yf.Ticker(symbol)
            history = ticker.history(
                start=start.isoformat(),
                end=end.isoformat(),
                interval="1d",
                auto_adjust=False,
                back_adjust=False,
                actions=True,
                repair=False,
                keepna=True,
                rounding=False,
                raise_errors=True,
                timeout=30,
            )
            metadata = dict(ticker.get_history_metadata())
        except Exception as error:
            raise ValueError(f"Yahoo download failed for {symbol}: {error}") from error
        if metadata.get("currency") != currency:
            raise ValueError(
                f"{symbol}: expected currency {currency}, "
                f"Yahoo reported {metadata.get('currency')!r}"
            )
        adjusted_prices.append(_adjusted_close(history, symbol, sessions))
        histories.append(history)
        provider_metadata.append(metadata)

    # Validate the entire request before creating a snapshot. Never overwrite one.
    output.mkdir(parents=True, exist_ok=False)
    raw_directory = output / "raw"
    raw_directory.mkdir()
    files: dict[str, str] = {}
    assets = []
    for index, symbol in enumerate(symbols):
        filename = f"raw/{index + 1:03d}.csv"
        histories[index].to_csv(output / filename, float_format="%.17g")
        files[filename] = hashlib.sha256((output / filename).read_bytes()).hexdigest()
        assets.append(
            {
                "symbol": symbol,
                "history_file": filename,
                "provider_metadata": provider_metadata[index],
            }
        )

    panel = pd.concat(adjusted_prices, axis=1)
    panel.to_csv(
        output / "adjusted_close.csv",
        index_label="session",
        date_format="%Y-%m-%d",
        float_format="%.17g",
    )
    files["adjusted_close.csv"] = hashlib.sha256(
        (output / "adjusted_close.csv").read_bytes()
    ).hexdigest()
    manifest = {
        "schema_version": 1,
        "provider": "Yahoo Finance via yfinance",
        "retrieved_at_utc": retrieved_at,
        "request": {"start_inclusive": str(start), "end_exclusive": str(end)},
        "currency": currency,
        "calendar": calendar,
        "interval": "1d",
        "adjustment": "Yahoo Adj Close: split- and dividend-adjusted closing prices",
        "raw_history": "Unmodified yfinance history response serialized as CSV",
        "fields": {
            "session": "Exchange-local trading date, YYYY-MM-DD",
            "adjusted_close.csv": "One adjusted price column per Yahoo symbol",
        },
        "universe_policy": "fixed-universe demonstration; survivorship bias accepted",
        "assets": assets,
        "session_count": len(panel),
        "versions": {
            "yfinance": version("yfinance"),
            "exchange-calendars": version("exchange-calendars"),
            "pandas": version("pandas"),
        },
        "sha256": files,
    }
    # Written last: only a snapshot with this manifest is complete.
    (output / "metadata.json").write_text(
        json.dumps(manifest, indent=2, default=str) + "\n", encoding="utf-8"
    )
    return output
