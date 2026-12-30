# Integrity audit

Version 3.0.0. The package is verified offline with Python 3.12 and,
for the live stack, through docker compose. bash audit/verify_all.sh
replays three variants in isolated copies: the unmodified starting
tree, the reference patch and the alternative implementation patch.
The starting tree must fail the behaviour suite while both solved
variants pass it in full, which keeps a real gradient between no work
and correct work. Outputs land in a temporary directory by default;
VERIFY_OUT=audit refreshes the recorded artifacts.

Five weakened negative controls are executed against the suite by
audit/run_negative_controls.py. Each control removes one behaviour
from the reference implementation, such as the grade term, the SoC
floor, the bay overlap check, charger detours or the V1 fuel factor.
A control counts as rejected only when the suite exits non-zero, and
the measured outcomes land in audit/negative_controls.json.

Mutation testing in audit/run_mutants.py applies 34 single semantic
edits to the reference implementation and runs the behaviour suite
against each one in an isolated copy. Detected and surviving mutants,
exit codes and measured durations are recorded in
audit/mutation_report.json, and the verifier requires a detection
rate of at least 95 percent.

Milestone replay runs each checkpoint directory verify.sh script for
real. M1 covers the seeded graph and V1 manifest, M2 the energy model,
M3 the router and M4 the full behaviour, platform and infrastructure
suites plus the compliance scan. Each script captures exit codes
without pipes and fails loudly on a non-zero result. Measured wait
times and test counts are written to audit/milestones_report.json by
audit/verify_milestones.py from those runs. No trial trace or model
trial artifact is fabricated in this package; isolated model trial
evidence is produced by the host after live acceptance.

audit/compliance_scan.py supports --out-dir and checks static and
runtime module reachability from the dispatch entry point, duplicate
files, duplicate line rate, banned punctuation, fake trial artifacts,
checkpoint script handling, patch similarity below 0.45, and the fair
import allowlist in tests/test_anti_cheat.py. audit/check_compose.py
checks the five service live stack, the internal bridge network, the
solve mount isolation, and the Dockerfile copy limits.
audit/check_spdx.py records the pinned pg8000 and redis drivers with
their transitive dependencies in audit/spdx_inventory.json and fails
on any copyleft name. audit/SHA256SUMS covers every delivered file.

The live suite in tests/test_live_integration.py runs under
REQUIRE_LIVE_INFRA=1 in the verify service. It uses native pg8000,
redis and urllib.request clients to prove PostgreSQL 16.4 schema and
reference rows, Redis commands and TTL values with INFO stats growth,
and HTTP dispatch and reservation persistence end to end.
