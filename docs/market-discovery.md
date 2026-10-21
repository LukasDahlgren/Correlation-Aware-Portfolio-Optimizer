# Current market-directory discovery

Phase 1 of [the expansion plan](../UNIVERSE_EXPANSION_PLAN.md) provides a Python
API for Nasdaq Trader directory discovery. It does not determine eligibility,
map Yahoo symbols, download prices, rank stocks or select a portfolio. There is
no discovery CLI command. All downloaded files remain in Git-ignored `data/`.
For the separate Phase 2 classification, eligibility and pilot APIs, see
[pilot selection](pilot-selection.md).

## Access and source scope

The [official format definitions](https://www.nasdaqtrader.com/trader.aspx?id=symboldirdefs)
identify the two public symbol-directory files and their fields. The adapter
uses Nasdaq's HTTPS copies under `https://www.nasdaqtrader.com/dynamic/SymDir/`:
`nasdaqlisted.txt` and `otherlisted.txt`. No credentials are used. Each file is
requested once, with a 30-second timeout and 20 MiB response limit. There are no
retries or alternate sources; a failed request aborts without a snapshot.

The [official lookup page](https://www.nasdaqtrader.com/trader.aspx?id=symbollookup)
describes current-trading-day information. It separately states unrestricted
availability for specified Nasdaq Events Data, including Nasdaq Listed, and
internal noncommercial use for Nasdaq Fund Network information. These statements
are not a blanket redistribution license for every directory dataset. This
implementation keeps both sources local; broader distribution/commercial usage
of other-exchange data needs its own rights review. No downloaded source data
is included in the repository. The public fixtures are invented.

A current directory is not historical membership evidence. Symbols can change
or be reused. A non-ETF is not necessarily an ordinary common share, and names
are evidence rather than an implemented security-type classifier. Discovery
retains all listings, including test issues, ETFs and unsupported exchanges;
later eligibility must record explicit exclusions. Calendar compatibility,
currency, liquidity and historical outcomes are not established here.

## Download and load

From `uv run python`:

```python
from pathlib import Path
from portfolio_lab.data.discovery import download_nasdaq_snapshot, load_nasdaq_snapshot

path = download_nasdaq_snapshot(Path("data/nasdaq/my-new-snapshot"))
snapshot = load_nasdaq_snapshot(path)
print(len(snapshot.records))
print(snapshot.records[0]["source_symbol"])
```

The output directory must not exist. Both sources are fetched and validated
before any output directory is created. I/O failure during writing can leave
an incomplete directory; only a successfully loaded snapshot is usable. The
manifest is written last. Neither writer nor downloader overwrites a path.

For retained source bytes or offline fixtures, use
`write_nasdaq_snapshot(raw_files, output, retrieved_at_utc=...)`, where `raw_files`
is a dictionary with exactly the two filenames as keys and their bytes as
values. The retrieval time must be an aware UTC `datetime` and must describe
the actual acquisition, not the creation footer. The downloader records UTC
completion time after both responses. `parse_directory(raw, filename)` validates
one file without I/O and returns a `ParsedDirectory`.

## Snapshot version 1

```text
metadata.json
records.json
raw/nasdaqlisted.txt
raw/otherlisted.txt
```

- Raw files preserve the exact downloaded bytes, including newline conventions.
- `records.json` is a UTF-8 JSON array, sorted by exchange code, source symbol,
  then source filename. It uses sorted object keys, two-space indentation and a
  final newline. No provider-symbol substitutions are made.
- `metadata.json` records `schema_version=1`, provider, parser version
  `nasdaq-directory-v1`, UTC retrieval time, current-directory universe policy,
  total count, and per-source URL, original footer text, parsed creation time,
  timezone and record count. `sha256` covers exactly the two raw files and the
  normalized records. The manifest itself is not a signed or authenticated record.

Every normalized record includes `source_file`, one-based `source_row`,
`source_symbol`, `exchange_code`, readable `exchange` (or null for unknown codes),
`security_name`, `is_etf`, `is_test`, integer `round_lot_size`, `market_category`,
`financial_status`, `is_nextshares`, `cqs_symbol`, `nasdaq_symbol`,
`ordinary_common_share`, `provider_symbol` and `source_fields`.
`source_fields` retains every column and value, including new columns and unknown
categorical codes. Security names, including trailing spaces seen in real files,
are preserved verbatim. Blank/missing optional evidence becomes null in its
normalized field. Ordinary-share status and provider mapping are always null in
this version. CQS and Nasdaq aliases are source identifiers, not Yahoo mappings.
The exchange/symbol pair is a snapshot-local identity, not a permanent asset ID.

The source footer has no documented timezone in the consulted field definitions.
`source_timezone` therefore remains null; `source_created_at` is an ISO local
label without an offset. It must not be interpreted as UTC. The original
`source_timestamp` remains available. The two creation dates must match, although
times can differ during intraday updates. This consistency check does not prove
an atomic exchange snapshot, freshness, or historical availability.

## Validation

Required headers must appear once; additional nonempty, distinct headers are
retained. Nasdaq's optional `NextShares` column can be absent. Each security row
must have the header's field count and required identifiers/name; identifiers
and flags with surrounding whitespace fail rather than being repaired. Source
symbols must be nonempty, at most 14 characters and contain no whitespace.
Control characters fail. ETF/test flags must be Y/N; nonblank NextShares flags
must also be Y/N. Round lots must be positive integers of up to six digits.
Unknown market/financial-status codes and single-character exchange codes remain
source evidence without inferred eligibility.

A creation footer is mandatory and must be last, with empty trailing fields.
Supported timestamps are `mmddyyyyHH:MM` and `mmddyyyyHHMM`, with actual date/time
validation. Footer width may match the header or the documented legacy widths
(six fields for Nasdaq, seven for other listings). Arbitrary widths fail.
Security rows never receive this footer exception. Empty files, blank rows,
invalid UTF-8, duplicate source symbols and conflicting exchange/symbol or Nasdaq
connectivity identities fail with file/row context. Neither securities nor
unparseable rows are silently skipped.

The loader checks supported metadata, the exact checksum file set, in-directory
file references, file presence and hashes. It independently reparses the raw pair
and requires identical canonical normalized bytes, source provenance and counts.
Thus changing normalized classification and merely updating its hash still fails.
Checksums detect changes relative to the manifest; they do not authenticate a
source, protect against coordinated replacement of all files and metadata, or
prove market-data accuracy.

## Verification checkpoint: 2026-10-21

The offline suite covers both invented formats, deterministic snapshots, exact
raw-byte retention, source/footer validation, unknown classification evidence,
duplicate/conflicting identities, incomplete outputs, metadata errors and
checksum/reparsed-record consistency. Network access is mocked in download tests.

A real-source download and loader round trip completed at
`2026-10-21T14:51:38.387005+00:00` in local
`data/nasdaq/discovery-smoke-2026-10-21-v1/`: 5,622 Nasdaq and 7,671 other listings
(13,293 total). Both creation labels were `2026-10-21T10:01`, timezone unknown.
The check exposed real trailing spaces in names and the shorter other-listings
footer; synthetic regression cases now cover both. Hashes and full provenance
are retained in the local manifest. This is discovery verification, not an
ordinary-share count, an eligibility result or a historical-universe claim.
No price data, existing experiment artifacts or reserved holdout were used.
