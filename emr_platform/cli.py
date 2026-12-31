"""Command line entrypoint exercising every platform subsystem."""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request

from .analytics import AnalyticsService
from .api_server import main as serve_main
from .cache import MemoryBackend, SummaryCache
from .capacity import CapacityService, LoadShedder
from .cds import CdsEngine
from .config import Settings
from .errors import error_payload
from .ingestion import LabIngestionService
from .metrics import Metrics
from .models import LAB_UNITS, Patient
from .queueing import BoundedIngestionQueue, WorkQueue
from .service import EmrService
from .store import Store
from .synthetic import BASE_TS, SyntheticGenerator
from .timeline import TimelineService


def _print(payload) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def _seeded_service(settings: Settings) -> EmrService:
    service = EmrService(settings)
    service.init_schema()
    if service.store.count("patients") == 0:
        service.seed_synthetic()
    return service


def cmd_seed(args) -> int:
    service = EmrService(Settings.from_env())
    service.init_schema()
    _print(service.seed_synthetic(patient_count=args.patients,
                                  encounters_per_patient=args.encounters))
    return 0


def cmd_timeline(args) -> int:
    service = _seeded_service(Settings.from_env())
    _print(service.get_timeline(args.patient, limit=args.limit, cursor=args.cursor))
    return 0


def cmd_summary(args) -> int:
    service = _seeded_service(Settings.from_env())
    _print(service.get_summary(args.patient))
    return 0


def cmd_capacity(args) -> int:
    service = _seeded_service(Settings.from_env())
    _print(service.capacity_snapshot())
    return 0


def cmd_analytics(args) -> int:
    service = _seeded_service(Settings.from_env())
    service.set_simulated_load(args.load)
    _print(service.analytics_report(args.report))
    return 0


def cmd_ingest_demo(args) -> int:
    service = _seeded_service(Settings.from_env())
    generator = SyntheticGenerator(service.settings.seed)
    batch = generator.lab_batch(args.patient, args.encounter, args.count,
                                BASE_TS + 400 * 86400, "cli-demo")
    _print(service.ingest_labs(batch))
    return 0


def cmd_migrate(args) -> int:
    service = EmrService(Settings.from_env())
    service.init_schema()
    _print(service.migrate())
    return 0


def cmd_benchmark(args) -> int:
    """Run a coupled workload and print the counters that prove the SLAs."""
    settings = Settings.from_env()
    settings.summary_compute_delay_seconds = 0.01
    service = _seeded_service(settings)
    patient_id = "SYN-P-0001"
    encounter_id = service.store.encounters_for_patient(patient_id)[0]["id"]
    queries_before = service.metrics.counter("db_queries")
    timeline = service.get_timeline(patient_id, limit=25)
    timeline_queries = service.metrics.counter("db_queries") - queries_before
    summary = service.get_summary(patient_id)
    generator = SyntheticGenerator(settings.seed)
    batch = generator.lab_batch(patient_id, encounter_id, 120,
                                BASE_TS + 401 * 86400, "bench")
    ingest = service.ingest_labs(batch)
    for index in range(20):
        service.enqueue_bulk_report(f"census-{index}")
    service.raise_critical_alert(patient_id, "benchmark critical value",
                                 BASE_TS + 402 * 86400)
    processed = service.process_work(max_items=5)
    service.set_simulated_load(90)
    try:
        service.analytics_report("census")
        analytics_under_load = "served"
    except Exception as exc:
        analytics_under_load = error_payload(exc)[1]["error"]
    critical_under_load = service.raise_critical_alert(
        patient_id, "critical under load", BASE_TS + 403 * 86400)
    _print({
        "timeline_entries": len(timeline["entries"]),
        "timeline_queries": timeline_queries,
        "summary_lab_count": summary["lab_count"],
        "ingest": ingest,
        "first_processed_kinds": [p["kind"] for p in processed["processed"]],
        "analytics_under_load": analytics_under_load,
        "critical_under_load_created": critical_under_load["created"],
        "metrics": service.metrics_snapshot(),
        "lab_codes": sorted(LAB_UNITS),
    })
    return 0


