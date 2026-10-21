"""Snapshot integrity and return calculations using hand-worked price examples."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from portfolio_lab.data.preparation import calculate_returns, load_yahoo_snapshot


@pytest.fixture
def prices():
    return pd.DataFrame(
        {"AAA": [100.0, 102.0, 99.96], "BBB": [50.0, 50.0, 55.0]},
        index=pd.date_range("2024-01-02", periods=3, name="session"),
    )


@pytest.fixture
def snapshot_directory(tmp_path):
    directory = tmp_path / "snapshot"
    directory.mkdir()
    (directory / "raw").mkdir()
    # These raw actions deliberately differ from the adjusted-price panel. Return
    # preparation must use the panel and must not apply dividends or splits again.
    raw_history = (
        "Date,Close,Adj Close,Dividends,Stock Splits\n"
        "2024-01-02,100,100,0,0\n"
        "2024-01-03,102,102,1,0\n"
        "2024-01-04,49.98,99.96,0,2\n"
    )
    for filename in ("raw/001.csv", "raw/002.csv"):
        (directory / filename).write_text(raw_history, encoding="utf-8")
    (directory / "adjusted_close.csv").write_text(
        "session,AAA,BBB\n2024-01-02,100,50\n2024-01-03,102,50\n2024-01-04,99.96,55\n",
        encoding="utf-8",
    )
    checksums = {}
    for filename in ("raw/001.csv", "raw/002.csv", "adjusted_close.csv"):
        checksums[filename] = hashlib.sha256(
            (directory / filename).read_bytes()
        ).hexdigest()
    metadata = {
        "schema_version": 1,
        "provider": "Yahoo Finance via yfinance",
        "interval": "1d",
        "adjustment": "Yahoo Adj Close: split- and dividend-adjusted closing prices",
        "currency": "USD",
        "calendar": "XNYS",
        "request": {"start_inclusive": "2024-01-01", "end_exclusive": "2024-01-05"},
        "assets": [
            {"symbol": "AAA", "history_file": "raw/001.csv"},
            {"symbol": "BBB", "history_file": "raw/002.csv"},
        ],
        "session_count": 3,
        "sha256": checksums,
        "universe_policy": "fixed-universe demonstration; survivorship bias accepted",
    }
    write_metadata(directory, metadata)
    return directory


def read_metadata(directory: Path) -> dict:
    return json.loads((directory / "metadata.json").read_text())


def write_metadata(directory: Path, metadata: dict) -> None:
    (directory / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")


def replace_panel(directory: Path, contents: str) -> None:
    """Make a checksum-consistent malformed fixture to exercise data validation."""
    panel_file = directory / "adjusted_close.csv"
    panel_file.write_text(contents, encoding="utf-8")
    metadata = read_metadata(directory)
    metadata["sha256"]["adjusted_close.csv"] = hashlib.sha256(
        panel_file.read_bytes()
    ).hexdigest()
    write_metadata(directory, metadata)


def test_load_snapshot_preserves_prices_and_metadata(snapshot_directory, prices):
    metadata_before = (snapshot_directory / "metadata.json").read_bytes()

    snapshot = load_yahoo_snapshot(snapshot_directory)

    pd.testing.assert_frame_equal(snapshot.prices, prices, check_freq=False)
    assert snapshot.metadata["currency"] == "USD"
    assert snapshot.metadata["calendar"] == "XNYS"
    assert "survivorship bias accepted" in snapshot.metadata["universe_policy"]
    assert (snapshot_directory / "metadata.json").read_bytes() == metadata_before


def test_snapshot_to_returns_uses_adjusted_prices_without_reapplying_actions(
    snapshot_directory,
):
    snapshot = load_yahoo_snapshot(snapshot_directory)

    returns = calculate_returns(snapshot.prices, calendar=snapshot.metadata["calendar"])

    expected = pd.DataFrame(
        {"AAA": [0.02, -0.02], "BBB": [0.0, 0.10]},
        index=pd.date_range("2024-01-03", periods=2, name="session"),
    )
    pd.testing.assert_frame_equal(
        returns, expected, check_freq=False, atol=1e-14, rtol=0
    )


def test_incomplete_snapshot_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="Incomplete snapshot"):
        load_yahoo_snapshot(tmp_path)


@pytest.mark.parametrize("schema_version", [2, True, None])
def test_unsupported_schema_is_rejected(snapshot_directory, schema_version):
    metadata = read_metadata(snapshot_directory)
    metadata["schema_version"] = schema_version
    write_metadata(snapshot_directory, metadata)

    with pytest.raises(ValueError, match="schema_version"):
        load_yahoo_snapshot(snapshot_directory)


def test_wrong_adjustment_convention_is_rejected(snapshot_directory):
    metadata = read_metadata(snapshot_directory)
    metadata["adjustment"] = "unadjusted close"
    write_metadata(snapshot_directory, metadata)

    with pytest.raises(ValueError, match="adjustment"):
        load_yahoo_snapshot(snapshot_directory)


def test_missing_calendar_is_rejected(snapshot_directory):
    metadata = read_metadata(snapshot_directory)
    del metadata["calendar"]
    write_metadata(snapshot_directory, metadata)

    with pytest.raises(ValueError, match="calendar"):
        load_yahoo_snapshot(snapshot_directory)


def test_invalid_request_dates_are_rejected(snapshot_directory):
    metadata = read_metadata(snapshot_directory)
    metadata["request"]["end_exclusive"] = "not-a-date"
    write_metadata(snapshot_directory, metadata)

    with pytest.raises(ValueError, match="request dates"):
        load_yahoo_snapshot(snapshot_directory)


@pytest.mark.parametrize("filename", ["adjusted_close.csv", "raw/001.csv"])
def test_changed_source_file_is_rejected(snapshot_directory, filename):
    with (snapshot_directory / filename).open("a") as source:
        source.write("changed\n")

    with pytest.raises(ValueError, match=f"Checksum mismatch for {filename}"):
        load_yahoo_snapshot(snapshot_directory)


def test_missing_checksum_is_rejected(snapshot_directory):
    metadata = read_metadata(snapshot_directory)
    del metadata["sha256"]["raw/002.csv"]
    write_metadata(snapshot_directory, metadata)

    with pytest.raises(ValueError, match="checksums must cover"):
        load_yahoo_snapshot(snapshot_directory)


def test_missing_source_file_is_rejected(snapshot_directory):
    (snapshot_directory / "raw/001.csv").unlink()

    with pytest.raises(FileNotFoundError):
        load_yahoo_snapshot(snapshot_directory)


def test_manifest_cannot_reference_files_outside_snapshot(snapshot_directory):
    metadata = read_metadata(snapshot_directory)
    metadata["assets"][0]["history_file"] = "../outside.csv"
    checksum = metadata["sha256"].pop("raw/001.csv")
    metadata["sha256"]["../outside.csv"] = checksum
    write_metadata(snapshot_directory, metadata)

    with pytest.raises(ValueError, match="escapes its directory"):
        load_yahoo_snapshot(snapshot_directory)


def test_duplicate_asset_symbols_are_rejected(snapshot_directory):
    metadata = read_metadata(snapshot_directory)
    metadata["assets"][1]["symbol"] = "AAA"
    write_metadata(snapshot_directory, metadata)

    with pytest.raises(ValueError, match="symbols must be nonempty and unique"):
        load_yahoo_snapshot(snapshot_directory)


@pytest.mark.parametrize(
    "header", ["session,BBB,AAA", "session,AAA,AAA", "session,AAA"]
)
def test_price_columns_must_match_declared_universe(snapshot_directory, header):
    replace_panel(snapshot_directory, header + "\n2024-01-02,100,50\n")

    with pytest.raises(ValueError, match="columns must match"):
        load_yahoo_snapshot(snapshot_directory)


def test_session_count_mismatch_is_rejected(snapshot_directory):
    metadata = read_metadata(snapshot_directory)
    metadata["session_count"] = 2
    write_metadata(snapshot_directory, metadata)

    with pytest.raises(ValueError, match="session_count"):
        load_yahoo_snapshot(snapshot_directory)


@pytest.mark.parametrize("missing_date", ["2024-01-02", "2024-01-03", "2024-01-04"])
def test_missing_requested_session_is_rejected(snapshot_directory, missing_date):
    lines = (snapshot_directory / "adjusted_close.csv").read_text().splitlines()
    kept_lines = []
    for line in lines:
        if not line.startswith(missing_date):
            kept_lines.append(line)
    replace_panel(snapshot_directory, "\n".join(kept_lines) + "\n")

    with pytest.raises(ValueError, match="calendar mismatch; missing sessions"):
        load_yahoo_snapshot(snapshot_directory)


def test_malformed_session_label_is_rejected(snapshot_directory):
    contents = (snapshot_directory / "adjusted_close.csv").read_text()
    replace_panel(snapshot_directory, contents.replace("2024-01-03", "2024-1-3"))

    with pytest.raises(ValueError, match="ISO dates"):
        load_yahoo_snapshot(snapshot_directory)


def test_missing_price_in_snapshot_is_rejected(snapshot_directory):
    contents = (snapshot_directory / "adjusted_close.csv").read_text()
    replace_panel(snapshot_directory, contents.replace("102,50", ",50"))

    with pytest.raises(ValueError, match="finite and positive"):
        load_yahoo_snapshot(snapshot_directory)


def test_returns_preserve_alignment_and_leave_input_unchanged(prices):
    unsorted = prices.iloc[::-1]
    before = unsorted.copy(deep=True)

    returns = calculate_returns(unsorted, calendar="XNYS")

    assert returns.index.tolist() == prices.index[1:].tolist()
    assert returns.columns.tolist() == ["AAA", "BBB"]
    np.testing.assert_allclose(returns["AAA"], [0.02, -0.02], atol=1e-14, rtol=0)
    pd.testing.assert_frame_equal(unsorted, before)


def test_weekends_and_exchange_holidays_do_not_create_missing_returns():
    # Friday to Tuesday spans a weekend and the Martin Luther King Jr. holiday.
    prices = pd.DataFrame(
        {"AAA": [100.0, 102.0]},
        index=pd.to_datetime(["2024-01-12", "2024-01-16"]),
    )

    returns = calculate_returns(prices, calendar="XNYS")

    assert returns.index.tolist() == [pd.Timestamp("2024-01-16")]
    assert returns.iloc[0, 0] == pytest.approx(0.02)


def test_missing_trading_session_cannot_be_bridged(prices):
    with pytest.raises(ValueError, match="missing sessions.*2024-01-03"):
        calculate_returns(prices.drop(prices.index[1]), calendar="XNYS")


def test_duplicate_price_sessions_are_rejected(prices):
    prices = pd.concat([prices, prices.iloc[:1]])

    with pytest.raises(ValueError, match="duplicate trading sessions"):
        calculate_returns(prices, calendar="XNYS")


def test_non_session_price_is_rejected(prices):
    prices.loc[pd.Timestamp("2024-01-01")] = [100, 50]

    with pytest.raises(ValueError, match="unexpected sessions.*2024-01-01"):
        calculate_returns(prices, calendar="XNYS")


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf, 0.0, -1.0])
def test_invalid_input_price_is_rejected(prices, value):
    prices.loc[prices.index[1], "AAA"] = value

    with pytest.raises(ValueError, match="finite and positive"):
        calculate_returns(prices, calendar="XNYS")


def test_non_numeric_prices_are_rejected(prices):
    prices["AAA"] = ["100", "bad", "102"]

    with pytest.raises(ValueError, match="real numeric values"):
        calculate_returns(prices, calendar="XNYS")


def test_boolean_prices_are_rejected(prices):
    prices["AAA"] = [True, True, True]

    with pytest.raises(ValueError, match="AAA: prices must be real numeric"):
        calculate_returns(prices, calendar="XNYS")


def test_complex_prices_are_rejected(prices):
    prices["AAA"] = [100 + 1j, 102 + 1j, 103 + 1j]

    with pytest.raises(ValueError, match="AAA: prices must be real numeric"):
        calculate_returns(prices, calendar="XNYS")


def test_duplicate_price_columns_are_rejected(prices):
    prices.columns = ["AAA", "AAA"]

    with pytest.raises(ValueError, match="columns must be unique"):
        calculate_returns(prices, calendar="XNYS")


def test_intraday_timestamps_are_rejected(prices):
    prices.index = prices.index + pd.Timedelta(hours=12)

    with pytest.raises(ValueError, match="invalid daily session labels"):
        calculate_returns(prices, calendar="XNYS")


def test_single_price_has_no_calculable_return(prices):
    with pytest.raises(ValueError, match="At least two price sessions"):
        calculate_returns(prices.iloc[:1], calendar="XNYS")


def test_empty_prices_are_rejected():
    with pytest.raises(ValueError, match="at least one asset and one session"):
        calculate_returns(pd.DataFrame(), calendar="XNYS")


def test_timezone_aware_session_labels_are_rejected(prices):
    prices.index = prices.index.tz_localize("America/New_York")

    with pytest.raises(ValueError, match="timezone-free"):
        calculate_returns(prices, calendar="XNYS")


def test_nonfinite_calculated_return_is_rejected(prices):
    prices["AAA"] = [1e-300, 1e300, 1e300]

    with pytest.raises(ValueError, match="Calculated returns must be finite"):
        calculate_returns(prices, calendar="XNYS")


def test_return_rounded_to_total_loss_is_rejected(prices):
    prices["AAA"] = [1e300, 1e-300, 1e-300]

    with pytest.raises(ValueError, match="greater than -1"):
        calculate_returns(prices, calendar="XNYS")
