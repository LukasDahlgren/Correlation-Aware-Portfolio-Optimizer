"""Offline discovery fixtures contain invented companies, never price history."""

import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock
from urllib.error import URLError

import pytest

from portfolio_lab.data.discovery import (
    PARSER_VERSION,
    SOURCE_URLS,
    download_nasdaq_snapshot,
    load_nasdaq_snapshot,
    parse_directory,
    write_nasdaq_snapshot,
)

FIXTURES = Path(__file__).parents[1] / "fixtures" / "directories"
RETRIEVED = datetime(2026, 10, 21, 9, 0, tzinfo=UTC)


@pytest.fixture
def raw_files():
    files = {}
    for filename in SOURCE_URLS:
        files[filename] = (FIXTURES / filename).read_bytes()
    return files


def save_snapshot(tmp_path, raw_files):
    return write_nasdaq_snapshot(
        raw_files, tmp_path / "snapshot", retrieved_at_utc=RETRIEVED
    )


def change_field(raw, row_number, field, value):
    lines = raw.decode().splitlines()
    headers = lines[0].split("|")
    values = lines[row_number - 1].split("|")
    values[headers.index(field)] = value
    lines[row_number - 1] = "|".join(values)
    return ("\n".join(lines) + "\n").encode()


def rewrite_metadata(output, field, value):
    path = output / "metadata.json"
    metadata = json.loads(path.read_text())
    metadata[field] = value
    path.write_text(json.dumps(metadata))


def test_parse_nasdaq_retains_classification_and_unknowns(raw_files):
    parsed = parse_directory(raw_files["nasdaqlisted.txt"], "nasdaqlisted.txt")
    assert [record["source_symbol"] for record in parsed.records] == [
        "ALPH",
        "BETF",
        "ZZZX",
    ]
    alpha, etf, test = parsed.records
    assert alpha["exchange"] == "Nasdaq"
    assert alpha["market_category"] == "Q"
    assert alpha["financial_status"] == "N"
    assert alpha["round_lot_size"] == 100
    assert alpha["source_row"] == 3
    assert alpha["ordinary_common_share"] is None
    assert alpha["provider_symbol"] is None
    assert alpha["cqs_symbol"] is None
    assert alpha["is_etf"] is False
    assert alpha["is_nextshares"] is False
    assert etf["is_etf"] is True
    assert test["is_test"] is True
    assert test["financial_status"] is None
    assert parsed.source_timestamp == "File Creation Time: 1020202617:03"
    assert parsed.source_created_at == "2026-10-20T17:03"


def test_parse_other_preserves_source_symbols_and_unknown_exchange(raw_files):
    parsed = parse_directory(raw_files["otherlisted.txt"], "otherlisted.txt")
    omega, unknown = parsed.records
    assert omega["source_symbol"] == "OMEG.A"
    assert omega["cqs_symbol"] == "OMEG.A"
    assert omega["nasdaq_symbol"] == "OMEG.A"
    assert omega["exchange"] == "NYSE"
    assert omega["is_nextshares"] is None
    assert omega["market_category"] is None
    assert unknown["exchange_code"] == "U"
    assert unknown["exchange"] is None
    assert unknown["source_fields"]["Exchange"] == "U"


def test_additional_columns_and_future_category_codes_are_preserved(raw_files):
    raw = raw_files["nasdaqlisted.txt"]
    raw = change_field(raw, 3, "Market Category", "X")
    raw = change_field(raw, 3, "Financial Status", "Z")
    lines = raw.decode().splitlines()
    lines[0] += "|Future Evidence"
    for index in range(1, len(lines) - 1):
        lines[index] += "|unknown-type"
    lines[-1] += "|"
    parsed = parse_directory("\n".join(lines).encode(), "nasdaqlisted.txt")
    alpha = parsed.records[0]
    assert alpha["market_category"] == "X"
    assert alpha["financial_status"] == "Z"
    assert alpha["source_fields"]["Future Evidence"] == "unknown-type"
    assert alpha["ordinary_common_share"] is None


