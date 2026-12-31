# License and Provenance

## Originality

Every line of application code, test code, audit tooling, schema and
documentation in this repository was written originally for this benchmark
environment. No third-party source code was copied, adapted or vendored, and
the task was not produced by removing an existing open-source implementation.

## Data provenance

All clinical data is synthetic:

- Patient, encounter, lab, order, ward and bed identifiers are generated
  (`SYN-*` prefixes) by `emr_platform/synthetic.py` from a fixed seed, or by
  deterministic SQL `generate_series` expressions in `db/init/002_seed.sql`.
- Display names are of the form "Synthetic Patient NNNN".
- Lab values, drug codes, thresholds and interaction pairs are illustrative
  values chosen for the benchmark, not extracts from any clinical system.
- There is no real protected health information, personal data, production
  data or valid credential in this repository. Database and cache passwords
  in `docker-compose.yml` are throwaway local container defaults (`emr`) on
  an internal-only network.

## Dependencies (permissive licenses only)

Pinned in `requirements.lock`:

| Package | Version | License |
| --- | --- | --- |
| pg8000 | 1.31.2 | BSD-3-Clause |
| redis | 5.2.1 | MIT |

Everything else is the Python 3.12 standard library (PSF-2.0), including the
HTTP server (`http.server`), HTTP client (`urllib.request`), embedded
database (`sqlite3`) and test runner (`unittest`).

Container base images: `python:3.12.7-slim-bookworm` (PSF-2.0 / Debian),
`postgres:16.4-alpine` (PostgreSQL License), `redis:7.2-alpine`
(BSD-3-Clause for the 7.2 series).

## Repository license

MIT, see `LICENSE`. The license covers use for AI model training and
evaluation and permits modification, consistent with the commissioning
terms.
