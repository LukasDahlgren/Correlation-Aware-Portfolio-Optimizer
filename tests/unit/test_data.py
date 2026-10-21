"""Offline checks for Yahoo snapshots using artificial provider responses."""

import hashlib
import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

from portfolio_lab.data.yahoo import download_yahoo_snapshot


@pytest.fixture
def yahoo(monkeypatch):
    # New Year's Day is a holiday. January 2, 3 and 4 are the expected sessions.
    history = pd.DataFrame(
        {
            "Close": [100.0, 101.0, 102.0],
            "Adj Close": [90.0, 90.9, 91.8],
            "Dividends": [0.0, 1.0, 0.0],
            "Stock Splits": [0.0, 0.0, 0.0],
        },
        index=pd.date_range("2024-01-02", periods=3, tz="America/New_York"),
    )
    ticker = SimpleNamespace(
        history=Mock(return_value=history),
        get_history_metadata=Mock(
            return_value={"currency": "USD", "exchangeTimezoneName": "America/New_York"}
        ),
    )
    factory = Mock(return_value=ticker)
    monkeypatch.setattr("portfolio_lab.data.yahoo.yf.Ticker", factory)
    return SimpleNamespace(history=history, ticker=ticker, factory=factory)


def save_snapshot(tmp_path, symbols=None, **overrides):
    arguments = {
        "symbols": ["AAA", "BBB"] if symbols is None else symbols,
        "start": date(2024, 1, 1),
        "end": date(2024, 1, 5),
        "output": tmp_path / "snapshot",
        "currency": "USD",
        "calendar": "XNYS",
    }
    arguments.update(overrides)
    return download_yahoo_snapshot(**arguments)


def test_snapshot_preserves_provider_data_adjustments_and_provenance(tmp_path, yahoo):
    original = yahoo.history.copy(deep=True)

    output = save_snapshot(tmp_path, symbols=["aaa", "BBB"])

    panel = pd.read_csv(output / "adjusted_close.csv")
    assert panel.columns.tolist() == ["session", "AAA", "BBB"]
    assert panel["session"].tolist() == ["2024-01-02", "2024-01-03", "2024-01-04"]
    np.testing.assert_allclose(panel["AAA"], [90.0, 90.9, 91.8])
    raw = pd.read_csv(output / "raw/001.csv", index_col=0)
    np.testing.assert_allclose(raw["Close"], original["Close"])
    np.testing.assert_allclose(raw["Dividends"], original["Dividends"])
    pd.testing.assert_frame_equal(yahoo.history, original)

    metadata = json.loads((output / "metadata.json").read_text())
    assert metadata["request"] == {
        "start_inclusive": "2024-01-01",
        "end_exclusive": "2024-01-05",
    }
    assert metadata["currency"] == "USD"
    assert metadata["calendar"] == "XNYS"
    assert metadata["session_count"] == 3
    assert "survivorship bias accepted" in metadata["universe_policy"]
    assert metadata["assets"][0]["symbol"] == "AAA"
    assert metadata["retrieved_at_utc"].endswith("+00:00")
    for filename, checksum in metadata["sha256"].items():
        assert hashlib.sha256((output / filename).read_bytes()).hexdigest() == checksum
    request = yahoo.ticker.history.call_args.kwargs
    assert request["auto_adjust"] is False
    assert request["repair"] is False
    assert request["keepna"] is True
    assert request["actions"] is True
    assert request["raise_errors"] is True
    assert request["end"] == "2024-01-05"


def test_single_symbol_and_unsorted_dates(tmp_path, yahoo):
    yahoo.ticker.history.return_value = yahoo.history.iloc[::-1]

    output = save_snapshot(tmp_path, symbols=["AAA"])

    panel = pd.read_csv(output / "adjusted_close.csv")
    assert panel.columns.tolist() == ["session", "AAA"]
    assert panel["session"].tolist() == ["2024-01-02", "2024-01-03", "2024-01-04"]


def test_missing_session_is_rejected_without_creating_snapshot(tmp_path, yahoo):
    yahoo.ticker.history.return_value = yahoo.history.drop(yahoo.history.index[1])

    with pytest.raises(ValueError, match="AAA: calendar mismatch; missing.*2024-01-03"):
        save_snapshot(tmp_path)

    assert not (tmp_path / "snapshot").exists()


def test_partial_multi_symbol_response_does_not_drop_failed_symbol(tmp_path, yahoo):
    yahoo.ticker.history.side_effect = [yahoo.history, pd.DataFrame()]

    with pytest.raises(ValueError, match="BBB: Yahoo returned no adjusted"):
        save_snapshot(tmp_path)

    assert not (tmp_path / "snapshot").exists()


def test_unexpected_session_is_rejected(tmp_path, yahoo):
    yahoo.history.loc[pd.Timestamp("2024-01-01", tz="America/New_York")] = [1, 1, 0, 0]

    with pytest.raises(ValueError, match="unexpected sessions.*2024-01-01"):
        save_snapshot(tmp_path)


