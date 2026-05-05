"""
setup_db.py  —  Run this ONCE to create tables and import your CSV data
Usage:  python setup_db.py
"""

import os, csv, time, psycopg2
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

DATA_DIR = Path(os.getenv("DATA_DIR", "./data"))

DB_CONFIG = {
    "host":     os.getenv("DB_HOST",     "localhost"),
    "port":     os.getenv("DB_PORT",     "5432"),
    "dbname":   os.getenv("DB_NAME",     "medrecord"),
    "user":     os.getenv("DB_USER",     "postgres"),
    "password": os.getenv("DB_PASSWORD", ""),
}

# ── SQL: create tables ────────────────────────────────────────────────────────
CREATE_TABLES = """
CREATE TABLE IF NOT EXISTS patients (
    patient_id        TEXT PRIMARY KEY,
    name              TEXT,
    dob               DATE,
    gender            CHAR(1),
    phone             TEXT,
    address           TEXT,
    insurance         TEXT,
    emergency_contact TEXT,
    created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS visits (
    visit_id       TEXT PRIMARY KEY,
    patient_id     TEXT REFERENCES patients(patient_id),
    visit_date     DATE,
    provider       TEXT,
    diagnosis      TEXT,
    procedure      TEXT,
    prescription   TEXT,
    billing_amount NUMERIC(12,2),
    status         TEXT,
    created_at     TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS clinical (
    record_id     TEXT PRIMARY KEY,
    patient_id    TEXT REFERENCES patients(patient_id),
    visit_id      TEXT REFERENCES visits(visit_id),
    date_recorded DATE,
    vitals_bp     TEXT,
    vitals_temp   NUMERIC(5,2),
    allergies     TEXT,
    med_history   TEXT,
    lab_results   TEXT,
    immunizations TEXT,
    created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS doctors (
    doctor_id      TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    specialty      TEXT,
    license_number TEXT UNIQUE,
    phone          TEXT,
    email          TEXT,
    department     TEXT,
    qualifications TEXT,
    created_at     TIMESTAMPTZ DEFAULT NOW()
);

-- indexes for fast lookups and search
CREATE INDEX IF NOT EXISTS idx_visits_patient    ON visits(patient_id);
CREATE INDEX IF NOT EXISTS idx_clinical_patient  ON clinical(patient_id);
CREATE INDEX IF NOT EXISTS idx_clinical_visit    ON clinical(visit_id);
CREATE INDEX IF NOT EXISTS idx_visits_date       ON visits(visit_date);
CREATE INDEX IF NOT EXISTS idx_patients_name     ON patients USING gin(to_tsvector('english', name));
CREATE INDEX IF NOT EXISTS idx_visits_diagnosis  ON visits USING gin(to_tsvector('english', coalesce(diagnosis,'')));
CREATE INDEX IF NOT EXISTS idx_visits_status     ON visits(status);
CREATE INDEX IF NOT EXISTS idx_visits_billing    ON visits(billing_amount);
CREATE INDEX IF NOT EXISTS idx_doctors_name      ON doctors USING gin(to_tsvector('english', name));
CREATE INDEX IF NOT EXISTS idx_doctors_specialty ON doctors(specialty);
CREATE INDEX IF NOT EXISTS idx_doctors_dept      ON doctors(department);
"""

def load_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))

def safe_date(val):
    return val if val and val.strip() else None

def safe_num(val):
    try: return float(val)
    except: return None

