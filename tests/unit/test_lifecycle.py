"""Strict lifecycle inputs and hand-calculated native ledger reconciliation."""

import copy
import csv
import io
import json
from unittest.mock import Mock

import pandas as pd
import pytest

from portfolio_lab import lifecycle


def cell(
    state, total_return=None, settlement_factor=None, source_ref="invented-source"
):
    return {
        "state": state,
        "total_return": total_return,
        "settlement_factor": settlement_factor,
        "source_ref": source_ref,
    }


@pytest.fixture
def inputs():
    manifest = {
        "schema_version": 2,
        "kind": "portfolio-lifecycle-bundle",
        "run_id": "invented-lifecycle",
        "assets": ["A", "B"],
        "calendar": "XNYS",
        "currency": "USD",
        "sessions": [
            "2024-01-30",
            "2024-01-31",
            "2024-02-01",
            "2024-02-02",
            "2024-02-05",
        ],
        "initial_states": ["active", "prelisting"],
        "initial_capital": 100.0,
        "cost_bps_per_side": 0.0,
        "max_weight": 1.0,
        "bankruptcy_policy": lifecycle.BANKRUPTCY_POLICY,
        "synthetic_data": True,
        "description": "Invented transitions; no historical-market claim",
        "observations_file": "observations.json",
        "targets_file": "targets.csv",
    }
    observations = {
        "schema_version": 2,
        "assets": ["A", "B"],
        "observations": [
            {
                "session": "2024-01-31",
                "values": [cell("active", 0.01), cell("prelisting")],
            },
            {
                "session": "2024-02-01",
                "values": [cell("suspended", 0.1), cell("active")],
            },
            {
                "session": "2024-02-02",
                "values": [
                    cell("settled", settlement_factor=0.4),
                    cell("active", 0.02),
                ],
            },
            {"session": "2024-02-05", "values": [cell("settled"), cell("active", 0.1)]},
        ],
    }
    targets = pd.DataFrame(
        [[1.0, 0.0], [0.0, 1.0]],
        index=pd.to_datetime(["2024-01-30", "2024-02-01"]),
        columns=["A", "B"],
    )
    return manifest, observations, targets


def write(directory, inputs):
    manifest, observations, targets = inputs
    return lifecycle.write_lifecycle_bundle(
        directory, manifest=manifest, observations=observations, targets=targets
    )


