"""Offline 30-stock pilot, complete failure audits and frozen evaluation inputs."""

import hashlib
import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
from pilot_fixtures import DECISION, RETRIEVED, evidence_for, history_for

from portfolio_lab.data.discovery import load_nasdaq_snapshot, write_nasdaq_snapshot
from portfolio_lab.data.screening import ProviderMapping, candidate_id
from portfolio_lab.research.pilot import (
    HistoryFailure,
    PilotConfig,
    PilotSelectionError,
    audit_pilot_evaluation,
    build_pilot_snapshot,
    load_pilot_snapshot,
    select_pilot,
)


@pytest.fixture
def pilot_inputs(tmp_path):
    fixtures = Path(__file__).parents[1] / "fixtures/pilot"
    raw = {}
    for filename in ("nasdaqlisted.txt", "otherlisted.txt"):
        raw[filename] = (fixtures / filename).read_bytes()
    directory_path = write_nasdaq_snapshot(
        raw, tmp_path / "directory", retrieved_at_utc=RETRIEVED
    )
    directory = load_nasdaq_snapshot(directory_path)
    evidence = {}
    mappings = {}
    histories = {}
    for record in directory.records:
        identity = candidate_id(record)
        symbol = record["source_symbol"]
        if symbol != "UNKN":
            classification = evidence_for(record)
            unsupported = {
                "UNIT": "Unit",
                "ADRR": "Depositary Receipt",
                "NYCO": "Closed-End Fund",
            }
            if symbol in unsupported:
                classification = evidence_for(record, securityType=unsupported[symbol])
            evidence[identity] = classification
        if symbol not in ("NOMP", "UNKN"):
            mappings[identity] = ProviderMapping(
                symbol, "invented identity mapping, fixture v1"
            )
        value = 1000 + int(symbol[1:]) if symbol.startswith("S") else 500
        histories[identity] = history_for(record, value=value)
    config = PilotConfig(DECISION, "invented-provider", synthetic_data=True)
    return directory_path, directory, evidence, mappings, histories, config


def fetcher_for(histories):
    def fetch(request):
        return histories[request.candidate_id]

    return Mock(side_effect=fetch)


def build(tmp_path, pilot_inputs, **overrides):
    directory_path, _, evidence, mappings, histories, config = pilot_inputs
    fetcher = overrides.pop("fetcher", fetcher_for(histories))
    arguments = dict(
        directory_path=directory_path,
        classifications=evidence,
        mappings=mappings,
        fetch_history=fetcher,
        config=config,
        output=tmp_path / "pilot",
    )
    arguments.update(overrides)
    return build_pilot_snapshot(**arguments)


def identity_for(directory, symbol):
    for record in directory.records:
        if record["source_symbol"] == symbol:
            return candidate_id(record)
    raise AssertionError(symbol)


def test_30_stock_pilot_round_trips_with_every_candidate_audited(
    tmp_path, pilot_inputs
):
    _, directory, _, _, histories, _ = pilot_inputs
    fetcher = fetcher_for(histories)
    output = build(tmp_path, pilot_inputs, fetcher=fetcher)
    pilot = load_pilot_snapshot(output)
    assert len(pilot.candidates) == len(directory.records) == 40
    assert len(pilot.selected_ids) == 30
    assert pilot.selected_ids[0] == identity_for(directory, "S031")
    assert pilot.selected_ids[-1] == identity_for(directory, "S002")
    assert fetcher.call_count == 32
    by_symbol = {}
    for audit in pilot.candidates:
        by_symbol[audit["directory_record"]["source_symbol"]] = audit
    assert by_symbol["S000"]["status"] == "eligible"
    assert by_symbol["S000"]["selected"] is False
    assert by_symbol["ETFO"]["reasons"] == ["etf"]
    assert by_symbol["TEST"]["reasons"] == ["test_security"]
    assert by_symbol["UNIT"]["reasons"] == ["unsupported_security_type"]
    assert by_symbol["ADRR"]["reasons"] == ["unsupported_security_type"]
    assert by_symbol["UNKN"]["reasons"] == ["classification_unknown"]
    assert by_symbol["NOMP"]["reasons"] == ["provider_mapping_unknown"]
    assert by_symbol["NYCO"]["reasons"] == ["unsupported_security_type"]
    assert by_symbol["ZUNK"]["reasons"] == ["unsupported_exchange"]
    inputs = json.loads((output / "inputs.json").read_text())
    assert len(inputs["classifications"]) == 39
    assert (
        "survivorship/selection bias accepted"
        in json.loads((output / "metadata.json").read_text())["universe_policy"]
    )


