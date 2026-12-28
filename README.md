# B4 EV Fleet Routing Evolution

A Harbor-style ultra long horizon task in the map and travel domain.
The agent evolves an ICE parcel-routing engine across four coupled
modules: EV energy modelling with a 15.0 percent SoC floor,
range-constrained charger detours, atomic charger bay locking, and a
V2 dispatch surface that keeps V1 ICE manifests byte-identical.

Acceptance behaviour comes first in this package. The verifier proves,
offline and deterministically, that the unmodified baseline fails, the
reference patch passes, a distinct alternative implementation passes,
cheating variants are rejected, and at least 24 semantic mutants are
killed by the test suite.

## Layout

`task.yaml` and `instruction.md` define the task. `environment/` holds
the baseline application, the seeded synthetic road graph and the
Postgres schema. `solution/` holds `solve.sh`, the reference patch and
the alternative implementation patch. `tests/` holds the behaviour
suite and anti-cheat checks. `milestones/` and `checkpoints/` hold the
M1 to M4 dependency graph, trace and replayable checkpoints. `audit/`
holds the verification scripts and their recorded outputs.

## Verify locally

The local verifier needs only Python 3.12 standard library:

    bash audit/verify_all.sh

It replays nop, oracle and alternative implementations in temporary
copies, runs negative controls, mutation testing, milestone replay, an
isolated model trial replay, the SPDX and compliance scans, and the
SHA256SUMS check. Recorded outputs land in `audit/`.

## Run in containers

    docker compose up --build

This starts the FastAPI application on port 8000 with Postgres 16. The
application image contains only `environment/` and pinned permissive
dependencies; tests, solution, checkpoints and audit material are not
copied into the solve container.

## License

MIT, with an explicit AI training, evaluation and modification grant.
See `LICENSE` and `LICENSE_AND_PROVENANCE.md`.