def csv_bytes(columns, rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return stream.getvalue().encode()


def native_fixture(tmp_path, inputs, *, factor=0.4):
    """Explicit algebra: 100 invested, marked to110, settles44, then grows48.4."""
    inputs = copy.deepcopy(inputs)
    inputs[1]["observations"][2]["values"][0]["settlement_factor"] = factor
    source = tmp_path / "source"
    write(source, inputs)
    directory = tmp_path / "replay"
    bundle, request_path = lifecycle.prepare_lifecycle_request(source, directory)
    request = json.loads(request_path.read_bytes())
    settled = 110.0 * factor
    final = settled * 1.1
    status_label = "filled" if factor > 0 else "bankrupt_cancelled"
    equities = [
        ["2024-01-31", 100, 0, 100, 0, 100, 0],
        ["2024-02-01", 110, 0, 110, 0.1, 0, 0],
        ["2024-02-02", settled, 0, settled, factor - 1, settled, 0],
        ["2024-02-05", final, 0, final, 0.1 if factor > 0 else 0, 0, 0],
    ]
    holdings = []
    for session, a, b in [
        ("2024-01-31", 100, 0),
        ("2024-02-01", 110, 0),
        ("2024-02-02", 0, settled),
        ("2024-02-05", 0, final),
    ]:
        total = a + b
        holdings.append([session, "A", a, a / total if total else 0])
        holdings.append([session, "B", b, b / total if total else 0])
    trades = [
        ["2024-01-30", "2024-01-31", "A", 0, 100, 100, 0, "filled"],
        ["2024-01-30", "2024-01-31", "B", 0, 0, 0, 0, "filled"],
        ["2024-02-01", "2024-02-02", "A", 0, 0, 0, 0, status_label],
        ["2024-02-01", "2024-02-02", "B", 0, settled, settled, 0, status_label],
    ]
    settlements = [["2024-02-02", "A", 110, factor, settled, "invented-source"]]
    results = directory / "results"
    results.mkdir()
    payloads = {
        "equity.csv": equities,
        "holdings.csv": holdings,
        "trades.csv": trades,
        "settlements.csv": settlements,
    }
    hashes = {}
    for name, rows in payloads.items():
        content = csv_bytes(lifecycle.TABLE_COLUMNS[name], rows)
        (results / name).write_bytes(content)
        hashes[name] = lifecycle._digest(content)
    status = {
        "schema_version": 2,
        "kind": "portfolio-replay-result",
        "success": True,
        "error": None,
        "error_code": None,
        "processed_sessions": 4,
        "request_sha256": lifecycle._digest(request_path.read_bytes()),
        "run_id": bundle.manifest["run_id"],
        "source_manifest_sha256": request["source_manifest_sha256"],
        "sha256": hashes,
        "engine_version": "invented-unit-output",
        "compiler": "invented",
        "build_type": "unit-test",
        "engine_source_sha256": "0" * 64,
    }
    (results / "status.json").write_bytes(lifecycle._json(status))
    invocation = {
        "schema_version": 1,
        "executable": "/invented/engine",
        "executable_sha256": "1" * 64,
        "request_sha256": status["request_sha256"],
        "timeout_seconds": 60,
        "returncode": 0,
    }
    (directory / "invocation.json").write_bytes(lifecycle._json(invocation))
    return directory


def alter_table(directory, name, column, row, value):
    path = directory / "results" / name
    rows = list(csv.reader(io.StringIO(path.read_text())))
    rows[row + 1][rows[0].index(column)] = str(value)
    content = csv_bytes(rows[0], rows[1:])
    path.write_bytes(content)
    status_path = directory / "results/status.json"
    status = json.loads(status_path.read_bytes())
    status["sha256"][name] = lifecycle._digest(content)
    status_path.write_bytes(lifecycle._json(status))


def test_bundle_roundtrip_preserves_nulls_sources_and_execution_timing(
    tmp_path, inputs
):
    bundle = write(tmp_path / "bundle", inputs)
    loaded = lifecycle.load_lifecycle_bundle(bundle.directory)
    assert loaded.observations == inputs[1]
    assert loaded.observations["observations"][1]["values"][1]["total_return"] is None
    assert loaded.targets.to_numpy().tolist() == [[1, 0], [0, 1]]
    assert loaded.execution_sessions.tolist() == list(
        pd.to_datetime(["2024-01-31", "2024-02-02"])
    )
    assert loaded.manifest["synthetic_data"] is True


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema_version", True),
        ("initial_capital", True),
        ("cost_bps_per_side", False),
        ("max_weight", True),
        ("synthetic_data", 1),
        ("bankruptcy_policy", "restart"),
        ("calendar", "OTHER"),
        ("description", ""),
    ],
)
def test_invalid_manifest_rejected_before_creation(tmp_path, inputs, field, value):
    inputs[0][field] = value
    output = tmp_path / "bundle"
    with pytest.raises(ValueError):
        write(output, inputs)
    assert not output.exists()


def test_nonconsecutive_calendar_rejected(tmp_path, inputs):
    inputs[0]["sessions"].pop(1)
    with pytest.raises(ValueError, match="consecutive"):
        write(tmp_path / "bundle", inputs)


@pytest.mark.parametrize(
    "prior,current",
    [
        ("prelisting", "suspended"),
        ("active", "prelisting"),
        ("settled", "active"),
        ("settled", "suspended"),
    ],
)
def test_unsupported_transition_rejected(tmp_path, inputs, prior, current):
    inputs[0]["initial_states"][0] = prior
    inputs[1]["observations"][0]["values"][0] = cell(current)
    with pytest.raises(ValueError, match="transition"):
        write(tmp_path / "bundle", inputs)


@pytest.mark.parametrize("ordinary", [None, -1, float("nan"), True])
def test_suspended_marks_cannot_be_missing_total_loss_or_boolean(
    tmp_path, inputs, ordinary
):
    inputs[1]["observations"][1]["values"][0]["total_return"] = ordinary
    with pytest.raises(ValueError):
        write(tmp_path / "bundle", inputs)


@pytest.mark.parametrize("factor", [None, -0.1, True, float("inf")])
def test_settlement_outcome_requires_finite_nonnegative_factor(
    tmp_path, inputs, factor
):
    inputs[1]["observations"][2]["values"][0]["settlement_factor"] = factor
    with pytest.raises(ValueError):
        write(tmp_path / "bundle", inputs)


def test_settlement_cannot_also_pay_ordinary_return(tmp_path, inputs):
    inputs[1]["observations"][2]["values"][0]["total_return"] = 0
    with pytest.raises(ValueError, match="Settlement"):
        write(tmp_path / "bundle", inputs)


@pytest.mark.parametrize("source", ["", "missing\nsource", "bad\tlabel"])
def test_source_evidence_is_explicit_single_line(tmp_path, inputs, source):
    inputs[1]["observations"][0]["values"][0]["source_ref"] = source
    with pytest.raises(ValueError, match="source_ref"):
        write(tmp_path / "bundle", inputs)


def test_first_listing_cannot_invent_prior_return(tmp_path, inputs):
    inputs[1]["observations"][1]["values"][1]["total_return"] = 0
    with pytest.raises(ValueError, match="Prelisting/listing"):
        write(tmp_path / "bundle", inputs)


