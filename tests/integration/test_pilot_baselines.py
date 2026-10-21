"""Offline 30-security acquisition, matched six-run replay and verification."""

import json
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from examples import prepare_pilot_demo as demo
from examples import run_pilot_baselines as experiment
from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.research.pilot import load_pilot_snapshot


@pytest.fixture
def declared(tmp_path, monkeypatch):
    monkeypatch.setattr(demo, "DECISION", date(2023, 12, 29))
    pilot_path = demo.prepare_demo(tmp_path / "demo")
    run = tmp_path / "run"
    experiment.declare(Path("configs/pilot-baselines-2024.json"), pilot_path, run)
    pilot = load_pilot_snapshot(pilot_path)
    return run / "protocol.json", tmp_path / "cache", pilot


def fake_history(protocol, row, *, missing_last=False):
    sessions = trading_sessions(date(2022, 12, 28), date(2025, 1, 1), "XNYS")
    if missing_last:
        sessions = sessions[:-1]
    offset = int(row["provider_symbol"][1:])
    positions = np.arange(len(sessions))
    daily = 0.0001 + 0.01 * np.sin(positions / (offset + 2))
    prices = (100 * np.cumprod(1 + daily)).tolist()
    timestamps = (sessions + pd.Timedelta(hours=16)).tz_localize("America/New_York")
    result = {
        "meta": {
            "symbol": row["provider_symbol"],
            "exchangeName": "NMS",
            "instrumentType": "EQUITY",
            "exchangeTimezoneName": "America/New_York",
            "currency": "USD",
        },
        "timestamp": (timestamps.as_unit("s").asi8).tolist(),
        "indicators": {
            "adjclose": [{"adjclose": prices}],
            "quote": [{"close": prices, "volume": [1000] * len(prices)}],
        },
    }
    return json.dumps({"chart": {"error": None, "result": [result]}}).encode()


def install_source(monkeypatch, protocol_path, pilot, *, missing_last=False):
    protocol = json.loads(protocol_path.read_bytes())
    records = experiment.records_by_id(pilot)
    by_url = {}
    for row in records.values():
        request = experiment.request_for(protocol, row)
        by_url[experiment.yahoo_url(request)] = fake_history(
            protocol, row, missing_last=missing_last
        )

    def fetch(request, path):
        path.mkdir(parents=True)
        (path / "response.bin").write_bytes(by_url[request.full_url])
        metadata = {
            "url": request.full_url,
            "error": None,
            "status": 200,
            "retrieved_at_utc": datetime(2026, 10, 21, tzinfo=UTC).isoformat(),
            "response_sha256": experiment.digest(path / "response.bin"),
        }
        experiment.save_json(path / "metadata.json", metadata)
        return metadata

    monkeypatch.setattr(experiment, "_fetch", fetch)
    monkeypatch.setattr(experiment.time, "sleep", lambda _: None)


def test_six_complete_runs_reproduce_sources_targets_ledgers_and_metrics(
    declared, monkeypatch
):
    protocol_path, cache, pilot = declared
    install_source(monkeypatch, protocol_path, pilot)
    experiment.acquire(protocol_path, cache, pilot)
    experiment.run_experiment(protocol_path, cache, pilot)
    experiment.verify(protocol_path, cache, pilot)
    output = protocol_path.parent / "results"
    summary = json.loads((output / "summary.json").read_bytes())
    assert summary["asset_count"] == 30
    assert summary["signal_count"] == 12
    assert summary["sessions"] == 252
    assert len(summary["metrics"]) == 6
    for metric in summary["metrics"]:
        if metric["cost_bps_per_side"] == 0:
            assert metric["fees"] == 0
        else:
            assert metric["fees"] > 0
    first = pd.read_csv(output / "equal_weight-0bps/equity.csv")
    assert first.loc[0, "net_daily_return"] == 0
    with pytest.raises(FileExistsError):
        experiment.run_experiment(protocol_path, cache, pilot)
    target = output / "equal_weight-0bps/targets.csv"
    target.write_bytes(target.read_bytes() + b"tampered")
    with pytest.raises(ValueError, match="checksum mismatch"):
        experiment.verify(protocol_path, cache, pilot)


def test_missing_later_data_fails_all_runs_without_replacement(declared, monkeypatch):
    protocol_path, cache, pilot = declared
    install_source(monkeypatch, protocol_path, pilot, missing_last=True)
    with pytest.raises(ValueError, match="no partial experiment"):
        experiment.acquire(protocol_path, cache, pilot)
    audit = json.loads((cache / "acquisition-audit.json").read_bytes())
    assert len(audit["candidates"]) == 30
    assert all(row["error"] for row in audit["candidates"])
    with pytest.raises(ValueError, match="failed acquisition"):
        experiment.run_experiment(protocol_path, cache, pilot)
    assert not (protocol_path.parent / "results").exists()


def test_holdout_overlap_rejected_before_acquisition(declared):
    protocol_path, _, pilot = declared
    protocol = json.loads(protocol_path.read_bytes())
    protocol["last_evaluation_session"] = "2025-01-02"
    protocol["end_exclusive"] = "2025-01-03"
    with pytest.raises(ValueError, match="reserved holdout"):
        experiment.validate_protocol(protocol, pilot)


def test_membership_change_rejected_before_acquisition(declared):
    protocol_path, _, pilot = declared
    protocol = json.loads(protocol_path.read_bytes())
    protocol["selected_ids"][0] = "replacement"
    with pytest.raises(ValueError, match="frozen pilot"):
        experiment.validate_protocol(protocol, pilot)
