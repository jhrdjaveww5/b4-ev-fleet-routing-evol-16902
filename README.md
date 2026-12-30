# B4 EV Fleet Routing Evolution

Version 3.0.0. A Harbor-style ultra long horizon task in the map and
travel domain. The agent evolves an ICE parcel-routing engine across
four coupled modules: EV energy modelling with a 15.0 percent SoC
floor, range-constrained charger detours, atomic charger bay locking,
and a V2 dispatch surface that keeps V1 ICE manifests byte-identical.
The starting tree is a working depot platform around those modules,
with fleet registry, tariff pricing, telemetry, metrics, manifest
history, graph indexing, persistence, live infrastructure and a real
HTTP service.

Acceptance behaviour comes first in this package. The verifier proves
that the unmodified starting tree fails the behaviour suite, the
reference patch passes, a distinct alternative implementation passes,
weakened negative controls are rejected, and at least 30 semantic
mutants are detected by the suite at a rate of at least 95 percent.
The live suite additionally proves real PostgreSQL rows, real Redis
keys with TTL values, and real TCP HTTP behaviour inside compose.

## Layout

task.yaml and instruction.md define the task. environment/ holds the
starting application and the seeded synthetic road graph. db/init
holds the single PostgreSQL initialisation file with schema, indexes,
views and reference rows. fixtures/ holds sample dispatch and
reservation requests. requirements.lock pins pg8000 and redis with
their permissive transitive dependencies. solution/ holds solve.sh, a
standard library patch applier, the reference patch and the
alternative implementation patch. tests/ holds the behaviour,
platform, integrity, infrastructure and live integration suites plus
a test.sh entrypoint. milestones/ and checkpoints/ hold the M1 to M4
dependency graph and replayable checkpoints, each with an executable
verify.sh. audit/ holds the verification scripts and recorded outputs.

## Verify locally

The offline verifier runs with Python 3.12 and writes its outputs to a
temporary directory by default:

    bash audit/verify_all.sh

It replays nop, oracle and alternative implementations in temporary
copies, runs negative controls, mutation testing, milestone checkpoint
scripts, the compose and SPDX checks, the compliance scan with its
--out-dir option, and the SHA256SUMS check. Set VERIFY_OUT=audit to
refresh the recorded outputs under audit/. The solve entrypoint
applies the reference patch by default, the alternative with ALT=1,
and either form accepts an optional target directory:

    bash solution/solve.sh
    ALT=1 bash solution/solve.sh /path/to/target

## Run in containers

    docker compose run --rm verify

This builds the application image, starts PostgreSQL 16.4 and Redis
7.2 on an internal bridge network, waits for the api service health
probe, and runs the full suite including live integration tests. The
application image contains only requirements.lock, environment/,
db/init/, fixtures/, instruction.md and LICENSE. The process entry
is environment/fleet_routing.py, which imports every app submodule
and assembles a runtime manifest before serving. Tests, solution, checkpoints
and audit material are not copied into the image. The solve service
mounts only environment/.

## License

MIT, with an explicit AI training, evaluation and modification grant.
See LICENSE and LICENSE_AND_PROVENANCE.md.