def test_only_required_training_dates_are_requested(tmp_path, pilot_inputs):
    histories = pilot_inputs[4]
    fetcher = fetcher_for(histories)
    build(tmp_path, pilot_inputs, fetcher=fetcher)
    sessions = next(iter(histories.values())).observations.index
    for call in fetcher.call_args_list:
        request = call.args[0]
        assert request.start_inclusive == sessions[0].date()
        assert request.end_exclusive == date(2024, 2, 1)
        assert request.currency == "USD"
        assert request.calendar == "XNYS"
        assert request.timeout_seconds == 30


def test_byte_deterministic_repeated_snapshot_and_offline_load(tmp_path, pilot_inputs):
    first = build(tmp_path, pilot_inputs)
    second = build(tmp_path, pilot_inputs, output=tmp_path / "second")
    for path in first.rglob("*"):
        if path.is_file():
            assert path.read_bytes() == (second / path.relative_to(first)).read_bytes()
    # Loading is independent of any fetcher or original source directory.
    assert (
        load_pilot_snapshot(first).selected_ids
        == load_pilot_snapshot(second).selected_ids
    )


def test_ties_use_exchange_and_source_symbol(pilot_inputs):
    _, directory, evidence, mappings, histories, config = pilot_inputs
    for history in histories.values():
        history.observations.loc[:, "traded_value"] = 1000.0
    nyco = identity_for(directory, "NYCO")
    record = next(r for r in directory.records if candidate_id(r) == nyco)
    evidence[nyco] = evidence_for(record)
    selected = select_pilot(
        directory, evidence, mappings, histories, replace(config, pilot_size=2)
    )
    assert selected.selected_ids == (nyco, identity_for(directory, "S000"))


def test_future_mutation_preserves_all_past_eligibility_and_ranking(pilot_inputs):
    _, directory, evidence, mappings, histories, config = pilot_inputs
    before = select_pilot(directory, evidence, mappings, histories, config)
    changed = {}
    for identity, history in histories.items():
        future = pd.DataFrame(
            {
                "adjusted_close": ["invalid"],
                "traded_value": [np.inf],
                "close": [False],
                "volume": [-999],
            },
            index=pd.DatetimeIndex(["2024-02-01"]),
        )
        changed[identity] = replace(
            history, observations=pd.concat([history.observations, future])
        )
    after = select_pilot(directory, evidence, mappings, changed, config)
    assert after == before


def test_fetch_failure_is_not_replaced_by_next_ranked_survivor(tmp_path, pilot_inputs):
    _, directory, _, _, histories, _ = pilot_inputs
    failed = identity_for(directory, "S031")

    def fetch(request):
        if request.candidate_id == failed:
            raise RuntimeError("invented transport outage")
        return histories[request.candidate_id]

    fetcher = Mock(side_effect=fetch)
    with pytest.raises(
        PilotSelectionError, match="Acquisition failed.*audit saved"
    ) as error:
        build(tmp_path, pilot_inputs, fetcher=fetcher)
    assert error.value.selection.selected_ids == ()
    result = load_pilot_snapshot(tmp_path / "pilot", allow_failed=True)
    assert result == error.value.selection
    audit = next(a for a in result.candidates if a["candidate_id"] == failed)
    assert audit["status"] == "fetch_failed"
    assert audit["reasons"] == ["history_fetch_failed"]
    assert "transport outage" in audit["detail"]
    assert fetcher.call_count == 32  # One attempt per classified/mapped candidate.
    with pytest.raises(PilotSelectionError):
        load_pilot_snapshot(tmp_path / "pilot")


