# Frozen evaluation groundwork

`portfolio_lab.research.evaluation` records a procedure before a final evaluation
opening. It binds stable asset order, subset method/K/search budget, training
count, weight cap, capital, costs, primary metrics, data-origin/universe policy
and disjoint development/holdout boundaries to retained artifact hashes.
It provides safeguards, not proof that a person never inspected a dataset.
No real final holdout was opened or evaluated for this implementation.

## Declare, snapshot, guard, claim

`EvaluationSpec` requires explicit settings. The following dates and IDs describe
an **invented** implementation test, not an untouched market experiment:

```python
from datetime import date
from pathlib import Path
from portfolio_lab.research.evaluation import (
    EvaluationSpec,
    claim_holdout,
    freeze_evaluation,
    guard_development_range,
    validate_frozen_bundle,
)
from portfolio_lab.research.selection import SELECTION_METHOD

spec = EvaluationSpec(
    asset_ids=("security-A", "security-B", "security-C"),
    selection_method=SELECTION_METHOD,
    subset_size=2,
    candidate_score_budget=5,
    max_weight=1.0,
    initial_capital=100000.0,
    cost_bps_per_side=(0.0, 10.0),
    development_last_session=date(2024, 1, 30),
    holdout_first_session=date(2024, 1, 31),
    holdout_last_session=date(2024, 2, 2),
    primary_metrics=("annualized_volatility", "max_drawdown"),
    universe_policy="Invented stable IDs and membership; no market-history claim",
    synthetic_data=True,
)
artifacts = {"lockfile": Path("uv.lock"), "engine": Path("build/portfolio_sim")}
for path in sorted(Path("src/portfolio_lab").rglob("*.py")):
    artifacts[f"source:{path.as_posix()}"] = path
# Also include your actual configuration, eligibility/source-policy evidence,
# declaration script and development snapshot. Never read reserved observations
# merely to generate the freeze inventory.
frozen = freeze_evaluation(
    Path("runs/synthetic-evaluation-freeze"),
    specification=spec,
    artifacts=artifacts,
)
guard_development_range(
    frozen,
    first_session=date(2024, 1, 26),
    last_session=date(2024, 1, 30),
)
```

Every source file is copied byte-for-byte into the new freeze directory. The
manifest identifies source paths, snapshots, checksums, UTC declaration time and
a canonical configuration fingerprint. Existing destinations are refused.
Loading checks saved bytes; claim/run validation additionally checks that the
original declared artifacts still match. A code/configuration change requires a
new declaration, not an edited fingerprint on an existing successful procedure.
Inventory completeness remains the caller's responsibility: include all code,
build/lockfiles, configuration, eligibility and development-source evidence used
by the procedure. A hash does not establish historical or as-of correctness.

`guard_development_range` is called **before** loading requested data, so a
request crossing the frozen development boundary can fail before observations
are read. The example's January 2024 holdout is synthetic and separate from the
project's real reserved 2025 observations.

When the actual procedure is ready, `claim_holdout(frozen.directory)` atomically
creates `holdout-claim/claim.json` **before** the caller reads final observations.
It binds the entire declared period and the frozen fingerprint. Only one claim
can succeed, including concurrent attempts. Failed/interrupted claims remain
consumed; there is no automatic reset, retry or replacement protocol. The claim
opens the fixed procedure's declared cost matrix, not a search over alternatives.
Reproducible verification of already saved outputs is different from opening a
new claim. These local files cannot prevent a person bypassing the API.

## Explicit matched strategy matrix

`EvaluationSpec.comparison_strategies` defaults to `("subset",)`. That default
retains the original schema-1 serialized fields and implicit subset-only policy.
Declare `("subset", "equal_weight", "full_min_variance")` before execution to
freeze the matched comparison in a schema-2 manifest. The tuple must be nonempty,
unique, contain only supported strategies and start with `subset`. It controls
the entire strategy × cost matrix under one whole-period claim; it is not a
holdout-driven method search. Schema 1 rejects the new field; schema 2 requires
the explicit array. Older records are never rewritten.

