-- Deterministic synthetic seed rows (generated identifiers only).
INSERT INTO wards (id, name, capacity) VALUES
    ('WARD-A', 'Synthetic Ward A', 24),
    ('WARD-B', 'Synthetic Ward B', 18),
    ('WARD-ED', 'Synthetic Emergency Department', 30)
ON CONFLICT (id) DO NOTHING;

INSERT INTO beds (id, ward_id, label)
SELECT 'WARD-A-BED-' || lpad(g::text, 2, '0'), 'WARD-A', 'Bed ' || lpad(g::text, 2, '0')
FROM generate_series(1, 24) AS g
ON CONFLICT (id) DO NOTHING;

INSERT INTO beds (id, ward_id, label)
SELECT 'WARD-B-BED-' || lpad(g::text, 2, '0'), 'WARD-B', 'Bed ' || lpad(g::text, 2, '0')
FROM generate_series(1, 18) AS g
ON CONFLICT (id) DO NOTHING;

INSERT INTO beds (id, ward_id, label)
SELECT 'WARD-ED-BED-' || lpad(g::text, 2, '0'), 'WARD-ED', 'Bed ' || lpad(g::text, 2, '0')
FROM generate_series(1, 30) AS g
ON CONFLICT (id) DO NOTHING;

INSERT INTO patients (id, display_name, birth_year, sex_code, risk_score)
SELECT 'SYN-P-' || lpad(g::text, 4, '0'),
       'Synthetic Patient ' || lpad(g::text, 4, '0'),
       1940 + (g % 70),
       CASE WHEN g % 3 = 0 THEN 'F' WHEN g % 3 = 1 THEN 'M' ELSE 'X' END,
       (g % 100) / 100.0
FROM generate_series(1, 40) AS g
ON CONFLICT (id) DO NOTHING;

INSERT INTO encounters (id, patient_id, ward_id, kind, admitted_at, discharged_at, acuity)
SELECT 'SYN-E-' || lpad(p::text, 4, '0') || '-' || lpad(e::text, 3, '0'),
       'SYN-P-' || lpad(p::text, 4, '0'),
       CASE WHEN e % 3 = 0 THEN 'WARD-A' WHEN e % 3 = 1 THEN 'WARD-B' ELSE 'WARD-ED' END,
       CASE WHEN e % 4 = 0 THEN 'icu' WHEN e % 4 = 1 THEN 'inpatient'
            WHEN e % 4 = 2 THEN 'ed' ELSE 'observation' END,
       1735689600 + e * 86400 + p * 3600,
       1735689600 + e * 86400 + p * 3600 + 86400,
       1 + (e % 5)
FROM generate_series(1, 40) AS p, generate_series(1, 8) AS e
ON CONFLICT (id) DO NOTHING;

INSERT INTO lab_observations
    (id, patient_id, encounter_id, code, value, unit, observed_at, critical, idempotency_key)
SELECT 'SYN-L-' || lpad(p::text, 4, '0') || '-' || lpad(n::text, 3, '0'),
       'SYN-P-' || lpad(p::text, 4, '0'),
       'SYN-E-' || lpad(p::text, 4, '0') || '-001',
       (ARRAY['K','NA','GLU','HGB','WBC','CRE','TROPONIN','LACTATE'])[1 + (n % 8)],
       1.0 + (n % 50) / 10.0,
       'unit',
       1735689600 + n * 3600 + p * 60,
       0,
       'seed-sql-lab-' || p::text || '-' || n::text
FROM generate_series(1, 40) AS p, generate_series(1, 40) AS n
ON CONFLICT DO NOTHING;
