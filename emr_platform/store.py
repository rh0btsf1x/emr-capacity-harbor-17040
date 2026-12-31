"""Persistence adapter: SQLite offline, Postgres (pg8000) in live mode.

Both backends speak the same small SQL dialect. Every statement and every
commit is counted so tests can prove query amplification and commit storms
without relying on wall-clock timing.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from urllib.parse import urlparse

from .errors import InfraError
from .metrics import Metrics
from .models import Alert, Bed, Encounter, LabObservation, MedicationOrder, Patient, Ward

SQLITE_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS patients (
        id TEXT PRIMARY KEY, display_name TEXT NOT NULL, birth_year INTEGER NOT NULL,
        sex_code TEXT NOT NULL, risk_score REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS wards (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, capacity INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS beds (
        id TEXT PRIMARY KEY, ward_id TEXT NOT NULL, label TEXT NOT NULL,
        occupied_by TEXT)""",
    """CREATE TABLE IF NOT EXISTS encounters (
        id TEXT PRIMARY KEY, patient_id TEXT NOT NULL, ward_id TEXT NOT NULL,
        kind TEXT NOT NULL, admitted_at INTEGER NOT NULL,
        discharged_at INTEGER, acuity INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS lab_observations (
        id TEXT PRIMARY KEY, patient_id TEXT NOT NULL, encounter_id TEXT NOT NULL,
        code TEXT NOT NULL, value REAL NOT NULL, unit TEXT NOT NULL,
        observed_at INTEGER NOT NULL, critical INTEGER NOT NULL DEFAULT 0,
        idempotency_key TEXT UNIQUE)""",
    """CREATE TABLE IF NOT EXISTS medication_orders (
        id TEXT PRIMARY KEY, patient_id TEXT NOT NULL, encounter_id TEXT NOT NULL,
        drug_code TEXT NOT NULL, dose_mg REAL NOT NULL, ordered_at INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'active', idempotency_key TEXT UNIQUE)""",
    """CREATE TABLE IF NOT EXISTS alerts (
        id TEXT PRIMARY KEY, patient_id TEXT NOT NULL, kind TEXT NOT NULL,
        severity TEXT NOT NULL, message TEXT NOT NULL, created_at INTEGER NOT NULL,
        acknowledged INTEGER NOT NULL DEFAULT 0, dedupe_key TEXT UNIQUE)""",
    """CREATE TABLE IF NOT EXISTS admissions (
        id TEXT PRIMARY KEY, patient_id TEXT NOT NULL, ward_id TEXT NOT NULL,
        bed_id TEXT NOT NULL, admitted_at INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'admitted')""",
]

# Starter indexes: single-column only. Longitudinal timeline reads filter by
# patient and sort by time, so none of these serve that access path.
STARTER_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_lab_code ON lab_observations(code)",
    "CREATE INDEX IF NOT EXISTS idx_order_drug ON medication_orders(drug_code)",
    "CREATE INDEX IF NOT EXISTS idx_encounter_ward ON encounters(ward_id)",
    "CREATE INDEX IF NOT EXISTS idx_bed_ward ON beds(ward_id)",
    "CREATE INDEX IF NOT EXISTS idx_alert_severity ON alerts(severity)",
]


