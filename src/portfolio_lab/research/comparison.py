"""Descriptive baseline metrics from complete accounting ledgers.

Returns are decimal daily net returns. Turnover is gross purchases plus sales,
including entry, divided by each day's pre-trade equity (never halved).
"""

import math

import numpy as np
import pandas as pd


def baseline_metrics(
    equity: pd.DataFrame,
    holdings: pd.DataFrame,
    *,
    initial_capital: float,
    issuer_groups: dict[str, str],
    bankruptcy_policy: str | None = None,
) -> dict[str, float]:
    """Include initial capital in drawdown; annualize using 252 sessions.

    HHI sums squared security weights, including cash as a separate exposure.
    Issuer concentration groups explicitly supplied share classes, without
    changing the security-level targets. All inputs must already be replayed.

    The opt-in absorbing_zero_cancel_targets policy includes bankruptcy in
    growth, drawdown and full-session volatility. Concentration uses funded
    end-of-day sessions only; zero equity cannot represent diversification.
    The default keeps the version-1 positive-equity contract unchanged.
    """
    if bankruptcy_policy not in (None, "absorbing_zero_cancel_targets"):
        raise ValueError("Unsupported metrics bankruptcy policy")
    lifecycle = bankruptcy_policy is not None
    if not math.isfinite(initial_capital) or initial_capital <= 0:
        raise ValueError("Initial capital must be finite and positive")
    if len(equity) < 2 or equity["session"].duplicated().any():
        raise ValueError("Metrics require at least two distinct chronological sessions")
    if not equity["session"].is_monotonic_increasing:
        raise ValueError("Equity sessions must be chronological")
    columns = [
        "equity_before_trades",
        "equity_after_trades",
        "net_daily_return",
        "costs",
        "gross_traded_notional",
        "cash",
    ]
    if not np.isfinite(equity[columns].to_numpy(dtype=float)).all():
        raise ValueError("Equity ledger must be finite")
    after = equity["equity_after_trades"].to_numpy(dtype=float)
    before = equity["equity_before_trades"].to_numpy(dtype=float)
    if lifecycle:
        if (after < 0).any() or (before < 0).any():
            raise ValueError("Lifecycle equity must be nonnegative")
        bankrupt = after == 0
        if not np.array_equal(before == 0, bankrupt):
            raise ValueError("Zero pre-trade equity requires zero post-trade equity")
        if not (after > 0).any():
            raise ValueError("Concentration requires at least one funded session")
        zero_seen = False
        for value in after:
            if value == 0:
                zero_seen = True
            elif zero_seen:
                raise ValueError("Bankruptcy must be absorbing; no future capital")
        for column in ("costs", "gross_traded_notional"):
            amounts = equity[column].to_numpy(dtype=float)
            if (amounts < 0).any():
                raise ValueError(
                    "Lifecycle fees and traded notional must be nonnegative"
                )
            if (amounts[bankrupt] != 0).any():
                raise ValueError(
                    "Bankrupt fees and traded notional must be exactly zero"
                )
        if (equity["cash"].to_numpy(dtype=float)[bankrupt] != 0).any():
            raise ValueError("Bankrupt cash must be exactly zero")
    elif (after <= 0).any() or (before <= 0).any():
        raise ValueError("Equity must remain positive")
    previous = np.concatenate(([initial_capital], after[:-1]))
    if lifecycle:
        daily = np.zeros(len(after), dtype=float)
        funded_previous = previous > 0
        np.divide(after, previous, out=daily, where=funded_previous)
        daily[funded_previous] -= 1
        reported = equity["net_daily_return"].to_numpy(dtype=float)
        if not np.array_equal(reported[bankrupt], daily[bankrupt]):
            raise ValueError(
                "Bankrupt daily return must be exactly -1 on loss then zero"
            )
    else:
        daily = after / previous - 1.0
    if not np.allclose(daily, equity["net_daily_return"], atol=1e-12, rtol=1e-10):
        raise ValueError("Daily returns do not reconcile with equity")
    if holdings.duplicated(["session", "asset_id"]).any():
        raise ValueError("Duplicate holdings rows")
    weights = holdings.pivot(index="session", columns="asset_id", values="weight")
    if not weights.index.equals(pd.DatetimeIndex(equity["session"])):
        raise ValueError("Holdings must cover the equity sessions")
    if set(weights.columns) != set(issuer_groups):
        raise ValueError("Issuer groups must cover every security exactly")
    if not np.isfinite(weights.to_numpy(dtype=float)).all():
        raise ValueError("Holdings weights must be complete and finite")
    if lifecycle:
        if "exposure" not in holdings:
            raise ValueError("Lifecycle metrics require holdings exposures")
        exposures = holdings.pivot(
            index="session", columns="asset_id", values="exposure"
        )
        if not np.isfinite(exposures.to_numpy(dtype=float)).all():
            raise ValueError("Lifecycle holdings exposures must be complete and finite")
        if (weights.to_numpy(dtype=float)[bankrupt] != 0).any() or (
            exposures.to_numpy(dtype=float)[bankrupt] != 0
        ).any():
            raise ValueError(
                "Bankrupt holdings exposures and weights must be exactly zero"
            )
        cash_weight = np.zeros(len(after), dtype=float)
        np.divide(
            equity["cash"].to_numpy(dtype=float),
            after,
            out=cash_weight,
            where=after > 0,
        )
        funded = after > 0
        weights = weights.loc[funded]
        cash_weight = cash_weight[funded]
    else:
        cash_weight = equity["cash"].to_numpy(dtype=float) / after
    if not np.allclose(weights.sum(axis=1) + cash_weight, 1.0, atol=1e-8, rtol=0):
        raise ValueError("Holdings and cash weights must sum to one")
    hhi = weights.pow(2).sum(axis=1).to_numpy() + cash_weight**2
    issuer_weights = pd.DataFrame(index=weights.index)
    for asset in weights.columns:
        issuer = issuer_groups[asset]
        if issuer not in issuer_weights:
            issuer_weights[issuer] = 0.0
        issuer_weights[issuer] += weights[asset]
    curve = np.concatenate(([initial_capital], after))
    drawdown = curve / np.maximum.accumulate(curve) - 1.0
    growth = after[-1] / initial_capital
    if lifecycle:
        turnover = np.zeros(len(before), dtype=float)
        np.divide(
            equity["gross_traded_notional"].to_numpy(dtype=float),
            before,
            out=turnover,
            where=before > 0,
        )
        gross_turnover = float(turnover.sum())
    else:
        gross_turnover = float((equity["gross_traded_notional"] / before).sum())
    return {
        "net_growth": float(growth - 1.0),
        "annualized_growth": float(growth ** (252.0 / len(daily)) - 1.0),
        "annualized_volatility": float(np.std(daily, ddof=1) * np.sqrt(252)),
        "max_drawdown": float(drawdown.min()),
        "fees": float(equity["costs"].sum()),
        "gross_turnover": gross_turnover,
        "max_realized_weight": float(weights.to_numpy().max()),
        "max_issuer_weight": float(issuer_weights.to_numpy().max()),
        "mean_hhi": float(hhi.mean()),
        "min_effective_assets": float((1.0 / hhi).min()),
    }