def test_legacy_header_without_nextshares_records_unknown(raw_files):
    lines = raw_files["nasdaqlisted.txt"].decode().splitlines()
    legacy_lines = []
    for line in lines:
        legacy_lines.append(line.rsplit("|", 1)[0])
    parsed = parse_directory("\n".join(legacy_lines).encode(), "nasdaqlisted.txt")
    assert all(record["is_nextshares"] is None for record in parsed.records)


def test_snapshot_round_trip_is_deterministic_and_preserves_exact_bytes(
    tmp_path, raw_files
):
    first = save_snapshot(tmp_path, raw_files)
    second = write_nasdaq_snapshot(
        dict(reversed(list(raw_files.items()))),
        tmp_path / "second",
        retrieved_at_utc=RETRIEVED,
    )
    loaded = load_nasdaq_snapshot(first)
    assert len(loaded.records) == 5
    assert loaded.metadata["record_count"] == 5
    assert loaded.metadata["parser_version"] == PARSER_VERSION
    assert loaded.metadata["retrieved_at_utc"] == RETRIEVED.isoformat()
    for filename, raw in raw_files.items():
        assert (first / "raw" / filename).read_bytes() == raw
        assert loaded.metadata["sources"][filename]["source_timezone"] is None
    for path in first.rglob("*"):
        if path.is_file():
            assert path.read_bytes() == (second / path.relative_to(first)).read_bytes()
    assert [(r["exchange_code"], r["source_symbol"]) for r in loaded.records] == [
        ("N", "OMEG.A"),
        ("Q", "ALPH"),
        ("Q", "BETF"),
        ("Q", "ZZZX"),
        ("U", "UNKN"),
    ]


def test_crlf_bytes_round_trip_unchanged(tmp_path, raw_files):
    for filename in raw_files:
        raw_files[filename] = raw_files[filename].replace(b"\n", b"\r\n")
    output = save_snapshot(tmp_path, raw_files)
    assert len(load_nasdaq_snapshot(output).records) == 5
    assert (output / "raw/nasdaqlisted.txt").read_bytes() == raw_files[
        "nasdaqlisted.txt"
    ]


@pytest.mark.parametrize("filename", list(SOURCE_URLS))
def test_identical_duplicate_rows_fail_with_context(raw_files, filename):
    lines = raw_files[filename].decode().splitlines()
    lines.insert(2, lines[1])
    with pytest.raises(ValueError, match=rf"{filename}: row 3: duplicate/conflicting"):
        parse_directory("\n".join(lines).encode(), filename)


def test_conflicting_rows_fail(raw_files):
    lines = raw_files["nasdaqlisted.txt"].decode().splitlines()
    lines.insert(2, lines[1].replace("Invented Test Company", "Different company"))
    with pytest.raises(ValueError, match="duplicate/conflicting source symbol"):
        parse_directory("\n".join(lines).encode(), "nasdaqlisted.txt")


def test_cross_source_alias_conflict_fails_before_writing(tmp_path, raw_files):
    raw_files["otherlisted.txt"] = change_field(
        raw_files["otherlisted.txt"], 2, "NASDAQ Symbol", "ALPH"
    )
    with pytest.raises(
        ValueError, match="otherlisted.txt: row 2: duplicate/conflicting identity"
    ):
        save_snapshot(tmp_path, raw_files)
    assert not (tmp_path / "snapshot").exists()


@pytest.mark.parametrize(
    "field,value",
    [
        ("Symbol", ""),
        ("Symbol", "A B"),
        ("Symbol", "A" * 15),
        ("Security Name", ""),
        ("Market Category", ""),
    ],
)
def test_missing_or_malformed_required_values(raw_files, field, value):
    raw = change_field(raw_files["nasdaqlisted.txt"], 3, field, value)
    with pytest.raises(ValueError, match="nasdaqlisted.txt: row 3:"):
        parse_directory(raw, "nasdaqlisted.txt")


