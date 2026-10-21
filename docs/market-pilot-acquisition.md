# Public-source market pilot acquisition

The live path is `portfolio_lab.data.market_pilot`: Nasdaq Trader discovery,
OpenFIGI classification, and Yahoo chart history. Source responses stay in ignored
`data/`; the declared protocol, source manifest and verification stay in ignored
`runs/`. Only invented responses are used in repository tests.

## Freeze the protocol first

Record the directory manifest hash, decision session, calendar/currency, 253-price
training window, 60-session activity window, 30-stock pilot, tie rule, source
policies, request limits and accepted membership bias before acquisition. The
pilot completed for this task uses the last XNYS session of 2023, 2023-12-29. This
leaves 2024 for a separately declared development experiment and does not request
the reserved 2025 daily observations. Do not change the date or ranking rule after
seeing an evaluation result.

A current directory and current classification cannot prove 2023 membership.
This is a current-list demonstration with survivorship/selection bias accepted.
No performance or historical-membership claim follows from its completion.

## Source and unit verification

OpenFIGI v2 classification uses unfiltered `TICKER` requests with the exact source
symbol and actual listing MIC. Nasdaq market categories Q/G/S map to
XNGS/XNMS/XNCM; NYSE maps to XNYS. An exact returned ticker, one match, Equity
sector, and both type fields equal to Common Stock are required. Native symbols
that do not match OpenFIGI's ticker vocabulary remain unknown: punctuation is
never repaired. Test issues, ETFs, NextShares and unsupported exchanges are
excluded before requests; funds, depositary receipts and other unsupported types
are excluded from returned classification evidence.

