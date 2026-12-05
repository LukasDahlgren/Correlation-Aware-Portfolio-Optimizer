# Guarded offline experiment command

`portfolio-lab experiment` connects as-of eligibility, training-only selection,
selected-only weight optimization, version-1 bundles, C++ replay and validated
summaries. It runs the frozen strategy and cost matrix. Subset-only procedures
retain version-1 behavior; version 2 additionally declares matched equal-weight
and full-eligible minimum-variance baselines. It does not search methods, K, caps
or outcomes, or choose a winner using final data.

Explicit [lifecycle experiments](lifecycle-experiments.md) are also implemented.
Their schema-2 request replaces `returns_file` with `lifecycle_file` and requires
a schema-3 freeze binding lifecycle accounting and 252-return history policy.
New listings, source-valued suspensions and terminal settlements compose with
training-only selection and the same complete strategy/cost acceptance rules.
The original complete-panel examples and schemas below remain supported.

## Matched strategy comparison

Prepare a fresh synthetic matrix with four securities, three eligible at each
decision and K=2, then run all three strategies at zero and 10 bps:

```bash
uv run python examples/prepare_experiment_demo.py \
  --engine build/portfolio_sim --matched-baselines \
  --output data/matched-experiment-demo
uv run portfolio-lab experiment \
  --config data/matched-experiment-demo/experiment.json \
  --engine build/portfolio_sim --output runs/matched-experiment-demo
```

Before execution, the helper freezes
`comparison_strategies=("subset", "equal_weight", "full_min_variance")` in an
EvaluationSpec version-2 record. Both baselines use **all** decision-known eligible
securities, not the subset's K stocks. Equal weighting assigns 1/N and estimates
no covariance. Full minimum variance fits Ledoit–Wolf on all eligible securities.
The subset method retains its selected-only fit. Every strategy uses the same
252-session window, decision/execution dates, candidate eligibility, full-panel
asset order, capital, cap and costs. No strategy or cost can be omitted after
seeing its outcome. Membership changes alter targets, not existing holdings.

Version-2 result status/summary records identify the ordered strategy matrix;
each metric row includes `strategy`. Output directories are
`subset-cost-000/`, `subset-cost-001/`, `equal_weight-cost-000/`,
`equal_weight-cost-001/`, `full_min_variance-cost-000/` and
`full_min_variance-cost-001/`. All six source bundles retain regenerable audits
and training panels. A failed baseline, held exit or missing cost invalidates the
whole comparison. Saved-result verification regenerates the intended strategy
for each cell, so substituting another declared strategy is rejected too.

The original subset-only demonstration below still creates schema-1 freezes and
results with `cost-000/` paths. Existing artifacts are never migrated or rewritten.
The new matrix is implementation evidence on invented 2024 data; it establishes
no market-performance conclusion and does not open the real reserved holdout.

## Complete invented example

Build the existing native engine, prepare a new local synthetic fixture and run:

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build
uv run python examples/prepare_experiment_demo.py \
  --engine build/portfolio_sim --output data/experiment-command-demo-v2
uv run portfolio-lab experiment \
  --config data/experiment-command-demo-v2/experiment.json \
  --engine build/portfolio_sim --output runs/experiment-command-demo-v2
```

The helper writes invented decimal returns, eligibility events and issuer groups,
then freezes the procedure/code/engine before execution. The command performs
all remaining stages without manual guard calls. Both destinations must be new.
The fixture has three securities, K=2, a five-score budget, 60% cap and USD100,000;
these are synthetic test choices, not tuned market settings. It runs six sessions
and two signals, changing A/B to B/C, at zero and 10 bps per side. Its invented
reserved interval is February 5–6, 2024; no actual reserved 2025 data is present.
The development command does not create a holdout claim.

To revalidate saved results without invoking C++ or claiming another period:

```python
from pathlib import Path
from portfolio_lab.experiment import load_experiment_result