def test_insufficient_eligible_candidates_save_all_rejections(tmp_path, pilot_inputs):
    histories = pilot_inputs[4]
    for identity, history in list(histories.items()):
        if history.provider_symbol in ("S000", "S001", "S002"):
            histories[identity] = replace(history, currency="SEK")
    with pytest.raises(PilotSelectionError, match="Need 30 eligible stocks; found 29"):
        build(tmp_path, pilot_inputs)
    result = load_pilot_snapshot(tmp_path / "pilot", allow_failed=True)
    assert result.selected_ids == ()
    rejected = [a for a in result.candidates if a["reasons"] == ["currency_mismatch"]]
    assert len(rejected) == 3
    assert all(a["status"] == "excluded" for a in rejected)


def test_request_budget_does_not_screen_first_n_names(tmp_path, pilot_inputs):
    fetcher = Mock()
    config = replace(pilot_inputs[5], max_history_requests=31)
    with pytest.raises(PilotSelectionError, match="Acquisition failed"):
        build(tmp_path, pilot_inputs, fetcher=fetcher, config=config)
    fetcher.assert_not_called()
    result = load_pilot_snapshot(tmp_path / "pilot", allow_failed=True)
    assert (
        len(
            [a for a in result.candidates if a["reasons"] == ["request_limit_exceeded"]]
        )
        == 32
    )
    assert result.selected_ids == ()


def test_unverified_activity_does_not_get_a_ranking(tmp_path, pilot_inputs):
    histories = pilot_inputs[4]
    for identity, history in list(histories.items()):
        histories[identity] = replace(
            history, activity_convention="Yahoo Adj Close times arbitrary Volume"
        )
    with pytest.raises(PilotSelectionError, match="found 0"):
        build(tmp_path, pilot_inputs)
    result = load_pilot_snapshot(tmp_path / "pilot", allow_failed=True)
    assert all(a["median_traded_value"] is None for a in result.candidates)


def test_existing_snapshot_is_preserved_without_fetching(tmp_path, pilot_inputs):
    output = build(tmp_path, pilot_inputs)
    original = (output / "metadata.json").read_bytes()
    fetcher = Mock()
    with pytest.raises(FileExistsError):
        build(tmp_path, pilot_inputs, fetcher=fetcher)
    fetcher.assert_not_called()
    assert (output / "metadata.json").read_bytes() == original


@pytest.mark.parametrize(
    "field,value",
    [
        ("synthetic_data", 1),
        ("pilot_size", 0),
        ("pilot_size", True),
        ("max_history_requests", 0),
        ("max_history_requests", 1.5),
        ("currency", "SEK"),
        ("calendar", "XSTO"),
        ("history_provider", ""),
        ("decision_session", date(2024, 2, 3)),
    ],
)
def test_bad_configuration_rejected_before_fetch(tmp_path, pilot_inputs, field, value):
    fetcher = Mock()
    with pytest.raises(ValueError):
        build(
            tmp_path,
            pilot_inputs,
            config=replace(pilot_inputs[5], **{field: value}),
            fetcher=fetcher,
        )
    fetcher.assert_not_called()
    assert not (tmp_path / "pilot").exists()


def test_unknown_input_id_is_rejected_before_requests(tmp_path, pilot_inputs):
    mappings = dict(pilot_inputs[3])
    mappings["outside-directory"] = ProviderMapping("OTHER", "invented")
    fetcher = Mock()
    with pytest.raises(ValueError, match="outside the directory"):
        build(tmp_path, pilot_inputs, mappings=mappings, fetcher=fetcher)
    fetcher.assert_not_called()


def test_duplicate_history_mapping_fails_before_requests(tmp_path, pilot_inputs):
    _, directory, _, mappings, _, _ = pilot_inputs
    first = identity_for(directory, "S000")
    second = identity_for(directory, "S001")
    mappings[second] = mappings[first]
    fetcher = Mock()
    with pytest.raises(
        ValueError, match="conflicting provider symbol or classified FIGI"
    ):
        build(tmp_path, pilot_inputs, fetcher=fetcher)
    fetcher.assert_not_called()
    assert not (tmp_path / "pilot").exists()


