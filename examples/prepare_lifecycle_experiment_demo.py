"""Freeze invented lifecycle research inputs; no market or reserved data access."""

import argparse
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.research.evaluation import EvaluationSpec, freeze_evaluation
from portfolio_lab.research.selection import SELECTION_METHOD


def _save(path: Path, record: dict) -> None:
    path.write_text(
        json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n"
    )


def prepare_demo(output: Path, *, executable: Path) -> Path:
    """Create five synthetic IDs, evolving history eligibility and six matrix cells."""
    executable = executable.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=False)
    assets = ["OLD", "CORE_A", "CORE_B", "IPO", "NEW"]
    sessions = trading_sessions(date(2022, 12, 1), date(2024, 2, 3), "XNYS")
    mature_session = pd.Timestamp("2024-01-31")
    listing = sessions[sessions.get_loc(mature_session) - 252]
    rng = np.random.default_rng(4477)
    returns = rng.normal(0.0003, 0.01, (len(sessions), len(assets)))
    history = {
        "schema_version": 1,
        "kind": "portfolio-lifecycle-history",
        "calendar": "XNYS",
        "assets": assets,
        "sessions": [str(session.date()) for session in sessions],
        "initial_states": ["active", "active", "active", "prelisting", "prelisting"],
        "observations": [],
        "availability_policy": "ordinary_252_session_close_v1",
    }
    for position, session in enumerate(sessions[1:], start=1):
        cells = []
        for index, asset in enumerate(assets):
            state = "active"
            value = float(returns[position, index])
            factor = None
            first_listing = listing if asset == "IPO" else pd.Timestamp("2024-01-26")
            if asset in ("IPO", "NEW"):
                if session < first_listing:
                    state, value = "prelisting", None
                elif session == first_listing:
                    value = None
            if asset == "OLD" and session >= pd.Timestamp("2024-01-29"):
                state, value = "settled", None
                if session == pd.Timestamp("2024-01-29"):
                    factor = 0.4
            if asset == "CORE_A" and session == pd.Timestamp("2024-01-30"):
                state = "suspended"
            cells.append(
                {
                    "state": state,
                    "total_return": value,
                    "settlement_factor": factor,
                    "source_ref": "invented-lifecycle-research-close-evidence",
                }
            )
        history["observations"].append(
            {"session": str(session.date()), "values": cells}
        )
    events = []

    def event(asset: str, kind: str, session: str, value: bool | str) -> None:
        events.append(
            {
                "asset_id": asset,
                "kind": kind,
                "effective_session": session,
                "known_at_session": session,
                "value": value,
                "source_ref": "invented-dated-membership-evidence",
            }
        )

    for asset in assets:
        known = str(listing.date()) if asset == "IPO" else "2022-12-01"
        if asset == "NEW":
            known = "2024-01-26"
        for kind, value in (
            ("listed", True),
            ("member", True),
            ("tradable", True),
            ("symbol", asset),
        ):
            event(asset, kind, known, value)
    event("OLD", "symbol", "2024-01-08", "RENAMED_OLD")
    event("OLD", "exit", "2024-01-29", True)
    event("CORE_A", "tradable", "2024-01-30", False)
    event("CORE_A", "tradable", "2024-01-31", True)
    config = {
        "schema_version": 2,
        "run_id": "invented-lifecycle-research",
        "phase": "development",
        "frozen_evaluation": "frozen",
        "lifecycle_file": "lifecycle-history.json",
        "eligibility_file": "eligibility.json",
        "issuer_groups_file": "issuer-groups.json",
        "valuation_start_session": "2024-01-25",
        "first_evaluation_session": "2024-01-26",
        "last_evaluation_session": "2024-02-02",
        "data_description": "Invented lifecycle research; no historical-source claim",
        "timeout_seconds": 60,
    }
    _save(output / "lifecycle-history.json", history)
    _save(
        output / "eligibility.json",
        {"schema_version": 1, "calendar": "XNYS", "events": events},
    )
    _save(
        output / "issuer-groups.json",
        {"schema_version": 1, "groups": {asset: f"issuer-{asset}" for asset in assets}},
    )
    _save(output / "experiment.json", config)
    spec = EvaluationSpec(
        asset_ids=tuple(assets),
        selection_method=SELECTION_METHOD,
        subset_size=2,
        candidate_score_budget=9,
        max_weight=1.0,
        initial_capital=100000.0,
        cost_bps_per_side=(0.0, 10.0),
        development_last_session=date(2024, 2, 2),
        holdout_first_session=date(2024, 2, 5),
        holdout_last_session=date(2024, 2, 6),
        primary_metrics=("annualized_volatility", "max_drawdown"),
        universe_policy="Five invented IDs and dated discovery; no real-history claim",
        synthetic_data=True,
        comparison_strategies=("subset", "equal_weight", "full_min_variance"),
        accounting_contract="lifecycle_v2",
        history_policy="ordinary_252_session_close_v1",
    )
    repository = Path(__file__).resolve().parents[1]
    package = repository / "src/portfolio_lab"
    artifacts = {
        "engine": executable,
        "lockfile": repository / "uv.lock",
        "declaration-script": Path(__file__),
        "declaration-config": output / "experiment.json",
        "development-lifecycle": output / "lifecycle-history.json",
        "eligibility": output / "eligibility.json",
        "issuer-groups": output / "issuer-groups.json",
    }
    for path in sorted(package.rglob("*.py")):
        artifacts[f"source:{path.relative_to(package).as_posix()}"] = path
    freeze_evaluation(output / "frozen", specification=spec, artifacts=artifacts)
    return output / "experiment.json"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    arguments = parser.parse_args()
    path = prepare_demo(arguments.output, executable=arguments.engine)
    print(f"Prepared synthetic lifecycle experiment configuration: {path}")


if __name__ == "__main__":
    main()
