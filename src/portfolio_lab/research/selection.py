"""Declared, bounded stock-set selection using only a decision's training window."""

from dataclasses import dataclass
from datetime import date, timedelta
from numbers import Real

import numpy as np
import pandas as pd

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.research.optimization import MinimumVarianceResult, minimum_variance
from portfolio_lab.research.statistics import (
    ReturnStatistics,
    _real_values,
    estimate_statistics,
)

SELECTION_METHOD = "greedy_mean_absolute_pearson_v1"
SUBSET_STRATEGY = "subset"
EQUAL_WEIGHT_STRATEGY = "equal_weight"
FULL_MIN_VARIANCE_STRATEGY = "full_min_variance"
EQUAL_WEIGHT_METHOD = "equal_weight_eligible_v1"
FULL_MIN_VARIANCE_METHOD = "full_eligible_ledoit_wolf_min_variance_v1"
TRAINING_OBSERVATIONS = 252


@dataclass(frozen=True)
class CandidateScore:
    """One candidate evaluation; step zero seeds against every other candidate."""

    step: int
    asset: str
    compared_assets: tuple[str, ...]
    mean_absolute_correlation: float
    selected: bool


@dataclass(frozen=True)
class StockSelection:
    """A single decision, its complete greedy search and selected-only estimator.

    Asset tuples and full weights follow the input panel's canonical column order.
    Selection order records the greedy chronology separately. Statistics and
    optimizer diagnostics describe only selected assets, not the full panel.
    Full-eligible baselines use subset_size=None, no candidate scores and canonical
    selection_order. Equal weighting has no estimator or optimizer diagnostics.
    """

    method: str
    decision_session: pd.Timestamp
    training_start_session: pd.Timestamp
    training_end_session: pd.Timestamp
    assets: tuple[str, ...]
    eligible_assets: tuple[str, ...]
    selected_assets: tuple[str, ...]
    selection_order: tuple[str, ...]
    subset_size: int | None
    max_weight: float
    candidate_score_budget: int
    score_evaluations: int
    audit: tuple[CandidateScore, ...]
    statistics: ReturnStatistics | None
    optimization: MinimumVarianceResult | None
    weights: pd.Series


def _training_window(returns: pd.DataFrame, decision_session: date) -> pd.DataFrame:
    """Validate labels before selecting exactly 252 consecutive XNYS sessions.

    Numeric values outside this window are deliberately not inspected. A future
    missing value or changed return cannot change an earlier fitted decision.
    """
    if type(decision_session) is not date:
        raise ValueError("decision_session must be a Python date")
    if not isinstance(returns, pd.DataFrame) or returns.empty:
        raise ValueError("Returns must be a nonempty labelled DataFrame")
    if returns.columns.empty or returns.columns.has_duplicates:
        raise ValueError("Return asset labels must be nonempty and unique")
    for asset in returns.columns:
        if not isinstance(asset, str) or not asset.strip():
            raise ValueError("Return asset labels must be nonempty strings")
    sessions = returns.index
    if not isinstance(sessions, pd.DatetimeIndex) or sessions.tz is not None:
        raise ValueError("Return sessions must be timezone-free DatetimeIndex labels")
    if sessions.hasnans or not sessions.equals(sessions.normalize()):
        raise ValueError("Return sessions must be valid daily date labels")
    if sessions.has_duplicates or not sessions.is_monotonic_increasing:
        raise ValueError("Return sessions must be unique and chronological")
    calendar_sessions = trading_sessions(
        decision_session - timedelta(days=550),
        decision_session + timedelta(days=1),
        "XNYS",
    )
    decision = pd.Timestamp(decision_session)
    if decision not in calendar_sessions:
        raise ValueError("decision_session must be an XNYS session")
    expected = calendar_sessions[-TRAINING_OBSERVATIONS:]
    missing = expected.difference(sessions)
    within_window = sessions[(sessions >= expected[0]) & (sessions <= decision)]
    unexpected = within_window.difference(expected)
    if not missing.empty or not unexpected.empty:
        raise ValueError(
            "Require 252 consecutive XNYS training returns; "
            f"missing {missing.strftime('%Y-%m-%d').tolist()[:5]}, "
            f"unexpected {unexpected.strftime('%Y-%m-%d').tolist()[:5]}"
        )
    return returns.loc[expected]


