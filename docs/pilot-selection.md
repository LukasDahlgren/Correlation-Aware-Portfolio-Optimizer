# Training-only eligibility and frozen pilot selection

Phase 2 supplies audited screening APIs, a synthetic demonstration, and a
public-source acquisition path using OpenFIGI and raw Yahoo chart responses. See
[market pilot acquisition](market-pilot-acquisition.md) for source verification,
protocols, caching and the live checkpoint. The existing adjusted-price downloader
is unchanged. No performance comparison or holdout replay is included.

## Run the invented demonstration

From the repository root, with locked dependencies installed:

```bash
uv run python examples/prepare_pilot_demo.py --output data/pilot-demo
```

The output must be new. Forty invented listings produce 32 eligible candidates;
the top 30 are S031 through S002. Eight listings exercise test/ETF/type/exchange,
unknown-classification and missing-mapping exclusions. Evidence and responses are
synthetic, including the OpenFIGI-shaped records. The source date, FIGI-like
labels, activity values and prices do not describe real securities. The example
never accesses the network or reserved holdout and makes no performance claim. Both configuration
and audit explicitly mark `synthetic_data=True` and synthetic data origin.

Load the frozen membership without invoking a provider:

```python
from pathlib import Path
from portfolio_lab.research.pilot import load_pilot_snapshot

pilot = load_pilot_snapshot(Path("data/pilot-demo/pilot"))
print(pilot.selected_ids)
```

## Classification policy

`portfolio_lab.data.screening.classification_decision` implements
`openfigi-explicit-common-stock-v2` (v1 artifacts retain their original policy
on replay). It first excludes directory test issues,
ETFs, NextShares and exchanges other than Nasdaq/NYSE. For other candidates it
requires an explicit `ClassificationEvidence`; missing evidence is unknown and
ineligible. Directory names and ETF=false are never a positive classification.

