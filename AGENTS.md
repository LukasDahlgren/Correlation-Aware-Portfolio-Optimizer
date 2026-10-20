# Repository instructions

## Main priority: readable code

Write clean, straightforward code that is easy to follow and explain. Prefer a
longer, explicit implementation over a shorter, clever one. Line count is not a
quality goal.

- Prefer ordinary `for` loops and named intermediate variables when processing
  collections. The intended style is an explicit loop rather than a Java stream
  pipeline.
- In Python, prefer loops over chained `map`/`filter` calls, dense comprehensions,
  nested comprehensions, or lambdas that hide several steps. A simple
  comprehension is fine when it is immediately clear.
- In C++, prefer straightforward loops over elaborate algorithm chains, ranges
  pipelines, template tricks, or terse lambdas.
- Use descriptive names. Avoid unexplained abbreviations and single-letter names
  except for familiar local indices or mathematical notation whose meaning is
  documented nearby.
- Split calculations and conditions into clear steps. Avoid nested ternaries,
  side effects inside expressions, and compact one-liners that need unpacking.
- Keep functions focused, with explicit inputs, outputs, and state changes. Add
  abstractions when they clarify existing code; avoid speculative frameworks,
  unnecessary inheritance, and helpers that only add indirection.
- Use early returns when they simplify control flow. Handle errors explicitly
  with useful context; do not silently swallow failures.
- Explain intent, assumptions, units, and non-obvious formulas in comments or
  docstrings. Do not narrate obvious statements.
- Use NumPy, pandas, SciPy, and other established numerical routines when they
  express the mathematics clearly. Do not replace a clear matrix operation with
  manual loops just to follow the loop preference. Break complex numerical
  expressions into named steps and document array shapes where needed.
- Optimize only after correctness and readability are established. Measure a
  bottleneck before adding complexity for performance.

## Project context and boundaries

- Read `README.md`, the relevant sections of `PROJECT_PLAN.md`, and the relevant
  code before implementing a change. The project plan describes both the current
  scaffold and planned functionality; do not assume planned commands or modules
  already exist.
- Keep the "Current progress and next task" section of `PROJECT_PLAN.md` current
  as part of every task. Before finishing, update completed work, remaining work,
  blockers, verification results and the next concrete task when they change.
  Clearly distinguish implemented, verified functionality from planned work.
  Update `README.md` and relevant usage docs when available functionality changes,
  so another agent can continue from the repository without relying on chat history.
- Python 3.13 code lives in `src/portfolio_lab/`; Python tests live in `tests/`.
  Use type hints for new functions and follow the existing Ruff configuration.
- C++17 code currently starts in `cpp/src/main.cpp` and builds through the root
  `CMakeLists.txt`. Keep CLI and file parsing separate from simulation logic as
  the engine grows. Prefer standard containers and value semantics; avoid manual
  memory management unless there is a demonstrated need.
- Python owns data preparation, statistics, optimization, scheduling, and reports.
  C++ owns portfolio replay, holdings, rebalancing, and costs. Preserve the
  documented versioned file interface between them.
- Keep changes small and relevant. Preserve unrelated user work. Do not add
  dependencies or refactor broadly without a concrete reason.

## Research and accounting correctness

- Follow `PROJECT_PLAN.md`'s data, timing, accounting, and evaluation contracts. Make
  any necessary contract change explicit in documentation and tests.
- Use only information available at each decision date. Keep training windows
  chronological and the final holdout separate from tuning.
- Keep units explicit: decimal returns, portfolio weights, currency amounts, and
  basis-point costs are different quantities. Document numerical tolerances.
- Validate inputs and solver outputs. Reject invalid or missing data with useful
  diagnostics; do not silently fill gaps, repair weights, or substitute results.
- Preserve execution delay, holdings drift, and self-financing transaction costs.
  Avoid double-counting dividends already represented in adjusted returns.
- Use deterministic synthetic or redistributable fixtures for tests. Tests must
  run offline without credentials. Keep data snapshots in `data/` and generated
  runs in `runs/`; do not commit secrets, private data, or build artifacts.
- Support research and performance claims with reproducible evidence. Report
  limitations and unsuccessful outcomes plainly.

## Local workflow and verification

Use `uv` for Python dependencies and commands. Install the locked environment
with `uv sync --locked`; use `uv add` or `uv add --dev` for intentional dependency
changes and include the updated lockfile.

Run checks appropriate to the files changed:

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .

cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build
ctest --test-dir build --output-on-failure
```

- Add or update focused tests when behavior changes. Prefer clear setup, action,
  and assertions over clever test helpers. Test distinct failure reasons clearly.
- For numerical and accounting changes, use small hand-calculated examples and,
  when available, compare C++ results with the independent Python reference.
- For documentation-only edits, verify accuracy and inspect the diff; running
  application tests is unnecessary unless executable behavior also changes.
- Before finishing, report changed files, verification performed, and any
  unresolved issues. Keep the response short and practical.
