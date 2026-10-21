"""Offline tests of public-source request forms, parsing and complete caches."""

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import MagicMock, Mock
from urllib.parse import unquote, urlparse
from urllib.request import Request

import numpy as np
import pandas as pd
import pytest

from portfolio_lab.data.discovery import load_nasdaq_snapshot, write_nasdaq_snapshot
from portfolio_lab.data.market_pilot import (
    YAHOO_PROVIDER,
    _fetch,
    _mapping_verified,
    _no_history,
    acquire_classifications,
    acquire_histories,
    cached_yahoo_history,
    classification_cache,
    freeze_market_pilot,
    openfigi_request,
    parse_yahoo_screening,
    yahoo_url,
)
from portfolio_lab.data.screening import (
    LEGACY_CLASSIFICATION_POLICY,
    ClassificationEvidence,
    HistoryRequest,
    ScreeningError,
    candidate_id,
    classification_decision,
    history_ranking_value,
    screening_sessions,
)
from portfolio_lab.research.pilot import load_pilot_snapshot

DECISION = date(2023, 12, 29)
RETRIEVED = datetime(2026, 10, 21, 16, tzinfo=UTC)


@pytest.fixture
def directory(tmp_path):
    fixtures = Path(__file__).parents[1] / "fixtures/pilot"
    raw = {}
    for filename in ("nasdaqlisted.txt", "otherlisted.txt"):
        raw[filename] = (fixtures / filename).read_bytes()
    return write_nasdaq_snapshot(
        raw, tmp_path / "directory", retrieved_at_utc=RETRIEVED
    )


def response_for(raw):
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = raw
    response.status = 200
    response.headers = {"Content-Type": "application/json"}
    return response


def classification_body(jobs):
    response = []
    for job in jobs:
        symbol = job["idValue"]
        if symbol == "UNKN":
            response.append({"warning": "No identifier found."})
            continue
        types = {
            "UNIT": "Unit",
            "ADRR": "Depositary Receipt",
            "NYCO": "Closed-End Fund",
        }
        response.append(
            {
                "data": [
                    {
                        "ticker": symbol,
                        "marketSector": "Equity",
                        "securityType": types.get(symbol, "Common Stock"),
                        "securityType2": "Common Stock",
                        "figi": "INVENTED-" + symbol,
                    }
                ]
            }
        )
    return json.dumps(response, separators=(",", ":")).encode()


def request_for(symbol="S000"):
    sessions = screening_sessions(DECISION, "XNYS")
    return HistoryRequest(
        "invented:" + symbol,
        symbol,
        sessions[0].date(),
        date(2023, 12, 30),
        "USD",
        "XNYS",
    )


def chart_body(symbol="S000"):
    sessions = screening_sessions(DECISION, "XNYS")
    timestamps = []
    for session in sessions:
        local_open = session.tz_localize("America/New_York") + pd.Timedelta(
            hours=9, minutes=30
        )
        timestamps.append(int(local_open.timestamp()))
    value = 1000 + int(symbol[1:]) if symbol.startswith("S") else 500
    return json.dumps(
        {
            "chart": {
                "error": None,
                "result": [
                    {
                        "meta": {
                            "symbol": symbol,
                            "currency": "USD",
                            "exchangeName": "NMS",
                            "instrumentType": "EQUITY",
                            "exchangeTimezoneName": "America/New_York",
                            "regularMarketPrice": 999999,
                        },
                        "timestamp": timestamps,
                        "indicators": {
                            "quote": [
                                {"close": [10.0] * 253, "volume": [value / 10] * 253}
                            ],
                            "adjclose": [
                                {"adjclose": np.linspace(90, 110, 253).tolist()}
                            ],
                        },
                    }
                ],
            }
        }
    ).encode()


def ranking(history):
    return history_ranking_value(
        history,
        request_for(),
        provider=YAHOO_PROVIDER,
        exchange_mic="XNAS",
        sessions=screening_sessions(DECISION, "XNYS"),
    )


def make_classification_cache(directory, output, monkeypatch):
    def fetch(request, timeout):
        return response_for(classification_body(json.loads(request.data)))

    opener = Mock(side_effect=fetch)
    monkeypatch.setattr("portfolio_lab.data.market_pilot.urlopen", opener)
    monkeypatch.setattr(
        "portfolio_lab.data.market_pilot.time.sleep", lambda duration: None
    )
    acquire_classifications(directory, output)
    return opener


def test_actual_nasdaq_segment_is_used(directory):
    record = next(
        r
        for r in load_nasdaq_snapshot(directory).records
        if r["source_symbol"] == "S000"
    )
    for category, mic in [("Q", "XNGS"), ("G", "XNMS"), ("S", "XNCM")]:
        job = openfigi_request(dict(record, market_category=category))
        assert job == {
            "idType": "TICKER",
            "idValue": "S000",
            "micCode": mic,
            "includeUnlistedEquities": False,
        }
    assert openfigi_request(dict(record, market_category="unknown")) is None
    assert openfigi_request(dict(record, is_etf=True)) is None


