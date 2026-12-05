"""Prepare invented listing, suspension and settlement accounting inputs offline."""

import argparse
from pathlib import Path

import pandas as pd

from portfolio_lab.lifecycle import write_lifecycle_bundle


def observation(
    state: str,
    total_return: float | None = None,
    settlement_factor: float | None = None,
    source_ref: str = "invented-lifecycle-demo",
) -> dict:
    return {
        "state": state,
        "total_return": total_return,
        "settlement_factor": settlement_factor,
        "source_ref": source_ref,
    }


def prepare_demo(output: Path, *, cost_bps: float = 0.0) -> Path:
    """Create a source-referenced accounting example, without market observations.

    At zero costs, OLD/STABLE start at500 each. During suspension OLD rises to550
    and STABLE falls to450. OLD's settlement pays220, so equity becomes670.
    New targets allocate335 each to IPO/STABLE. IPO rises to368.5 then settles
    at zero, leaving STABLE335. All numbers are currency exposures, not shares.
    """
    assets = ["OLD", "IPO", "STABLE"]
    sessions = [
        "2024-01-02",
        "2024-01-03",
        "2024-01-04",
        "2024-01-05",
        "2024-01-08",
        "2024-01-09",
    ]
    rows = [
        [
            observation("active", 0.0),
            observation("prelisting"),
            observation("active", 0.0),
        ],
        [
            observation("suspended", 0.10),
            observation("active"),
            observation("active", -0.10),
        ],
        [
            observation("settled", settlement_factor=0.4),
            observation("active", 0.02),
            observation("active", 0.0),
        ],
        [
            observation("settled"),
            observation("active", 0.10),
            observation("active", 0.0),
        ],
        [
            observation("settled"),
            observation("settled", settlement_factor=0.0),
            observation("active", 0.0),
        ],
    ]
    observations = {"schema_version": 2, "assets": assets, "observations": []}
    for session, values in zip(sessions[1:], rows, strict=True):
        observations["observations"].append({"session": session, "values": values})
    targets = pd.DataFrame(
        [[0.5, 0.0, 0.5], [0.0, 0.5, 0.5]],
        index=pd.DatetimeIndex(["2024-01-02", "2024-01-04"]),
        columns=assets,
    )
    manifest = {
        "schema_version": 2,
        "kind": "portfolio-lifecycle-bundle",
        "run_id": "invented-lifecycle-demo",
        "assets": assets,
        "calendar": "XNYS",
        "currency": "USD",
        "sessions": sessions,
        "initial_states": ["active", "prelisting", "active"],
        "initial_capital": 1000.0,
        "cost_bps_per_side": cost_bps,
        "max_weight": 1.0,
        "bankruptcy_policy": "absorbing_zero_cancel_targets",
        "synthetic_data": True,
        "description": "Invented accounting examples only; no historical-source claim",
        "observations_file": "observations.json",
        "targets_file": "targets.csv",
    }
    write_lifecycle_bundle(
        output, manifest=manifest, observations=observations, targets=targets
    )
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cost-bps", type=float, default=0.0)
    arguments = parser.parse_args()
    path = prepare_demo(arguments.output, cost_bps=arguments.cost_bps)
    print(f"Prepared synthetic lifecycle bundle: {path}")


if __name__ == "__main__":
    main()
