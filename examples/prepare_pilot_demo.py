"""Create an invented 30-stock pilot offline; no market performance is evaluated."""

import argparse
import json
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from portfolio_lab.data.discovery import load_nasdaq_snapshot, write_nasdaq_snapshot
from portfolio_lab.data.screening import (
    ClassificationEvidence,
    HistoryRequest,
    ProviderMapping,
    ScreeningHistory,
    candidate_id,
    screening_sessions,
)
from portfolio_lab.research.pilot import (
    PilotConfig,
    build_pilot_snapshot,
    load_pilot_snapshot,
)

DECISION = date(2024, 1, 31)
RETRIEVED = datetime(2024, 1, 31, 22, tzinfo=UTC)


def prepare_demo(output: Path) -> Path:
    """Use invented classifications and activity, never downloaded company data."""
    if output.exists():
        raise FileExistsError(f"Demo already exists: {output}")
    fixtures = Path(__file__).resolve().parents[1] / "tests/fixtures/pilot"
    raw = {}
    for filename in ("nasdaqlisted.txt", "otherlisted.txt"):
        raw[filename] = (fixtures / filename).read_bytes()
    directory_path = write_nasdaq_snapshot(
        raw, output / "directory-source", retrieved_at_utc=RETRIEVED
    )
    directory = load_nasdaq_snapshot(directory_path)
    evidence = {}
    mappings = {}
    for record in directory.records:
        identity = candidate_id(record)
        symbol = record["source_symbol"]
        if symbol == "UNKN":
            continue
        security_type = "Common Stock"
        if symbol == "UNIT":
            security_type = "Unit"
        elif symbol == "ADRR":
            security_type = "Depositary Receipt"
        elif symbol == "NYCO":
            security_type = "Closed-End Fund"
        request = {
            "idType": "ID_EXCH_SYMBOL",
            "idValue": symbol,
            "micCode": "XNAS" if record["exchange_code"] == "Q" else "XNYS",
            "includeUnlistedEquities": False,
        }
        response = [
            {
                "data": [
                    {
                        "ticker": symbol,
                        "marketSector": "Equity",
                        "securityType": security_type,
                        "securityType2": "Common Stock",
                        "figi": "INVENTED-" + symbol,
                    }
                ]
            }
        ]
        evidence[identity] = ClassificationEvidence(
            request, json.dumps(response).encode(), RETRIEVED
        )
        if symbol != "NOMP":
            mappings[identity] = ProviderMapping(symbol, "invented fixture mapping v1")
    config = PilotConfig(DECISION, "invented-provider", synthetic_data=True)
    return build_pilot_snapshot(
        directory_path, evidence, mappings, _invented_history, config, output / "pilot"
    )


def _invented_history(request: HistoryRequest) -> ScreeningHistory:
    sessions = screening_sessions(DECISION, "XNYS")
    # Values depend only on the synthetic identifier, not subsequent outcomes.
    activity = 1000.0 + int(request.provider_symbol[1:])
    observations = pd.DataFrame(
        {"adjusted_close": np.linspace(90.0, 110.0, 253), "traded_value": activity},
        index=sessions,
    )
    raw_response = json.dumps(
        {
            "source": "invented-provider",
            "symbol": request.provider_symbol,
            "start": str(request.start_inclusive),
            "end_exclusive": str(request.end_exclusive),
            "adjusted_prices": observations["adjusted_close"].tolist(),
            "daily_traded_value": observations["traded_value"].tolist(),
        }
    ).encode()
    return ScreeningHistory(
        observations,
        raw_response,
        "invented-provider",
        request.provider_symbol,
        "USD",
        "XNYS",
        "XNAS",
        "provider_daily_traded_value",
        "Invented daily USD traded values defined by this offline example",
        RETRIEVED,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    path = prepare_demo(arguments.output)
    pilot = load_pilot_snapshot(path)
    print(
        f"Verified invented pilot: {len(pilot.selected_ids)} selected / "
        f"{len(pilot.candidates)} audited; {path}"
    )
    print("Synthetic mechanics only; no market pilot or performance claim.")


if __name__ == "__main__":
    main()