The [OpenFIGI documentation](https://www.openfigi.com/api/documentation) describes
its mapping fields and positional response order. Live probes showed two errors
in the earlier imported-evidence interface: ID_EXCH_SYMBOL requires a type filter,
and the parent Nasdaq MIC XNAS does not identify MSFT whereas XNGS does. Policy
`openfigi-explicit-common-stock-v2` uses the supported form. Existing v1 artifacts
retain their original policy on replay; they are not rewritten. A response index
allows each candidate to reference the **original full batch bytes**, without
serializing a fabricated one-job response.

Yahoo `Close` is split-adjusted, with no dividend adjustment, while its historical
volume is inversely adjusted for splits. This is an explicit third activity
convention: `split_adjusted_close_times_inverse_split_adjusted_volume`. Their
product is a closing-price traded-value proxy in USD/day: for split factor f,
`(P / f) * (V * f) = P * V`. Never multiply dividend-adjusted close by that volume,
and never apply a second volume factor. Source evidence includes the
[official Matplotlib finance documentation](https://matplotlib.org/2.0.2/api/finance_api.html)
(which explicitly describes Yahoo volume's backward split adjustment), Yahoo's
[close/adjusted-close labels](https://finance.yahoo.com/quote/MSFT/history/), and
[a current yfinance collaborator explanation](https://github.com/ranaroussi/yfinance/issues/2929).
These establish the development convention, not perfect vendor data quality.
Missing, invalid or inconsistent data still fails the screening rules.

The adapter reads the original chart JSON directly. It checks returned symbol,
NYSE/Nasdaq exchange, EQUITY type and New York timezone, and rejects observations
outside the requested training dates. It preserves missing volume as missing;
yfinance's daily-history routine would convert missing volume to zero. The
`adjclose` series is used only for training returns, and `quote.close`/`volume`
only for activity. No gap fill, repair or scaling is performed.

Chart metadata can include current quote fields even for a historical request.
Those fields are retained in the raw response but not read for screening/ranking.
Only the requested daily observations enter calculations. Current symbol/exchange
identity is checked; permanent identity through past symbol changes remains a
historical-data limitation.

## Bounded acquisition and caching

```python
from datetime import date
from pathlib import Path
from portfolio_lab.data.market_pilot import (
    acquire_classifications,
    acquire_histories,
    freeze_market_pilot,
)

source = Path("data/nasdaq/discovery-smoke-2026-10-21-v1")
cache = Path("data/pilot-market-2023-12-29-v1")
run = Path("runs/pilot-market-2023-12-29-v1")
# Declare run/protocol.json before the acquisition commands.
acquire_classifications(source, cache / "classifications")
acquire_histories(
    source, cache / "classifications", cache / "histories", date(2023, 12, 29)
)
freeze_market_pilot(
    source,
    cache / "classifications",
    cache / "histories",
    run / "pilot",
    decision=date(2023, 12, 29),
    protocol_path=run / "protocol.json",
)
```

Classification uses at most 10 jobs/request, at least 2.6 seconds between request
starts, and a 10,000-job ceiling. This stays below the public unauthenticated
25-request/minute limit. History requests are sequential with at least 0.25
seconds between starts, a 30-second timeout and a 20 MiB response cap. There are
no automatic retries, fallback endpoints or replacement symbols. The history
ceiling includes identity-search requests. Re-running acquisition reuses retained
responses; an existing incompatible or incomplete cache is rejected.

The history stage can follow completed classification batches while classification
acquisition continues. Each accepted common-stock candidate requests only the
253 initial sessions. Every request retains the original body (including an HTTP
error body), UTC acquisition time, URL, response status/headers and SHA-256.
Incomplete acquisition has no completion marker and cannot freeze a pilot.

An explicit Yahoo chart Not Found/Bad Request saying the date range has no data
is a training-data availability exclusion only after a separate **price-free**
Yahoo search confirms the exact current symbol, exchange and EQUITY type. Its
currency remains unknown and no observations/zero returns are invented. A valid
search with no exact identity leaves the provider mapping unverified and
ineligible. Transport errors, rate limiting and malformed source responses remain
acquisition failures; they cannot be recast as data unavailability or silently
removed from a successful pilot. Prior parser diagnostics stay in the cache
when corrected parsing revalidates their original bytes.

## Freeze and verification

Finalization verifies complete classification/history caches, records all
candidate acquisition outcomes, exact mapping evidence, and a source manifest
covering the acquisition files. `build_pilot_snapshot` then uses a **cache-only**
adapter: it does not issue more requests. Its ordinary audit includes every
directory record, classification evidence, eligibility reason, median, rank and
selected flag. Failed acquisitions still prevent freezing the whole pilot.

The finalizer reparses the original provider responses again and checks every
candidate decision/rank against the loaded snapshot. It saves `verification.json`
with source/pilot manifest hashes and the matching frozen membership. Source and
configuration hashes, protocol, policy versions, retained parser failures and
mapping revalidation remain inspectable. Unknown classification is a declared
coverage limit rather than evidence that a stock is not common. Absence from this
pilot does not establish absence from the historical market.

Evaluation data is acquired only after this freeze, under a new Phase 3 protocol.
That work includes matching full-universe baselines, accounting and costs; it is
not part of this acquisition task.

## Staged reproduction command

With the saved protocol and source snapshot present, each stage can be invoked
explicitly. Only the first two stages access the network:

```bash
uv run python examples/prepare_market_pilot.py \
  --protocol runs/pilot-market-2023-12-29-v1/protocol.json \
  --cache-root data/pilot-market-2023-12-29-v1 --stage classifications
uv run python examples/prepare_market_pilot.py \
  --protocol runs/pilot-market-2023-12-29-v1/protocol.json \
  --cache-root data/pilot-market-2023-12-29-v1 --stage histories
uv run python examples/prepare_market_pilot.py \
  --protocol runs/pilot-market-2023-12-29-v1/protocol.json \
  --cache-root data/pilot-market-2023-12-29-v1 --stage freeze
```

Completed response caches are reused without new requests. The final freeze
refuses an existing pilot output; use `load_pilot_snapshot` to recheck an existing
pilot instead. Root acquisition-time parser diagnostics are preserved even when
the final parser can resolve their original bytes.

## Verified local checkpoint (2026-10-21)

The completed run is `runs/pilot-market-2023-12-29-v1/`: `protocol.json`
predeclares the experiment, `source-implementation.json` records source conventions
and recovery provenance, `source-manifest.json` hashes the cached inputs/code,
`selection-summary.json` records counts/ranks, and `verification.json` confirms
raw-source reselection matches the frozen `pilot/`. These local data/run artifacts
are ignored by Git and are not distributed with the implementation.

The audit covers 13,293 discovered listings: 3,646 are eligible and 9,647
excluded. Among 4,716 classified common-stock histories, 889 have explicitly
unavailable training history, 131 lack consecutive history, two have invalid
adjusted prices and 48 fail activity ranking. The remaining 3,646 are ranked;
the highest 30 are frozen. Classification unknowns and unsupported listings/types
remain in the full audit. Exclusion reasons can overlap across listings.

Training prices span 2022-12-28 through 2023-12-29; activity spans 2023-10-05
through 2023-12-29. Ranked selected symbols are TSLA, NVDA, AAPL, MSFT, AMZN,
AMD, META, GOOGL, GOOG, AVGO, XOM, NFLX, LLY, CVX, ADBE, INTC, UNH, V, JPM,
BAC, UBER, BA, COIN, WMT, COST, PLTR, MA, JNJ, DIS and CRM. GOOG and GOOGL
are separate share classes under the declared security-level policy; this is not
an issuer-diversification constraint. Listings/exchanges are current identifiers,
not proof of their historical venue. No eligibility/ranking rule was changed
after seeing this list.

One of 714 OpenFIGI batches returned a batch-level service error instead of ten
results. Strict positional validation blocked the freeze. A separately declared
recovery (`acquisition-pass-2.json`) repeated the same ten jobs; its response
succeeded. The first pass remains intact in `classifications/`; the resolved
`classifications-pass-2/` also retains the failed bytes in `previous-attempts/`.
The history stage reused its original responses and obtained six newly required
histories. It revalidated 4,716 histories with zero unresolved acquisition errors.
Earlier parser diagnostics and the original completion counts remain retained.

For this recovered run, pass
`--classification-cache data/pilot-market-2023-12-29-v1/classifications-pass-2`
to the history/freeze commands above. This selects the explicit retained pass;
it does not silently retry, rewrite classification evidence or alter ranking.
Existing frozen outputs should be checked with `load_pilot_snapshot`, rather than
running freeze into the same directory again.
