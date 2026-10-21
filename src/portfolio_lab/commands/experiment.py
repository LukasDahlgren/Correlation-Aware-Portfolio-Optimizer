"""CLI for a frozen, audited offline subset experiment."""

import argparse
from pathlib import Path

from portfolio_lab.experiment import run_experiment


def configure_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.set_defaults(handler=run)


def run(arguments: argparse.Namespace) -> int:
    result = run_experiment(
        arguments.config, executable=arguments.engine, output=arguments.output
    )
    print(
        f"Verified experiment: {len(result.summary['metrics'])} runs; "
        f"{result.directory}"
    )
    return 0
