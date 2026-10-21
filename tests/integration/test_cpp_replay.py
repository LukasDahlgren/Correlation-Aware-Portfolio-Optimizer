"""Offline native I/O, independent ledger parity and failure-path verification."""

import hashlib
import json
import os
import subprocess
from datetime import date
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

from portfolio_lab.cli import main
from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.replay import load_cpp_result, prepare_request, run_cpp
from portfolio_lab.research.walk_forward import generate_target_schedule
from portfolio_lab.run_bundle import RunSettings, write_run_bundle
from tests.reference_replay import replay_bundle
from tests.test_reference_replay import FIXTURE, _fixed_bundle, _json_bytes


@pytest.fixture(scope="session")
def engine(tmp_path_factory):
    """Build offline, or test an explicitly supplied sanitizer/native binary."""
    supplied = os.environ.get("PORTFOLIO_SIM")
    if supplied:
        return Path(supplied).resolve(strict=True)
    root = Path(__file__).resolve().parents[2]
    build = tmp_path_factory.mktemp("native-build")
    subprocess.run(
        ["cmake", "-S", str(root), "-B", str(build), "-DCMAKE_BUILD_TYPE=Release"],
        check=True,
        capture_output=True,
    )
    subprocess.run(["cmake", "--build", str(build)], check=True, capture_output=True)
    filename = "portfolio_sim.exe" if os.name == "nt" else "portfolio_sim"
    return build / filename


def assert_parity(actual, expected):
    for name in ("equity", "holdings", "trades"):
        left = getattr(actual, name)
        right = getattr(expected, name)
        assert left.columns.tolist() == right.columns.tolist()
        assert len(left) == len(right)
        for column in left:
            if column.endswith("session") or column == "asset_id":
                assert left[column].tolist() == right[column].tolist()
            else:
                tolerance = 1e-12 if column == "net_daily_return" else 1e-8
                if column == "cash":
                    # Different fee solvers can leave different tiny residuals.
                    # Bound their currency effect by the two normalized roots'
                    # 1e-14 tolerances, instead of comparing near-zero cash on
                    # its own scale. No ledger value is clipped or repaired.
                    scale = expected.equity["equity_before_trades"].max()
                    tolerance += 2e-14 * scale
                np.testing.assert_allclose(
                    left[column], right[column], atol=tolerance, rtol=1e-10
                )


def test_hand_fixture_reference_and_cli_match_every_ledger(engine, tmp_path, capsys):
    output = tmp_path / "replay"
    assert (
        main(
            [
                "replay",
                "--bundle",
                str(FIXTURE / "input"),
                "--engine",
                str(engine),
                "--output",
                str(output),
            ]
        )
        == 0
    )
    assert "Verified C++ replay: 3 sessions" in capsys.readouterr().out
    result = load_cpp_result(output)
    reference = replay_bundle(FIXTURE / "input")
    assert_parity(result, reference)
    for name in ("equity", "holdings", "trades"):
        expected = pd.read_csv(FIXTURE / "expected" / f"{name}.csv")
        actual = getattr(result, name)
        for column in actual:
            if column.endswith("session"):
                assert (
                    actual[column].tolist() == pd.to_datetime(expected[column]).tolist()
                )
            elif column == "asset_id":
                assert actual[column].tolist() == expected[column].tolist()
            else:
                np.testing.assert_allclose(
                    actual[column], expected[column], atol=1e-8, rtol=1e-10
                )
    assert result.status["compiler"]
    assert len(result.status["engine_source_sha256"]) == 64
    assert result.equity.iloc[0].equity_before_trades == 1000
    assert len(result.trades) == 4  # No terminal liquidation.
    # Completed replay remains portable without the original bundle or engine.
    assert load_cpp_result(output).status == result.status


@pytest.mark.parametrize("asset_count", [1, 5, 20])
def test_seeded_multiasset_replays_and_changing_sets(engine, tmp_path, asset_count):
    rng = np.random.default_rng(804 + asset_count)
    returns = rng.normal(0.001, 0.02, size=(20, asset_count))
    weights = []
    for day in range(4):
        vector = np.zeros(asset_count)
        active = np.arange(asset_count)[day % 2 :: 2]
        if len(active) == 0:
            active = np.array([0])
        vector[active] = rng.dirichlet(np.ones(len(active)))
        weights.append(vector.tolist())
    source = _fixed_bundle(tmp_path / "source", returns.tolist(), weights, cost_bps=10)
    result = run_cpp(source, executable=engine, output=tmp_path / "cpp")
    assert_parity(result, replay_bundle(source))
    assert len(result.holdings) == 20 * asset_count
    assert len(result.trades) == 4 * asset_count


