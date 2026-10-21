"""Hand-calculated, offline classification and screening rules."""

import json
from dataclasses import replace
from datetime import date

import numpy as np
import pandas as pd
import pytest
from pilot_fixtures import DECISION, evidence_for, history_for

from portfolio_lab.data.discovery import parse_directory
from portfolio_lab.data.screening import (
    HistoryRequest,
    ScreeningError,
    candidate_id,
    classification_decision,
    history_ranking_value,
    screening_sessions,
)


@pytest.fixture
def record():
    raw = (
        b"Symbol|Security Name|Market Category|Test Issue|Financial Status|"
        b"Round Lot Size|ETF|NextShares\n"
        b"AAAA|Invented Company Common Stock|Q|N|N|100|N|N\n"
        b"File Creation Time: 0131202417:03|||||||\n"
    )
    return parse_directory(raw, "nasdaqlisted.txt").records[0]


def rank(history, record):
    sessions = screening_sessions(DECISION, "XNYS")
    request = HistoryRequest(
        candidate_id(record),
        record["source_symbol"],
        sessions[0].date(),
        date(2024, 2, 1),
        "USD",
        "XNYS",
    )
    return history_ranking_value(
        history,
        request,
        provider="invented-provider",
        exchange_mic="XNAS",
        sessions=sessions,
    )


def test_explicit_common_stock_is_classified(record):
    assert classification_decision(record, evidence_for(record)) == (
        [],
        "INVENTED-AAAA",
    )
    assert record["ordinary_common_share"] is None


def test_etf_false_alone_does_not_establish_common_stock(record):
    assert classification_decision(record, None) == (["classification_unknown"], None)


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("is_test", True, "test_security"),
        ("is_etf", True, "etf"),
        ("is_nextshares", True, "nextshares"),
        ("exchange_code", "P", "unsupported_exchange"),
    ],
)
def test_directory_rules_exclude_before_classification(record, field, value, reason):
    changed = dict(record)
    changed[field] = value
    assert classification_decision(changed, evidence_for(record)) == ([reason], None)


@pytest.mark.parametrize(
    "security_type",
    ["ETP", "Closed-End Fund", "Preferred", "Warrant", "Unit", "Depositary Receipt"],
)
def test_unsupported_security_types_are_excluded(record, security_type):
    assert classification_decision(
        record, evidence_for(record, securityType=security_type)
    )[0] == ["unsupported_security_type"]


def test_common_stock_broad_type_does_not_override_depositary_receipt(record):
    evidence = evidence_for(record, securityType2="Depositary Receipt")
    assert classification_decision(record, evidence)[0] == ["unsupported_security_type"]


@pytest.mark.parametrize(
    "field", ["securityType", "securityType2", "marketSector", "figi"]
)
def test_incomplete_classification_is_unknown(record, field):
    evidence = evidence_for(record, **{field: None})
    assert classification_decision(record, evidence)[0] == ["classification_unknown"]


def test_ambiguous_classification_does_not_choose_a_match(record):
    evidence = evidence_for(record)
    response = json.loads(evidence.response)
    response[0]["data"].append(dict(response[0]["data"][0], figi="OTHER"))
    evidence = replace(evidence, response=json.dumps(response).encode())
    assert classification_decision(record, evidence)[0] == ["classification_ambiguous"]


def test_provider_error_is_a_fetch_failure(record):
    evidence = replace(
        evidence_for(record), response=b'[{"error":"provider unavailable"}]'
    )
    assert classification_decision(record, evidence)[0] == [
        "classification_fetch_failed"
    ]


def test_no_match_warning_is_unknown(record):
    evidence = replace(evidence_for(record), response=b'[{"warning":"No FIGI found"}]')
    assert classification_decision(record, evidence)[0] == ["classification_unknown"]


@pytest.mark.parametrize(
    "payload", [b"not-json", b"{}", b"[]", b"[null]", b'[{"data":[null]}]']
)
def test_malformed_classification_is_recorded(record, payload):
    evidence = replace(evidence_for(record), response=payload)
    assert classification_decision(record, evidence)[0] == [
        "classification_response_invalid"
    ]