result = load_experiment_result(Path("runs/experiment-command-demo-v2"))
print(result.summary["evaluation_sessions"])
print(result.summary["metrics"])
```

The original frozen procedure and its declared artifacts must remain available
and unchanged. Snapshot/config/source/native hashes, audits, entering holdings
and metrics are checked again. Each cell's entire retained training/evaluation
panel must match the canonical frozen root input, including observations after
the last decision. A failed or incomplete matrix cannot be loaded as success.
This verifier is read-only; it never resets/reuses a holdout claim.

## Configuration version 1

The JSON request has exactly these fields; paths resolve relative to this file,
independently of the command's working directory:

```json
{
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
  "data_description": "Invented returns and dated events; synthetic only",
  "timeout_seconds": 60
}
```

Use `freeze_evaluation` to declare the corresponding `EvaluationSpec` first;
[the freeze guide](frozen-evaluation.md) describes that API. K, method, score
budget, cap, capital, costs, data origin, universe policy, primary metrics and
reserved boundaries come from that immutable spec. Request fields cannot
override them. The request remains version 1, referencing either a version-1
subset-only freeze or a version-2 strategy matrix. It supports
`greedy_mean_absolute_pearson_v1` on XNYS and USD exposures; every frozen
strategy/cost setting is run, with no selective omission.
At least two evaluation sessions are required for sample volatility summaries.
Unknown fields/versions, duplicate JSON keys, boolean numbers and malformed
boundaries fail explicitly.

The frozen artifact inventory must include:

- Every runtime `src/portfolio_lab/**/*.py` file, including the command/runner.
- The exact native executable supplied through `--engine`.
- A `lockfile` artifact identifying the declared locked environment.
- The exact eligibility and issuer-group files; development also requires its
  return file to be declared. Artifact labels are otherwise caller chosen;
  identity is checked against resolved source paths and exact SHA-256 bytes.

Include other actual declaration/configuration/development inputs as appropriate.
All artifacts are checked for live drift by the existing freeze guards. Final
observations must remain uninspected until their claim and must not be
read merely to populate the pre-evaluation artifact inventory. This command is
offline and never downloads them. The runner checks artifact/code
identity, not whether installed numerical libraries truly match a lockfile; use
`uv sync --locked` and `uv run` as documented. Source references/data-origin flags
are declarations, not proof of point-in-time historical coverage.

## Local input formats

Returns use UTF-8 CSV with header `session,<frozen stable IDs in exact order>`.
Dates are exact ISO exchange-session labels; values are decimal simple total
returns. Provide at least 252 consecutive training returns through valuation and
every evaluation session through the inclusive end. Earlier complete training
history is allowed. Observations beyond the requested end are rejected rather
than silently sliced. Use a separate development file; a mixed file containing
reserved observations is not an acceptable way to request an earlier slice.
Malformed labels, missing/duplicate rows, nonfinite values and returns <= -1 fail;
there is no fill, repair, zero return or replacement asset.

Eligibility uses JSON with exactly `schema_version: 1`, `calendar: "XNYS"` and
`events: [...]`. Each event contains exactly `asset_id`, `kind`,
`effective_session`, `known_at_session`, `value` and `source_ref`, following
[historical-eligibility-v1](../contracts/historical-eligibility-v1.md). Asset IDs
must belong to the frozen universe; unknown state remains ineligible. This v1
runner uses a frozen offline event file, not a prospective vendor event stream.

Issuer groups use JSON with exactly `schema_version: 1` and `groups`, an object
mapping every frozen security ID to an explicit issuer ID. Classes of the same
issuer share a value. This policy is frozen so concentration reporting cannot
silently regroup securities after seeing results. No grouping is guessed from
tickers or names.

Each input/loaded output file is limited to 64 MiB. JSON must be finite and reject
duplicate keys. All sources are retained verbatim after phase gating.

## Mandatory order and results

The command checks requested dates before reading the requested return file.
It verifies runtime code/engine and declared source identities. Development must
end by its frozen cutoff. Final requests must cover the whole reserved period;
the command atomically calls `claim_holdout` before reading the final return file.
It cannot resume/retry a claimed final period. A failed attempt stays consumed;
existing outputs and protocol records are never overwritten. These are workflow
safeguards, not controls that can hide files from a person bypassing the API.

For each declared strategy and cost setting it must:

1. Generate the decision-known eligibility and declared strategy schedules.
2. Export and regenerate-check its research audit/training panel/fixed-v1 bundle.
3. Validate frozen policy/settings, invoke C++ and reconcile numerical outputs.
4. Check **entering** held exposures and actual trades against historical safety.
5. Calculate descriptive metrics only from accepted native ledgers.

Each strategy's schedule is shared across its cost matrix: fees do not change
the declared selection or optimization procedure. Native accounting success alone
cannot approve an unsupported historical exit. There is no Python simulation fallback.
A later failed cost run makes the entire experiment fail; earlier native outputs
may remain for diagnostics but no successful matrix summary is published.

Output layout:

```text
NEW_OUTPUT/
  input/                  # Raw/resolved request + origin, frozen manifest,
                          # exact returns/events/groups, optional claim copy
  cost-000/
    bundle/               # Full selection audit + training panel + v1 inputs
    replay/               # Native request/snapshot/invocation/logs/ledgers
  cost-001/                # Next frozen cost setting
  summary.json            # Validated metric matrix and declared primary metrics
  comparison.csv          # Same complete matrix, 17-digit round-trip values
  status.json             # Written as success only after all research checks
```

Status records schema/kind, stage/error, expected/accepted run counts, request
and frozen fingerprints, and the complete file checksum inventory on success.
Before a workspace exists, invalid configuration/range/artifact failures return
an error without creating results. Later failures retain failed status and their
inputs/native logs. Interrupted workspaces remain incomplete and require a new
output. Keep complete outputs immutable: the verifier rejects missing/extra or
changed files, mismatched claims/config resolution, native identities, unsafe
holdings, or metric rows that do not reproduce.

Metric definitions are shared with [the baseline comparison](pilot-baselines.md):
net/annualized growth, sample annualized volatility, initial-capital-inclusive
drawdown, fees, gross turnover, realized security/issuer concentration, HHI and
effective asset count. Summaries preserve synthetic/current-list/source limits;
they do not rank procedures or claim investment success. Historical sources,
ragged IPO panels and terminal outcome accounting remain separate gates.

## Verification

```bash
uv run pytest tests/integration/test_experiment.py
uv run pytest tests/integration/test_experiment_matrix.py tests/unit/test_evaluation_matrix.py
PORTFOLIO_SIM=build-sanitized/portfolio_sim uv run pytest tests/integration/test_experiment.py
```

Tests exercise the real CLI/native pipeline, exact ledger parity, saved-result
reverification, working-directory-independent paths, data/code/engine identity,
mandatory audits, unsupported held exits, incomplete matrices, malformed history,
frozen issuer groups, boundary checks and consumed/repeated synthetic claims.
All final-period fixtures use invented 2024 observations; the actual reserved
2025 data is neither read nor claimed.
