# Historical source feasibility

Documentation review: 2026-10-22. No market observations were downloaded, no
subscription/access was assumed, and the actual reserved 2025 data remains unused.
This is a source assessment, not evidence that historical integration is complete.

## Requirements and current evidence

| Requirement | Implemented evidence | Remaining real-data gate |
| --- | --- | --- |
| Historical identity and eligibility | Stable IDs and effective/known-at events in `research/eligibility.py`; offline eligibility tests | Source-supported classification, membership, listing and announcement evidence |
| Training-window stock selection | `research/lifecycle_schedule.py`; lifecycle schedule integration tests | A supported historical ordinary-return panel with availability evidence |
| Matched strategy comparison | Three methods, shared dates/pools and declared costs in `lifecycle_experiment.py`; complete-matrix integration tests | Declared real universe, period and source adapter |
| Terminal outcomes and unavailable trading | Native lifecycle replay v2, independent Python oracle and ledger reconciliation | Evidence for actual valuation, outcome amount and cash availability timing |
| Frozen final evaluation | Schema-3 policy/source binding, one whole-matrix claim and saved-result regeneration tests | Freeze the completed real procedure after development, then evaluate reserved data once |

The full offline suite passes 917 tests. Synthetic tests establish mechanics;
they do not establish vendor coverage or investment performance. See
[lifecycle research](../contracts/lifecycle-research-v1.md) and
[experiment usage](lifecycle-experiments.md).

## Candidate source constraints

**CRSP needs a format-specific adapter.** WRDS documents historical identifiers,
returns, distribution and delisting fields. Its public monthly interface is useful
field documentation, not the daily dataset required by this project. It also lists
missing-return codes, including cases where no post-delisting value is available.
These must remain unavailable, rather than becoming zero returns or invented
recoveries. [WRDS CRSP documentation](https://wrds-www.wharton.upenn.edu/demo/crsp/form/)

The official SIZ-to-CIZ mapping says some delisting fields occur in the daily file
on the trading day after delisting, which may differ from `DLPDT`; WRDS identifies
`DLPDT` as the payment date. Therefore a daily row date alone cannot justify our
immediately spendable net-cash settlement. This is an accounting inference from
the documented fields. Ordinary returns and terminal outcomes also need an
explicit format-specific rule to avoid double counting.
[CRSP mapping](https://www.crsp.org/wp-content/uploads/appendix/FlagType_MU.html),
[WRDS field definitions](https://wrds-www.wharton.upenn.edu/demo/crsp/form/)

**Norgate alone does not meet the terminal-outcome contract.** Its FAQ describes
delisted coverage and historical constituents, but explicitly excludes delisting
returns/recovery values and provides only the latest historical security name
and symbol. Its suggested final-bar exit approximation cannot establish an
available trade or actual net payout under our contract.
[Norgate FAQ](https://norgatedata.com/data-package-faq.php)

**SEC EDGAR can supplement disclosure evidence.** Its documented APIs provide
filing histories and XBRL data, updated as submissions are disseminated. Their
documented scope does not supply the complete daily return and terminal-outcome
panel required here; that coverage conclusion is an inference, not an SEC claim
about all possible data products.
[SEC API documentation](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)

## Next decision and adapter acceptance

Confirm available licensed sources and their export format before implementing
a vendor adapter. Do not assume institutional access. Choose the historical
universe and development bounds without opening reserved observations.

For the selected source, document field mappings, units, missing codes, revision
policy, source hashes and known-at evidence. Verify development-only examples
covering an IPO, symbol change, suspension and terminal event. Delayed payments
or noncash consideration require an explicit accounting extension or a separately
declared research convention; silently treating them as immediate cash is invalid.
Unsupported held positions must continue to fail rather than disappear.

Only after those checks and development decisions should the real procedure be
frozen for its single reserved evaluation. No real final claim has been consumed.
