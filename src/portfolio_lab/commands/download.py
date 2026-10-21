"""CLI arguments and execution for Yahoo Finance downloads."""

import argparse
from datetime import UTC, date, datetime
from pathlib import Path

from portfolio_lab.data.yahoo import download_yahoo_snapshot


def configure_parser(parser: argparse.ArgumentParser) -> None:
    """Register download arguments and select its command handler."""
    parser.add_argument("--tickers", nargs="+", required=True)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument(
        "--end", type=date.fromisoformat, required=True, help="Exclusive end date"
    )
    parser.add_argument("--currency", required=True, help="Expected currency, e.g. USD")
    parser.add_argument("--calendar", required=True, help="Session calendar, e.g. XNYS")
    parser.add_argument("--output", type=Path, help="New snapshot directory")
    parser.set_defaults(handler=run)


def run(arguments: argparse.Namespace) -> int:
    """Download a snapshot from parsed arguments and report its location."""
    output = arguments.output
    if output is None:
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        output = Path("data/yahoo") / timestamp
    download_yahoo_snapshot(
        arguments.tickers,
        arguments.start,
        arguments.end,
        output,
        currency=arguments.currency,
        calendar=arguments.calendar,
    )
    print(f"Saved Yahoo snapshot to {output.resolve()}")
    return 0