def test_duplicate_sessions_are_rejected(tmp_path, yahoo):
    yahoo.ticker.history.return_value = pd.concat(
        [yahoo.history, yahoo.history.iloc[:1]]
    )

    with pytest.raises(ValueError, match="duplicate trading sessions"):
        save_snapshot(tmp_path)


@pytest.mark.parametrize("price", [np.nan, np.inf, -np.inf, 0.0, -1.0])
def test_invalid_adjusted_prices_are_rejected(tmp_path, yahoo, price):
    yahoo.history.loc[yahoo.history.index[1], "Adj Close"] = price

    with pytest.raises(ValueError, match="finite and positive"):
        save_snapshot(tmp_path)


def test_boolean_adjusted_prices_are_rejected_before_saving(tmp_path, yahoo):
    yahoo.history["Adj Close"] = [True, True, True]

    with pytest.raises(ValueError, match="AAA: adjusted prices must be real numeric"):
        save_snapshot(tmp_path)

    assert not (tmp_path / "snapshot").exists()


def test_complex_adjusted_prices_are_rejected_before_saving(tmp_path, yahoo):
    yahoo.history["Adj Close"] = [90 + 1j, 91 + 1j, 92 + 1j]

    with pytest.raises(ValueError, match="AAA: adjusted prices must be real numeric"):
        save_snapshot(tmp_path)

    assert not (tmp_path / "snapshot").exists()


def test_non_numeric_adjusted_prices_are_rejected_before_saving(tmp_path, yahoo):
    yahoo.history["Adj Close"] = ["90", "bad", "92"]

    with pytest.raises(ValueError, match="AAA: adjusted prices must be real numeric"):
        save_snapshot(tmp_path)

    assert not (tmp_path / "snapshot").exists()


def test_empty_response_is_rejected(tmp_path, yahoo):
    yahoo.ticker.history.return_value = pd.DataFrame()

    with pytest.raises(ValueError, match="no adjusted closing prices"):
        save_snapshot(tmp_path)


def test_unadjusted_close_cannot_replace_missing_adjusted_close(tmp_path, yahoo):
    yahoo.ticker.history.return_value = yahoo.history.drop(columns="Adj Close")

    with pytest.raises(ValueError, match="no adjusted closing prices"):
        save_snapshot(tmp_path)


def test_currency_mismatch_is_rejected(tmp_path, yahoo):
    yahoo.ticker.get_history_metadata.return_value = {"currency": "SEK"}

    with pytest.raises(ValueError, match="AAA: expected currency USD.*SEK"):
        save_snapshot(tmp_path)


def test_missing_currency_metadata_is_rejected(tmp_path, yahoo):
    yahoo.ticker.get_history_metadata.return_value = {}

    with pytest.raises(ValueError, match="AAA: expected currency USD.*None"):
        save_snapshot(tmp_path)


def test_provider_failure_identifies_symbol(tmp_path, yahoo):
    yahoo.ticker.history.side_effect = RuntimeError("request timed out")

    with pytest.raises(ValueError, match="Yahoo download failed for AAA.*timed out"):
        save_snapshot(tmp_path)

    assert not (tmp_path / "snapshot").exists()


def test_existing_snapshot_is_preserved(tmp_path, yahoo):
    output = save_snapshot(tmp_path)
    original = (output / "metadata.json").read_bytes()
    yahoo.factory.reset_mock()

    with pytest.raises(FileExistsError, match="Snapshot already exists"):
        save_snapshot(tmp_path)

    assert (output / "metadata.json").read_bytes() == original
    yahoo.factory.assert_not_called()


def test_duplicate_symbols_are_rejected_before_download(tmp_path, yahoo):
    with pytest.raises(ValueError, match="must be unique"):
        save_snapshot(tmp_path, symbols=["AAA", "aaa"])

    yahoo.factory.assert_not_called()


def test_empty_universe_is_rejected(tmp_path, yahoo):
    with pytest.raises(ValueError, match="at least one"):
        save_snapshot(tmp_path, symbols=[])

    yahoo.factory.assert_not_called()


def test_reversed_dates_are_rejected(tmp_path, yahoo):
    with pytest.raises(ValueError, match="Start date must be before"):
        save_snapshot(tmp_path, start=date(2024, 1, 6))

    yahoo.factory.assert_not_called()


def test_unknown_calendar_is_rejected(tmp_path, yahoo):
    with pytest.raises(ValueError, match="Cannot load calendar UNKNOWN"):
        save_snapshot(tmp_path, calendar="UNKNOWN")

    yahoo.factory.assert_not_called()


def test_weekend_only_range_is_rejected(tmp_path, yahoo):
    with pytest.raises(ValueError, match="no trading sessions"):
        save_snapshot(tmp_path, start=date(2024, 1, 6), end=date(2024, 1, 8))

    yahoo.factory.assert_not_called()