def test_batch_acquisition_preserves_exact_bytes_and_indices(
    directory, tmp_path, monkeypatch
):
    output = tmp_path / "classification"
    opener = make_classification_cache(directory, output, monkeypatch)
    evidence = classification_cache(output)
    assert opener.call_count == 4
    record = next(
        r
        for r in load_nasdaq_snapshot(directory).records
        if r["source_symbol"] == "S000"
    )
    retained = evidence[candidate_id(record)]
    assert classification_decision(record, retained) == ([], "INVENTED-S000")
    assert retained.response_index is not None
    assert len(json.loads(retained.response)) == 10
    assert retained.response in [p.read_bytes() for p in output.glob("*/response.bin")]
    opener.reset_mock()
    acquire_classifications(directory, output)
    opener.assert_not_called()


def test_missing_completed_batch_is_rejected(directory, tmp_path, monkeypatch):
    output = tmp_path / "classification"
    make_classification_cache(directory, output, monkeypatch)
    (output / "00000/jobs.json").unlink()
    with pytest.raises(ValueError, match="Missing completed classification batch"):
        classification_cache(output)


def test_classification_raw_tampering_is_detected(directory, tmp_path, monkeypatch):
    output = tmp_path / "classification"
    make_classification_cache(directory, output, monkeypatch)
    (output / "00000/response.bin").write_bytes(b"[]")
    with pytest.raises(ValueError, match="checksum mismatch"):
        classification_cache(output)


def test_rehashed_wrong_batch_arity_is_detected(directory, tmp_path, monkeypatch):
    output = tmp_path / "classification"
    make_classification_cache(directory, output, monkeypatch)
    path = output / "00000"
    (path / "response.bin").write_bytes(b"[]")
    metadata = json.loads((path / "metadata.json").read_bytes())
    metadata["response_sha256"] = hashlib.sha256(b"[]").hexdigest()
    (path / "metadata.json").write_text(json.dumps(metadata))
    with pytest.raises(ValueError, match="response job count mismatch"):
        classification_cache(output)


def test_declared_request_rate_cannot_be_exceeded(directory, tmp_path):
    with pytest.raises(ValueError, match="at least 2.6 seconds"):
        acquire_classifications(directory, tmp_path / "cache", interval_seconds=1)


def test_v2_rejects_legacy_live_request_but_v1_remains_replayable(directory):
    record = next(
        r
        for r in load_nasdaq_snapshot(directory).records
        if r["source_symbol"] == "S000"
    )
    job = {
        "idType": "ID_EXCH_SYMBOL",
        "idValue": "S000",
        "micCode": "XNAS",
        "includeUnlistedEquities": False,
    }
    evidence = ClassificationEvidence(job, classification_body([job]), RETRIEVED)
    assert classification_decision(record, evidence)[0] == [
        "classification_identity_unverified"
    ]
    assert (
        classification_decision(record, evidence, policy=LEGACY_CLASSIFICATION_POLICY)[
            0
        ]
        == []
    )


@pytest.mark.parametrize("index", [-1, 2, True])
def test_invalid_batch_index_is_rejected(directory, index):
    record = next(
        r
        for r in load_nasdaq_snapshot(directory).records
        if r["source_symbol"] == "S000"
    )
    job = openfigi_request(record)
    evidence = ClassificationEvidence(
        job, classification_body([job]), RETRIEVED, response_index=index
    )
    assert classification_decision(record, evidence)[0] == [
        "classification_response_invalid"
    ]


def test_chart_parser_uses_close_and_keeps_source_body():
    raw = chart_body()
    history = parse_yahoo_screening(raw, request_for(), RETRIEVED, exchange_mic="XNAS")
    assert history.raw_response == raw
    assert (
        history.activity_convention
        == "split_adjusted_close_times_inverse_split_adjusted_volume"
    )
    assert ranking(history) == 1000.0
    assert history.observations["close"].iloc[0] == 10.0
    assert history.observations["adjusted_close"].iloc[0] == 90.0


def test_missing_volume_stays_missing_instead_of_becoming_zero():
    payload = json.loads(chart_body())
    payload["chart"]["result"][0]["indicators"]["quote"][0]["volume"][-1] = None
    history = parse_yahoo_screening(
        json.dumps(payload).encode(), request_for(), RETRIEVED, exchange_mic="XNAS"
    )
    assert pd.isna(history.observations["volume"].iloc[-1])
    with pytest.raises(ScreeningError):
        ranking(history)


def test_split_basis_rescaling_preserves_activity():
    payload = json.loads(chart_body())
    quotes = payload["chart"]["result"][0]["indicators"]["quote"][0]
    quotes["close"] = [1.0] * 253
    quotes["volume"] = [1000.0] * 253
    history = parse_yahoo_screening(
        json.dumps(payload).encode(), request_for(), RETRIEVED, exchange_mic="XNAS"
    )
    assert ranking(history) == 1000.0


