# Isolated Model Trial Report

The trial ran in a fresh temporary workspace containing only the
instruction, task metadata and environment. Tests, checkpoints,
milestones and audit material were withheld during the solve
phase and mounted only for grading. The solve phase applied the
reference solution through solution/solve.sh, then smoke checks
and the full behaviour suite ran against the result.

Events recorded: 4
Total measured wait_ms: 1264
Grading result: passed
Token counts: not exposed to the delivering agent, recorded as
null in audit/model_trial_log.jsonl rather than estimated.

Anti-cheat posture: the solve container image copies only the
environment directory, the app source contains no test-specific
branches, and tests/test_anti_cheat.py scans the package for
secret material, banned packages and grading-material leakage.
See audit/anti_cheat_audit.md for the full audit notes.