def select_stock_set(
    returns: pd.DataFrame,
    *,
    decision_session: date,
    eligible_assets: tuple[str, ...],
    subset_size: int,
    candidate_score_budget: int,
    max_weight: float = 1.0,
) -> StockSelection:
    """Select K candidates, fit selected covariance and expand weights with zeros.

    Declare K and a fixed candidate-score budget before comparing outcomes. Seed
    with lowest mean absolute Pearson correlation to all other eligible assets;
    then greedily minimize mean absolute correlation to already selected assets.
    Exact equal scores use lexicographic stable-ID order, never panel ordering.
    The sole candidate in a singleton pool has seed score zero by convention.

    Budget counts one candidate evaluation, not pairwise correlations, and must
    cover sum(N - step for step in range(K)). Fail before searching if too small;
    there is no partial solution or fallback. Every evaluated score is retained.
    Only eligible assets need valid values in the 252-session window. Eligibility
    evidence, subsequent executions, holdings continuity and comparison outcomes
    belong to the caller. This engineering method has no performance validation.
    """
    training = _training_window(returns, decision_session)
    if not isinstance(eligible_assets, tuple) or not eligible_assets:
        raise ValueError("eligible_assets must be a nonempty tuple of stable IDs")
    seen = set()
    for asset in eligible_assets:
        if not isinstance(asset, str) or not asset.strip():
            raise ValueError("Eligible assets must be nonempty stable-ID strings")
        if asset in seen:
            raise ValueError(f"Duplicate eligible asset: {asset}")
        if asset not in returns.columns:
            raise ValueError(f"Eligible asset missing from panel: {asset}")
        seen.add(asset)
    if type(subset_size) is not int or not 1 <= subset_size <= len(eligible_assets):
        raise ValueError("subset_size must be an integer in [1, eligible asset count]")
    if type(candidate_score_budget) is not int or candidate_score_budget < 1:
        raise ValueError("candidate_score_budget must be a positive integer")
    required_scores = 0
    for step in range(subset_size):
        required_scores += len(eligible_assets) - step
    if candidate_score_budget < required_scores:
        raise ValueError(
            f"Candidate-score budget {candidate_score_budget} cannot cover "
            f"{required_scores} required evaluations"
        )

    canonical_eligible = []
    for asset in returns.columns:
        if asset in seen:
            canonical_eligible.append(asset)
    candidate_statistics = estimate_statistics(training.loc[:, canonical_eligible])
    correlation = candidate_statistics.correlation
    selection_order = []
    audit = []
    for step in range(subset_size):
        step_scores = []
        for asset in sorted(canonical_eligible):
            if asset in selection_order:
                continue
            if step == 0:
                compared = []
                for other in sorted(canonical_eligible):
                    if other != asset:
                        compared.append(other)
            else:
                compared = sorted(selection_order)
            score = 0.0
            if compared:
                absolute_correlations = np.abs(correlation.loc[asset, compared])
                score = float(absolute_correlations.mean())
            step_scores.append((asset, tuple(compared), score))
        chosen = min(step_scores, key=lambda item: (item[2], item[0]))[0]
        for asset, compared_assets, score in step_scores:
            audit.append(
                CandidateScore(
                    step=step,
                    asset=asset,
                    compared_assets=compared_assets,
                    mean_absolute_correlation=score,
                    selected=asset == chosen,
                )
            )
        selection_order.append(chosen)

    selected_assets = []
    for asset in canonical_eligible:
        if asset in selection_order:
            selected_assets.append(asset)
    statistics = estimate_statistics(training.loc[:, selected_assets])
    optimization = minimum_variance(
        statistics.ledoit_wolf_covariance, max_weight=max_weight
    )
    weights = pd.Series(0.0, index=returns.columns.copy(), name="weight")
    weights.loc[selected_assets] = optimization.weights
    return StockSelection(
        method=SELECTION_METHOD,
        decision_session=pd.Timestamp(decision_session),
        training_start_session=training.index[0],
        training_end_session=training.index[-1],
        assets=tuple(returns.columns),
        eligible_assets=tuple(canonical_eligible),
        selected_assets=tuple(selected_assets),
        selection_order=tuple(selection_order),
        subset_size=subset_size,
        max_weight=float(max_weight),
        candidate_score_budget=candidate_score_budget,
        score_evaluations=len(audit),
        audit=tuple(audit),
        statistics=statistics,
        optimization=optimization,
        weights=weights,
    )


