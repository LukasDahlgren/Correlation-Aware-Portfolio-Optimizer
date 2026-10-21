"""CLI for validated offline C++ portfolio replay."""

import argparse
from pathlib import Path

from portfolio_lab.replay import run_cpp


def configure_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=60)
    parser.set_defaults(handler=run)


def run(arguments: argparse.Namespace) -> int:
    result = run_cpp(
        arguments.bundle,
        executable=arguments.engine,
        output=arguments.output,
        timeout=arguments.timeout,
    )
    print(f"Verified C++ replay: {len(result.equity)} sessions; {result.directory}")
    return 0
