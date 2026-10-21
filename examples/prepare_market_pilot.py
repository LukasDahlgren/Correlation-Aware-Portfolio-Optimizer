"""Acquire or freeze a market pilot under a previously saved protocol."""

import argparse
import hashlib
import json
from datetime import date
from pathlib import Path

from portfolio_lab.data.market_pilot import (
    acquire_classifications,
    acquire_histories,
    freeze_market_pilot,
)
from portfolio_lab.research.pilot import load_pilot_snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--cache-root", type=Path, required=True)
    parser.add_argument(
        "--classification-cache",
        type=Path,
        help="Retained classification pass (default: cache-root/classifications)",
    )
    parser.add_argument(
        "--stage", choices=("classifications", "histories", "freeze"), required=True
    )
    arguments = parser.parse_args()
    protocol = json.loads(arguments.protocol.read_bytes())
    directory = Path(protocol["directory"])
    actual_digest = hashlib.sha256(
        (directory / "metadata.json").read_bytes()
    ).hexdigest()
    if protocol["directory_manifest_sha256"] != actual_digest:
        raise ValueError("Directory differs from the declared acquisition protocol")
    decision = date.fromisoformat(protocol["decision_session"])
    classifications = arguments.classification_cache
    if classifications is None:
        classifications = arguments.cache_root / "classifications"
    histories = arguments.cache_root / "histories"
    if arguments.stage == "classifications":
        acquire_classifications(directory, classifications)
    elif arguments.stage == "histories":
        acquire_histories(directory, classifications, histories, decision)
    else:
        output = arguments.protocol.parent / "pilot"
        freeze_market_pilot(
            directory,
            classifications,
            histories,
            output,
            decision=decision,
            protocol_path=arguments.protocol,
        )
        pilot = load_pilot_snapshot(output)
        print(f"Verified frozen pilot: {len(pilot.selected_ids)} selected; {output}")


if __name__ == "__main__":
    main()
