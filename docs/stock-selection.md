# Training-only stock-set selection

`portfolio_lab.research.selection.select_stock_set` implements a declared,
bounded greedy selection rule followed by selected-only Ledoit–Wolf minimum
variance. It is engineering groundwork, not an empirically chosen investment
method. There is no market experiment, tuned subset size or performance claim.

```python
from datetime import date
from portfolio_lab.research.selection import select_stock_set

# returns: daily decimal simple returns, stable-ID columns in canonical order.
# Eligibility must have been established from evidence available at the decision.
decision = select_stock_set(
    returns,
    decision_session=date(2024, 1, 31),
    eligible_assets=("security-A", "security-B", "security-C"),
    subset_size=2,
    candidate_score_budget=5,
    max_weight=1.0,
)
print(decision.selected_assets)
print(decision.weights)
print(decision.audit)
```

The example requires all three IDs in `returns`, with at least 252 complete XNYS
return sessions through the decision close. The input may also contain later
observations. There is no data acquisition or CLI in this module.

## Declared method and budget

The method identifier is `greedy_mean_absolute_pearson_v1`, exported as
`SELECTION_METHOD`. Callers must explicitly supply the subset size K and the
candidate-score budget before inspecting comparison outcomes. The rule is:

1. Estimate Pearson correlation over the latest 252 consecutive XNYS returns
   through the decision close for all eligible candidates.
2. Seed with the candidate having the lowest mean absolute correlation to all
   other eligible candidates.
3. At each subsequent step, choose the remaining candidate having the lowest
   mean absolute correlation to the assets already selected.
4. Break exact equal scores by lexicographic stable ID. No approximate tie band
   is applied. Comparison lists are sorted by stable ID before averaging.
5. Re-estimate covariance on the selected assets and optimize their Ledoit–Wolf
   covariance with the existing long-only minimum-variance optimizer.

For a pool of N candidates, K steps evaluate
`N + (N - 1) + ... + (N - K + 1)` candidate scores. One evaluation is a candidate's
mean score; the budget does not count individual pairwise correlations or bound
matrix memory use. A singleton pool has a seed score of zero because there are
no peers. The budget must cover the whole declared procedure; insufficient
budget fails before search, without returning a truncated selection. Surplus
budget does not trigger additional searches.

Every candidate score at every step is retained, including rejected candidates,
comparison IDs and the winning flag. The algorithm does not search alternative
K values, configurations or realized returns. Absolute correlation penalizes
strong negative correlation as well as positive correlation; that is the
explicit mechanical objective, not a statement that negative correlation is
undesirable for portfolios. It does not guarantee a global optimum or prove a
smaller set is superior to the full universe.

## Timing, validation and output

The decision must be a Python `date` and an XNYS session. Labels must be unique,
chronological, timezone-free daily dates; assets must be unique nonempty strings.
The exact expected 252-session window is determined from the exchange calendar,
then matched against the panel. Missing dates cannot silently shift the window
backward. Missing, nonfinite, nonnumeric, constant or invalid simple returns
(`<= -1`) in an eligible asset fail explicitly. Ineligible assets need no valid
numeric observations for this decision. Numeric observations outside the window
are not inspected, so changing or inserting missing future values does not alter
an earlier choice, estimator or weights. Index structure remains validated for
the full input.

`eligible_assets` must be a nonempty tuple of unique known stable IDs. It is a
caller-supplied eligibility decision, not historical-membership evidence. K must
be an integer from one through the eligible pool size; booleans are rejected.
The weight cap applies to the selected K assets and must be feasible. Solver
failure and invalid estimator inputs propagate without fallback or repair.

`StockSelection` retains:

- Full canonical asset order, canonical eligible IDs and canonical selected IDs.
- Greedy selection order, method, K, cap, score budget and actual evaluations.
- Training start/end and decision close, plus every candidate evaluation.
- Selected-only correlations, covariance/shrinkage/conditioning diagnostics and
  complete optimizer diagnostics.
- Weights in the full input asset order, with explicit zero for every unselected
  or ineligible asset.

Selected-only diagnostics must not be presented as full-universe estimates in
the version-1 bundle estimator contract. Scheduling, a separate selection audit,
normal delayed execution and trade-cost reconciliation belong to the integration
layer. Changing a target set does not authorize dropping old holdings or
inventing missing realized returns. Replay on a historical ragged panel, symbol
changes, exits and delisting proceeds require the separate historical-data
contracts; this selector alone does not make those simulations supported.

Offline tests check hand-calculated correlation scores, exact ties, deterministic
replays, future isolation, zero expansion, selected covariance, calendar gaps,
invalid eligibility/budgets and infeasible optimizer caps. Final holdout data
remains outside this development work.
