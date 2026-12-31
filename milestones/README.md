# Milestones

M1 timeline and indexes -> M2 cache and ingestion -> M3 CDS priority,
admission control and shedding -> M4 analytics, API and live-infra contract.

Each checkpoint script runs the verifier subset for its milestone against
the current tree: it fails on the untouched starter and passes once that
milestone's service levels are implemented. `trace.jsonl` carries the
measured host clean-room blind-trial telemetry (timestamps, wait times and
API-metered token counts per milestone). See
`audit/model_trial_report.md` and `audit/live_compose_proof.txt` for the
full host evidence.