def run():
    print("🔌 Connecting to PostgreSQL...")
    # Retry loop — important inside Docker where DB may still be starting
    conn = None
    for attempt in range(1, 11):
        try:
            conn = psycopg2.connect(**DB_CONFIG)
            print(f"   Connected on attempt {attempt}")
            break
        except psycopg2.OperationalError as e:
            print(f"   Attempt {attempt}/10 — waiting for DB... ({e})")
            if attempt == 10:
                raise
            time.sleep(3)
    conn.autocommit = False
    cur = conn.cursor()

    print("🏗️  Creating tables and indexes...")
    cur.execute(CREATE_TABLES)
    conn.commit()
    print("✅ Tables ready.\n")

    # ── patients ──────────────────────────────────────────────────────────────
    patients = load_csv(DATA_DIR / "synthetic_patients_10k.csv")
    print(f"📥 Importing {len(patients):,} patients...")
    t0 = time.time()
    inserted = 0
    for p in patients:
        cur.execute("""
            INSERT INTO patients (patient_id, name, dob, gender, phone, address, insurance, emergency_contact)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (patient_id) DO NOTHING
        """, (p["patient_id"], p["name"], safe_date(p["dob"]), p.get("gender",""),
              p.get("phone",""), p.get("address",""), p.get("insurance",""), p.get("emergency_contact","")))
        inserted += cur.rowcount
    conn.commit()
    print(f"   ✅ {inserted:,} patients inserted in {round(time.time()-t0,1)}s\n")

    # ── visits ────────────────────────────────────────────────────────────────
    visits = load_csv(DATA_DIR / "synthetic_visits_10k.csv")
    print(f"📥 Importing {len(visits):,} visits...")
    t0 = time.time()
    inserted = 0
    for v in visits:
        cur.execute("""
            INSERT INTO visits (visit_id, patient_id, visit_date, provider, diagnosis, procedure, prescription, billing_amount, status)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (visit_id) DO NOTHING
        """, (v["visit_id"], v["patient_id"], safe_date(v["visit_date"]), v.get("provider",""),
              v.get("diagnosis",""), v.get("procedure",""), v.get("prescription",""),
              safe_num(v.get("billing_amount","")), v.get("status","")))
        inserted += cur.rowcount
    conn.commit()
    print(f"   ✅ {inserted:,} visits inserted in {round(time.time()-t0,1)}s\n")

    # ── clinical ──────────────────────────────────────────────────────────────
    clinical = load_csv(DATA_DIR / "synthetic_clinical_10k.csv")
    print(f"📥 Importing {len(clinical):,} clinical records...")
    t0 = time.time()
    inserted = 0
    for c in clinical:
        cur.execute("""
            INSERT INTO clinical (record_id, patient_id, visit_id, date_recorded, vitals_bp, vitals_temp, allergies, med_history, lab_results, immunizations)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (record_id) DO NOTHING
        """, (c["record_id"], c["patient_id"], c["visit_id"], safe_date(c["date_recorded"]),
              c.get("vitals_bp",""), safe_num(c.get("vitals_temp","")),
              c.get("allergies",""), c.get("med_history",""),
              c.get("lab_results",""), c.get("immunizations","")))
        inserted += cur.rowcount
    conn.commit()
    print(f"   ✅ {inserted:,} clinical records inserted in {round(time.time()-t0,1)}s\n")

    # ── doctors ───────────────────────────────────────────────────────────────
    doctors_path = DATA_DIR / "synthetic_doctors.csv"
    if doctors_path.exists():
        doctors = load_csv(doctors_path)
        print(f"📥 Importing {len(doctors):,} doctors...")
        t0 = time.time()
        inserted = 0
        for d in doctors:
            cur.execute("""
                INSERT INTO doctors (doctor_id, name, specialty, license_number, phone, email, department, qualifications)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (doctor_id) DO NOTHING
            """, (d["doctor_id"], d["name"], d.get("specialty",""), d.get("license_number") or None,
                  d.get("phone",""), d.get("email",""), d.get("department",""), d.get("qualifications","")))
            inserted += cur.rowcount
        conn.commit()
        print(f"   ✅ {inserted:,} doctors inserted in {round(time.time()-t0,1)}s\n")
    else:
        print("⚠️  data/synthetic_doctors.csv not found — skipping doctors import.\n")

    cur.close()
    conn.close()
    print("🎉 Database setup complete! You can now start the API with:")
    print("   uvicorn main:app --reload\n")

if __name__ == "__main__":
    run()