@pytest.mark.parametrize("capital", [1e-6, 1000.0, 1e12])
@pytest.mark.parametrize("cost", [0.0, 10.0, 5000.0])
def test_currency_scales_and_fee_rates(engine, tmp_path, capital, cost):
    source = _fixed_bundle(
        tmp_path / "source",
        [[0.1, -0.1], [0.02, -0.03], [0, 0.01]],
        [[0.7, 0.3], [0.0, 1.0]],
        capital=capital,
        cost_bps=cost,
    )
    result = run_cpp(source, executable=engine, output=tmp_path / "cpp")
    assert_parity(result, replay_bundle(source))


def test_residual_weights_are_preserved_without_repair(engine, tmp_path):
    weights = [-5e-9, 1 + 5e-9]
    source = _fixed_bundle(tmp_path / "source", [[0, 0], [0, 0]], [weights], cost_bps=0)
    result = run_cpp(source, executable=engine, output=tmp_path / "cpp")
    assert result.holdings.iloc[0].weight == weights[0]
    assert_parity(result, replay_bundle(source))


def test_budget_residual_remains_explicit_cash(engine, tmp_path):
    source = _fixed_bundle(
        tmp_path / "source", [[0, 0], [0, 0]], [[0.5, 0.5 + 5e-9]], cost_bps=0
    )
    result = run_cpp(source, executable=engine, output=tmp_path / "cpp")
    assert result.equity.iloc[0]["cash"] < 0
    assert_parity(result, replay_bundle(source))


def test_all_scheduled_strategies_have_continuous_30_asset_ledger_parity(
    engine, tmp_path
):
    sessions = trading_sessions(date(2023, 1, 3), date(2024, 4, 3), "XNYS")
    rng = np.random.default_rng(318)
    returns = pd.DataFrame(
        rng.normal(0.0002, 0.01, (len(sessions), 30)),
        index=sessions,
        columns=[f"ASSET_{index}" for index in range(30)],
    )
    schedule = generate_target_schedule(
        returns,
        calendar="XNYS",
        valuation_start_session=date(2024, 1, 25),
        first_evaluation_session=date(2024, 1, 26),
        last_evaluation_session=date(2024, 4, 2),
        max_weight=1.0,
    )
    template = json.loads((FIXTURE / "input/manifest.json").read_bytes())
    assert len(schedule.signals) == 4
    for strategy in ("equal_weight", "ledoit_wolf", "sample"):
        for cost in (0.0, 10.0):
            name = f"{strategy}-{int(cost)}"
            source = tmp_path / name
            settings = RunSettings(
                run_id=name,
                currency="USD",
                initial_capital=100000,
                cost_bps_per_side=cost,
                provenance=template["provenance"],
                software=template["software"],
                experiment=template["experiment"],
            )
            write_run_bundle(
                source,
                returns=returns,
                schedule=schedule,
                strategy=strategy,
                settings=settings,
            )
            result = run_cpp(source, executable=engine, output=tmp_path / f"cpp-{name}")
            assert_parity(result, replay_bundle(source))
            assert len(result.trades) == 4 * 30
            assert len(result.equity) == 46


def test_future_returns_do_not_change_earlier_state(engine, tmp_path):
    before = [[0.5, -0.5], [0.1, -0.1], [0.02, 0.03]]
    after = [before[0], before[1], [-0.9, 2.0]]
    weights = [[0.6, 0.4], [0.0, 1.0]]
    first = _fixed_bundle(tmp_path / "first", before, weights)
    second = _fixed_bundle(tmp_path / "second", after, weights)
    first_result = run_cpp(first, executable=engine, output=tmp_path / "out-first")
    second_result = run_cpp(second, executable=engine, output=tmp_path / "out-second")
    pd.testing.assert_frame_equal(
        first_result.equity.iloc[:2], second_result.equity.iloc[:2]
    )
    pd.testing.assert_frame_equal(first_result.trades, second_result.trades)


