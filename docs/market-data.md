# Yahoo Finance development data

For current market listings before price acquisition, see the separate
[discovery API](market-discovery.md). It does not establish price-provider
mappings or ordinary-share eligibility. The separate
[pilot screening API](pilot-selection.md) requires explicit classification and
verified activity conventions; this adjusted-price loader does not supply them.
The separate [raw-chart acquisition adapter](market-pilot-acquisition.md) supports
the explicitly documented split-consistent close/volume activity proxy.

Install the locked dependencies with `uv sync --locked`. The `download` command
uses yfinance without an API key:

```bash
uv run portfolio-lab download \
  --tickers AAPL MSFT \
  --start 2015-01-01 --end 2025-01-01 \
  --currency USD --calendar XNYS \
  --output data/yahoo/us-development
```

Start is inclusive; end is exclusive. Request historical, completed sessions.
Choose your own symbols and dates. `--output` must name a new directory; existing
snapshots are never overwritten. Omit it to create a timestamped directory under
`data/yahoo/`. Local data is ignored by Git.

`XNYS` is the shared US equity session schedule used in this example. For
Stockholm stocks, use Yahoo's Stockholm symbols, `--currency SEK` and
`--calendar XSTO`. The calendar is an explicit user choice, not inferred exchange
membership. Each symbol's Yahoo currency must match the declared currency.

## Snapshot contents

- `raw/001.csv`, etc.: each unmodified yfinance daily-history response serialized
  as CSV, retaining adjusted close, dividends and splits. These are library
  responses, not original Yahoo HTTP payloads or guaranteed as-traded OHLC.
- `adjusted_close.csv`: sorted daily adjusted prices, with exchange-local session
  dates and Yahoo symbols as columns. The preparation API derives returns from
  this panel. Permanent research asset IDs remain future work.
- `metadata.json`: requested symbols and dates, retrieval time in UTC, currency,
  calendar, Yahoo metadata, adjustment convention, dependency versions, accepted
  bias and SHA-256 file checksums. This is written last: a directory without this
  file is incomplete and must not be used.

The downloader disables automatic OHLC adjustment and price repair. It retains
Yahoo's `Adj Close` and rejects empty responses, missing adjusted prices,
duplicate dates, non-finite/nonpositive prices, currency mismatches, and missing
or unexpected sessions against the declared calendar. It never fills gaps or
silently drops a ticker. Tests use artificial provider responses and run offline.

Use adjusted-price ratios for subsequent total returns. Do not add dividends a
second time. Yahoo can revise historical data, so reuse a completed snapshot for
reproducible experiments.

## Load and prepare returns offline

The preparation functions use completed local snapshots and make no network
requests. In Python (`uv run python`):

```python
from pathlib import Path
from portfolio_lab.data.preparation import calculate_returns, load_yahoo_snapshot

snapshot = load_yahoo_snapshot(Path("data/yahoo/us-development"))
returns = calculate_returns(snapshot.prices, calendar=snapshot.metadata["calendar"])
```

`load_yahoo_snapshot()` returns a `PriceSnapshot` containing a `prices` DataFrame
and the saved `metadata` dictionary. It accepts version 1 Yahoo daily snapshots,
checks the declared adjustment convention and symbol order, verifies the panel
and every raw-history checksum, and validates prices against every session in
the requested range. Missing first or last sessions fail too. File references
must stay inside the snapshot directory. Checksum verification detects changed
files relative to the manifest; it does not authenticate the provider or prove
that the underlying market data is correct.

`calculate_returns(prices, calendar=...)` also works with synthetic adjusted-price
DataFrames indexed by timezone-free exchange session dates. It sorts a copy,
rejects duplicates, gaps, invalid prices and dates outside the supplied calendar,
then computes `prices / prices.shift(1) - 1`. It preserves the columns and labels
each return with its ending session. It removes only the first row, which lacks
a preceding price. It requires at least two price sessions and rejects non-finite
results or returns at or below -1. It never fills gaps, adds dividends or modifies
the supplied prices. Request boundaries are checked by the snapshot loader;
direct calculation checks the interval from the first to the last supplied date.

For example, prices `[100, 102, 99.96]` produce decimal returns `[0.02, -0.02]`.
The DataFrame is ready for the statistics, optimization and
[rolling scheduling](walk-forward.md) Python APIs. The `prepare` CLI command and
simulation remain planned.

## Accepted development limits

Using a fixed list of today's stocks accepts survivorship and selection bias.
Each snapshot records this as a **fixed-universe demonstration**. More history
and local snapshots do not remove that bias. Do not select or remove assets
based on their later performance or missing data. Historical-universe research,
delisting handling and permanent security identifiers remain future work.

The [yfinance documentation](https://ranaroussi.github.io/yfinance/) describes the
unofficial integration and personal-use scope. Keep downloaded data out of Git
and use synthetic or redistributable fixtures for public demonstrations.