def cmd_http_check(args) -> int:
    settings = Settings.from_env()
    url = f"{settings.api_base_url.rstrip('/')}/health"
    with urllib.request.urlopen(url, timeout=10) as response:
        _print({"url": url, "status": response.status,
                "body": json.loads(response.read().decode("utf-8"))})
    return 0


def cmd_wiring(args) -> int:
    """Instantiate each subsystem directly so wiring is visible and tested."""
    metrics = Metrics()
    settings = Settings()
    store = Store(metrics)
    store.init_schema()
    cache = SummaryCache(MemoryBackend(), metrics)
    cds = CdsEngine(store, metrics)
    queue = WorkQueue(metrics)
    staging = BoundedIngestionQueue(metrics, settings.ingestion_queue_capacity)
    timeline = TimelineService(store, metrics, settings)
    ingestion = LabIngestionService(store, cds, cache, queue, metrics, settings)
    capacity = CapacityService(store, metrics, settings)
    shedder = LoadShedder(metrics, settings)
    analytics = AnalyticsService(store, metrics)
    generator = SyntheticGenerator(settings.seed)
    patient = Patient(id="SYN-P-9000", display_name="Synthetic Wiring Patient",
                      birth_year=1980, sex_code="X", risk_score=0.5)
    _print({
        "subsystems": ["store", "cache", "cds", "queue", "staging", "timeline",
                       "ingestion", "capacity", "shedder", "analytics",
                       "generator"],
        "patient": patient.to_dict(),
        "staging_capacity": staging.capacity,
        "queue_depth": queue.depth(),
        "timeline_limit": timeline.settings.timeline_default_limit,
        "ingestion_batch_size": ingestion.settings.ingestion_batch_size,
        "wards": [w.id for w in generator.wards_and_beds()[0]],
        "shedder_analytics_at_zero_load": shedder.decide("analytics", load=0),
        "capacity_wards": len(capacity.all_ward_status()),
        "analytics_keys": sorted(analytics.full_report().keys()),
    })
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="emr_platform.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    seed = sub.add_parser("seed")
    seed.add_argument("--patients", type=int, default=12)
    seed.add_argument("--encounters", type=int, default=6)
    seed.set_defaults(func=cmd_seed)
    timeline = sub.add_parser("timeline")
    timeline.add_argument("--patient", default="SYN-P-0001")
    timeline.add_argument("--limit", type=int, default=25)
    timeline.add_argument("--cursor", default=None)
    timeline.set_defaults(func=cmd_timeline)
    summary = sub.add_parser("summary")
    summary.add_argument("--patient", default="SYN-P-0001")
    summary.set_defaults(func=cmd_summary)
    capacity = sub.add_parser("capacity")
    capacity.set_defaults(func=cmd_capacity)
    analytics = sub.add_parser("analytics")
    analytics.add_argument("--report", default="full")
    analytics.add_argument("--load", type=int, default=0)
    analytics.set_defaults(func=cmd_analytics)
    ingest = sub.add_parser("ingest-demo")
    ingest.add_argument("--patient", default="SYN-P-0001")
    ingest.add_argument("--encounter", default="SYN-E-0001-001")
    ingest.add_argument("--count", type=int, default=60)
    ingest.set_defaults(func=cmd_ingest_demo)
    migrate = sub.add_parser("migrate")
    migrate.set_defaults(func=cmd_migrate)
    benchmark = sub.add_parser("benchmark")
    benchmark.set_defaults(func=cmd_benchmark)
    http_check = sub.add_parser("http-check")
    http_check.set_defaults(func=cmd_http_check)
    wiring = sub.add_parser("wiring")
    wiring.set_defaults(func=cmd_wiring)
    serve = sub.add_parser("serve")
    serve.set_defaults(func=lambda args: (serve_main(), 0)[1])
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:
        status, payload = error_payload(exc)
        print(json.dumps({"status": status, **payload}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
