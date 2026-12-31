# Milestones

M1 timeline and indexes -> M2 cache and ingestion -> M3 CDS priority,
admission control and shedding -> M4 analytics, API and live-infra contract.

Each checkpoint script runs the verifier subset for its milestone against
the current tree: it fails on the untouched starter and passes once that
milestone's service levels are implemented. `trace.jsonl` carries the
required telemetry fields; the host clean-room blind trial overwrites the
token and wait accounting with its measured values.
