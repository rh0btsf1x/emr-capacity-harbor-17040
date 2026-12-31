-- Synthetic EMR schema. All rows are generated; no real patient data.
CREATE TABLE IF NOT EXISTS patients (
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    birth_year INTEGER NOT NULL,
    sex_code TEXT NOT NULL,
    risk_score DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS wards (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    capacity INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS beds (
    id TEXT PRIMARY KEY,
    ward_id TEXT NOT NULL REFERENCES wards(id),
    label TEXT NOT NULL,
    occupied_by TEXT
);

CREATE TABLE IF NOT EXISTS encounters (
    id TEXT PRIMARY KEY,
    patient_id TEXT NOT NULL REFERENCES patients(id),
    ward_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    admitted_at BIGINT NOT NULL,
    discharged_at BIGINT,
    acuity INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS lab_observations (
    id TEXT NOT NULL,
    patient_id TEXT NOT NULL,
    encounter_id TEXT NOT NULL,
    code TEXT NOT NULL,
    value DOUBLE PRECISION NOT NULL,
    unit TEXT NOT NULL,
    observed_at BIGINT NOT NULL,
    critical INTEGER NOT NULL DEFAULT 0,
    idempotency_key TEXT,
    PRIMARY KEY (id, observed_at)
) PARTITION BY RANGE (observed_at);

CREATE TABLE IF NOT EXISTS lab_observations_2025 PARTITION OF lab_observations
    FOR VALUES FROM (1735689600) TO (1767225600);
CREATE TABLE IF NOT EXISTS lab_observations_2026 PARTITION OF lab_observations
    FOR VALUES FROM (1767225600) TO (1798761600);
CREATE TABLE IF NOT EXISTS lab_observations_default PARTITION OF lab_observations DEFAULT;

CREATE UNIQUE INDEX IF NOT EXISTS uq_lab_idempotency
    ON lab_observations (idempotency_key, observed_at);

CREATE TABLE IF NOT EXISTS medication_orders (
    id TEXT PRIMARY KEY,
    patient_id TEXT NOT NULL,
    encounter_id TEXT NOT NULL,
    drug_code TEXT NOT NULL,
    dose_mg DOUBLE PRECISION NOT NULL,
    ordered_at BIGINT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    idempotency_key TEXT UNIQUE
);

CREATE TABLE IF NOT EXISTS alerts (
    id TEXT PRIMARY KEY,
    patient_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    severity TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at BIGINT NOT NULL,
    acknowledged INTEGER NOT NULL DEFAULT 0,
    dedupe_key TEXT UNIQUE
);

CREATE TABLE IF NOT EXISTS admissions (
    id TEXT PRIMARY KEY,
    patient_id TEXT NOT NULL,
    ward_id TEXT NOT NULL,
    bed_id TEXT NOT NULL,
    admitted_at BIGINT NOT NULL,
    status TEXT NOT NULL DEFAULT 'admitted'
);

-- Starter indexes only: single-column, none serves patient+time reads.
CREATE INDEX IF NOT EXISTS idx_lab_code ON lab_observations(code);
CREATE INDEX IF NOT EXISTS idx_order_drug ON medication_orders(drug_code);
CREATE INDEX IF NOT EXISTS idx_encounter_ward ON encounters(ward_id);
CREATE INDEX IF NOT EXISTS idx_bed_ward ON beds(ward_id);
CREATE INDEX IF NOT EXISTS idx_alert_severity ON alerts(severity);