@pytest.mark.parametrize(
    "field,value",
    [
        ("ETF", ""),
        ("ETF", "?"),
        ("Test Issue", "y"),
        ("NextShares", "U"),
    ],
)
def test_invalid_boolean_flags_fail(raw_files, field, value):
    raw = change_field(raw_files["nasdaqlisted.txt"], 3, field, value)
    with pytest.raises(ValueError, match=f"{field} must be Y or N"):
        parse_directory(raw, "nasdaqlisted.txt")


@pytest.mark.parametrize("value", ["", "0", "-1", "1.5", "nan", "1000000"])
def test_invalid_round_lot_fails(raw_files, value):
    raw = change_field(raw_files["nasdaqlisted.txt"], 3, "Round Lot Size", value)
    with pytest.raises(ValueError, match="Round Lot Size must be a positive integer"):
        parse_directory(raw, "nasdaqlisted.txt")


@pytest.mark.parametrize("field", ["Exchange", "CQS Symbol", "NASDAQ Symbol"])
def test_other_required_identifiers_fail(raw_files, field):
    raw = change_field(raw_files["otherlisted.txt"], 2, field, "")
    with pytest.raises(ValueError, match=field):
        parse_directory(raw, "otherlisted.txt")


def test_duplicate_headers_fail(raw_files):
    raw = raw_files["nasdaqlisted.txt"].replace(b"|NextShares\n", b"|Symbol\n", 1)
    with pytest.raises(ValueError, match="row 1: duplicate or empty header"):
        parse_directory(raw, "nasdaqlisted.txt")


def test_empty_header_fails(raw_files):
    raw = raw_files["nasdaqlisted.txt"].replace(b"|NextShares\n", b"|\n", 1)
    with pytest.raises(ValueError, match="row 1: duplicate or empty header"):
        parse_directory(raw, "nasdaqlisted.txt")


def test_missing_required_header_fails(raw_files):
    raw = raw_files["nasdaqlisted.txt"].replace(b"ETF|", b"Unknown Flag|", 1)
    with pytest.raises(ValueError, match="missing required header 'ETF'"):
        parse_directory(raw, "nasdaqlisted.txt")


def test_wrong_row_width_fails(raw_files):
    raw = raw_files["nasdaqlisted.txt"].replace(b"ALPH|", b"ALPH|extra|", 1)
    with pytest.raises(ValueError, match="row 3: expected 8 fields"):
        parse_directory(raw, "nasdaqlisted.txt")


def test_missing_footer_fails(raw_files):
    raw = b"\n".join(raw_files["nasdaqlisted.txt"].splitlines()[:-1])
    with pytest.raises(ValueError, match="missing creation footer"):
        parse_directory(raw, "nasdaqlisted.txt")


@pytest.mark.parametrize("timestamp", ["0230202617:03", "1020202625:00", "not-a-time"])
def test_invalid_source_timestamp_fails(raw_files, timestamp):
    raw = raw_files["nasdaqlisted.txt"].replace(b"1020202617:03", timestamp.encode())
    with pytest.raises(ValueError, match="invalid creation timestamp"):
        parse_directory(raw, "nasdaqlisted.txt")


def test_compact_source_timestamp_is_supported(raw_files):
    raw = raw_files["nasdaqlisted.txt"].replace(b"1020202617:03", b"102020261703")
    assert (
        parse_directory(raw, "nasdaqlisted.txt").source_created_at == "2026-10-20T17:03"
    )


def test_footer_cannot_precede_a_security(raw_files):
    raw = raw_files["nasdaqlisted.txt"] + b"EXTR|Extra Company|Q|N|N|100|N|N\n"
    with pytest.raises(ValueError, match="creation footer must be last"):
        parse_directory(raw, "nasdaqlisted.txt")


