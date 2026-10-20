"""Minimal command-line entry point for the project scaffold."""

import argparse
from importlib.metadata import version


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="portfolio-lab",
        description=(
            "Correlation-aware portfolio research. "
            "Setup scaffold only; prepare and report are not implemented yet."
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('portfolio-lab')}"
    )
    parser.parse_args(argv)
    parser.print_help()
    return 0