def test_declared_fetch_failure_remains_explicit(pilot_inputs):
    _, directory, evidence, mappings, histories, config = pilot_inputs
    identity = identity_for(directory, "S000")
    histories[identity] = HistoryFailure(
        "history_fetch_failed", "offline source response"
    )
    result = select_pilot(directory, evidence, mappings, histories, config)
    assert result.failure is not None
    assert result.selected_ids == ()


def test_hashes_cover_raw_classifications_history_and_directory(tmp_path, pilot_inputs):
    output = build(tmp_path, pilot_inputs)
    metadata = json.loads((output / "metadata.json").read_text())
    assert "directory/raw/nasdaqlisted.txt" in metadata["sha256"]
    assert "raw/classification-00000.json" in metadata["sha256"]
    assert "raw/history-00000.bin" in metadata["sha256"]
    for filename, checksum in metadata["sha256"].items():
        assert hashlib.sha256((output / filename).read_bytes()).hexdigest() == checksum
    (output / "raw/history-00000.bin").write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256 checksum mismatch"):
        load_pilot_snapshot(output)


def test_rehashed_selected_membership_tampering_is_rejected(tmp_path, pilot_inputs):
    output = build(tmp_path, pilot_inputs)
    path = output / "audit.json"
    audit = json.loads(path.read_text())
    audit["selected_ids"] = []
    path.write_text(json.dumps(audit))
    metadata = json.loads((output / "metadata.json").read_text())
    metadata["sha256"]["audit.json"] = hashlib.sha256(path.read_bytes()).hexdigest()
    (output / "metadata.json").write_text(json.dumps(metadata))
    with pytest.raises(ValueError, match="Pilot audit differs"):
        load_pilot_snapshot(output)


def test_unhashed_extra_file_fails(tmp_path, pilot_inputs):
    output = build(tmp_path, pilot_inputs)
    (output / "extra.txt").write_text("unexpected")
    with pytest.raises(ValueError, match="checksum file set differs"):
        load_pilot_snapshot(output)


def test_missing_manifest_fails(tmp_path):
    with pytest.raises(ValueError, match="Incomplete pilot snapshot"):
        load_pilot_snapshot(tmp_path)


def test_nonfinite_rejected_history_round_trips_as_a_rule_failure(
    tmp_path, pilot_inputs
):
    histories = pilot_inputs[4]
    for history in histories.values():
        if history.provider_symbol == "S031":
            history.observations.iloc[-1, 0] = np.nan
    output = build(tmp_path, pilot_inputs)
    result = load_pilot_snapshot(output)
    rejected = next(
        a for a in result.candidates if a["directory_record"]["source_symbol"] == "S031"
    )
    assert rejected["reasons"] == ["invalid_history_values"]
    assert rejected["selected"] is False
    assert len(result.selected_ids) == 30


def evaluation_prices(pilot):
    prices = pd.DataFrame(
        100.0,
        index=pd.DatetimeIndex(["2024-01-31", "2024-02-01", "2024-02-02"]),
        columns=list(pilot.selected_ids),
    )
    prices.iloc[1:, :] = 101.0
    return prices


def test_frozen_pilot_evaluation_uses_exact_membership_and_dates(
    tmp_path, pilot_inputs
):
    output = build(tmp_path, pilot_inputs)
    pilot = load_pilot_snapshot(output)
    result = audit_pilot_evaluation(
        output,
        evaluation_prices(pilot),
        end_session=date(2024, 2, 2),
        output=tmp_path / "evaluation",
    )
    assert result.columns.tolist() == list(pilot.selected_ids)
    np.testing.assert_allclose(result.iloc[0].to_numpy(), 0.01)
    np.testing.assert_allclose(result.iloc[1].to_numpy(), 0.0)
    assert (
        json.loads((tmp_path / "evaluation/audit.json").read_text())["status"]
        == "complete"
    )


