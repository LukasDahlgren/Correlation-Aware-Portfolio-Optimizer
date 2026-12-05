"""Prepare invented inputs and a frozen procedure for portfolio-lab experiment."""

import argparse
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.research.evaluation import EvaluationSpec, freeze_evaluation
from portfolio_lab.research.selection import SELECTION_METHOD


def prepare_demo(
    output: Path, *, executable: Path, matched_baselines: bool = False
) -> Path:
    """Create synthetic development data only; no reserved observations or claim."""
    executable = executable.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=False)
    sessions = trading_sessions(date(2022, 12, 1), date(2024, 2, 3), "XNYS")
    rng = np.random.default_rng(7759)
    assets = ["A", "B", "C", "D"] if matched_baselines else ["A", "B", "C"]
    panel = pd.DataFrame(
        rng.normal(0.0003, 0.01, (len(sessions), len(assets))),
        index=pd.DatetimeIndex(sessions, name="session"),
        columns=assets,
    )
    panel.to_csv(output / "returns.csv", float_format="%.17g")
    events = []
    for asset in panel.columns:
        values = {
            "listed": True,
            "member": asset != "C",
            "symbol": asset,
            "tradable": True,
        }
        for kind, value in values.items():
            events.append(
                {
                    "asset_id": asset,
                    "kind": kind,
                    "effective_session": "2022-12-01",
                    "known_at_session": "2022-12-01",
                    "value": value,
                    "source_ref": "invented-demo-initial",
                }
            )
    for asset, member in (("A", False), ("C", True)):
        events.append(
            {
                "asset_id": asset,
                "kind": "member",
                "effective_session": "2024-01-31",
                "known_at_session": "2024-01-31",
                "value": member,
                "source_ref": "invented-demo-membership-change",
            }
        )
    eligibility = {"schema_version": 1, "calendar": "XNYS", "events": events}
    groups = {
        "schema_version": 1,
        "groups": {asset: f"issuer-{asset}" for asset in assets},
    }
    config = {
        "schema_version": 1,
        "run_id": "invented-selection-demo",
        "phase": "development",
        "frozen_evaluation": "frozen",
        "returns_file": "returns.csv",
        "eligibility_file": "eligibility.json",
        "issuer_groups_file": "issuer-groups.json",
        "valuation_start_session": "2024-01-25",
        "first_evaluation_session": "2024-01-26",
        "last_evaluation_session": "2024-02-02",
        "timeout_seconds": 60,
        "data_description": "Invented returns and dated events; synthetic only",
    }
    for name, value in (
        ("eligibility.json", eligibility),
        ("issuer-groups.json", groups),
        ("experiment.json", config),
    ):
        (output / name).write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    spec = EvaluationSpec(
        asset_ids=tuple(panel.columns),
        selection_method=SELECTION_METHOD,
        subset_size=2,
        candidate_score_budget=7 if matched_baselines else 5,
        max_weight=0.6,
        initial_capital=100000,
        cost_bps_per_side=(0.0, 10.0),
        development_last_session=date(2024, 2, 2),
        holdout_first_session=date(2024, 2, 5),
        holdout_last_session=date(2024, 2, 6),
        primary_metrics=("annualized_volatility", "max_drawdown"),
        universe_policy=f"{len(assets)} invented securities; no market-history claim",
        synthetic_data=True,
        comparison_strategies=("subset", "equal_weight", "full_min_variance")
        if matched_baselines
        else ("subset",),
    )
    repository = Path(__file__).resolve().parents[1]
    package = repository / "src/portfolio_lab"
    artifacts = {
        "engine": executable,
        "lockfile": repository / "uv.lock",
        "declaration-script": Path(__file__),
        "declaration-config": output / "experiment.json",
        "eligibility": output / "eligibility.json",
        "issuer-groups": output / "issuer-groups.json",
        "development-returns": output / "returns.csv",
    }
    for path in sorted(package.rglob("*.py")):
        artifacts[f"source:{path.relative_to(package).as_posix()}"] = path
    freeze_evaluation(output / "frozen", specification=spec, artifacts=artifacts)
    return output / "experiment.json"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument(
        "--matched-baselines",
        action="store_true",
        help="Freeze subset, equal-weight and full minimum-variance comparisons",
    )
    arguments = parser.parse_args()
    path = prepare_demo(
        arguments.output,
        executable=arguments.engine,
        matched_baselines=arguments.matched_baselines,
    )
    print(f"Prepared synthetic experiment configuration: {path}")


if __name__ == "__main__":
    main()