Full-eligible baselines use the same known-at eligibility and 252-session windows
as subset selection. Their exact method identifiers are
`equal_weight_eligible_v1` and `full_eligible_ledoit_wolf_min_variance_v1`, with
`subset_size=null`, candidate-score budget `0` and training count `252` in bundle
metadata. A baseline cannot be accepted under an undeclared subset-only freeze.
K/search budget continue to govern the subset procedure only. The command runs
all declared cells and publishes no partial successful comparison.

## Bind research bundles and native outputs

Use the selection-schedule writer's caller-supplied `RunSettings` to declare:

- phase `development` or `final_holdout`, `procedure_frozen=True`, and exactly the
  frozen universe/holdout policy;
- `provenance.metadata.frozen_evaluation_sha256 = frozen.fingerprint`;
- `provenance.metadata.synthetic_data = spec.synthetic_data`.

The writer adds exact method/K/budget/training metadata under `selection`.
`validate_frozen_bundle(frozen.directory, source_bundle)` verifies those settings,
full asset order, capital/cap/cost, calendar, phase and bounds. Metadata checks
reject a final bundle without a claim **before the complete bundle loader opens
its return observations**. Final bundles must cover the entire declared holdout;
partial-period peeks do not pass. Development ends at/before its declared cutoff.
It does not infer which caller implementation actually generated arbitrary
weights or authenticate external sources.

For complete acceptance, compose the existing focused checks:

1. Gate the data request (`guard_development_range` or `claim_holdout`).
2. Generate the as-of eligibility/selection schedule and export its fixed-v1
   bundle with retained training panel and full selection audit.
3. Call `validate_frozen_bundle` and `validate_selection_bundle` on that source.
4. Call `run_cpp`, then `validate_selection_replay` on the schedule and result.
5. Retain the frozen record, claim, original research sources and complete native
   output/invocation. Report only validated outputs under the declared metrics.

The freeze layer never invokes a Python simulation fallback or silently changes
targets. Native v1 accounting remains unchanged; held exits and missing history
remain explicit research failures. Real historical claims still require suitable
sources and a supported terminal-outcome/data contract.

## Verification

```bash
uv run pytest tests/integration/test_frozen_evaluation.py
```

Twenty synthetic tests cover immutable bytes/settings, current artifact drift,
development overlap, repeated/concurrent claims, gating before observation
loading, partial final periods, setting/data-origin changes and invalid declared
budgets/caps/metrics. One test composes eligibility changes, monthly stock-set
selection, selected-only optimization, frozen development/final protocol checks,
zero/10bps C++ runs and held-position safety. It verifies the transition from
A/B to B/C while retaining all three columns and the same freeze fingerprint.
The invented holdout is in 2024; no real reserved 2025 data is used.


## Guarded command

Lifecycle research additionally declares
`accounting_contract="lifecycle_v2"` and
`history_policy="ordinary_252_session_close_v1"`. This creates a schema-3 freeze
with explicit strategies. Schemas 1/2 omit these new fields and retain implicit
complete-panel policies; a mixed pair or migration through an old request fails.
`validate_frozen_lifecycle_bundle` reads `research.json` and checks phase/claims
before opening history or native observations, then binds settings and sources.
The normal schema-2 experiment request composes that gate with history-eligibility
audits, native-v2 replay and complete matrix acceptance. See
[the lifecycle guide](lifecycle-experiments.md).

The normal [experiment command](experiments.md) now composes these safeguards with
selection-source regeneration, native accounting and entering-held-position
validation. Its versioned request references this frozen spec; it cannot override
K/method/costs or skip phase checks. The command requires the declared runtime
package/engine/lockfile and offline evidence identities, then publishes a complete
validated matrix or a retained failure. The focused APIs above remain available.
