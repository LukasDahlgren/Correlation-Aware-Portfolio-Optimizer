"""Command-line entry point for portfolio research and data downloads."""

import argparse
from importlib.metadata import version

from portfolio_lab.commands import download, experiment, replay


def build_parser() -> argparse.ArgumentParser:
    """Build the shared CLI and register each command's arguments and handler."""
    parser = argparse.ArgumentParser(
        prog="portfolio-lab",
        description=(
            "Correlation-aware portfolio research. "
            "Download data, replay portfolios and run guarded offline experiments."
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('portfolio-lab')}"
    )
    parser.set_defaults(handler=None)
    commands = parser.add_subparsers(dest="command")
    download_parser = commands.add_parser(
        "download", help="Snapshot Yahoo daily prices"
    )
    download.configure_parser(download_parser)
    replay_parser = commands.add_parser(
        "replay", help="Validate and replay a bundle in C++"
    )
    replay.configure_parser(replay_parser)
    experiment_parser = commands.add_parser(
        "experiment", help="Run a frozen offline subset experiment"
    )
    experiment.configure_parser(experiment_parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    if arguments.handler is None:
        parser.print_help()
        return 0
    try:
        return arguments.handler(arguments)
    except (ValueError, OSError) as error:
        parser.exit(1, f"{arguments.command.capitalize()} failed: {error}\n")