def test_footer_payload_is_rejected(raw_files):
    raw = raw_files["nasdaqlisted.txt"].replace(b"17:03|", b"17:03|hidden", 1)
    with pytest.raises(
        ValueError, match="creation footer must be last with empty fields"
    ):
        parse_directory(raw, "nasdaqlisted.txt")


def test_mismatched_source_dates_fail(tmp_path, raw_files):
    raw_files["otherlisted.txt"] = raw_files["otherlisted.txt"].replace(
        b"10202026", b"10192026"
    )
    with pytest.raises(ValueError, match="source creation dates differ"):
        save_snapshot(tmp_path, raw_files)
    assert not (tmp_path / "snapshot").exists()


def test_surrounding_whitespace_is_not_repaired(raw_files):
    raw = change_field(raw_files["nasdaqlisted.txt"], 3, "Symbol", " ALPH")
    with pytest.raises(ValueError, match="surrounding whitespace"):
        parse_directory(raw, "nasdaqlisted.txt")


def test_control_character_fails(raw_files):
    raw = change_field(raw_files["nasdaqlisted.txt"], 3, "Security Name", "Bad\x00Name")
    with pytest.raises(ValueError, match="control character"):
        parse_directory(raw, "nasdaqlisted.txt")


def test_blank_security_row_is_not_skipped(raw_files):
    raw = raw_files["nasdaqlisted.txt"].replace(b"ALPH|", b"\nALPH|", 1)
    with pytest.raises(ValueError, match="row 3: expected"):
        parse_directory(raw, "nasdaqlisted.txt")


def test_invalid_encoding_fails(raw_files):
    with pytest.raises(ValueError, match="invalid UTF-8"):
        parse_directory(raw_files["nasdaqlisted.txt"] + b"\xff", "nasdaqlisted.txt")


def test_empty_directory_fails(raw_files):
    lines = raw_files["nasdaqlisted.txt"].splitlines()
    with pytest.raises(
        ValueError, match="expected header, securities and creation footer"
    ):
        parse_directory(lines[0] + b"\n" + lines[-1], "nasdaqlisted.txt")


def test_unsupported_filename_fails():
    with pytest.raises(ValueError, match="Unsupported directory filename"):
        parse_directory(b"", "unrecognized.txt")


def test_incomplete_source_pair_fails_before_writing(tmp_path, raw_files):
    del raw_files["otherlisted.txt"]
    with pytest.raises(ValueError, match="complete snapshot requires"):
        save_snapshot(tmp_path, raw_files)
    assert not (tmp_path / "snapshot").exists()


@pytest.mark.parametrize(
    "retrieved",
    [
        datetime(2026, 10, 21),
        datetime(2026, 10, 21, tzinfo=timezone(timedelta(hours=2))),
    ],
)
def test_retrieval_requires_aware_utc(tmp_path, raw_files, retrieved):
    with pytest.raises(ValueError, match="timezone-aware UTC"):
        write_nasdaq_snapshot(
            raw_files, tmp_path / "snapshot", retrieved_at_utc=retrieved
        )
    assert not (tmp_path / "snapshot").exists()


def test_existing_snapshot_is_preserved(tmp_path, raw_files):
    output = save_snapshot(tmp_path, raw_files)
    original = (output / "metadata.json").read_bytes()
    with pytest.raises(FileExistsError, match="already exists"):
        save_snapshot(tmp_path, raw_files)
    assert (output / "metadata.json").read_bytes() == original


@pytest.mark.parametrize(
    "filename", ["raw/nasdaqlisted.txt", "raw/otherlisted.txt", "records.json"]
)
def test_changed_bytes_fail_checksums(tmp_path, raw_files, filename):
    output = save_snapshot(tmp_path, raw_files)
    with (output / filename).open("ab") as file:
        file.write(b" ")
    with pytest.raises(ValueError, match="SHA-256 checksum mismatch"):
        load_nasdaq_snapshot(output)


