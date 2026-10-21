# Historical eligibility groundwork

The Python API implements dated eligibility evidence and safety guards for held
positions. Offline invented event histories test listing, renaming, suspension,
membership changes and delisting. No historical market source has been acquired
or established as sufficient. This completes implementation groundwork, not the
full historical-source gate in expansion Phase 4.

Use stable IDs for individual securities. Keep tickers as dated attributes and
retain the evidence behind each assertion. For example, the following is entirely
synthetic:

```python
from datetime import date
from portfolio_lab.research.eligibility import (
    EligibilityEvent,
    EligibilityLedger,
    validate_held_assets,
)

listed = date(2024, 1, 2)
decision = date(2024, 1, 3)
execution = date(2024, 1, 4)
source = "synthetic:example-events-v1"
records = []
for kind, value in (
    ("listed", True),
    ("member", True),
    ("symbol", "OLD"),
    ("tradable", True),
):
    records.append(EligibilityEvent("security-1", kind, listed, listed, value, source))
records.append(
    EligibilityEvent("security-1", "symbol", execution, decision, "NEW", source)
)
ledger = EligibilityLedger(tuple(records), calendar="XNYS")

snapshot = ledger.query(decision, execution_session=execution)
assert snapshot.eligible_asset_ids == ("security-1",)
assert snapshot.audits[0].symbol == "OLD"  # Decision-close state.
assert ledger.query(execution).audits[0].symbol == "NEW"

validate_held_assets(
    ledger,
    holdings={"security-1": 100.0},
    returns={"security-1": 0.01},
    session=execution,
    trading_asset_ids=("security-1",),
)
```

`query` uses evidence known at the decision close, and returns stable-ID-ordered
eligibility audits with applied events and explicit exclusion reasons. Future
records learned later cannot change an earlier result. An optional execution
check applies only already-known announcements and requires eligibility at both
closes. It cannot predict an unexpected later suspension. Query again with the
realized session and validate proposed trades before execution.

The audit's state fields describe the decision; its reasons and evidence also
include execution blockers when requested. Unknown listing, membership,
tradability or symbol excludes selection. Duplicate effective assertions fail
instead of choosing an undocumented correction priority. Effective changes occur
at session close; other intraday conventions require a separate contract.

`validate_held_assets` is a guard, not an exit implementation. It requires actual
finite returns for every positive position. Membership removal permits a normal
sale; suspension prevents trading. Held delisting or exit blocks the replay
rather than silently removing the position. Existing version-1 C++ inputs still
require complete panels and returns greater than -1; terminal total losses,
payouts, conversions and ragged prelisting panels remain unsupported.

The selector can consume `snapshot.eligible_asset_ids` on a complete synthetic
panel. This does not automatically make a rolling schedule historically valid:
classification, liquidity, training availability, realized trading checks and
source coverage remain separate obligations. No existing scheduler, replay CLI
or market baseline is silently switched to changing historical universes.

See [the versioned evidence contract](../contracts/historical-eligibility-v1.md)
for exact event fields and failure rules. Real retrospective claims remain
blocked until a source supports the required coverage and availability evidence,
and terminal outcomes have an explicit accounting contract. Current-directory
survivorship bias is not removed by this module. No reserved 2025 observations
were used.

Verification:

```bash
UV_CACHE_DIR=/tmp/portfolio-lab-uv-cache uv run --offline pytest tests/unit/test_eligibility.py
```
