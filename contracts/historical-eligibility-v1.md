# Historical eligibility evidence, version 1

This is a Python in-memory evidence contract, implemented by
`portfolio_lab.research.eligibility`. It is not a new C++ file interface, an exit
accounting implementation, or proof of historical source completeness.

## Identity and event records

An immutable `EligibilityLedger` contains a tuple of `EligibilityEvent` records
and an explicit exchange calendar (default `XNYS`). Session labels are Python
`date` values that must be sessions of that calendar. Multiple exchange calendars
in a single ledger are unsupported.

Each record has:

| Field | Meaning |
| --- | --- |
| `asset_id` | Stable security identity; never inferred from a mutable ticker |
| `kind` | `listed`, `member`, `symbol`, `tradable` or `exit` |
| `effective_session` | Session close at which the assertion starts applying |
| `known_at_session` | First close at which the retained evidence was available |
| `value` | Nonempty symbol string for `symbol`; explicit boolean otherwise |
| `source_ref` | Nonempty reference identifying inspectable retained evidence |

Identifiers and references must be trimmed, nonempty strings. Listing is distinct
from membership in the declared candidate universe. Neither asserts ordinary-share
classification, liquidity, complete training data or provider identity. Those
remain separate screening contracts.

A symbol change preserves the security ID. A successor security needs a new ID;
a corporate action cannot be represented by replacing the ticker on an unrelated
security. Evidence must establish the stable identity externally. The ledger does
not verify source authenticity, completeness, licensing or ticker uniqueness.

Duplicate assertions for the same asset, kind and effective session are rejected,
even if their values agree or their known-at sessions differ. There is no implicit
revision priority. Corrected historical evidence requires an explicitly revised
source snapshot and a future versioned correction policy. Exit must be true and
unique; no listed/member/tradable true event may be effective at or after exit.
Exit cannot be reversed for the same security ID.

## As-of query

`ledger.query(decision_session, execution_session=None)` returns an immutable
`EligibilitySnapshot`. Only records with `known_at_session <= decision_session`
are visible. Effective events are applied chronologically, with deterministic
kind ordering. Assets with no evidence known by the decision do not appear even
in the audit. Known announcements without effective state may appear as unknown.
This prevents later candidate identities leaking through earlier audit contents.

Selection requires explicit listed/member/tradable true state and a symbol at
the decision close, with no effective exit. Missing state excludes with an
`*_unknown` reason; false state excludes with `*_false`; exit adds
`unsupported_exit`. Results and `eligible_asset_ids` are ordered by stable ID.
Audit records retain the applied evidence rather than only a final boolean.

An optional execution session must be on/after the decision. It additionally
requires eligible state through that close, using only evidence already known
at the decision. It cannot qualify an IPO before its effective listing. Audit
state fields and symbol describe the decision close; reasons include decision
and execution blockers, and evidence includes applicable known announcements.
Unexpected later events are unavailable to this query and require realized
execution-time checks. No query may use a later-known event to rewrite an earlier
decision.

## Held positions and version-1 replay safety

`validate_held_assets(ledger, holdings, returns, session=...,
trading_asset_ids=...)` is a safety guard and performs no accounting or mutations.
Holdings are nonnegative finite currency exposures entering the session. Its
return mapping contains decimal total returns for the interval ending at that
session. Every positive position requires known listing/identity evidence and
an explicit finite return strictly greater than -1. Missing/invalid returns fail
with `HeldAssetSafetyError`; zero exposure does not require a return. There is no
zero fill, dropped position, substituted survivor or free liquidation.

Membership removal does not erase holdings. A suspended security can be valued
only with an explicit supported return and cannot be traded. Every requested
trade requires currently listed, tradable, non-exited state using evidence known
by that realized close. An asset outside the candidate universe can still be
sold normally. The guard does not generate targets or execute these sales.

Held exit or delisting always blocks: even a plausible vendor return is
insufficient to establish terminal accounting. The existing C++ version-1 bundle
requires complete panels and total returns strictly greater than -1. It cannot
represent a -100% terminal return, terminal cash payout, merger conversion or a
ragged panel containing prelisting gaps. These outcomes need an explicit new
accounting/data contract; this module does not relax the existing one.

## Evidence gate

Synthetic tests cover the mechanics only. Credible retrospective eligibility
requires a source supporting full candidate coverage, identities, dated
membership/listing/tradability changes, original availability timestamps and
terminal outcomes. A current directory, successful-download list, modern ticker
history or saved snapshot alone does not supply that evidence. Until adequate
sources and terminal accounting are implemented, end-to-end historical
eligibility claims remain blocked. No reserved evaluation data is needed to test
these rules.
