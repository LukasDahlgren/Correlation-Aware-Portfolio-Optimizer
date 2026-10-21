# Offline fixtures

Store deterministic synthetic or redistributable test inputs here.
`tiny_accounting/` contains a validated version-1 two-asset input bundle and
hand-calculated expected ledgers for initial cash, delayed execution, drift and
self-financing fees. See its README for the equations. Replay is not implemented
yet; the golden files are independent expectations for the next task.

Keep downloaded market data in the ignored `data/` directory and generated run
bundles in `runs/`.