def test_retired_id_cannot_repeat_payout(tmp_path, inputs):
    inputs[1]["observations"][3]["values"][0]["settlement_factor"] = 0
    with pytest.raises(ValueError, match="repeat"):
        write(tmp_path / "bundle", inputs)


def test_prelisting_positive_signal_target_rejected(tmp_path, inputs):
    inputs[2].iloc[0] = [0, 1]
    with pytest.raises(ValueError, match="active assets at the signal"):
        write(tmp_path / "bundle", inputs)


def test_suspended_positive_signal_target_rejected(tmp_path, inputs):
    inputs[2].iloc[1] = [1, 0]
    with pytest.raises(ValueError, match="active assets at the signal"):
        write(tmp_path / "bundle", inputs)


@pytest.mark.parametrize("weight", [-1e-12, float("inf"), True])
def test_target_weights_strictly_reject_negative_nonfinite_boolean(
    tmp_path, inputs, weight
):
    targets = inputs[2].astype(object)
    targets.iloc[0, 1] = weight
    inputs = (inputs[0], inputs[1], targets)
    with pytest.raises(ValueError):
        write(tmp_path / "bundle", inputs)


def test_incomplete_target_vector_not_filled(tmp_path, inputs):
    inputs = (inputs[0], inputs[1], inputs[2].drop(columns="B"))
    with pytest.raises(ValueError, match="columns"):
        write(tmp_path / "bundle", inputs)


def test_existing_bundle_never_overwritten(tmp_path, inputs):
    output = tmp_path / "bundle"
    write(output, inputs)
    original = (output / "manifest.json").read_bytes()
    with pytest.raises(FileExistsError):
        write(output, inputs)
    assert (output / "manifest.json").read_bytes() == original


def test_payload_checksum_drift_rejected(tmp_path, inputs):
    output = tmp_path / "bundle"
    write(output, inputs)
    path = output / "observations.json"
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="checksum"):
        lifecycle.load_lifecycle_bundle(output)


def test_duplicate_json_fields_rejected(tmp_path, inputs):
    output = tmp_path / "bundle"
    write(output, inputs)
    path = output / "manifest.json"
    path.write_bytes(
        path.read_bytes().replace(
            b'"schema_version": 2', b'"schema_version": 2, "schema_version": 2'
        )
    )
    with pytest.raises(ValueError, match="Duplicate"):
        lifecycle.load_lifecycle_bundle(output)


def test_prepare_snapshots_native_and_refuses_existing_output(tmp_path, inputs):
    source = tmp_path / "source"
    write(source, inputs)
    output = tmp_path / "replay"
    bundle, request = lifecycle.prepare_lifecycle_request(source, output)
    record = json.loads(request.read_bytes())
    assert record["schema_version"] == 2
    assert record["initial_states"] == inputs[0]["initial_states"]
    assert set(record["sha256"]) == {
        "observations.json",
        "targets.csv",
        "bundle-manifest.json",
    }
    assert (output / "input/observations.json").read_bytes() == (
        bundle.directory / "observations.json"
    ).read_bytes()
    with pytest.raises(FileExistsError):
        lifecycle.prepare_lifecycle_request(source, output)


def test_escaping_payload_symlink_rejected(tmp_path, inputs):
    source = tmp_path / "source"
    write(source, inputs)
    payload = source / "observations.json"
    outside = tmp_path / "outside.json"
    payload.rename(outside)
    payload.symlink_to(outside)
    with pytest.raises(ValueError, match="escaping"):
        lifecycle.load_lifecycle_bundle(source)


def test_hand_calculated_listing_suspension_and_settlement_reconcile(tmp_path, inputs):
    directory = native_fixture(tmp_path, inputs)
    result = lifecycle.load_lifecycle_result(directory)
    assert result.equity["equity_after_trades"].tolist() == pytest.approx(
        [100, 110, 44, 48.4]
    )
    assert result.settlements["cash_proceeds"].tolist() == [44]


def test_total_loss_and_subsequent_bankruptcy_reconcile(tmp_path, inputs):
    directory = native_fixture(tmp_path, inputs, factor=0)
    result = lifecycle.load_lifecycle_result(directory)
    assert result.equity["equity_after_trades"].tolist() == [100, 110, 0, 0]
    assert result.equity["net_daily_return"].tolist() == [0, 0.1, -1, 0]
    assert result.trades["execution_status"].tolist() == [
        "filled",
        "filled",
        "bankrupt_cancelled",
        "bankrupt_cancelled",
    ]


