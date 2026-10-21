# Two-asset accounting oracle

All inputs are invented, redistributable numbers. No provider data is included.
`input/` is a complete version-1 bundle with explicit fixed signals, not an
optimizer output. `expected/` contains hand-calculated replay ledgers; the Python
reference now matches every field in these files. The C++ engine is not yet
implemented. The fixture bypasses 252-row estimation because it tests accounting,
not statistical fitting. See [the reference API](../../../docs/reference-replay.md).

Currency is USD, starting cash 1,000, costs 100 basis points (c = 0.01) per
purchase/sale, zero cash return, 100% target cap. The exaggerated cost makes
mistakes visible. XNYS sessions:

| Signal close | Execute close | Target A / B |
|---|---|---|
| 2024-01-30 | 2024-01-31 | 60% / 40% |
| 2024-01-31 | 2024-02-01 | 50% / 50% |

Returns ending Jan 31 are +50% / -50%. All capital is still cash during this
interval, so these returns do not change the initial equity. Deployment is at
that close. Solve `E = 1000 - 0.01 E`: E = 100000/101, fee = 1000/101,
A = 60000/101, B = 40000/101. Cash is zero after fees; pre-fee equity must not be
allocated and then charged again.

Returns ending Feb 1 are +10% / 0%. Old holdings first grow to A = 66000/101,
B = 40000/101. Pre-trade equity is 106000/101. The old A weight is 33/53, showing
drift from 60%. The Jan 31 signal now rebalances to 50% / 50%. At the solution,
A is sold and B bought. Gross notional is
`(66000/101 - E/2) + (E/2 - 40000/101) = 26000/101`.
Fee = 260/101; E = 105740/101; each post-trade exposure = 52870/101.
Signed trades: A = -13130/101, B = +12870/101. Their allocated costs are
1313/1010 and 1287/1010; purchases plus sales are counted without halving.

Returns ending Feb 2 are -10% / +20%. There is no trade. End exposures are
A = 47583/101, B = 63444/101, equity = 111027/101, weights 3/7 and 4/7.
There is no terminal liquidation or terminal fee.

| Session | Pre-trade equity | Cost | Post-trade equity | Net daily return |
|---|---|---|---|---|
| Jan 31 | 1000 | 1000/101 | 100000/101 | -1/101 |
| Feb 1 | 106000/101 | 260/101 | 105740/101 | 287/5000 |
| Feb 2 | 111027/101 | 0 | 111027/101 | 1/20 |

CSV expectations use 17 significant digits. Compare numeric ledgers with
`abs(a-b) <= 1e-8 + 1e-10 * max(abs(a), abs(b))` as in the plan. The first daily
return includes entry costs relative to starting capital. Golden files are not
part of input checksums and cannot be substituted for engine output.

Fixture provenance names its source CSVs; software hashes identify the Python
bundle reader and dependency lock at fixture creation, not a simulation engine.
The source hash recipe here is SHA-256 of `src/portfolio_lab/run_bundle.py` bytes.
