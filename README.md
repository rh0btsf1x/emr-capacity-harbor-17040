# EMR Capacity Harbor — Medical EMR Performance & Capacity Engineering

A Harbor ultra-long-horizon benchmark environment: a coupled synthetic EMR
platform whose starter code is functionally correct but breaches timeline
query, cache stampede/invalidation, batch-ingestion backpressure, CDS alert
priority, admission rate-limiting, load-shedding and analytics SLAs.

All clinical data is synthetic and generated deterministically. There is no
real patient data, credential or identifier anywhere in this repository.

## Layout

- `emr_platform/` — starter application (16 coupled modules): config, models,
  store (SQLite offline / Postgres via pg8000 live), timeline, summary cache
  (memory offline / Redis live), CDS, work queue, lab ingestion, ward
  capacity and load shedding, analytics, service facade, HTTP API, CLI.
- `db/init/` — Postgres schema (range-partitioned lab observations) and
  synthetic seed rows, loaded by the Postgres container on first start.
- `fixtures/` — small synthetic fixture payloads.
- `tests/` — verifier suite (offline by default; live checks activate with
  `REQUIRE_LIVE_INFRA=1` and never skip in that mode).
- `solution/` — reference patch, independent alternative patch, idempotent
  `solve.sh` (`ALT=1` selects the alternative).
- `audit/` — negative controls, mutation suite and `verify_all.py`.
- `milestones/`, `checkpoints/` — milestone DAG and per-milestone checks.

## Offline quick start

```sh
python3 -m emr_platform.cli benchmark   # starter SLA counters
python3 -m unittest discover -s tests -v  # starter: expected to fail
sh solution/solve.sh                     # apply the reference solution
python3 -m unittest discover -s tests -v  # expected to pass
```

## Live Docker proof (host)

```sh
docker compose up -d --build postgres redis api
docker compose --profile verify run --rm verify   # starter: expected to fail
docker compose --profile solve run --rm solve     # apply solution + migrate
docker compose restart api
docker compose --profile verify run --rm verify   # expected: pass, 0 skipped
```

The compose network is internal-only. The image contains only starter code,
`db/init/`, `fixtures/` and `instruction.md`; tests, solution, checkpoints
and audit material are mounted at run time, never baked into the image.

## Audit

Host evidence from the cold Docker Compose audit and the physically
isolated clean-room blind trial (48/69 -> 53/69 -> 60/69 -> 69/69, live
Compose 69/69 with 0 skipped) is preserved in `audit/model_trial_report.md`,
`audit/model_trial_log.jsonl`, `audit/model_trial_diff.patch`,
`audit/live_compose_proof.txt` and `milestones/trace.jsonl`.

```sh
python3 audit/verify_all.py            # full audit incl. mutants
python3 audit/run_negative_controls.py # cheat variants must be rejected
python3 audit/run_mutants.py           # mutation kill rate report
```

## License

MIT. See `LICENSE` and `LICENSE_AND_PROVENANCE.md`.
