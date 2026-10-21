"""Invented evidence and compatible observations for offline pilot checks."""

import json
from datetime import UTC, date, datetime

import numpy as np
import pandas as pd

from portfolio_lab.data.screening import (
    ClassificationEvidence,
    ScreeningHistory,
    screening_sessions,
)

RETRIEVED = datetime(2024, 1, 31, 22, tzinfo=UTC)
DECISION = date(2024, 1, 31)


def evidence_for(record, **changes):
    match = {
        "ticker": record["source_symbol"],
        "marketSector": "Equity",
        "securityType": "Common Stock",
        "securityType2": "Common Stock",
        "figi": "INVENTED-" + record["source_symbol"],
    }
    match.update(changes)
    return ClassificationEvidence(
        {
            "idType": "ID_EXCH_SYMBOL",
            "idValue": record["source_symbol"],
            "micCode": "XNAS" if record["exchange_code"] == "Q" else "XNYS",
            "includeUnlistedEquities": False,
        },
        json.dumps([{"data": [match]}]).encode(),
        RETRIEVED,
    )


def history_for(record, *, convention="provider_daily_traded_value", value=1000.0):
    sessions = screening_sessions(DECISION, "XNYS")
    frame = pd.DataFrame(
        {
            "adjusted_close": np.linspace(90, 110, 253),
            "traded_value": value,
            "close": 10.0,
            "volume": value / 10,
        },
        index=sessions,
    )
    return ScreeningHistory(
        frame,
        b"invented raw source",
        "invented-provider",
        record["source_symbol"],
        "USD",
        "XNYS",
        "XNAS" if record["exchange_code"] == "Q" else "XNYS",
        convention,
        "synthetic as-traded fixture definition",
        RETRIEVED,
    )
