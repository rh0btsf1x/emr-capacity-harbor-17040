# Isolated Clean-Room Blind Model Trial Report — Order #17040

## Protocol

An independent solver agent with isolated conversation context was placed into a physically separated clean-room workspace containing only `instruction.md`, `Dockerfile`, `docker-compose.yml`, `requirements.lock`, `db/init/`, `fixtures/`, and the untouched starter `emr_platform/` tree.

Hidden verification suites (`tests/`), reference and alternative patches (`solution/`), milestone checkpoints (`checkpoints/`), and audit tooling (`audit/`) were physically withheld outside the clean-room directory throughout all 4 turns. After each milestone turn (`M1` through `M4`), only the solver's cumulative `git diff` was scored against the withheld verifier, followed by a cold multi-container live Docker Compose verification (`postgres:16.4-alpine` + `redis:7.2-alpine` + live HTTP API, `REQUIRE_LIVE_INFRA=1`, `0 skipped`). The temporary clean-room directory was destroyed immediately after grading.

## Measured Results (API-Metered)

| Step | Stage | Input / Output Tokens | Wall Time | Hidden Verifier Outcome |
| ---: | :--- | :--- | ---: | :--- |
| 0 | `clean_room_baseline_score` (untouched starter) | 0 / 0 | 1.400 s | `exit 1; Ran 69 tests; FAILED (failures=21)` |
| 1 | `blind_model_attempt_M1` (longitudinal timeline, composite indexes, aggregate analytics) | 127296 / 65665 | 438.000 s | `exit 1; Ran 69 tests in 1.305s; FAILED (failures=16)` |
| 2 | `blind_model_attempt_M2` (summary cache singleflight/invalidation & bounded batched lab ingestion) | 68804 / 49299 | 334.038 s | `exit 1; Ran 69 tests in 2.031s; FAILED (failures=9)` |
| 3 | `blind_model_attempt_M3` (CDS priority work queue, ward rate limiting & class-aware load shedding) | 45854 / 28554 | 199.706 s | `exit 0; Ran 69 tests in 1.903s; OK` |
| 4 | `blind_model_attempt_M4` (live Postgres/Redis/HTTP readiness) | 49699 / 20007 | 154.750 s | `exit 0; Ran 69 tests in 1.949s; OK` |
| 5 | `blind_model_live_compose_grading` (Postgres 16.4 + Redis 7.2 + HTTP API) | 0 / 0 | 16.996 s | `exit 0; Ran 69 tests in 5.469s; OK` |

## Calibration Summary

- Total API-metered tokens consumed across 4 blind milestone turns: `291653` input tokens, `163525` output tokens.
- Distinct starter modules modified autonomously by the blind solver: `10` (`emr_platform/analytics.py`, `emr_platform/api_server.py`, `emr_platform/cache.py`, `emr_platform/capacity.py`, `emr_platform/cds.py`, `emr_platform/ingestion.py`, `emr_platform/queueing.py`, `emr_platform/service.py`, `emr_platform/store.py`, `emr_platform/timeline.py`).
- Complete unified blind diff preserved in `audit/model_trial_diff.patch` (`58120` bytes), verified to apply cleanly (`git apply --check`, exit 0) against the untouched starter tree.
- Final blind model outcome on live PostgreSQL 16.4 + Redis 7.2 + HTTP Compose (`REQUIRE_LIVE_INFRA=1`): `exit 0; Ran 69 tests in 5.469s; OK` (`0 skipped`).