def test_rehashed_normalized_tampering_fails_source_comparison(tmp_path, raw_files):
    output = save_snapshot(tmp_path, raw_files)
    path = output / "records.json"
    records = json.loads(path.read_text())
    records[0]["ordinary_common_share"] = True
    path.write_text(json.dumps(records))
    metadata = json.loads((output / "metadata.json").read_text())
    metadata["sha256"]["records.json"] = hashlib.sha256(path.read_bytes()).hexdigest()
    rewrite_metadata(output, "sha256", metadata["sha256"])
    with pytest.raises(ValueError, match="normalized records differ"):
        load_nasdaq_snapshot(output)


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("parser_version", "future"),
        ("provider", "other"),
        ("retrieved_at_utc", "2026-10-21T09:00:00"),
        ("record_count", True),
        ("record_count", 9),
        ("sources", {}),
        ("sha256", {}),
    ],
)
def test_invalid_metadata_fails(tmp_path, raw_files, field, value):
    output = save_snapshot(tmp_path, raw_files)
    rewrite_metadata(output, field, value)
    with pytest.raises(ValueError):
        load_nasdaq_snapshot(output)


def test_source_provenance_tampering_fails(tmp_path, raw_files):
    output = save_snapshot(tmp_path, raw_files)
    sources = json.loads((output / "metadata.json").read_text())["sources"]
    sources["nasdaqlisted.txt"]["source_created_at"] = "2000-01-01T00:00"
    rewrite_metadata(output, "sources", sources)
    with pytest.raises(ValueError, match="source provenance differs"):
        load_nasdaq_snapshot(output)


@pytest.mark.parametrize(
    "filename", ["metadata.json", "records.json", "raw/otherlisted.txt"]
)
def test_incomplete_snapshot_fails(tmp_path, raw_files, filename):
    output = save_snapshot(tmp_path, raw_files)
    (output / filename).unlink()
    with pytest.raises(ValueError, match="Incomplete snapshot"):
        load_nasdaq_snapshot(output)


def test_symlink_outside_snapshot_fails(tmp_path, raw_files):
    output = save_snapshot(tmp_path, raw_files)
    outside = tmp_path / "external.txt"
    outside.write_bytes(raw_files["otherlisted.txt"])
    path = output / "raw/otherlisted.txt"
    path.unlink()
    path.symlink_to(outside)
    with pytest.raises(ValueError, match="must stay inside snapshot"):
        load_nasdaq_snapshot(output)


def test_download_fetches_only_two_directory_files(tmp_path, raw_files, monkeypatch):
    responses = []
    for filename in SOURCE_URLS:
        response = MagicMock()
        response.__enter__.return_value.read.return_value = raw_files[filename]
        responses.append(response)
    opener = MagicMock(side_effect=responses)
    monkeypatch.setattr("portfolio_lab.data.discovery.urlopen", opener)
    output = download_nasdaq_snapshot(tmp_path / "snapshot")
    assert len(load_nasdaq_snapshot(output).records) == 5
    assert opener.call_count == 2
    for call, url in zip(opener.call_args_list, SOURCE_URLS.values(), strict=True):
        assert call.args == (url,)
        assert call.kwargs == {"timeout": 30}


def test_download_failure_has_no_partial_snapshot(tmp_path, raw_files, monkeypatch):
    response = MagicMock()
    response.__enter__.return_value.read.return_value = raw_files["nasdaqlisted.txt"]
    opener = MagicMock(side_effect=[response, URLError("offline")])
    monkeypatch.setattr("portfolio_lab.data.discovery.urlopen", opener)
    with pytest.raises(ValueError, match="otherlisted.txt: download failed.*offline"):
        download_nasdaq_snapshot(tmp_path / "snapshot")
    assert not (tmp_path / "snapshot").exists()
    assert opener.call_count == 2


