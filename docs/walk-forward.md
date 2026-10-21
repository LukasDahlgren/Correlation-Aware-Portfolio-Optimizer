# Rolling target schedules

`portfolio_lab.research.walk_forward.generate_target_schedule` composes the
statistics and optimization APIs into an initial and monthly target schedule.
It is a pure Python API with no file I/O, CLI command or portfolio replay.

## Offline example

This deterministic example needs no downloads or credentials. In real research,
pass the decimal return panel from `data.preparation.calculate_returns` instead.

```python
from datetime import date

import numpy as np
import pandas as pd

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.research.walk_forward import generate_target_schedule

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
for signal in schedule.signals:
    print(signal.signal_session.date(), "->", signal.execution_session.date())
    print(signal.ledoit_wolf.weights)
    print(signal.sample.weights)
    print(signal.equal_weight)
```

Signal/execution pairs are January 25/26, January 31/February 1, February 29/March
1, and March 28/April 1, 2024. March 29 is an exchange holiday. The final partial
April does not create another signal.

## Timing and inputs

- Boundaries must be Python `datetime.date` values naming actual exchange
  sessions, with `valuation_start < first_evaluation <= last_evaluation`.
  Evaluation endpoints are inclusive, and the first evaluation session must
  immediately follow the valuation start on the declared exchange calendar.
- Supply a nonempty table with unique nonempty string asset labels and unique,
  chronological, timezone-free daily session labels. Values must be real finite
  decimal simple returns greater than −1. The whole supplied panel is validated,
  including rows after the evaluation end, if present.
- Include at least 252 observed returns through the valuation-start close and
  every exchange session through the evaluation end. All supplied dates must
  match the declared calendar; missing sessions, missing asset values and extra
  non-session rows fail explicitly. No rows are filled, sorted or dropped.
- A signal is generated at the valuation start even if it is not month end.
  Subsequent signals use the last actual exchange session of each month. An
  initial month-end signal is emitted only once. Calendar lookup includes the
  entire final month so a truncated input panel cannot invent a month end.
- Each training window contains exactly the latest 252 return rows, ending at
  the signal close. Earlier rows and future rows are excluded from estimation.
  The training length is fixed for this strategy, not a tuning argument.
- Each signal executes at the next exchange-session close. Signals that cannot
  execute by the evaluation end are omitted, including a month end on the final
  evaluation session. Execution on the final session is permitted.
- The same finite cap in `(0, 1]` applies to all three strategies, with
  `asset_count * max_weight >= 1`. Equal weights therefore satisfy the cap too.
  Optimizer output tolerances remain those documented in
  [optimization.md](optimization.md).

All capital starts as cash at the valuation close. The first evaluation interval
therefore holds cash; deployment occurs at its closing valuation. Targets first
earn asset returns over the interval after their execution close. This applies
equally to the equal-weight baseline. The scheduler records dates only; a future
replay engine must apply returns, holdings drift and self-financing costs without
resetting capital between signals. A one-session evaluation can contain initial
deployment but no interval of asset exposure afterward.

## Outputs and errors

The `TargetSchedule` contains the calendar, ordered asset tuple, evaluation and
valuation boundaries, cap and a chronological tuple of `SignalTargets` objects.
Each signal provides:

| Field | Meaning |
|---|---|
| `signal_session`, `execution_session` | Decision close and next-session execution close shared by all three strategies |
| `training_start_session` | First of the 252 training return dates; the signal date is the last |
| `statistics` | Correlation, both daily covariance estimates, shrinkage coefficient and condition numbers |
| `ledoit_wolf`, `sample` | `MinimumVarianceResult` objects with labelled weights, daily variance, solver diagnostics and constraint residuals |
| `equal_weight` | Labelled Series named `weight`, containing `1 / asset_count` for each asset |

The universe and its supplied order are preserved throughout. Input tables are
left unchanged. Containers are frozen dataclasses, but their pandas members are
mutable; treat returned matrices and weight Series as results rather than editing
them in place.

Invalid panels, dates, caps, insufficient history or estimation failures raise
`ValueError`. Solver failures retain `OptimizationError`. Failures during a signal
calculation include its date; the call returns no partial schedule or fallback
allocation. An exactly constant asset in any training window is rejected by the
statistics API. Singular valid covariance matrices retain the optimizer's
documented numerical limitations.

## Verification and limits

Offline synthetic tests check 252-row windows against independently calculated
sample covariance, matched strategy universes and dates, initial/month-end
overlap, holiday execution, truncated months, run-end limits, calendar gaps,
insufficient history and contextual failures. Mutating every future return after
a chosen signal leaves estimates and weights on or before that signal unchanged.

This establishes target generation and timing, not realized accounting or
investment performance. [Run bundles](run-bundles.md) can now save the selected
strategy's targets and diagnostics. Continuous replay, reporting and final
holdout evaluation remain planned. Callers must still freeze their universe,
parameters and holdout boundaries before evaluation.