class Store:
    def __init__(self, metrics: Metrics, database_url: str = ""):
        self.metrics = metrics
        self.database_url = database_url
        self._lock = threading.RLock()
        self._tx_depth = 0
        if database_url:
            self.backend = "postgres"
            self._conn = self._connect_postgres(database_url)
            self._ph = "%s"
        else:
            self.backend = "sqlite"
            self._conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._ph = "?"

    @staticmethod
    def _connect_postgres(database_url: str):
        try:
            import pg8000.dbapi as pg8000
        except ImportError as exc:
            raise InfraError("pg8000 is required for live Postgres mode") from exc
        parsed = urlparse(database_url)
        try:
            return pg8000.connect(
                user=parsed.username or "emr",
                password=parsed.password or "emr",
                host=parsed.hostname or "postgres",
                port=parsed.port or 5432,
                database=(parsed.path or "/emr").lstrip("/") or "emr",
            )
        except Exception as exc:
            raise InfraError(f"cannot connect to Postgres: {exc}") from exc

    @property
    def ph(self) -> str:
        return self._ph

    def _sql(self, sql: str) -> str:
        return sql.replace("?", self._ph)

    def execute(self, sql: str, params: tuple = ()) -> int:
        with self._lock:
            self.metrics.incr("db_queries")
            cursor = self._conn.cursor()
            try:
                cursor.execute(self._sql(sql), tuple(params))
                return cursor.rowcount if cursor.rowcount is not None else 0
            finally:
                cursor.close()

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        with self._lock:
            self.metrics.incr("db_queries")
            cursor = self._conn.cursor()
            try:
                cursor.execute(self._sql(sql), tuple(params))
                columns = [col[0] for col in cursor.description]
                return [dict(zip(columns, row)) for row in cursor.fetchall()]
            finally:
                cursor.close()

    def query_one(self, sql: str, params: tuple = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def commit(self) -> None:
        with self._lock:
            self._conn.commit()
            self.metrics.incr("db_commits")

    def rollback(self) -> None:
        with self._lock:
            self._conn.rollback()
            self.metrics.incr("db_rollbacks")

    @contextmanager
    def transaction(self):
        with self._lock:
            self._tx_depth += 1
            try:
                yield self
            except Exception:
                self._tx_depth -= 1
                if self._tx_depth == 0:
                    self.rollback()
                raise
            else:
                self._tx_depth -= 1
                if self._tx_depth == 0:
                    self.commit()

    def init_schema(self) -> None:
        with self._lock:
            for statement in SQLITE_SCHEMA:
                self.execute(statement)
            self.commit()
            self.ensure_indexes()

    def ensure_indexes(self) -> list[str]:
        created = []
        with self._lock:
            for statement in STARTER_INDEXES:
                self.execute(statement)
                created.append(statement.split("EXISTS ")[1].split(" ON")[0])
            self.commit()
        return created

    def index_definitions(self) -> list[str]:
        if self.backend == "postgres":
            rows = self.query(
                "SELECT indexdef FROM pg_indexes WHERE schemaname = 'public'"
            )
            return [row["indexdef"] for row in rows]
        rows = self.query(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL"
        )
        return [row["sql"] for row in rows]

    def explain_timeline(self, patient_id: str) -> str:
        sql = (
            "SELECT id, observed_at FROM lab_observations "
            "WHERE patient_id = ? ORDER BY observed_at DESC, id DESC LIMIT 25"
        )
        if self.backend == "postgres":
            self.execute("SET enable_seqscan = off")
            rows = self.query("EXPLAIN " + sql, (patient_id,))
            return "\n".join(str(next(iter(row.values()))) for row in rows)
        rows = self.query("EXPLAIN QUERY PLAN " + sql, (patient_id,))
        return "\n".join(str(row.get("detail", row)) for row in rows)

    # -- writes ---------------------------------------------------------
    def insert_patient(self, patient: Patient) -> None:
        patient.validate()
        self.execute(
            "INSERT INTO patients (id, display_name, birth_year, sex_code, risk_score) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT (id) DO NOTHING"
            if self.backend == "postgres" else
            "INSERT OR IGNORE INTO patients (id, display_name, birth_year, sex_code, risk_score) "
            "VALUES (?, ?, ?, ?, ?)",
            (patient.id, patient.display_name, patient.birth_year,
             patient.sex_code, patient.risk_score),
        )

    def insert_ward(self, ward: Ward) -> None:
        ward.validate()
        verb = "INSERT INTO" if self.backend == "postgres" else "INSERT OR IGNORE INTO"
        suffix = " ON CONFLICT (id) DO NOTHING" if self.backend == "postgres" else ""
        self.execute(
            f"{verb} wards (id, name, capacity) VALUES (?, ?, ?){suffix}",
            (ward.id, ward.name, ward.capacity),
        )

    def insert_bed(self, bed: Bed) -> None:
        verb = "INSERT INTO" if self.backend == "postgres" else "INSERT OR IGNORE INTO"
        suffix = " ON CONFLICT (id) DO NOTHING" if self.backend == "postgres" else ""
        self.execute(
            f"{verb} beds (id, ward_id, label, occupied_by) VALUES (?, ?, ?, ?){suffix}",
            (bed.id, bed.ward_id, bed.label, bed.occupied_by),
        )

    def insert_encounter(self, encounter: Encounter) -> None:
        encounter.validate()
        verb = "INSERT INTO" if self.backend == "postgres" else "INSERT OR IGNORE INTO"
        suffix = " ON CONFLICT (id) DO NOTHING" if self.backend == "postgres" else ""
        self.execute(
            f"{verb} encounters (id, patient_id, ward_id, kind, admitted_at, "
            f"discharged_at, acuity) VALUES (?, ?, ?, ?, ?, ?, ?){suffix}",
            (encounter.id, encounter.patient_id, encounter.ward_id, encounter.kind,
             encounter.admitted_at, encounter.discharged_at, encounter.acuity),
        )

    def insert_lab(self, lab: LabObservation) -> None:
        lab.validate()
        self.execute(
            "INSERT INTO lab_observations (id, patient_id, encounter_id, code, value, "
            "unit, observed_at, critical, idempotency_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (lab.id, lab.patient_id, lab.encounter_id, lab.code, lab.value, lab.unit,
             lab.observed_at, lab.critical, lab.idempotency_key or None),
        )

    def insert_order(self, order: MedicationOrder) -> None:
        order.validate()
        self.execute(
            "INSERT INTO medication_orders (id, patient_id, encounter_id, drug_code, "
            "dose_mg, ordered_at, status, idempotency_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (order.id, order.patient_id, order.encounter_id, order.drug_code,
             order.dose_mg, order.ordered_at, order.status,
             order.idempotency_key or None),
        )

    def insert_alert(self, alert: Alert) -> bool:
        alert.validate()
        existing = None
        if alert.dedupe_key:
            existing = self.query_one(
                "SELECT id FROM alerts WHERE dedupe_key = ?", (alert.dedupe_key,)
            )
        if existing:
            return False
        self.execute(
            "INSERT INTO alerts (id, patient_id, kind, severity, message, created_at, "
            "acknowledged, dedupe_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (alert.id, alert.patient_id, alert.kind, alert.severity, alert.message,
             alert.created_at, alert.acknowledged, alert.dedupe_key or None),
        )
        return True

    # -- reads ----------------------------------------------------------
    def get_patient(self, patient_id: str) -> dict | None:
        return self.query_one("SELECT * FROM patients WHERE id = ?", (patient_id,))

    def list_patients(self, limit: int = 100) -> list[dict]:
        return self.query("SELECT * FROM patients ORDER BY id LIMIT ?", (limit,))

    def encounters_for_patient(self, patient_id: str) -> list[dict]:
        return self.query(
            "SELECT * FROM encounters WHERE patient_id = ? ORDER BY admitted_at DESC, id DESC",
            (patient_id,),
        )

    def labs_for_encounter(self, encounter_id: str) -> list[dict]:
        return self.query(
            "SELECT * FROM lab_observations WHERE encounter_id = ? "
            "ORDER BY observed_at DESC, id DESC",
            (encounter_id,),
        )

    def orders_for_encounter(self, encounter_id: str) -> list[dict]:
        return self.query(
            "SELECT * FROM medication_orders WHERE encounter_id = ? "
            "ORDER BY ordered_at DESC, id DESC",
            (encounter_id,),
        )

    def labs_for_patient(self, patient_id: str) -> list[dict]:
        return self.query(
            "SELECT * FROM lab_observations WHERE patient_id = ? "
            "ORDER BY observed_at DESC, id DESC",
            (patient_id,),
        )

    def orders_for_patient(self, patient_id: str, status: str | None = None) -> list[dict]:
        if status:
            return self.query(
                "SELECT * FROM medication_orders WHERE patient_id = ? AND status = ? "
                "ORDER BY ordered_at DESC, id DESC",
                (patient_id, status),
            )
        return self.query(
            "SELECT * FROM medication_orders WHERE patient_id = ? "
            "ORDER BY ordered_at DESC, id DESC",
            (patient_id,),
        )

    def alerts_for_patient(self, patient_id: str) -> list[dict]:
        return self.query(
            "SELECT * FROM alerts WHERE patient_id = ? ORDER BY created_at DESC, id DESC",
            (patient_id,),
        )

    def existing_lab_keys(self, keys: list[str]) -> set[str]:
        if not keys:
            return set()
        placeholders = ", ".join(["?"] * len(keys))
        rows = self.query(
            f"SELECT idempotency_key FROM lab_observations "
            f"WHERE idempotency_key IN ({placeholders})",
            tuple(keys),
        )
        return {row["idempotency_key"] for row in rows}

    def count(self, table: str, where: str = "", params: tuple = ()) -> int:
        if table not in ("patients", "encounters", "lab_observations",
                         "medication_orders", "alerts", "beds", "admissions", "wards"):
            raise InfraError(f"count not allowed for table {table}")
        sql = f"SELECT COUNT(*) AS n FROM {table}"
        if where:
            sql += f" WHERE {where}"
        row = self.query_one(sql, params)
        return int(row["n"]) if row else 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()
