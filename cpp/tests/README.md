# Native replay tests

`replay_tests.cpp` exercises the pure C++ numerical API with hand-calculated
entry delay, drift, changing holdings, fee accounting and invalid inputs.
Run through CTest after building the root CMake project.

`tests/integration/test_cpp_replay.py` additionally compiles/runs the engine,
compares complete ledgers with the independent Python reference, and tests
native parsing, output validation and process failures. It also accepts an
existing sanitizer binary via PORTFOLIO_SIM. See `docs/cpp-replay.md`.
