"""Command-line entry point for portfolio research and data downloads."""

import argparse
from datetime import UTC, date, datetime
from importlib.metadata import version
from pathlib import Path

from portfolio_lab.data import download_yahoo_snapshot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="portfolio-lab",
        description=(
            "Correlation-aware portfolio research. "
            "Download market data; prepare and report are not implemented yet."
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('portfolio-lab')}"
    )
    commands = parser.add_subparsers(dest="command")
    download = commands.add_parser("download", help="Snapshot Yahoo daily prices")
    download.add_argument("--tickers", nargs="+", required=True)
    download.add_argument("--start", type=date.fromisoformat, required=True)
    download.add_argument(
        "--end", type=date.fromisoformat, required=True, help="Exclusive end date"
    )
    download.add_argument(
        "--currency", required=True, help="Expected currency, e.g. USD"
    )
    download.add_argument(
        "--calendar", required=True, help="Session calendar, e.g. XNYS"
    )
    download.add_argument("--output", type=Path, help="New snapshot directory")
    arguments = parser.parse_args(argv)
    if arguments.command == "download":
        output = arguments.output
        if output is None:
            timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
            output = Path("data/yahoo") / timestamp
        try:
            download_yahoo_snapshot(
                arguments.tickers,
                arguments.start,
                arguments.end,
                output,
                currency=arguments.currency,
                calendar=arguments.calendar,
            )
        except (ValueError, OSError) as error:
            parser.exit(1, f"Download failed: {error}\n")
        print(f"Saved Yahoo snapshot to {output.resolve()}")
        return 0
    parser.print_help()
    return 0
