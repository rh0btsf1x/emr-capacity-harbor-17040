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


## Verified Patch States & Reproducibility Matrix

Measured on the host (cold multi-container Docker Compose:
`postgres:16.4-alpine` + `redis:7.2-alpine` + live HTTP API,
`REQUIRE_LIVE_INFRA=1`) and reproduced offline. Full evidence:
`audit/live_compose_proof.txt`, `audit/model_trial_report.md`,
`milestones/trace.jsonl`.

| State | Command | Result |
| --- | --- | --- |
| nop (untouched starter) | `docker compose --profile verify run --rm verify` | exit 1 — Ran 69 tests, **FAILED (failures=21)**, 0 skipped |
| `solution/reference.patch` | `sh solution/solve.sh` then verify profile | exit 0 — **69/69 OK**, 0 skipped |
| `solution/alt_impl.patch` | `ALT=1 sh solution/solve.sh` then verify profile | exit 0 — **69/69 OK**, 0 skipped |
| Negative controls (4 cheat variants) | `python3 audit/run_negative_controls.py` | **4/4 REJECTED** by the verifier |
| Mutation suite (38 mutants) | `python3 audit/run_mutants.py` | **38/38 killed (100%)**, `audit/mutation_report.md` |
| Live Compose proof | `audit/live_compose_proof.txt` | Postgres 16.4 + Redis 7.2 + HTTP API, **0 skipped** in every state |
| Clean-room blind trial (4 turns, M1->M4) | `audit/model_trial_report.md`, `milestones/trace.jsonl` | **48/69 -> 53/69 -> 60/69 -> 69/69**, then live Compose **69/69**; **291,653 input / 163,525 output** API-metered tokens |
| Blind model diff | `git apply --check audit/model_trial_diff.patch` | exit 0 on the untouched starter |

Before/after SLA measurements (starter -> reference): longitudinal
timeline **74 queries -> 2 queries** (constant, keyset pagination +
Postgres composite index scan); summary-cache cold-read stampede
**16 concurrent readers -> 1 recomputation** (singleflight, zero stale
invalidation drift); batch lab ingestion **120 commits -> 3 chunk
commits** (bounded deferral, idempotent deduplication); CDS work queue
FIFO -> **4-tier strict priority with FIFO inside each tier**; ward
admissions unbounded -> sliding-window rate limit with urgent bypass;
overload shedding none -> class-aware shedding that sheds analytics
while always preserving critical alerts.

## License

MIT. See `LICENSE` and `LICENSE_AND_PROVENANCE.md`.
