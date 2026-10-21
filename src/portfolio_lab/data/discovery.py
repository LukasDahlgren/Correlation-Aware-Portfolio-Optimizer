"""Nasdaq Trader current-directory discovery, without eligibility inference."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen

PARSER_VERSION = "nasdaq-directory-v1"
SOURCE_URLS = {
    "nasdaqlisted.txt": "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt",
    "otherlisted.txt": "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt",
}
HEADERS = {
    "nasdaqlisted.txt": (
        "Symbol",
        "Security Name",
        "Market Category",
        "Test Issue",
        "Financial Status",
        "Round Lot Size",
        "ETF",
        "NextShares",
    ),
    "otherlisted.txt": (
        "ACT Symbol",
        "Security Name",
        "Exchange",
        "CQS Symbol",
        "ETF",
        "Round Lot Size",
        "Test Issue",
        "NASDAQ Symbol",
    ),
}
EXCHANGES = {
    "Q": "Nasdaq",
    "A": "NYSE American",
    "N": "NYSE",
    "P": "NYSE Arca",
    "Z": "Cboe BZX",
    "V": "IEX",
}


@dataclass(frozen=True)
class ParsedDirectory:
    """Source-local creation time has no asserted timezone or membership history."""

    source_timestamp: str
    source_created_at: str
    records: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class DirectorySnapshot:
    """Normalized records independently reconstructed from verified raw sources."""

    records: tuple[dict[str, Any], ...]
    metadata: dict[str, Any]


def _flag(value: str, field: str, context: str) -> bool:
    if value not in ("Y", "N"):
        raise ValueError(f"{context}: {field} must be Y or N, got {value!r}")
    return value == "Y"


def parse_directory(raw: bytes, filename: str) -> ParsedDirectory:
    """Parse one complete pipe-delimited file; errors identify file and row.

    Unknown categorical codes and additional columns are retained verbatim.
    Blank optional evidence becomes None; ETF=false never implies common stock.
    """
    if filename not in HEADERS:
        raise ValueError(f"Unsupported directory filename: {filename!r}")
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError as error:
        raise ValueError(f"{filename}: invalid UTF-8 source bytes") from error
    if len(lines) < 3:
        raise ValueError(f"{filename}: expected header, securities and creation footer")
    headers = lines[0].split("|")
    if len(headers) != len(set(headers)) or any(
        not name or name != name.strip() for name in headers
    ):
        raise ValueError(f"{filename}: row 1: duplicate or empty header")
    for required in HEADERS[filename]:
        # Older Nasdaq directories predate NextShares. Absence is unknown.
        if required == "NextShares":
            continue
        if required not in headers:
            raise ValueError(f"{filename}: row 1: missing required header {required!r}")
    records = []
    seen_symbols: dict[str, int] = {}
    source_timestamp = None
    source_created_at = None
    for row_number, line in enumerate(lines[1:], start=2):
        context = f"{filename}: row {row_number}"
        values = line.split("|")
        if values[0].startswith("File Creation Time:"):
            # The documented legacy footer has fewer delimiters than today's
            # header; otherlisted still uses that shape in the live source.
            legacy_width = 6 if filename == "nasdaqlisted.txt" else 7
            if len(values) not in (legacy_width, len(headers)):
                raise ValueError(f"{context}: invalid creation footer width")
            if row_number != len(lines) or any(values[1:]):
                raise ValueError(
                    f"{context}: creation footer must be last with empty fields"
                )
            match = re.fullmatch(
                r"File Creation Time: ([0-9]{8})([0-9]{2}):?([0-9]{2})", values[0]
            )
            if match is None:
                raise ValueError(f"{context}: invalid creation timestamp")
            date_text, hour, minute = match.groups()
            try:
                created = datetime.strptime(date_text + hour + minute, "%m%d%Y%H%M")
            except ValueError as error:
                raise ValueError(f"{context}: invalid creation timestamp") from error
            source_timestamp = values[0]
            source_created_at = created.isoformat(timespec="minutes")
            continue
        if len(values) != len(headers):
            raise ValueError(f"{context}: expected {len(headers)} fields")
        for value in values:
            if any(ord(character) < 32 or ord(character) == 127 for character in value):
                raise ValueError(f"{context}: control character in field")
        fields = dict(zip(headers, values, strict=True))
        for field in HEADERS[filename]:
            # Names in the real files sometimes end in spaces. Preserve names
            # and extra evidence exactly, but never repair identifiers or flags.
            if field != "Security Name" and field in fields:
                if fields[field] != fields[field].strip():
                    raise ValueError(
                        f"{context}: surrounding whitespace is not repaired"
                    )
        symbol_field = "Symbol" if filename == "nasdaqlisted.txt" else "ACT Symbol"
        symbol = fields[symbol_field]
        if not symbol or len(symbol) > 14 or any(char.isspace() for char in symbol):
            raise ValueError(f"{context}: invalid source symbol {symbol!r}")
        if symbol in seen_symbols:
            raise ValueError(
                f"{context}: duplicate/conflicting source symbol {symbol!r}; "
                f"first seen at row {seen_symbols[symbol]}"
            )
        seen_symbols[symbol] = row_number
        if not fields["Security Name"].strip():
            raise ValueError(f"{context}: Security Name is required")
        lot_text = fields["Round Lot Size"]
        if re.fullmatch(r"[0-9]{1,6}", lot_text) is None or int(lot_text) <= 0:
            raise ValueError(f"{context}: Round Lot Size must be a positive integer")
        if filename == "nasdaqlisted.txt":
            exchange_code = "Q"
            if not fields["Market Category"]:
                raise ValueError(f"{context}: Market Category is required")
        else:
            exchange_code = fields["Exchange"]
            if not exchange_code or len(exchange_code) != 1:
                raise ValueError(f"{context}: Exchange must be a single nonempty code")
            for alias_field in ("CQS Symbol", "NASDAQ Symbol"):
                if not fields[alias_field]:
                    raise ValueError(f"{context}: {alias_field} is required")
        nextshares = fields.get("NextShares", "")
        record = {
            "source_file": filename,
            "source_row": row_number,
            "source_symbol": symbol,
            "exchange_code": exchange_code,
            "exchange": EXCHANGES.get(exchange_code),
            "security_name": fields["Security Name"],
            "is_etf": _flag(fields["ETF"], "ETF", context),
            "is_test": _flag(fields["Test Issue"], "Test Issue", context),
            "round_lot_size": int(lot_text),
            "market_category": fields.get("Market Category") or None,
            "financial_status": fields.get("Financial Status") or None,
            "is_nextshares": _flag(nextshares, "NextShares", context)
            if nextshares
            else None,
            "cqs_symbol": fields.get("CQS Symbol"),
            "nasdaq_symbol": fields.get("NASDAQ Symbol"),
            "ordinary_common_share": None,
            "provider_symbol": None,
            "source_fields": fields,
        }
        records.append(record)
    if source_timestamp is None or source_created_at is None:
        raise ValueError(f"{filename}: missing creation footer")
    if not records:
        raise ValueError(f"{filename}: no securities")
    records.sort(key=_record_order)
    return ParsedDirectory(source_timestamp, source_created_at, tuple(records))


def _record_order(record: dict[str, Any]) -> tuple[str, str, str]:
    return record["exchange_code"], record["source_symbol"], record["source_file"]


def _parse_sources(raw_files: dict[str, bytes]) -> tuple[list[dict], dict[str, dict]]:
    if set(raw_files) != set(SOURCE_URLS):
        raise ValueError(
            "A complete snapshot requires nasdaqlisted.txt and otherlisted.txt"
        )
    records = []
    sources = {}
    identities = set()
    nasdaq_symbols = set()
    source_dates = set()
    for filename, url in SOURCE_URLS.items():
        parsed = parse_directory(raw_files[filename], filename)
        source_dates.add(parsed.source_created_at[:10])
        for record in parsed.records:
            identity = (record["exchange_code"], record["source_symbol"])
            # Nasdaq connectivity symbols share a namespace across these files.
            nasdaq_symbol = record["nasdaq_symbol"] or record["source_symbol"]
            if identity in identities or nasdaq_symbol in nasdaq_symbols:
                raise ValueError(
                    f"{filename}: row {record['source_row']}: "
                    f"duplicate/conflicting identity {identity!r} or Nasdaq symbol "
                    f"{nasdaq_symbol!r} across sources"
                )
            identities.add(identity)
            nasdaq_symbols.add(nasdaq_symbol)
            records.append(record)
        sources[filename] = {
            "url": url,
            "source_timestamp": parsed.source_timestamp,
            "source_created_at": parsed.source_created_at,
            "source_timezone": None,
            "record_count": len(parsed.records),
        }
    if len(source_dates) != 1:
        raise ValueError(
            "Directory source creation dates differ; fetch a coherent pair"
        )
    records.sort(key=_record_order)
    return records, sources


def _json_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    ).encode()


def _utc_timestamp(value: datetime) -> str:
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise ValueError("retrieved_at_utc must be a timezone-aware UTC datetime")
    return value.isoformat()


def write_nasdaq_snapshot(
    raw_files: dict[str, bytes], output: Path, *, retrieved_at_utc: datetime
) -> Path:
    """Save caller-retained exact source bytes after validating the entire pair.

    The caller supplies the actual retrieval time; no historical membership or
    provider mapping is inferred. A manifest written last marks completion.
    """
    if output.exists():
        raise FileExistsError(f"Snapshot already exists: {output}")
    retrieved_at = _utc_timestamp(retrieved_at_utc)
    records, sources = _parse_sources(raw_files)
    payloads = {"records.json": _json_bytes(records)}
    for filename, raw in raw_files.items():
        payloads[f"raw/{filename}"] = raw
    checksums = {}
    for filename, payload in payloads.items():
        checksums[filename] = hashlib.sha256(payload).hexdigest()
    metadata = {
        "schema_version": 1,
        "provider": "Nasdaq Trader symbol directory",
        "parser_version": PARSER_VERSION,
        "retrieved_at_utc": retrieved_at,
        "sources": sources,
        "record_count": len(records),
        "universe_policy": "current-directory discovery; not historical membership",
        "sha256": checksums,
    }
    output.mkdir(parents=True, exist_ok=False)
    (output / "raw").mkdir()
    for filename, payload in payloads.items():
        (output / filename).write_bytes(payload)
    (output / "metadata.json").write_bytes(_json_bytes(metadata))
    return output


def download_nasdaq_snapshot(output: Path) -> Path:
    """Fetch two public HTTPS files once each, with a 30-second request timeout.

    No retries, fallback source, price downloads or silent partial snapshots.
    Responses are limited to 20 MiB per source to bound unexpected payloads.
    """
    if output.exists():
        raise FileExistsError(f"Snapshot already exists: {output}")
    raw_files = {}
    limit = 20 * 1024 * 1024
    for filename, url in SOURCE_URLS.items():
        try:
            with urlopen(url, timeout=30) as response:
                raw = response.read(limit + 1)
        except (OSError, URLError) as error:
            raise ValueError(
                f"{filename}: download failed from {url}: {error}"
            ) from error
        if len(raw) > limit:
            raise ValueError(f"{filename}: response exceeds 20 MiB")
        raw_files[filename] = raw
    return write_nasdaq_snapshot(raw_files, output, retrieved_at_utc=datetime.now(UTC))


def load_nasdaq_snapshot(directory: Path) -> DirectorySnapshot:
    """Check hashes, reparse raw files, and compare all derived records/metadata.

    Hashes detect changes against this manifest; they do not authenticate the
    source. Fixed paths prevent manifest-controlled traversal or file selection.
    """
    manifest = directory / "metadata.json"
    if not manifest.is_file():
        raise ValueError(f"Incomplete snapshot: missing {manifest}")
    try:
        metadata = json.loads(manifest.read_bytes())
    except (ValueError, UnicodeDecodeError) as error:
        raise ValueError(f"{manifest}: invalid metadata JSON") from error
    if not isinstance(metadata, dict):
        raise ValueError(f"{manifest}: metadata must be an object")
    expected = {
        "schema_version": 1,
        "provider": "Nasdaq Trader symbol directory",
        "parser_version": PARSER_VERSION,
        "universe_policy": "current-directory discovery; not historical membership",
    }
    for field, value in expected.items():
        if type(metadata.get(field)) is not type(value) or metadata[field] != value:
            raise ValueError(f"{manifest}: unsupported {field}")
    try:
        retrieved_at = datetime.fromisoformat(metadata["retrieved_at_utc"])
        _utc_timestamp(retrieved_at)
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"{manifest}: invalid retrieved_at_utc") from error
    filenames = {"records.json"}
    for filename in SOURCE_URLS:
        filenames.add(f"raw/{filename}")
    checksums = metadata.get("sha256")
    if not isinstance(checksums, dict) or set(checksums) != filenames:
        raise ValueError(f"{manifest}: expected exact raw and normalized checksum set")
    payloads = {}
    for filename in sorted(filenames):
        path = directory / filename
        if not path.resolve().is_relative_to(directory.resolve()):
            raise ValueError(f"{filename}: file must stay inside snapshot")
        if not path.is_file():
            raise ValueError(f"Incomplete snapshot: missing {path}")
        payload = path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != checksums[filename]:
            raise ValueError(f"{filename}: SHA-256 checksum mismatch")
        payloads[filename] = payload
    raw_files = {}
    for filename in SOURCE_URLS:
        raw_files[filename] = payloads[f"raw/{filename}"]
    records, sources = _parse_sources(raw_files)
    if payloads["records.json"] != _json_bytes(records):
        raise ValueError("records.json: normalized records differ from parsed sources")
    if _json_bytes(metadata.get("sources")) != _json_bytes(sources):
        raise ValueError("metadata.json: source provenance differs from parsed sources")
    if type(metadata.get("record_count")) is not int or metadata["record_count"] != len(
        records
    ):
        raise ValueError("metadata.json: record_count differs from parsed sources")
    return DirectorySnapshot(tuple(records), metadata)
