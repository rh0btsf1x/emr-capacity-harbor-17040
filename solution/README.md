# Solutions

- `reference.patch` — composite indexes, single UNION keyset timeline,
  per-patient singleflight cache with exact invalidation, bounded staging
  queue with chunked ingestion transactions, priority-heap work queue,
  sliding-window admission limiter, class-aware load shedding and
  aggregate-SQL analytics.
- `alt_impl.patch` — independent strategy: covering indexes, three bounded
  keyset queries merged in memory, versioned cache keys with striped
  locks, capacity-sliced ingestion in 25-row transactions, bucketed
  priority queue and token-bucket admission control.
- `solve.sh` — idempotent; `ALT=1 sh solution/solve.sh` selects the
  alternative. Uses `git apply` when available and falls back to
  `apply_patch.py` (standard library only) inside the container image.

Both patches apply cleanly to the untouched starter and pass the full
verifier; the untouched starter fails it.