def test_quoted_unicode_asset_ids_and_crlf(engine, tmp_path):
    source = _fixed_bundle(
        tmp_path / "source",
        [[0, 0], [0.1, -0.1]],
        [[0.5, 0.5]],
        assets=['Å,"first"', "二,second"],
    )
    # Writer quoting is preserved; CRLF is accepted without changing field values.
    manifest = json.loads((source / "manifest.json").read_bytes())
    for name in ("returns.csv", "targets.csv"):
        contents = (source / name).read_bytes().replace(b"\n", b"\r\n")
        (source / name).write_bytes(contents)
        manifest["sha256"][name] = hashlib.sha256(contents).hexdigest()
    (source / "manifest.json").write_bytes(_json_bytes(manifest))
    result = run_cpp(source, executable=engine, output=tmp_path / "cpp")
    assert_parity(result, replay_bundle(source))


def test_replay_is_deterministic_and_does_not_overwrite(engine, tmp_path):
    first = run_cpp(FIXTURE / "input", executable=engine, output=tmp_path / "first")
    second = run_cpp(FIXTURE / "input", executable=engine, output=tmp_path / "second")
    for filename in ("equity.csv", "holdings.csv", "trades.csv", "status.json"):
        assert (first.directory / "results" / filename).read_bytes() == (
            second.directory / "results" / filename
        ).read_bytes()
    original = (first.directory / "results/status.json").read_bytes()
    with pytest.raises(FileExistsError):
        run_cpp(FIXTURE / "input", executable=engine, output=first.directory)
    assert (first.directory / "results/status.json").read_bytes() == original


def native_run(engine, request, output):
    return subprocess.run(
        [str(engine), "--request", str(request), "--output", str(output)],
        capture_output=True,
        text=True,
    )


def test_native_checksum_error_has_failure_status(engine, tmp_path):
    _, request = prepare_request(FIXTURE / "input", tmp_path / "work")
    path = request.parent / "returns.csv"
    path.write_bytes(path.read_bytes() + b"tampered")
    output = tmp_path / "result"
    process = native_run(engine, request, output)
    assert process.returncode != 0
    status = json.loads((output / "status.json").read_bytes())
    assert status["success"] is False
    assert status["processed_sessions"] == 0
    assert "checksum mismatch" in status["error"]
    assert not (output / "equity.csv").exists()


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema_version", 2),
        ("schema_version", True),
        ("initial_capital", True),
        ("cost_bps_per_side", 10000),
        ("max_weight", 0.2),
        ("sessions", ["2024-01-30", "2024-02-30", "2024-02-01", "2024-02-02"]),
        ("assets", ["ASSET_A", "ASSET_A"]),
    ],
)
def test_native_request_validation(engine, tmp_path, field, value):
    _, request = prepare_request(FIXTURE / "input", tmp_path / "work")
    record = json.loads(request.read_bytes())
    record[field] = value
    request.write_bytes(_json_bytes(record))
    process = native_run(engine, request, tmp_path / "result")
    assert process.returncode != 0
    assert (
        json.loads((tmp_path / "result/status.json").read_bytes())["success"] is False
    )


def test_duplicate_json_keys_rejected_by_native_reader(engine, tmp_path):
    _, request = prepare_request(FIXTURE / "input", tmp_path / "work")
    request.write_bytes(request.read_bytes().replace(b"{", b'{"schema_version": 1,', 1))
    process = native_run(engine, request, tmp_path / "result")
    assert process.returncode != 0
    assert "Duplicate JSON key" in process.stderr


@pytest.mark.parametrize(
    "contents",
    [
        b"signal_session,asset_id,target_weight\n2024-01-30,ASSET_A,1\n",
        b"signal_session,asset_id,target_weight\n2024-01-30,ASSET_A,nan\n2024-01-30,ASSET_B,0\n",
        b"signal_session,asset_id,target_weight\n2024-01-30,ASSET_B,0.5\n2024-01-30,ASSET_A,0.5\n",
        b"signal_session,asset_id,target_weight\n2024-02-02,ASSET_A,0.5\n2024-02-02,ASSET_B,0.5\n",
    ],
)
def test_native_rejects_malformed_targets_even_with_matching_hash(
    engine, tmp_path, contents
):
    _, request = prepare_request(FIXTURE / "input", tmp_path / "work")
    (request.parent / "targets.csv").write_bytes(contents)
    record = json.loads(request.read_bytes())
    record["sha256"]["targets.csv"] = hashlib.sha256(contents).hexdigest()
    request.write_bytes(_json_bytes(record))
    process = native_run(engine, request, tmp_path / "result")
    assert process.returncode != 0


