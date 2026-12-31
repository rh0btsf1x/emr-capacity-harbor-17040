"""HTTP API over EmrService using only the Python standard library."""
from __future__ import annotations

import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .config import Settings
from .errors import ValidationError, error_payload
from .service import EmrService

TIMELINE_RE = re.compile(r"^/patients/([^/]+)/timeline$")
SUMMARY_RE = re.compile(r"^/patients/([^/]+)/summary$")


def make_handler(service: EmrService):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            service.metrics.incr("http_requests")

        def _send_json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                raise ValidationError("request body must be JSON") from exc
            if not isinstance(parsed, dict):
                raise ValidationError("request body must be a JSON object")
            return parsed

        def _apply_simulated_load(self) -> None:
            header = self.headers.get("X-Simulated-Load")
            if header is not None:
                try:
                    service.set_simulated_load(int(header))
                except ValueError:
                    raise ValidationError("X-Simulated-Load must be an integer")

        def do_GET(self):
            service.metrics.begin_request()
            try:
                self._apply_simulated_load()
                parsed = urlparse(self.path)
                query = parse_qs(parsed.query)
                if parsed.path == "/health":
                    self._send_json(200, service.health())
                elif parsed.path == "/metrics":
                    self._send_json(200, service.metrics_snapshot())
                elif parsed.path == "/capacity":
                    self._send_json(200, service.capacity_snapshot())
                elif TIMELINE_RE.match(parsed.path):
                    patient_id = TIMELINE_RE.match(parsed.path).group(1)
                    limit = int(query["limit"][0]) if "limit" in query else None
                    cursor = query["cursor"][0] if "cursor" in query else None
                    self._send_json(200, service.get_timeline(patient_id, limit, cursor))
                elif SUMMARY_RE.match(parsed.path):
                    patient_id = SUMMARY_RE.match(parsed.path).group(1)
                    self._send_json(200, service.get_summary(patient_id))
                elif parsed.path == "/analytics":
                    report = query.get("report", ["full"])[0]
                    self._send_json(200, service.analytics_report(report))
                else:
                    self._send_json(404, {"error": "not_found",
                                          "message": f"no route {parsed.path}",
                                          "details": {}})
            except Exception as exc:
                status, payload = error_payload(exc)
                self._send_json(status, payload)
            finally:
                service.metrics.end_request()

        def do_POST(self):
            service.metrics.begin_request()
            try:
                self._apply_simulated_load()
                parsed = urlparse(self.path)
                body = self._read_json()
                if parsed.path == "/labs/batch":
                    labs = body.get("labs")
                    if not isinstance(labs, list):
                        raise ValidationError("labs must be a list")
                    self._send_json(201, service.ingest_labs(labs))
                elif parsed.path == "/orders":
                    self._send_json(201, service.place_order(body))
                elif parsed.path == "/alerts/critical":
                    self._send_json(201, service.raise_critical_alert(
                        str(body.get("patient_id", "")),
                        str(body.get("message", "")),
                        int(body.get("created_at", 0)),
                    ))
                elif parsed.path == "/reports/bulk":
                    self._send_json(202, service.enqueue_bulk_report(
                        str(body.get("report", "census"))))
                elif parsed.path == "/work/process":
                    max_items = body.get("max_items")
                    self._send_json(200, service.process_work(
                        int(max_items) if max_items is not None else None))
                elif parsed.path == "/admissions":
                    self._send_json(201, service.admit(
                        str(body.get("patient_id", "")),
                        str(body.get("ward_id", "")),
                        int(body.get("admitted_at", 0)),
                        urgent=bool(body.get("urgent", False)),
                    ))
                elif parsed.path == "/discharges":
                    self._send_json(200, service.discharge(
                        str(body.get("patient_id", ""))))
                elif parsed.path == "/admin/seed":
                    self._send_json(201, service.seed_synthetic(
                        patient_count=int(body.get("patient_count", 12)),
                        encounters_per_patient=int(
                            body.get("encounters_per_patient", 6)),
                    ))
                elif parsed.path == "/admin/migrate":
                    self._send_json(200, service.migrate())
                else:
                    self._send_json(404, {"error": "not_found",
                                          "message": f"no route {parsed.path}",
                                          "details": {}})
            except Exception as exc:
                status, payload = error_payload(exc)
                self._send_json(status, payload)
            finally:
                service.metrics.end_request()

    return Handler


def start_server(service: EmrService, host: str = "127.0.0.1",
                 port: int = 8765) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(service))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def main() -> None:
    settings = Settings.from_env()
    service = EmrService(settings)
    service.init_schema()
    if service.store.count("patients") == 0:
        service.seed_synthetic()
    host = os.environ.get("API_HOST", "0.0.0.0")
    port = int(os.environ.get("API_PORT", "8765"))
    server = ThreadingHTTPServer((host, port), make_handler(service))
    print(f"emr api listening on {host}:{port} backend={service.store.backend}",
          flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
