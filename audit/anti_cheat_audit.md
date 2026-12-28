# Anti-Cheat Audit

Scope: the delivered task package, its reference and alternative
solutions, and the grading surface an agent could try to game.

## Isolation

The application image built from `Dockerfile` copies only
`requirements.txt` and `environment/`. Tests, solution patches,
checkpoints, milestones and audit material never enter the solve
container. `docker-compose.yml` mounts only the Postgres schema into
the database container. The isolated model trial replay in
`audit/run_model_trial.py` withholds tests, checkpoints, milestones
and audit material during the solve phase and mounts them only for
grading; measured events are in `audit/model_trial_log.jsonl`.

## Behaviour-only grading

Tests assert public behaviour: exact energy values, SoC floor
rejection, charger detour insertion and near-optimality against an
independent brute force enumeration, half-open bay intervals, 16-way
parallel reservation outcomes, V1 canonical bytes, V2 field
consistency, seeded graph shape and hash, and the Postgres exclusion
constraint text. No test imports private helpers or compares source
text of the solution, so a distinct implementation passes: the
alternative patch uses Decimal energy arithmetic, a bucketed Dijkstra
router and sorted interval lists, and passes the same suite.

## Negative controls

Five cheating variants are executed against the suite by
`audit/run_negative_controls.py`: ignoring grade, lowering the SoC
floor, disabling the bay overlap check, never charging, and drifting
V1 manifest values. Each must be rejected with a non-zero exit; the
recorded outcome is in `audit/negative_controls.txt` and the exact
edits are kept as patches under `audit/negative_controls/`.

## Mutation evidence

`audit/run_mutants.py` executes 30 semantic mutants across the energy
model, router, scheduler, dispatch API and seed fixture against the
behaviour suite. Killed and survived mutants, exit codes and measured
durations are recorded in `audit/mutation_report.json`.

## Hygiene

`tests/test_anti_cheat.py` scans the package for secret-shaped strings,
banned or copyleft packages in `requirements.txt`, grading material in
the solve image, missing solution artifacts, and test-specific branches
in application source. `audit/compliance_scan.txt` records the
package-wide scan and `audit/spdx_inventory.json` the dependency
licenses. All fixtures are synthetic with seed 416902; there is no
real customer data, personal data or credential material to leak.