@pytest.mark.parametrize(
    "name,column,row,value",
    [
        ("settlements.csv", "cash_proceeds", 0, 45),
        ("settlements.csv", "source_ref", 0, "different-source"),
        ("settlements.csv", "settlement_factor", 0, 0.5),
        ("holdings.csv", "exposure", 4, 1e-12),
        ("trades.csv", "execution_status", 0, "bankrupt_cancelled"),
        ("trades.csv", "allocated_cost", 0, 1),
        ("equity.csv", "cash", 0, 1e-12),
        ("equity.csv", "net_daily_return", 1, 0.2),
    ],
)
def test_rehashed_ledger_tampering_is_algebraically_rejected(
    tmp_path, inputs, name, column, row, value
):
    directory = native_fixture(tmp_path, inputs)
    alter_table(directory, name, column, row, value)
    with pytest.raises(ValueError):
        lifecycle.load_lifecycle_result(directory)


@pytest.mark.parametrize(
    "name,column,row,value",
    [
        ("equity.csv", "equity_after_trades", 2, 1e-12),
        ("equity.csv", "net_daily_return", 3, 1e-12),
        ("trades.csv", "signed_traded_notional", 3, 1e-12),
        ("settlements.csv", "cash_proceeds", 0, 1e-12),
    ],
)
def test_bankruptcy_cannot_create_roundoff_capital_or_trades(
    tmp_path, inputs, name, column, row, value
):
    directory = native_fixture(tmp_path, inputs, factor=0)
    alter_table(directory, name, column, row, value)
    with pytest.raises(ValueError):
        lifecycle.load_lifecycle_result(directory)


def test_missing_settlement_rows_rejected_even_with_rehashed_table(tmp_path, inputs):
    directory = native_fixture(tmp_path, inputs)
    path = directory / "results/settlements.csv"
    content = csv_bytes(lifecycle.TABLE_COLUMNS["settlements.csv"], [])
    path.write_bytes(content)
    status_path = directory / "results/status.json"
    status = json.loads(status_path.read_bytes())
    status["sha256"]["settlements.csv"] = lifecycle._digest(content)
    status_path.write_bytes(lifecycle._json(status))
    with pytest.raises(ValueError, match="settlement order"):
        lifecycle.load_lifecycle_result(directory)


def test_native_snapshot_drift_rejected(tmp_path, inputs):
    directory = native_fixture(tmp_path, inputs)
    path = directory / "input/observations.json"
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="native input differs"):
        lifecycle.load_lifecycle_result(directory)


def test_failed_invocation_cannot_be_loaded_as_success(tmp_path, inputs):
    directory = native_fixture(tmp_path, inputs)
    (directory / "failure.json").write_text("{}")
    with pytest.raises(ValueError, match="previously failed"):
        lifecycle.load_lifecycle_result(directory)


def test_native_failure_retains_diagnostics_without_fallback(
    tmp_path, inputs, monkeypatch
):
    source = tmp_path / "source"
    write(source, inputs)
    executable = tmp_path / "engine"
    executable.write_text("invented engine bytes")
    invoke = Mock(side_effect=OSError("invented native failure"))
    monkeypatch.setattr(lifecycle.subprocess, "run", invoke)
    output = tmp_path / "replay"
    with pytest.raises(ValueError, match="diagnostics retained"):
        lifecycle.run_lifecycle_cpp(source, executable=executable, output=output)
    assert (output / "failure.json").exists()
    assert not (output / "results/status.json").exists()


@pytest.mark.parametrize("reported", [-1e-14, 0])
def test_tiny_positive_equity_cannot_be_reported_negative_or_bankrupt(
    tmp_path, inputs, reported
):
    directory = native_fixture(tmp_path, inputs, factor=1e-15)
    alter_table(directory, "equity.csv", "equity_before_trades", 2, reported)
    with pytest.raises(ValueError, match="funded/zero state"):
        lifecycle.load_lifecycle_result(directory)


def test_settlement_factor_is_exact_source_evidence_even_for_zero_loss(
    tmp_path, inputs
):
    directory = native_fixture(tmp_path, inputs, factor=0)
    alter_table(directory, "settlements.csv", "settlement_factor", 0, -1e-14)
    with pytest.raises(ValueError, match="factor differs"):
        lifecycle.load_lifecycle_result(directory)


def test_capital_integer_beyond_native_uint64_range_rejected_before_creation(
    tmp_path, inputs
):
    inputs[0]["initial_capital"] = 10**20
    output = tmp_path / "bundle"
    with pytest.raises(ValueError, match="Integer capital exceeds native uint64 range"):
        write(output, inputs)
    assert not output.exists()


def test_equivalent_large_finite_float_capital_roundtrips(tmp_path, inputs):
    inputs[0]["initial_capital"] = 1e20
    bundle = write(tmp_path / "bundle", inputs)
    loaded = lifecycle.load_lifecycle_bundle(bundle.directory)
    assert type(loaded.manifest["initial_capital"]) is float
    assert loaded.manifest["initial_capital"] == 1e20
