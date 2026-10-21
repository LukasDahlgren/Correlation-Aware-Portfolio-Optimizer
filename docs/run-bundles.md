# Save reproducible simulation inputs

`portfolio_lab.run_bundle` writes and loads version-1 bundles for a single
strategy. A bundle contains evaluation returns, complete dated targets, selected
estimator/solver diagnostics and the experiment's provenance. It does not replay
holdings or measure performance. The separate [C++ replay API/CLI](cpp-replay.md) consumes validated bundles.
The normative format is [contracts/run-bundle-v1.md](../contracts/run-bundle-v1.md).

Inspect the tiny offline fixture from the repository root:

```python
from pathlib import Path
from portfolio_lab.run_bundle import load_run_bundle

bundle = load_run_bundle(Path("tests/fixtures/tiny_accounting/input"))
print(bundle.targets)
print(bundle.execution_sessions)
```

The [worked example](../tests/fixtures/tiny_accounting/README.md) derives every
entry fee, rebalance and final holding. Its expected ledgers are an accounting
oracle for future replay tests, not simulation output or strategy evidence.

## Offline schedule-to-bundle example

Run this from the repository root with `uv run python`. It writes three new
directories under `runs/`. Each must be absent; rerunning requires new names.
No network access or market data is needed.

```python
import hashlib
import subprocess
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.research.walk_forward import generate_target_schedule
from portfolio_lab.run_bundle import RunSettings, load_run_bundle, write_run_bundle


def sha256(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


sessions = trading_sessions(date(2023, 1, 3), date(2024, 4, 3), "XNYS")
positions = np.arange(len(sessions))
returns = pd.DataFrame(
    {"ASSET_A": 0.01 * np.sin(positions / 3), "ASSET_B": 0.02 * np.cos(positions / 5)},
    index=sessions,
)
schedule = generate_target_schedule(
    returns,
    calendar="XNYS",
    valuation_start_session=date(2024, 1, 25),
    first_evaluation_session=date(2024, 1, 26),
    last_evaluation_session=date(2024, 4, 2),
    max_weight=0.6,
)
# Preserve the full source panel, including training data, outside the run inputs.
source_directory = Path("runs/offline-source-v1")
source_directory.mkdir(parents=True, exist_ok=False)
source = returns.to_csv(float_format="%.17g").encode("utf-8")
(source_directory / "returns-with-training.csv").write_bytes(source)

# Source identity includes uncommitted Python edits. Hash a sorted inventory:
# relative path + NUL + that file's SHA-256 hex + LF, all UTF-8.
inventory = bytearray()
for path in sorted(Path("src").rglob("*.py")):
    inventory.extend(f"{path.as_posix()}\0{sha256(path.read_bytes())}\n".encode())
software = {
    "revision": subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True
    ).strip(),
    "working_tree_dirty": bool(
        subprocess.check_output(["git", "status", "--porcelain"], text=True).strip()
    ),
    "source_sha256": sha256(bytes(inventory)),
    "lockfile_sha256": sha256(Path("uv.lock").read_bytes()),
}
for strategy in ("ledoit_wolf", "sample", "equal_weight"):
    settings = RunSettings(
        run_id=f"offline-{strategy}-v1",
        currency="USD",
        initial_capital=100000.0,
        cost_bps_per_side=10.0,
        provenance={
            "description": "Deterministic synthetic decimal total returns",
            "source_sha256": {
                str(source_directory / "returns-with-training.csv"): sha256(source)
            },
            "metadata": {
                "source_hash_recipe": "Sorted src/**/*.py path-NUL-digest-LF inventory",
                "adjustment": "Synthetic total returns; no separate dividends",
            },
        },
        software=software,
        experiment={
            "phase": "demonstration",
            "universe_policy": "Two invented assets; no stock selection claim",
            "procedure_frozen": False,
            "holdout": {
                "start_session": None,
                "end_session": None,
                "policy": "Offline API demonstration; no research holdout",
            },
        },
    )
    directory = Path("runs") / settings.run_id
    write_run_bundle(
        directory,
        returns=returns,
        schedule=schedule,
        strategy=strategy,
        settings=settings,
    )
    saved = load_run_bundle(directory)
    print(strategy, len(saved.returns), len(saved.targets))
```

All three bundles share dates, universe, capital, cap and costs. The writer copies
only evaluation returns and the selected strategy. The full snapshot and source
identities remain the caller's responsibility; the API never downloads data,
guesses a revision or reconstructs missing targets. Source hashes record identity
without proving point-in-time availability or eliminating survivorship bias.

Research runs must declare non-null holdout dates. Development evaluation must
end before that holdout; final-holdout runs must be frozen and stay inside its
boundaries. A bundle records this policy but cannot enforce how a person chose it.

Loading validates file/configuration hashes, calendar coverage, strategy dates,
complete asset order, weight feasibility and diagnostics. It independently
derives each next-session execution date, even though diagnostics also save it.
Malformed input raises `ValueError`; writing to an existing path raises
`FileExistsError`. No fallback or weight repair occurs. A missing manifest after
an interrupted write makes the directory incomplete.

The [independent Python reference replay](reference-replay.md) now matches the
hand-worked fixture and verifies timing/accounting invariants. C++ replay with
full ledger parity is now available through the [validated boundary](cpp-replay.md). The exploratory
[fixed-pilot comparison](pilot-baselines.md) now exports six matched bundles and
replays them through the tests-only reference. It retains full ledgers and source
provenance, with current-directory bias and no production-performance claim.