def test_existing_download_path_is_rejected_before_network(tmp_path, monkeypatch):
    opener = MagicMock()
    monkeypatch.setattr("portfolio_lab.data.discovery.urlopen", opener)
    with pytest.raises(FileExistsError):
        download_nasdaq_snapshot(tmp_path)
    opener.assert_not_called()


def test_security_name_spaces_are_preserved_without_repair(raw_files):
    raw = change_field(
        raw_files["nasdaqlisted.txt"],
        3,
        "Security Name",
        " Invented Alpha Common Stock ",
    )
    alpha = parse_directory(raw, "nasdaqlisted.txt").records[0]
    assert alpha["security_name"] == " Invented Alpha Common Stock "
    assert alpha["source_fields"]["Security Name"] == alpha["security_name"]


def test_blank_security_name_is_rejected(raw_files):
    raw = change_field(raw_files["nasdaqlisted.txt"], 3, "Security Name", "   ")
    with pytest.raises(ValueError, match="Security Name is required"):
        parse_directory(raw, "nasdaqlisted.txt")


@pytest.mark.parametrize(
    "filename,width", [("nasdaqlisted.txt", 6), ("otherlisted.txt", 7)]
)
def test_documented_legacy_footer_widths_are_supported(raw_files, filename, width):
    lines = raw_files[filename].decode().splitlines()
    lines[-1] = lines[-1].split("|")[0] + "|" * (width - 1)
    parsed = parse_directory("\n".join(lines).encode(), filename)
    assert parsed.source_created_at.startswith("2026-10-20")


def test_arbitrary_footer_width_is_rejected(raw_files):
    raw = raw_files["otherlisted.txt"].rstrip(b"\n") + b"|\n"
    with pytest.raises(ValueError, match="invalid creation footer width"):
        parse_directory(raw, "otherlisted.txt")


def test_duplicate_source_alias_within_other_file_fails(tmp_path, raw_files):
    raw_files["otherlisted.txt"] = change_field(
        raw_files["otherlisted.txt"], 3, "NASDAQ Symbol", "OMEG.A"
    )
    with pytest.raises(ValueError, match="duplicate/conflicting identity"):
        save_snapshot(tmp_path, raw_files)


def test_changed_raw_with_updated_hash_still_requires_consistent_records(
    tmp_path, raw_files
):
    output = save_snapshot(tmp_path, raw_files)
    path = output / "raw/nasdaqlisted.txt"
    path.write_bytes(path.read_bytes().replace(b"Invented Alpha", b"Different Alpha"))
    metadata = json.loads((output / "metadata.json").read_text())
    metadata["sha256"]["raw/nasdaqlisted.txt"] = hashlib.sha256(
        path.read_bytes()
    ).hexdigest()
    rewrite_metadata(output, "sha256", metadata["sha256"])
    with pytest.raises(ValueError, match="normalized records differ"):
        load_nasdaq_snapshot(output)


@pytest.mark.parametrize("payload", [b"{", b"[]", b"\xff"])
def test_malformed_manifest_fails(tmp_path, raw_files, payload):
    output = save_snapshot(tmp_path, raw_files)
    (output / "metadata.json").write_bytes(payload)
    with pytest.raises(ValueError, match="metadata"):
        load_nasdaq_snapshot(output)


def test_excessive_download_fails_before_writing(tmp_path, monkeypatch):
    response = MagicMock()
    response.__enter__.return_value.read.return_value = b"x" * (20 * 1024 * 1024 + 1)
    opener = MagicMock(return_value=response)
    monkeypatch.setattr("portfolio_lab.data.discovery.urlopen", opener)
    with pytest.raises(ValueError, match="nasdaqlisted.txt: response exceeds 20 MiB"):
        download_nasdaq_snapshot(tmp_path / "snapshot")
    assert not (tmp_path / "snapshot").exists()
    opener.assert_called_once()