def test_source_observations_after_decision_are_rejected():
    payload = json.loads(chart_body())
    payload["chart"]["result"][0]["timestamp"][-1] = int(
        datetime(2024, 1, 2, 15, tzinfo=UTC).timestamp()
    )
    with pytest.raises(ValueError, match="outside the training request"):
        parse_yahoo_screening(
            json.dumps(payload).encode(), request_for(), RETRIEVED, exchange_mic="XNAS"
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("symbol", "OTHER"),
        ("exchangeName", "PCX"),
        ("instrumentType", "ETF"),
        ("exchangeTimezoneName", "Europe/Stockholm"),
    ],
)
def test_unverified_chart_identity_is_rejected(field, value):
    payload = json.loads(chart_body())
    payload["chart"]["result"][0]["meta"][field] = value
    with pytest.raises(ValueError, match="identity is unverified"):
        parse_yahoo_screening(
            json.dumps(payload).encode(), request_for(), RETRIEVED, exchange_mic="XNAS"
        )


def test_url_only_requests_the_training_window():
    url = yahoo_url(request_for())
    assert "interval=1d" in url and "range=" not in url
    assert "period1=1672185600" in url and "period2=1703894400" in url


def test_fetch_error_is_cached_without_retry(tmp_path, monkeypatch):
    opener = Mock(side_effect=OSError("offline"))
    monkeypatch.setattr("portfolio_lab.data.market_pilot.urlopen", opener)
    output = tmp_path / "failed"
    metadata = _fetch(Request("https://example.invalid/"), output)
    assert metadata["status"] is None and "offline" in metadata["error"]
    assert (output / "response.bin").read_bytes() == b""
    opener.assert_called_once()


def test_no_history_is_an_exclusion_when_identity_is_verified(tmp_path, monkeypatch):
    unavailable = json.dumps(
        {
            "chart": {
                "result": None,
                "error": {
                    "code": "Bad Request",
                    "description": "Data doesn't exist for startDate = 1, endDate = 2",
                },
            }
        }
    ).encode()
    monkeypatch.setattr(
        "portfolio_lab.data.market_pilot.urlopen",
        lambda request, timeout: response_for(unavailable),
    )
    output = tmp_path / "history"
    _fetch(Request("https://example.invalid/chart"), output)
    search = b'{"quotes":[{"symbol":"S000","exchange":"NAS","quoteType":"EQUITY"}]}'
    monkeypatch.setattr(
        "portfolio_lab.data.market_pilot.urlopen",
        lambda request, timeout: response_for(search),
    )
    _fetch(Request("https://example.invalid/search"), output / "identity")
    history = cached_yahoo_history(output, request_for(), exchange_mic="XNAS")
    assert history.observations.empty and history.currency is None
    assert _mapping_verified(output, request_for(), "XNAS")
    with pytest.raises(ScreeningError) as failure:
        ranking(history)
    assert failure.value.reason == "history_unavailable"


def test_arbitrary_errors_are_not_reclassified_as_missing_history():
    assert (
        _no_history(
            b'{"chart":{"error":{"code":"Too Many Requests",'
            b'"description":"rate limited"}}}'
        )
        is None
    )
    assert _no_history(b"<html>Server error</html>") is None


def test_full_cached_workflow_reproduces_a_pilot_offline(
    directory, tmp_path, monkeypatch
):
    classification_path = tmp_path / "classification"
    make_classification_cache(directory, classification_path, monkeypatch)

    def fetch_chart(request, timeout):
        symbol = unquote(urlparse(request.full_url).path.rsplit("/", 1)[1])
        return response_for(chart_body(symbol))

    monkeypatch.setattr("portfolio_lab.data.market_pilot.urlopen", fetch_chart)
    history_path = tmp_path / "history"
    acquire_histories(directory, classification_path, history_path, DECISION)
    protocol_path = tmp_path / "protocol.json"
    protocol_path.write_text(
        '{"purpose":"invented offline test","decision_session":"2023-12-29"}\n'
    )
    output = freeze_market_pilot(
        directory,
        classification_path,
        history_path,
        tmp_path / "pilot",
        decision=DECISION,
        protocol_path=protocol_path,
        synthetic_data=True,
    )
    pilot = load_pilot_snapshot(output)
    assert len(pilot.selected_ids) == 30
    assert pilot.config.synthetic_data
    assert pilot.selected_ids[0].endswith(":S031")
    assert len(pilot.candidates) == 40
    assert (tmp_path / "source-manifest.json").exists()


def test_unknown_listing_category_cannot_pass_with_null_mic(directory):
    record = next(
        r
        for r in load_nasdaq_snapshot(directory).records
        if r["source_symbol"] == "S000"
    )
    record = dict(record, market_category="unknown")
    job = {
        "idType": "TICKER",
        "idValue": "S000",
        "micCode": None,
        "includeUnlistedEquities": False,
    }
    evidence = ClassificationEvidence(job, classification_body([job]), RETRIEVED)
    assert classification_decision(record, evidence)[0] == [
        "classification_identity_unverified"
    ]
