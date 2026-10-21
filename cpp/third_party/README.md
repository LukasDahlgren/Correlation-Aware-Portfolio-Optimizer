# Vendored parser and checksum dependencies

These headers are used only by the native file adapter, keeping the numerical
replay library dependent only on the C++17 standard library. Builds are offline.

- JSON for Modern C++ 3.12.0, MIT: `json.hpp`, `json.LICENSE.MIT`.
  The header matches the upstream release's published SHA-256:
  https://github.com/nlohmann/json/releases/tag/v3.12.0
- PicoSHA2 v1.0.1, MIT, commit
  `161cb3fc4170fa7a3eca9e582cebd27cc4d1fe29`: `picosha2.h`,
  `picosha2.LICENSE`. Upstream: https://github.com/okdshin/PicoSHA2

`sources.json` records exact acquisition URLs and SHA-256 digests. Both upstream
licenses are retained. No code modifications have been made to these headers.
SHA-256 identifies bytes; it is not source authentication or a security boundary.