@pytest.mark.parametrize(
    "field,value",
    [
        ("idType", "ID_EXCH_SYMBOL"),
        ("idValue", "AAAA-A"),
        ("micCode", "XNYS"),
        ("includeUnlistedEquities", True),
        ("securityType", "Common Stock"),
    ],
)
def test_unverified_or_filtered_classification_request_is_rejected(
    record, field, value
):
    evidence = evidence_for(record)
    request = dict(evidence.request)
    request[field] = value
    assert classification_decision(record, replace(evidence, request=request))[0] == [
        "classification_identity_unverified"
    ]


def test_returned_symbol_mismatch_is_not_repaired(record):
    assert classification_decision(record, evidence_for(record, ticker="AAAA.A"))[
        0
    ] == ["classification_identity_unverified"]


def test_exact_windows_and_hand_calculated_median(record):
    history = history_for(record)
    history.observations.loc[:, "traded_value"] = 99999999.0
    history.observations.loc[history.observations.index[-60:], "traded_value"] = (
        np.arange(1, 61)
    )
    assert len(history.observations) == 253
    assert history.observations.index[-1].date() == DECISION
    assert rank(history, record) == 30.5


def test_as_traded_proxy_uses_close_and_volume_not_adjusted_close(record):
    history = history_for(record, convention="as_traded_close_times_as_traded_volume")
    history.observations.loc[:, "adjusted_close"] = 0.5
    history.observations.loc[history.observations.index[-60:], "close"] = np.arange(
        1, 61
    )
    history.observations.loc[:, "volume"] = 10.0
    assert rank(history, record) == 305.0


def test_split_day_as_traded_proxy_is_currency_consistent(record):
    history = history_for(record, convention="as_traded_close_times_as_traded_volume")
    sessions = history.observations.index
    history.observations.loc[sessions[-60:-30], "close"] = 20.0
    history.observations.loc[sessions[-60:-30], "volume"] = 100.0
    history.observations.loc[sessions[-30:], "close"] = 10.0
    history.observations.loc[sessions[-30:], "volume"] = 200.0
    assert rank(history, record) == 2000.0


def test_future_observation_mutation_cannot_change_ranking(record):
    history = history_for(record)
    expected = rank(history, record)
    future = pd.DataFrame(
        {
            "adjusted_close": ["invalid"],
            "traded_value": [np.inf],
            "close": [False],
            "volume": [-999],
        },
        index=pd.DatetimeIndex(["2024-02-01"]),
    )
    changed = replace(history, observations=pd.concat([history.observations, future]))
    assert rank(changed, record) == expected


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("provider", "other-provider", "provider_identity_mismatch"),
        ("provider_symbol", "OTHER", "provider_identity_mismatch"),
        ("currency", "SEK", "currency_mismatch"),
        ("calendar", "XSTO", "calendar_mismatch"),
        ("exchange_mic", "XNYS", "calendar_mismatch"),
        (
            "activity_convention",
            "adjusted_close_times_volume",
            "activity_convention_unknown",
        ),
        ("activity_reference", "", "activity_convention_unknown"),
    ],
)
def test_history_metadata_rules_are_distinct(record, field, value, reason):
    with pytest.raises(ScreeningError) as error:
        rank(replace(history_for(record), **{field: value}), record)
    assert error.value.reason == reason


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf, True, "100"])
def test_invalid_price_values_are_rejected(record, value):
    history = history_for(record)
    frame = history.observations.astype(object)
    frame.iloc[0, frame.columns.get_loc("adjusted_close")] = value
    with pytest.raises(ScreeningError) as error:
        rank(replace(history, observations=frame), record)
    assert error.value.reason == "invalid_history_values"


@pytest.mark.parametrize("value", [0.0, -1.0])
def test_nonpositive_prices_are_rejected(record, value):
    history = history_for(record)
    history.observations.iloc[0, 0] = value
    with pytest.raises(ScreeningError) as error:
        rank(history, record)
    assert error.value.reason == "invalid_adjusted_prices"


def test_missing_price_session_does_not_get_filled(record):
    history = history_for(record)
    with pytest.raises(ScreeningError) as error:
        rank(replace(history, observations=history.observations.iloc[1:]), record)
    assert error.value.reason == "insufficient_consecutive_history"


def test_duplicate_training_session_is_rejected(record):
    history = history_for(record)
    frame = pd.concat([history.observations, history.observations.iloc[-1:]])
    with pytest.raises(ScreeningError) as error:
        rank(replace(history, observations=frame), record)
    assert error.value.reason == "insufficient_consecutive_history"