def test_missing_later_data_fails_and_is_recorded_without_replacement(
    tmp_path, pilot_inputs
):
    output = build(tmp_path, pilot_inputs)
    pilot = load_pilot_snapshot(output)
    prices = evaluation_prices(pilot)
    prices.iloc[-1, 0] = np.nan
    with pytest.raises(ValueError, match="evaluation failure saved"):
        audit_pilot_evaluation(
            output, prices, end_session=date(2024, 2, 2), output=tmp_path / "evaluation"
        )
    audit = json.loads((tmp_path / "evaluation/audit.json").read_text())
    assert audit["status"] == "failed"
    assert audit["selected_ids"] == list(pilot.selected_ids)
    assert load_pilot_snapshot(output).selected_ids == pilot.selected_ids


def test_swapping_survivor_into_frozen_panel_fails(tmp_path, pilot_inputs):
    output = build(tmp_path, pilot_inputs)
    pilot = load_pilot_snapshot(output)
    prices = evaluation_prices(pilot)
    prices = prices.rename(columns={pilot.selected_ids[0]: "next-ranked-survivor"})
    with pytest.raises(ValueError, match="columns must equal frozen selected IDs"):
        audit_pilot_evaluation(
            output, prices, end_session=date(2024, 2, 2), output=tmp_path / "evaluation"
        )
    assert (
        json.loads((tmp_path / "evaluation/audit.json").read_text())["status"]
        == "failed"
    )


def test_missing_evaluation_session_fails(tmp_path, pilot_inputs):
    output = build(tmp_path, pilot_inputs)
    pilot = load_pilot_snapshot(output)
    prices = evaluation_prices(pilot).drop(pd.Timestamp("2024-02-01"))
    with pytest.raises(ValueError, match="without gaps"):
        audit_pilot_evaluation(
            output, prices, end_session=date(2024, 2, 2), output=tmp_path / "evaluation"
        )


def test_classification_acquisition_error_cannot_disappear_from_pilot(
    tmp_path, pilot_inputs
):
    _, directory, evidence, _, histories, _ = pilot_inputs
    identity = identity_for(directory, "S031")
    evidence[identity] = replace(
        evidence[identity], response=b'[{"error":"classification service unavailable"}]'
    )
    fetcher = fetcher_for(histories)
    with pytest.raises(PilotSelectionError, match="Acquisition failed"):
        build(tmp_path, pilot_inputs, fetcher=fetcher)
    assert fetcher.call_count == 31
    result = load_pilot_snapshot(tmp_path / "pilot", allow_failed=True)
    audit = next(a for a in result.candidates if a["candidate_id"] == identity)
    assert audit["reasons"] == ["classification_fetch_failed"]
    assert audit["status"] == "fetch_failed"


def test_invalid_adapter_response_is_retained_as_fetch_failure(tmp_path, pilot_inputs):
    with pytest.raises(PilotSelectionError, match="Acquisition failed"):
        build(tmp_path, pilot_inputs, fetcher=Mock(return_value=None))
    result = load_pilot_snapshot(tmp_path / "pilot", allow_failed=True)
    failed = [a for a in result.candidates if a["status"] == "fetch_failed"]
    assert len(failed) == 32
    assert "did not return ScreeningHistory" in failed[0]["detail"]


def test_configuration_digest_tampering_fails(tmp_path, pilot_inputs):
    output = build(tmp_path, pilot_inputs)
    path = output / "metadata.json"
    metadata = json.loads(path.read_text())
    metadata["config"]["pilot_size"] = 1
    path.write_text(json.dumps(metadata))
    with pytest.raises(ValueError, match="configuration digest mismatch"):
        load_pilot_snapshot(output)


def test_external_cached_source_symlink_is_rejected(tmp_path, pilot_inputs):
    output = build(tmp_path, pilot_inputs)
    path = output / "raw/history-00000.bin"
    outside = tmp_path / "outside.bin"
    outside.write_bytes(path.read_bytes())
    path.unlink()
    path.symlink_to(outside)
    with pytest.raises(ValueError, match="must stay inside snapshot"):
        load_pilot_snapshot(output)