[OpenFIGI's documented mapping interface](https://www.openfigi.com/api/documentation)
returns instrument type, market sector and identity fields. This policy accepts
one unambiguous result with `marketSector="Equity"` and both `securityType` and
`securityType2` equal to `"Common Stock"`. Missing fields remain unknown. Other
types are excluded, including funds, preferred shares, warrants, units and
depositary receipts; a broad common-stock field cannot override a different
specific type. This conservative policy may reject other economically ordinary
shares. It does not claim universal type coverage.

Evidence contains the actual mapping request dictionary, original JSON array response bytes (with an explicit response index for batches) and an aware UTC retrieval timestamp. The request must be
`TICKER` with the exact directory source symbol, the actual listing MIC
(XNGS/XNMS/XNCM for Nasdaq Q/G/S, or XNYS for NYSE), and
`includeUnlistedEquities=False`. Live v2 requests do not use ID_EXCH_SYMBOL, which
requires a type filter, or the non-mapping parent MIC XNAS. No extra filters are
accepted; filtering by type before recording the response could hide conflicting
matches. The returned ticker must also match exactly. Multiple matches are
ambiguous even if they look similar. Mapping/source-identifier compatibility
must be established by the evidence supplier; symbol punctuation is not guessed.
An explicit transport `error` can be retained with an empty response when no
response was received. Service errors and malformed responses are acquisition
failures, distinct from a genuine no-match/unknown classification.

The market acquisition adapter automates 10-job OpenFIGI batches within the
public rate limit and retains original batch bodies and response indices. The
core screening API also accepts imported evidence. See the acquisition guide for
exact bounds, cache validation and unknown-identity handling. FIGIs are retained as classification evidence, while pilot
IDs remain snapshot-local `source_file:exchange_code:source_symbol` strings.
Duplicate eligible FIGIs or provider mappings fail instead of counting the same
instrument twice. `ProviderMapping(symbol, reference)` supplies the independently
verified history-provider symbol; OpenFIGI identifiers are not Yahoo mappings.

## History and activity contract

`PilotConfig(decision_session, history_provider)` defaults to a 30-stock, USD,
XNYS pilot and a 10,000-call acquisition ceiling. Synthetic inputs must explicitly
set `synthetic_data=True`; the default declares caller-supplied market evidence,
which is not independently authenticated by this API. The price window is fixed at
253 consecutive sessions through the declared decision close (252 returns).
Activity ranking uses exactly the last 60 sessions. The supported listing
calendar (XNAS/XNYS) must agree with XNYS over that window under the pinned
calendar library; its XNAS alias currently shares the XNYS session model. This
check does not model individual-security suspensions or intraday differences.

A supplied history adapter receives a `HistoryRequest` with snapshot-local ID,
explicit provider symbol, exact inclusive first price date, exclusive end date
(decision + one calendar day), USD, XNYS and a 30-second timeout contract. Return
a `ScreeningHistory` with original response bytes, provider/symbol/currency,
listing MIC/calendar, aware UTC retrieval time, normalized observations,
`activity_convention` and a nonempty `activity_reference` explaining verified
provider units/adjustments. The adapter must honor the requested bounds and
timeout and must not perform internal retries or provider substitution.

Supported observation columns and activity conventions:

| Convention | Required columns | Interpretation |
|---|---|---|
| `provider_daily_traded_value` | `adjusted_close`, `traded_value` | Provider's documented daily currency traded value |
| `as_traded_close_times_as_traded_volume` | `adjusted_close`, `close`, `volume` | Actual session closing price times volume in that session's actual shares |
| `split_adjusted_close_times_inverse_split_adjusted_volume` | `adjusted_close`, `close`, `volume` | Split-only closing price times inversely split-adjusted share volume; used by the raw Yahoo adapter |

The product is a closing-price activity proxy, not exact intraday traded value.
No dividend-adjusted price is used in that product. An adapter must establish
as-traded price/volume consistency before declaring the second convention; an
arbitrary string/reference is not independent proof of a provider's behavior.
Unknown conventions are rejected. A split example verifies that a 20-unit price
and 100 shares has the same proxy as a 10-unit price and 200 shares. Dividend
adjustments affect training returns, not the as-traded activity proxy.

The [Yahoo adjusted-close definition](https://help.yahoo.com/kb/SLN28256.html)
includes dividend and split adjustments. That does not establish compatible
volume units for this proxy. The existing adjusted-price loader therefore does not satisfy this activity
contract automatically. The separate raw-chart adapter uses the documented
split-only close/volume convention, with source evidence and no dividend factor
or second volume adjustment. It preserves source null volume instead of the
yfinance daily-history routine's conversion to zero.

Prices must be finite and positive and imply finite returns greater than -1.
The 253 price labels must be chronological, unique and complete, without extra
labels inside that window. Activity must be real, finite and nonnegative across
all 60 ranking sessions, with a finite positive median. Zero-volume days are
allowed but never invented for missing observations. No minimum liquidity
threshold is added. Data outside these windows is ignored by the pure selector;
future observation mutations, including dtype changes, cannot alter past rules
or ranks. This does not undo future-informed directory membership or later
provider revisions to earlier observations.

## Acquisition, audit and deterministic ranking

```python
from portfolio_lab.research.pilot import PilotConfig, build_pilot_snapshot

config = PilotConfig(decision_session, history_provider="my-verified-provider")
path = build_pilot_snapshot(
    directory_path,
    classifications,  # candidate ID -> ClassificationEvidence
    mappings,  # candidate ID -> ProviderMapping
    fetch_history,  # HistoryRequest -> ScreeningHistory
    config,
    output_path,
)
```

The directory is loaded and validated first. The builder requests history only
for classification-eligible, explicitly mapped candidates. History requests are
sequential, one candidate per call, zero retries and zero fallback providers.
The adapter boundary is caller-supplied code; timeout and internal request-count
compliance require that adapter to honor the declared contract. If all requests
would exceed the configured ceiling, none are issued and every affected
candidate receives a request-limit failure. Successful responses and errors are
cached, with no silent candidate deletion. Completed artifacts load offline;
the writer refuses existing output paths rather than refetching into a cache.

Each candidate has a full directory record, classification policy/FIGI, provider
mapping/reference, status, reason(s), detail, median, rank and selected flag.
Eligible candidates rank by descending median traded value, then ascending
exchange code and source symbol. Every discovered candidate appears in the
audit, including all exclusions and fetch failures. No future returns enter the
ranking. The same retained inputs reproduce identical audit and snapshot bytes.

Any acquisition failure prevents freezing the whole pilot, even if 30 other
stocks would qualify. Data-rule exclusions are distinct: e.g. insufficient
history or wrong currency is recorded as a rule failure. An explicit chart
no-data response can become `history_unavailable` only after the price-free
identity check described in the acquisition guide; unknown identity remains
ineligible, and transport/rate-limit failures continue to block freezing. Fewer than the configured
number of eligible stocks also fails. No partial membership is returned.
`PilotSelectionError` points to the saved failed audit and carries `selection`.
Use `load_pilot_snapshot(path, allow_failed=True)` to inspect failed artifacts;
the default loader rejects them. The pure `select_pilot` API returns a
`PilotSelection`; callers must check `failure` before consuming `selected_ids`,
which is always empty for failed results.

## Snapshot and evaluation contract

A complete snapshot contains:

- `directory/`: the verified Phase 1 manifest and its exact declared source files.
- `raw/classification-*.json`: exact supplied classification response bytes.
- `raw/history-*.bin`: exact supplied history response bytes.
- `inputs.json`: requests, evidence URLs/retrieval times, mappings and references,
  cached normalized observations with history metadata, and acquisition errors.
- `audit.json`: full candidate decisions, window/ranking policy and frozen IDs.
- `metadata.json`: schema/kind, configuration and digest, declared data origin/source policy, request
  limits/counts, status, and SHA-256 hashes of every other file; written last.

Normalized observations use ordered columns/sessions/values in JSON. Nonfinite
raw numeric inputs use named `nonfinite_float` tags, allowing rejection audits
to reload without nonstandard JSON numbers. Numeric values are not rounded or
repaired. The loader verifies the exact file set, in-directory references,
hashes/configuration, the nested discovery snapshot, complete history response
coverage and recomputed candidate audit/ranking. It cannot independently parse
an arbitrary history provider's raw response: provider normalization and the
truth of its convention declaration remain the adapter's responsibility.
Checksums do not authenticate a provider or prevent coordinated replacement of
all inputs and metadata.

Freeze and save the pilot before acquiring evaluation data. Then call
`audit_pilot_evaluation(pilot_path, prices, end_session=..., output=...)` on a
complete adjusted-price panel whose columns are exactly the frozen IDs in
ranking order, from the initial decision close through the declared final session.
It saves prices and a success/failure audit tied to the pilot manifest hash and
returns daily decimal returns only on success. Missing later prices/sessions or
replacement identifiers fail and are recorded. No replacement, exit assumption,
zero return, holdings replay or performance calculation is supplied.

The fixed policy is a **current-directory demonstration with survivorship and
selection bias accepted**. It does not check historical membership or assert
that directory/classification acquisition preceded a retrospective decision.
Those timestamps remain visible in the saved inputs. Training-only calculations
do not make that universe point-in-time. Historical claims, listing/exit handling
and terminal returns remain Phase 4 work; the reserved 2025 data is unchanged.


The separate [Phase 3 experiment](pilot-baselines.md) now applies this evaluation
audit to the frozen 30 securities and their complete 2024 panel before any
scheduled replay. It preserves the Phase 2 snapshot and reserved 2025 holdout.
