# License and Provenance

All code, prose, tests and fixtures in this package are original work
written for this task. The road graph, chargers and manifests are
synthetic and generated deterministically from seed 416902 by
`environment/app/seed_roadgraph.py`. The package contains no real map
tiles, no production data, no personal data and no credentials. The
only password-shaped string is the throwaway local compose database
password, which protects nothing outside a disposable local container.

## Grant

The package is released under the MIT License in `LICENSE`. That grant
explicitly covers use for AI model training, AI model evaluation,
benchmarking, and modification or adaptation of the task, code, tests
and fixtures, with attribution preserved through the license notice.

## Dependency SPDX inventory

Direct pinned dependencies for container runs are listed in
`requirements.txt`. The offline verifier uses only the Python 3.12
standard library, so local test runs need none of these installed.

| Package | Version | SPDX license | Role |
| --- | --- | --- | --- |
| fastapi | 0.115.6 | MIT | HTTP adapter |
| uvicorn | 0.32.1 | BSD-3-Clause | ASGI server |
| pydantic | 2.10.3 | MIT | Request modelling |
| pg8000 | 1.31.2 | BSD-3-Clause | Postgres driver |
| pyyaml | 6.0.2 | MIT | Task metadata parsing |
| pytest | 8.3.4 | MIT | Optional test runner |
| ruff | 0.8.4 | MIT | Linting |
| python | 3.12-slim | PSF-2.0 | Runtime image |
| postgres | 16-alpine | PostgreSQL | Database image |

Notable transitive dependencies stay permissive as well: starlette
(BSD-3-Clause), click (BSD-3-Clause), h11 (MIT), annotated-types (MIT),
pydantic-core (MIT), typing-extensions (PSF-2.0), scramp (BSD-3-Clause)
and asn1crypto (MIT). No copyleft dependency is used anywhere in the
package; `audit/spdx_inventory.json` records the machine-readable
inventory and `audit/compliance_scan.txt` records the scan result.