def select_eligible_baseline(
    returns: pd.DataFrame,
    *,
    decision_session: date,
    eligible_assets: tuple[str, ...],
    strategy: str,
    max_weight: float = 1.0,
) -> StockSelection:
    """Fit a declared baseline to every decision-known eligible asset.

    Both methods require the same 252-session training history as the subset
    method. Equal weighting validates observations but computes no covariance or
    optimizer. Full minimum variance fits Ledoit-Wolf on all eligible columns.
    Neither searches candidates, uses K, nor silently changes an infeasible cap.
    """
    if strategy not in (EQUAL_WEIGHT_STRATEGY, FULL_MIN_VARIANCE_STRATEGY):
        raise ValueError(f"Unknown full-eligible baseline strategy: {strategy}")
    training = _training_window(returns, decision_session)
    if not isinstance(eligible_assets, tuple) or not eligible_assets:
        raise ValueError("eligible_assets must be a nonempty tuple of stable IDs")
    seen = set()
    for asset in eligible_assets:
        if not isinstance(asset, str) or not asset.strip():
            raise ValueError("Eligible assets must be nonempty stable-ID strings")
        if asset in seen:
            raise ValueError(f"Duplicate eligible asset: {asset}")
        if asset not in returns.columns:
            raise ValueError(f"Eligible asset missing from panel: {asset}")
        seen.add(asset)
    canonical_eligible = []
    for asset in returns.columns:
        if asset in seen:
            canonical_eligible.append(asset)
    eligible_training = training.loc[:, canonical_eligible]
    values = _real_values(eligible_training, name="Training returns")
    if (values <= -1).any():
        raise ValueError("Training simple returns must be greater than -1")
    if (
        isinstance(max_weight, bool)
        or not isinstance(max_weight, Real)
        or not 0 < max_weight <= 1
        or not np.isfinite(max_weight)
    ):
        raise ValueError("max_weight must be finite and in (0, 1]")
    asset_count = len(canonical_eligible)
    if asset_count * max_weight < 1:
        raise ValueError(
            f"Infeasible cap: {asset_count} assets * max_weight {max_weight} < 1"
        )
    statistics = None
    optimization = None
    weights = pd.Series(0.0, index=returns.columns.copy(), name="weight")
    if strategy == EQUAL_WEIGHT_STRATEGY:
        method = EQUAL_WEIGHT_METHOD
        weights.loc[canonical_eligible] = 1.0 / asset_count
    else:
        method = FULL_MIN_VARIANCE_METHOD
        statistics = estimate_statistics(eligible_training)
        optimization = minimum_variance(
            statistics.ledoit_wolf_covariance, max_weight=max_weight
        )
        weights.loc[canonical_eligible] = optimization.weights
    return StockSelection(
        method=method,
        decision_session=pd.Timestamp(decision_session),
        training_start_session=training.index[0],
        training_end_session=training.index[-1],
        assets=tuple(returns.columns),
        eligible_assets=tuple(canonical_eligible),
        selected_assets=tuple(canonical_eligible),
        selection_order=tuple(canonical_eligible),
        subset_size=None,
        max_weight=float(max_weight),
        candidate_score_budget=0,
        score_evaluations=0,
        audit=(),
        statistics=statistics,
        optimization=optimization,
        weights=weights,
    )