def test_out_of_order_training_is_rejected(record):
    history = history_for(record)
    with pytest.raises(ScreeningError) as error:
        rank(replace(history, observations=history.observations.iloc[::-1]), record)
    assert error.value.reason == "insufficient_consecutive_history"


def test_missing_activity_field_is_explicit(record):
    history = history_for(record)
    with pytest.raises(ScreeningError) as error:
        rank(
            replace(
                history, observations=history.observations.drop(columns="traded_value")
            ),
            record,
        )
    assert error.value.reason == "missing_history_field"


def test_activity_before_the_60_session_window_is_unused(record):
    history = history_for(record)
    history.observations.loc[history.observations.index[:-60], "traded_value"] = np.nan
    assert rank(history, record) == 1000.0


@pytest.mark.parametrize("value", [-1.0, np.inf, np.nan])
def test_bad_activity_is_rejected(record, value):
    history = history_for(record)
    history.observations.iloc[
        -1, history.observations.columns.get_loc("traded_value")
    ] = value
    with pytest.raises(ScreeningError):
        rank(history, record)


def test_zero_median_fails_even_when_some_days_trade(record):
    history = history_for(record, value=0.0)
    history.observations.iloc[
        -1, history.observations.columns.get_loc("traded_value")
    ] = 10.0
    with pytest.raises(ScreeningError) as error:
        rank(history, record)
    assert error.value.reason == "invalid_ranking_value"


def test_negative_volume_is_rejected(record):
    history = history_for(record, convention="as_traded_close_times_as_traded_volume")
    history.observations.iloc[-1, history.observations.columns.get_loc("volume")] = -1.0
    with pytest.raises(ScreeningError) as error:
        rank(history, record)
    assert error.value.reason == "invalid_activity_values"


def test_proxy_overflow_is_rejected(record):
    history = history_for(record, convention="as_traded_close_times_as_traded_volume")
    history.observations.loc[:, "close"] = 1e308
    history.observations.loc[:, "volume"] = 1e308
    with pytest.raises(ScreeningError) as error:
        rank(history, record)
    assert error.value.reason == "invalid_activity_values"


def test_large_valid_values_do_not_overflow_median(record):
    assert rank(history_for(record, value=1e308), record) == 1e308


def test_invalid_training_returns_are_rejected(record):
    history = history_for(record)
    history.observations.iloc[0, 0] = 1e-300
    history.observations.iloc[1, 0] = 1e300
    with pytest.raises(ScreeningError) as error:
        rank(history, record)
    assert error.value.reason == "invalid_training_returns"


def test_weekend_decision_fails():
    with pytest.raises(ValueError, match="Decision must be a trading session"):
        screening_sessions(date(2024, 2, 3), "XNYS")


def test_unsupported_calendar_fails():
    with pytest.raises(ValueError, match="XNYS only"):
        screening_sessions(DECISION, "XSTO")


def test_incompatible_listing_calendar_fails(record, monkeypatch):
    history = history_for(record)
    sessions = history.observations.index
    monkeypatch.setattr(
        "portfolio_lab.data.screening.trading_sessions", lambda *args: sessions[1:]
    )
    request = HistoryRequest(
        candidate_id(record),
        record["source_symbol"],
        sessions[0].date(),
        date(2024, 2, 1),
        "USD",
        "XNYS",
    )
    with pytest.raises(ScreeningError) as error:
        history_ranking_value(
            history,
            request,
            provider="invented-provider",
            exchange_mic="XNAS",
            sessions=sessions,
        )
    assert error.value.reason == "calendar_mismatch"


def test_positive_subnormal_median_does_not_underflow(record):
    smallest_positive = np.nextafter(0.0, 1.0)
    assert (
        rank(history_for(record, value=smallest_positive), record) == smallest_positive
    )


def test_activity_reference_must_be_known(record):
    with pytest.raises(ScreeningError) as error:
        rank(replace(history_for(record), activity_reference=None), record)
    assert error.value.reason == "activity_convention_unknown"


def test_classification_transport_failure_is_explicit(record):
    evidence = replace(
        evidence_for(record), response=b"", error="timeout before response"
    )
    assert classification_decision(record, evidence)[0] == [
        "classification_fetch_failed"
    ]
