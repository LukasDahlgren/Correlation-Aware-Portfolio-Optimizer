"""CLI for validated offline C++ portfolio replay."""

import argparse
from pathlib import Path

from portfolio_lab.lifecycle import run_lifecycle_cpp
from portfolio_lab.replay import _inside, run_cpp
from portfolio_lab.run_bundle import _read_json


def configure_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=60)
    parser.set_defaults(handler=run)


def run(arguments: argparse.Namespace) -> int:
    manifest = _read_json(_inside(arguments.bundle, "manifest.json"))
    if not isinstance(manifest, dict):
        raise ValueError("Replay bundle manifest must be an object")
    runner = run_cpp
    if manifest.get("kind") == "portfolio-lifecycle-bundle":
        runner = run_lifecycle_cpp
    result = runner(
        arguments.bundle,
        executable=arguments.engine,
        output=arguments.output,
        timeout=arguments.timeout,
    )
    print(f"Verified C++ replay: {len(result.equity)} sessions; {result.directory}")
    return 0