def test_native_refuses_existing_output_without_touching_it(engine, tmp_path):
    _, request = prepare_request(FIXTURE / "input", tmp_path / "work")
    output = tmp_path / "result"
    output.mkdir()
    (output / "status.json").write_text("sentinel")
    assert native_run(engine, request, output).returncode != 0
    assert (output / "status.json").read_text() == "sentinel"


def test_accounting_failure_names_session_and_cannot_publish_success(engine, tmp_path):
    source = _fixed_bundle(tmp_path / "source", [[0], [1e308]], [[1]])
    output = tmp_path / "cpp"
    with pytest.raises(ValueError, match=r"C\+\+ replay failed"):
        run_cpp(source, executable=engine, output=output)
    status = json.loads((output / "results/status.json").read_bytes())
    assert status["success"] is False
    assert "Session 2024-02-01" in status["error"]
    assert status["processed_sessions"] == 0
    assert not (output / "results/equity.csv").exists()


def test_input_bundle_failure_does_not_invoke_engine(monkeypatch, tmp_path):
    source = _fixed_bundle(tmp_path / "source", [[0, 0]], [[0.5, 0.5]])
    (source / "returns.csv").write_text("broken")
    process = Mock()
    monkeypatch.setattr("portfolio_lab.replay.subprocess.run", process)
    with pytest.raises(ValueError, match="Checksum"):
        run_cpp(source, executable=Path(__file__), output=tmp_path / "cpp")
    process.assert_not_called()
    assert not (tmp_path / "cpp").exists()


def test_timeout_has_no_success_or_python_fallback(monkeypatch, tmp_path):
    process = Mock(side_effect=subprocess.TimeoutExpired("engine", 1))
    monkeypatch.setattr("portfolio_lab.replay.subprocess.run", process)
    with pytest.raises(ValueError, match="timed out"):
        run_cpp(FIXTURE / "input", executable=Path(__file__), output=tmp_path / "cpp")
    assert (tmp_path / "cpp/failure.json").is_file()
    with pytest.raises(ValueError, match="previously failed"):
        load_cpp_result(tmp_path / "cpp")


def test_failed_process_is_not_accepted_even_if_it_left_success_files(
    engine, tmp_path, monkeypatch
):
    output = tmp_path / "cpp"
    result = run_cpp(FIXTURE / "input", executable=engine, output=output)
    assert result.status["success"]
    (output / "failure.json").write_text('{"error":"nonzero exit"}')
    with pytest.raises(ValueError, match="previously failed"):
        load_cpp_result(output)


def test_output_tampering_is_rejected(engine, tmp_path):
    output = tmp_path / "cpp"
    run_cpp(FIXTURE / "input", executable=engine, output=output)
    path = output / "results/equity.csv"
    path.write_bytes(path.read_bytes() + b"bad")
    with pytest.raises(ValueError, match="checksum mismatch"):
        load_cpp_result(output)


def test_invalid_engine_source_identity_is_rejected(engine, tmp_path):
    output = tmp_path / "cpp"
    run_cpp(FIXTURE / "input", executable=engine, output=output)
    path = output / "results/status.json"
    record = json.loads(path.read_bytes())
    record["engine_source_sha256"] = "not-a-digest"
    path.write_bytes(_json_bytes(record))
    with pytest.raises(ValueError, match="engine_source_sha256"):
        load_cpp_result(output)


def test_invalid_executable_identity_is_rejected(engine, tmp_path):
    output = tmp_path / "cpp"
    run_cpp(FIXTURE / "input", executable=engine, output=output)
    path = output / "invocation.json"
    record = json.loads(path.read_bytes())
    record["executable_sha256"] = "not-a-digest"
    path.write_bytes(_json_bytes(record))
    with pytest.raises(ValueError, match="executable_sha256"):
        load_cpp_result(output)


def test_algebraically_invalid_output_rejected_even_with_matching_hash(
    engine, tmp_path
):
    output = tmp_path / "cpp"
    run_cpp(FIXTURE / "input", executable=engine, output=output)
    path = output / "results/equity.csv"
    frame = pd.read_csv(path)
    frame.loc[0, "cash"] = 100
    frame.to_csv(path, index=False, float_format="%.17g")
    status_path = output / "results/status.json"
    status = json.loads(status_path.read_bytes())
    status["sha256"]["equity.csv"] = hashlib.sha256(path.read_bytes()).hexdigest()
    status_path.write_bytes(_json_bytes(status))
    with pytest.raises(ValueError, match="cash continuity"):
        load_cpp_result(output)