def test_evaluation_invalid_session_type_still_gets_failure_audit(
    tmp_path, pilot_inputs
):
    output = build(tmp_path, pilot_inputs)
    pilot = load_pilot_snapshot(output)
    prices = evaluation_prices(pilot).reset_index(drop=True)
    with pytest.raises(ValueError, match="evaluation failure saved"):
        audit_pilot_evaluation(
            output, prices, end_session=date(2024, 2, 2), output=tmp_path / "evaluation"
        )
    audit = json.loads((tmp_path / "evaluation/audit.json").read_text())
    assert audit["status"] == "failed"
    assert "unserializable_input" in json.loads(
        (tmp_path / "evaluation/prices.json").read_text()
    )


def test_evaluation_audit_is_not_overwritten(tmp_path, pilot_inputs):
    output = build(tmp_path, pilot_inputs)
    pilot = load_pilot_snapshot(output)
    prices = evaluation_prices(pilot)
    audit_pilot_evaluation(
        output, prices, end_session=date(2024, 2, 2), output=tmp_path / "evaluation"
    )
    with pytest.raises(FileExistsError):
        audit_pilot_evaluation(
            output, prices, end_session=date(2024, 2, 2), output=tmp_path / "evaluation"
        )


def test_classification_transport_failure_round_trips(tmp_path, pilot_inputs):
    _, directory, evidence, _, _, _ = pilot_inputs
    identity = identity_for(directory, "S031")
    evidence[identity] = replace(
        evidence[identity], response=b"", error="transport timeout"
    )
    with pytest.raises(PilotSelectionError):
        build(tmp_path, pilot_inputs)
    result = load_pilot_snapshot(tmp_path / "pilot", allow_failed=True)
    assert (
        next(a for a in result.candidates if a["candidate_id"] == identity)["status"]
        == "fetch_failed"
    )
    inputs = json.loads((tmp_path / "pilot/inputs.json").read_text())
    assert inputs["classifications"][identity]["error"] == "transport timeout"


def test_unrelated_directory_files_are_not_copied(tmp_path, pilot_inputs):
    directory_path = pilot_inputs[0]
    (directory_path / "unrelated.txt").write_text("not part of directory snapshot")
    output = build(tmp_path, pilot_inputs)
    assert not (output / "directory/unrelated.txt").exists()
    assert len(load_pilot_snapshot(output).selected_ids) == 30


def test_synthetic_origin_is_explicit_in_saved_artifacts(tmp_path, pilot_inputs):
    output = build(tmp_path, pilot_inputs)
    for filename in ("metadata.json", "audit.json"):
        record = json.loads((output / filename).read_text())
        assert record["data_origin"] == "synthetic fixtures; no market evidence"
        assert record["config"]["synthetic_data"] is True


def test_timezone_aware_invalid_history_with_dst_round_trips(tmp_path, pilot_inputs):
    histories = pilot_inputs[4]
    for identity, history in list(histories.items()):
        if history.provider_symbol == "S031":
            frame = history.observations.copy()
            frame.index = frame.index.tz_localize("America/New_York")
            histories[identity] = replace(history, observations=frame)
    output = build(tmp_path, pilot_inputs)
    pilot = load_pilot_snapshot(output)
    audit = next(
        a for a in pilot.candidates if a["directory_record"]["source_symbol"] == "S031"
    )
    assert audit["reasons"] == ["invalid_history_sessions"]
    assert audit["selected"] is False
    assert len(pilot.selected_ids) == 30


def test_malformed_normalization_still_retains_source_bytes(tmp_path, pilot_inputs):
    histories = pilot_inputs[4]
    target = None
    for identity, history in list(histories.items()):
        if history.provider_symbol == "S031":
            target = identity
            frame = history.observations.reset_index(drop=True)
            histories[identity] = replace(history, observations=frame)
    with pytest.raises(PilotSelectionError):
        build(tmp_path, pilot_inputs)
    output = tmp_path / "pilot"
    load_pilot_snapshot(output, allow_failed=True)
    inputs = json.loads((output / "inputs.json").read_text())
    cached = inputs["histories"][target]
    assert "failure" in cached
    assert (output / cached["raw_file"]).read_bytes() == histories[target].raw_response
