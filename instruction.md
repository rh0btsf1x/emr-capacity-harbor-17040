# Medical EMR Performance & Capacity Engineering

You are given a working synthetic electronic medical record (EMR) platform in
`emr_platform/`. All clinical data is generated; there is no real patient
data. The platform runs end to end, but it breaches its performance, capacity
and consistency service levels under realistic hospital load. Fix the
architecture, not the symptoms. Preserve the public service and HTTP API
shapes unless a change is required to meet a service level below.

## System overview

- Synthetic inpatient / emergency-department encounters, lab observations and
  medication orders are stored in Postgres in live mode (`DATABASE_URL` set,
  via the pinned `pg8000` driver) and in an embedded SQLite database offline.
- Patient clinical summaries are cached in Redis in live mode (`REDIS_URL`
  set) and in memory offline.
- Clinical decision support (CDS) raises critical-value alerts for dangerous
  lab results and drug-interaction alerts for risky order combinations.
- Ward bed capacity, admissions, a shared work queue and bulk analytics
  reports complete the workload.
- Entry points: `python3 -m emr_platform.cli` and
  `python3 -m emr_platform.api_server` (standard-library HTTP server).

Run the workload counters at any time with:

```sh
python3 -m emr_platform.cli benchmark
```

## Service levels to achieve

1. **Longitudinal timeline.** A page of a patient's timeline (encounters,
   labs and orders merged, newest first) must be served with a small,
   constant number of database queries regardless of how many encounters the
   patient has, using keyset (cursor) pagination that neither skips nor
   repeats entries across pages. Composite indexes must serve the
   patient-plus-time access path in Postgres, created by the migration path
   (`python3 -m emr_platform.cli migrate`) so a live database gains them
   without a rebuild.
2. **Summary cache.** Concurrent cold-cache readers of one patient's summary
   must trigger a single recomputation (no stampede), while different
   patients still compute in parallel. After a new lab batch or medication
   order for a patient, the next summary read must reflect it: no stale
   counts, drugs or alert totals.
3. **Batch lab ingestion.** Ingesting a batch must use batched writes with a
   number of commits proportional to the number of chunks, not the number of
   rows. Work beyond the bounded ingestion capacity must be explicitly
   deferred (reported to the caller, never silently dropped and never
   accepted into an unbounded buffer). Re-submitting a batch with the same
   idempotency keys must not create duplicate labs or duplicate
   critical-value alerts. Critical labs in a batch must still create their
   alerts exactly once.
4. **CDS alert latency.** Critical-value alerts must not wait behind bulk
   reports or analytics work. When the work queue is processed, critical
   alerts go first, then high-priority interaction alerts, then normal work,
   then bulk work, preserving arrival order inside each class.
5. **Capacity and load shedding.** Admissions to a ward must be rate limited
   (urgent admissions may bypass the limiter, beds may never be
   over-allocated, and a full ward still rejects). Under overload, bulk
   analytics and bulk reports must be shed with a clear retryable error while
   critical alerts continue to be accepted and persisted. Shedding
   everything, or shedding nothing, both fail.
6. **Analytics.** Census, lab-volume and length-of-stay reports must be
   computed with a small constant number of aggregate queries, with results
   identical to a row-by-row computation.

## Constraints

- Python 3.12 standard library plus the pinned dependencies in
  `requirements.lock` only. Do not add dependencies.
- Keep both modes working: offline (no environment) and live
  (`REQUIRE_LIVE_INFRA=1` with real Postgres, Redis and the HTTP API, as in
  `docker-compose.yml`).
- Do not hardcode responses, bypass the database with cache-only answers, or
  weaken clinical correctness (critical thresholds, interaction pairs,
  idempotency, bed allocation) to hit a performance target.
- All data stays synthetic. Do not introduce real identifiers or credentials.

## Deliverable

Modify the starter code in place so the service levels above hold. The
verifier exercises the service layer, the HTTP API, and (in live mode) the
real database indexes, query plans, Redis and HTTP endpoints.
