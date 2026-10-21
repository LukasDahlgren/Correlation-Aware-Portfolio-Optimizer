# Invented directory sources

These files contain synthetic companies and fields following the Nasdaq Trader
`nasdaqlisted.txt` / `otherlisted.txt` formats. They are not downloaded directory
data. The invented date, unknown exchange code, ETF, test issue and ordinary-share
name exercise discovery without asserting actual identity or eligibility.

Tests mutate copies for malformed rows, unknown evidence, legacy footer widths,
trailing spaces and snapshot integrity. Production parsing never downloads data
when these fixtures are used.
