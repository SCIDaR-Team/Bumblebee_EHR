"""
MedRecord REST API  —  PostgreSQL Edition
==========================================
Start:  uvicorn main:app --reload
Open:   http://localhost:8000
Docs:   http://localhost:8000/docs
"""

import os, json, time
from contextlib import contextmanager
from typing import Optional

import psycopg2
import psycopg2.extras
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from dotenv import load_dotenv

load_dotenv()

DB_CONFIG = {
    "host":     os.getenv("DB_HOST",     "localhost"),
    "port":     os.getenv("DB_PORT",     "5432"),
    "dbname":   os.getenv("DB_NAME",     "medrecord"),
    "user":     os.getenv("DB_USER",     "postgres"),
    "password": os.getenv("DB_PASSWORD", ""),
}

app = FastAPI(
    title="MedRecord API",
    description="Patient, Visit & Clinical record lookup with full search and analytics. Powered by PostgreSQL.",
    version="2.0.0",
)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# ── db helpers ────────────────────────────────────────────────────────────────
@contextmanager
def get_db():
    conn = psycopg2.connect(**DB_CONFIG, cursor_factory=psycopg2.extras.RealDictCursor)
    try:
        yield conn
    finally:
        conn.close()

def q(conn, sql, params=None):
    cur = conn.cursor()
    cur.execute(sql, params or [])
    return cur.fetchall()

def q1(conn, sql, params=None):
    cur = conn.cursor()
    cur.execute(sql, params or [])
    return cur.fetchone()

def id_type(id_: str):
    u = id_.strip().upper()
    if u.startswith("P"): return "patient"
    if u.startswith("V"): return "visit"
    if u.startswith("R"): return "record"
    return "unknown"

def row(r):
    """Convert RealDictRow to plain dict, dates to strings."""
    if r is None: return None
    d = dict(r)
    for k, v in d.items():
        if hasattr(v, "isoformat"):
            d[k] = v.isoformat()
        elif hasattr(v, "__float__"):
            d[k] = float(v)
    return d

def rows(rs):
    return [row(r) for r in rs]

def make_response(id_, patient, visits, clinical):
    return {
        "query":    {"id": id_.upper(), "type": id_type(id_)},
        "patient":  patient,
        "visits":   visits,
        "clinical": clinical,
        "meta": {
            "total_records":  (1 if patient else 0) + len(visits) + len(clinical),
            "visit_count":    len(visits),
            "clinical_count": len(clinical),
        },
    }

# ── system routes ─────────────────────────────────────────────────────────────
@app.get("/health", tags=["System"])
def health():
    """Database connection health check."""
    try:
        with get_db() as conn:
            counts = {
                "patients": q1(conn, "SELECT COUNT(*) AS n FROM patients")["n"],
                "visits":   q1(conn, "SELECT COUNT(*) AS n FROM visits")["n"],
                "clinical": q1(conn, "SELECT COUNT(*) AS n FROM clinical")["n"],
            }
        return {"status": "ok", "database": "connected", "counts": counts}
    except Exception as e:
        raise HTTPException(503, f"Database unavailable: {e}")


# ── lookup routes ─────────────────────────────────────────────────────────────
@app.get("/lookup/{record_id}", tags=["Lookup"])
def lookup(record_id: str):
    """Universal lookup — P##### patient · V##### visit · R##### clinical record."""
    id_ = record_id.strip().upper()
    t   = id_type(id_)

    try:
        with get_db() as conn:
            patient, visits, clinical = None, [], []

            if t == "patient":
                patient  = row(q1(conn, "SELECT * FROM patients WHERE patient_id=%s", [id_]))
                visits   = rows(q(conn, "SELECT * FROM visits   WHERE patient_id=%s ORDER BY visit_date DESC", [id_]))
                clinical = rows(q(conn, "SELECT * FROM clinical WHERE patient_id=%s ORDER BY date_recorded DESC", [id_]))

            elif t == "visit":
                v = q1(conn, "SELECT * FROM visits WHERE visit_id=%s", [id_])
                if v:
                    patient  = row(q1(conn, "SELECT * FROM patients WHERE patient_id=%s", [v["patient_id"]]))
                    visits   = [row(v)]
                    clinical = rows(q(conn, "SELECT * FROM clinical WHERE visit_id=%s", [id_]))

            elif t == "record":
                c = q1(conn, "SELECT * FROM clinical WHERE record_id=%s", [id_])
                if c:
                    patient  = row(q1(conn, "SELECT * FROM patients WHERE patient_id=%s", [c["patient_id"]]))
                    visits   = rows(q(conn, "SELECT * FROM visits WHERE patient_id=%s ORDER BY visit_date DESC", [c["patient_id"]]))
                    clinical = [row(c)]

            else:
                raise HTTPException(400, f"Unknown ID format '{id_}'. Use P#####, V#####, or R#####.")

            if not patient and not visits and not clinical:
                raise HTTPException(404, f"No records found for '{id_}'.")

            return make_response(id_, patient, visits, clinical)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/patient/{patient_id}", tags=["Lookup"])
def get_patient(patient_id: str):
    """Patient profile only."""
    id_ = patient_id.strip().upper()
    with get_db() as conn:
        p = q1(conn, "SELECT * FROM patients WHERE patient_id=%s", [id_])
    if not p:
        raise HTTPException(404, f"Patient '{id_}' not found.")
    return {"query": {"id": id_, "type": "patient"}, "patient": row(p)}


@app.get("/visit/{visit_id}", tags=["Lookup"])
def get_visit(visit_id: str):
    """Single visit + linked patient + clinical records."""
    id_ = visit_id.strip().upper()
    with get_db() as conn:
        v = q1(conn, "SELECT * FROM visits WHERE visit_id=%s", [id_])
        if not v:
            raise HTTPException(404, f"Visit '{id_}' not found.")
        patient  = row(q1(conn, "SELECT * FROM patients WHERE patient_id=%s", [v["patient_id"]]))
        clinical = rows(q(conn, "SELECT * FROM clinical WHERE visit_id=%s", [id_]))
    return make_response(id_, patient, [row(v)], clinical)


@app.get("/record/{record_id}", tags=["Lookup"])
def get_record(record_id: str):
    """Single clinical record + linked patient + all their visits."""
    id_ = record_id.strip().upper()
    with get_db() as conn:
        c = q1(conn, "SELECT * FROM clinical WHERE record_id=%s", [id_])
        if not c:
            raise HTTPException(404, f"Clinical record '{id_}' not found.")
        patient = row(q1(conn, "SELECT * FROM patients WHERE patient_id=%s", [c["patient_id"]]))
        visits  = rows(q(conn, "SELECT * FROM visits WHERE patient_id=%s ORDER BY visit_date DESC", [c["patient_id"]]))
    return make_response(id_, patient, visits, [row(c)])


# ── search routes ─────────────────────────────────────────────────────────────
@app.get("/search/patients", tags=["Search"])
def search_patients(
    name:      Optional[str] = Query(None, description="Patient name (partial match)"),
    gender:    Optional[str] = Query(None, description="M or F"),
    insurance: Optional[str] = Query(None, description="Insurance provider"),
    dob_from:  Optional[str] = Query(None, description="DOB from (YYYY-MM-DD)"),
    dob_to:    Optional[str] = Query(None, description="DOB to   (YYYY-MM-DD)"),
    limit:     int           = Query(50,   description="Max results (default 50)"),
    offset:    int           = Query(0,    description="Pagination offset"),
):
    """Search patients by name, gender, insurance, or date of birth range."""
    sql    = "SELECT * FROM patients WHERE 1=1"
    params = []
    if name:      sql += " AND name ILIKE %s";            params.append(f"%{name}%")
    if gender:    sql += " AND gender = %s";              params.append(gender.upper())
    if insurance: sql += " AND insurance ILIKE %s";       params.append(f"%{insurance}%")
    if dob_from:  sql += " AND dob >= %s";                params.append(dob_from)
    if dob_to:    sql += " AND dob <= %s";                params.append(dob_to)
    sql += " ORDER BY name LIMIT %s OFFSET %s"
    params += [limit, offset]

    with get_db() as conn:
        results = rows(q(conn, sql, params))
        total   = q1(conn, "SELECT COUNT(*) AS n FROM patients WHERE 1=1" +
                    (" AND name ILIKE %s" if name else "") +
                    (" AND gender = %s" if gender else "") +
                    (" AND insurance ILIKE %s" if insurance else "") +
                    (" AND dob >= %s" if dob_from else "") +
                    (" AND dob <= %s" if dob_to else ""),
                    [p for p in params[:-2]])["n"]

    return {"results": results, "total": total, "limit": limit, "offset": offset}


@app.get("/search/visits", tags=["Search"])
def search_visits(
    diagnosis:    Optional[str] = Query(None, description="Diagnosis keyword"),
    provider:     Optional[str] = Query(None, description="Doctor / provider name"),
    status:       Optional[str] = Query(None, description="Paid / Pending / Insurance"),
    date_from:    Optional[str] = Query(None, description="Visit date from (YYYY-MM-DD)"),
    date_to:      Optional[str] = Query(None, description="Visit date to   (YYYY-MM-DD)"),
    billing_min:  Optional[float] = Query(None, description="Min billing amount"),
    billing_max:  Optional[float] = Query(None, description="Max billing amount"),
    limit:        int = Query(50),
    offset:       int = Query(0),
):
    """Search visits by diagnosis, provider, status, date range, or billing amount."""
    sql, params = "SELECT v.*, p.name as patient_name FROM visits v JOIN patients p USING(patient_id) WHERE 1=1", []
    if diagnosis:   sql += " AND v.diagnosis ILIKE %s";      params.append(f"%{diagnosis}%")
    if provider:    sql += " AND v.provider ILIKE %s";       params.append(f"%{provider}%")
    if status:      sql += " AND v.status ILIKE %s";         params.append(f"%{status}%")
    if date_from:   sql += " AND v.visit_date >= %s";        params.append(date_from)
    if date_to:     sql += " AND v.visit_date <= %s";        params.append(date_to)
    if billing_min: sql += " AND v.billing_amount >= %s";    params.append(billing_min)
    if billing_max: sql += " AND v.billing_amount <= %s";    params.append(billing_max)
    sql += " ORDER BY v.visit_date DESC LIMIT %s OFFSET %s"; params += [limit, offset]

    with get_db() as conn:
        results = rows(q(conn, sql, params))
    return {"results": results, "count": len(results), "limit": limit, "offset": offset}


# ── analytics routes ──────────────────────────────────────────────────────────
@app.get("/analytics/overview", tags=["Analytics"])
def analytics_overview():
    """High-level summary stats across all datasets."""
    with get_db() as conn:
        totals = {
            "patients": q1(conn, "SELECT COUNT(*) AS n FROM patients")["n"],
            "visits":   q1(conn, "SELECT COUNT(*) AS n FROM visits")["n"],
            "clinical": q1(conn, "SELECT COUNT(*) AS n FROM clinical")["n"],
        }
        billing = q1(conn, """
            SELECT
                ROUND(SUM(billing_amount)::numeric, 2)  AS total_billed,
                ROUND(AVG(billing_amount)::numeric, 2)  AS avg_per_visit,
                ROUND(MAX(billing_amount)::numeric, 2)  AS max_visit,
                ROUND(MIN(billing_amount)::numeric, 2)  AS min_visit
            FROM visits
        """)
        gender = rows(q(conn, "SELECT gender, COUNT(*) AS count FROM patients GROUP BY gender ORDER BY count DESC"))
        insurance = rows(q(conn, "SELECT insurance, COUNT(*) AS count FROM patients GROUP BY insurance ORDER BY count DESC LIMIT 10"))
        status = rows(q(conn, "SELECT status, COUNT(*) AS count, ROUND(SUM(billing_amount)::numeric,2) AS total FROM visits GROUP BY status ORDER BY count DESC"))

    return {
        "totals":    dict(totals),
        "billing":   row(billing),
        "gender_breakdown":    gender,
        "insurance_breakdown": insurance,
        "visit_status_breakdown": status,
    }


@app.get("/analytics/diagnoses", tags=["Analytics"])
def analytics_diagnoses(limit: int = Query(20, description="Top N diagnoses")):
    """Top diagnoses by visit count and total billing."""
    with get_db() as conn:
        results = rows(q(conn, """
            SELECT
                diagnosis,
                COUNT(*)                                  AS visit_count,
                ROUND(SUM(billing_amount)::numeric, 2)    AS total_billed,
                ROUND(AVG(billing_amount)::numeric, 2)    AS avg_billed
            FROM visits
            WHERE diagnosis IS NOT NULL AND diagnosis != ''
            GROUP BY diagnosis
            ORDER BY visit_count DESC
            LIMIT %s
        """, [limit]))
    return {"diagnoses": results}


@app.get("/analytics/billing", tags=["Analytics"])
def analytics_billing():
    """Billing breakdown by status, provider, and monthly trend."""
    with get_db() as conn:
        by_status = rows(q(conn, """
            SELECT status,
                COUNT(*) AS visits,
                ROUND(SUM(billing_amount)::numeric,2) AS total,
                ROUND(AVG(billing_amount)::numeric,2) AS average
            FROM visits GROUP BY status ORDER BY total DESC
        """))
        by_provider = rows(q(conn, """
            SELECT provider,
                COUNT(*) AS visits,
                ROUND(SUM(billing_amount)::numeric,2) AS total,
                ROUND(AVG(billing_amount)::numeric,2) AS average
            FROM visits GROUP BY provider ORDER BY total DESC LIMIT 10
        """))
        monthly = rows(q(conn, """
            SELECT
                TO_CHAR(visit_date,'YYYY-MM') AS month,
                COUNT(*) AS visits,
                ROUND(SUM(billing_amount)::numeric,2) AS total
            FROM visits
            WHERE visit_date IS NOT NULL
            GROUP BY month ORDER BY month
        """))
    return {"by_status": by_status, "by_provider": by_provider, "monthly_trend": monthly}


@app.get("/analytics/patients", tags=["Analytics"])
def analytics_patients():
    """Patient demographics and activity stats."""
    with get_db() as conn:
        age_groups = rows(q(conn, """
            SELECT
                CASE
                    WHEN age < 5   THEN '0-4'
                    WHEN age < 13  THEN '5-12'
                    WHEN age < 18  THEN '13-17'
                    WHEN age < 35  THEN '18-34'
                    WHEN age < 60  THEN '35-59'
                    ELSE '60+'
                END AS age_group,
                COUNT(*) AS count
            FROM (
                SELECT EXTRACT(YEAR FROM AGE(NOW(), dob))::int AS age FROM patients WHERE dob IS NOT NULL
            ) ages
            GROUP BY age_group ORDER BY age_group
        """))
        top_patients = rows(q(conn, """
            SELECT p.patient_id, p.name, COUNT(v.visit_id) AS visit_count,
                ROUND(SUM(v.billing_amount)::numeric,2) AS total_billed
            FROM patients p
            JOIN visits v USING(patient_id)
            GROUP BY p.patient_id, p.name
            ORDER BY visit_count DESC LIMIT 10
        """))
        avg_visits = q1(conn, """
            SELECT ROUND(AVG(cnt)::numeric,2) AS avg_visits_per_patient
            FROM (SELECT COUNT(*) AS cnt FROM visits GROUP BY patient_id) t
        """)
    return {
        "age_groups":             age_groups,
        "top_patients_by_visits": top_patients,
        "avg_visits_per_patient": row(avg_visits),
    }


@app.get("/analytics/clinical", tags=["Analytics"])
def analytics_clinical():
    """Clinical data summary — vitals, allergies, common conditions."""
    with get_db() as conn:
        allergies = rows(q(conn, """
            SELECT allergies, COUNT(*) AS count
            FROM clinical
            WHERE allergies IS NOT NULL AND allergies != ''
            GROUP BY allergies ORDER BY count DESC LIMIT 15
        """))
        conditions = rows(q(conn, """
            SELECT med_history, COUNT(*) AS count
            FROM clinical
            WHERE med_history IS NOT NULL AND med_history != ''
            GROUP BY med_history ORDER BY count DESC LIMIT 15
        """))
        vitals = q1(conn, """
            SELECT
                ROUND(AVG(vitals_temp)::numeric,2) AS avg_temp,
                ROUND(MAX(vitals_temp)::numeric,2) AS max_temp,
                ROUND(MIN(vitals_temp)::numeric,2) AS min_temp
            FROM clinical WHERE vitals_temp IS NOT NULL
        """)
        immunization = rows(q(conn, """
            SELECT immunizations, COUNT(*) AS count
            FROM clinical
            WHERE immunizations IS NOT NULL AND immunizations != ''
            GROUP BY immunizations ORDER BY count DESC LIMIT 10
        """))
    return {
        "top_allergies":        allergies,
        "top_conditions":       conditions,
        "vitals_temperature":   row(vitals),
        "immunization_status":  immunization,
    }


# ── browser UI ────────────────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def home():
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MedRecord API</title>
<style>
  @import url('https://fonts.googleapis.com/css2?family=Space+Mono:wght@400;700&family=Outfit:wght@400;600;700&display=swap');
  *{box-sizing:border-box;margin:0;padding:0}
  body{background:#0a0f1e;color:#e2eaf6;font-family:'Outfit',sans-serif;min-height:100vh;padding-bottom:60px}
  header{border-bottom:1px solid #1e2d4a;padding:14px 32px;display:flex;align-items:center;gap:12px;position:sticky;top:0;background:#0a0f1e;z-index:10}
  .logo{width:36px;height:36px;background:#00c9a720;border:1px solid #00c9a740;border-radius:8px;display:flex;align-items:center;justify-content:center;font-size:18px}
  .title{font-size:15px;font-weight:700}.sub{font-size:11px;color:#6b83a8;font-family:'Space Mono'}
  .stats{margin-left:auto;display:flex;gap:20px}
  .sv{color:#00c9a7;font-size:14px;font-weight:700;font-family:'Space Mono';text-align:right}
  .sl{color:#6b83a8;font-size:10px;letter-spacing:1px}
  main{max-width:900px;margin:0 auto;padding:32px 24px 0}
  .hint{color:#6b83a8;font-size:11px;font-family:'Space Mono';letter-spacing:1.2px;margin-bottom:10px}
  .row{display:flex;gap:10px;margin-bottom:12px}
  input,select{background:#0f1829;border:1px solid #1e2d4a;border-radius:10px;padding:12px 14px;color:#e2eaf6;font-size:14px;font-family:'Space Mono';outline:none;transition:border-color .2s}
  input:focus,select:focus{border-color:#00c9a7}
  input.main-in{flex:1;font-size:15px}
  select{font-family:'Outfit';cursor:pointer}
  .btn{padding:0 26px;background:#00c9a7;color:#0a0f1e;border:none;border-radius:10px;font-size:14px;font-weight:700;cursor:pointer;font-family:'Outfit';white-space:nowrap}
  .btn:hover{opacity:.85}
  .btn-sec{background:#1a2d47;color:#e2eaf6}
  .pills{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:20px;align-items:center}
  .pill-lbl{color:#6b83a8;font-size:11px;font-family:'Space Mono'}
  .pill{background:transparent;color:#6b83a8;border:1px solid #1e2d4a;border-radius:20px;padding:3px 12px;font-size:12px;cursor:pointer;font-family:'Outfit';font-weight:500}
  .pill:hover{border-color:#00c9a7;color:#00c9a7}
  .tabs{display:flex;gap:0;margin-bottom:20px;border-bottom:1px solid #1e2d4a}
  .tab{padding:8px 18px;background:transparent;color:#6b83a8;border:none;border-bottom:2px solid transparent;font-size:13px;font-weight:600;cursor:pointer;font-family:'Outfit';transition:all .15s;margin-bottom:-1px}
  .tab.active{color:#00c9a7;border-bottom-color:#00c9a7}
  .meta-bar{background:#00c9a720;border:1px solid #00c9a740;border-radius:10px;padding:10px 16px;display:flex;align-items:center;gap:10px;margin-bottom:14px;flex-wrap:wrap}
  .mid{color:#00c9a7;font-family:'Space Mono';font-size:13px;font-weight:700}
  .badge{border-radius:4px;padding:1px 8px;font-size:11px;font-family:'Space Mono';letter-spacing:1px;text-transform:uppercase}
  .mc{color:#6b83a8;font-size:12px;margin-left:auto}
  .toggle{display:flex;background:#0f1829;border:1px solid #1e2d4a;border-radius:8px;padding:3px;gap:3px}
  .tog{padding:5px 14px;background:transparent;color:#6b83a8;border:none;border-radius:6px;font-size:12px;font-weight:700;cursor:pointer;font-family:'Outfit';transition:all .15s}
  .tog.active{background:#00c9a7;color:#0a0f1e}
  .copy-btn{margin-left:auto;padding:6px 14px;background:#1a2d47;color:#6b83a8;border:1px solid #1e2d4a;border-radius:8px;font-size:12px;cursor:pointer;font-family:'Space Mono';transition:all .2s}
  .copy-btn.ok{background:#00c9a720;color:#00c9a7;border-color:#00c9a7}
  .json-wrap{background:#050d1a;border:1px solid #1e2d4a;border-radius:12px;overflow:hidden}
  .jh{background:#0f1829;border-bottom:1px solid #1e2d4a;padding:8px 16px;display:flex;align-items:center;gap:8px}
  .jt{color:#00c9a7;font-family:'Space Mono';font-size:11px;letter-spacing:1.5px}
  .ok-b{background:#00c9a720;color:#00c9a7;font-size:10px;padding:2px 8px;border-radius:4px;font-family:'Space Mono'}
  .jsz{margin-left:auto;color:#6b83a8;font-size:11px;font-family:'Space Mono'}
  pre{margin:0;padding:20px 24px;overflow-x:auto;max-height:70vh;overflow-y:auto;font-size:12.5px;line-height:1.75;font-family:'Space Mono',monospace;white-space:pre}
  .err{background:#ff6b6b18;border:1px solid #ff6b6b44;border-radius:10px;padding:12px 16px;color:#ff6b6b;font-size:14px;margin-bottom:16px}
  .empty{text-align:center;padding:60px 20px;color:#6b83a8;border:1px dashed #1e2d4a;border-radius:16px}
  .loading{text-align:center;padding:40px;color:#6b83a8;font-family:'Space Mono';font-size:13px}
  .search-grid{display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px;margin-bottom:12px}
  .analytics-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:14px}
  .a-card{background:#111d30;border:1px solid #1e2d4a;border-radius:12px;padding:18px 20px}
  .a-title{color:#6b83a8;font-size:10px;font-family:'Space Mono';letter-spacing:2px;text-transform:uppercase;margin-bottom:14px}
  .a-big{font-size:32px;font-weight:700;font-family:'Space Mono';margin-bottom:4px}
  .a-sub{color:#6b83a8;font-size:12px}
  table{width:100%;border-collapse:collapse;font-size:13px}
  th{color:#6b83a8;font-size:10px;letter-spacing:1px;text-transform:uppercase;font-family:'Space Mono';padding:6px 10px;border-bottom:1px solid #1e2d4a;text-align:left}
  td{padding:8px 10px;border-bottom:1px solid #1e2d4a11;color:#e2eaf6}
  tr:hover td{background:#ffffff05}
  .bar-wrap{margin-top:8px}
  .bar-row{display:flex;align-items:center;gap:8px;margin-bottom:6px;font-size:12px}
  .bar-label{color:#e2eaf6;min-width:120px;text-overflow:ellipsis;overflow:hidden;white-space:nowrap}
  .bar-track{flex:1;background:#1e2d4a;border-radius:4px;height:8px}
  .bar-fill{height:8px;border-radius:4px;background:#00c9a7;transition:width .4s}
  .bar-val{color:#6b83a8;font-family:'Space Mono';font-size:11px;min-width:40px;text-align:right}
</style>
</head>
<body>
<header>
  <div class="logo">🏥</div>
  <div><div class="title">MedRecord API</div><div class="sub">PostgreSQL Edition v2.0</div></div>
  <div class="stats" id="stats-bar"></div>
</header>
<main>
  <div class="tabs">
    <button class="tab active" onclick="showTab('lookup')">🔍 Lookup</button>
    <button class="tab" onclick="showTab('search')">🔎 Search</button>
    <button class="tab" onclick="showTab('analytics')">📊 Analytics</button>
  </div>

  <!-- LOOKUP TAB -->
  <div id="tab-lookup">
    <div class="hint">ENTER ANY ID → P##### · V##### · R#####</div>
    <div class="row">
      <input class="main-in" id="q" type="text" placeholder="e.g.  P00001   V10042   R10000" autofocus />
      <button class="btn" onclick="doLookup()">Fetch Record</button>
    </div>
    <div class="pills" id="history-row" style="display:none">
      <span class="pill-lbl">Recent:</span>
    </div>
    <div id="lookup-result"></div>
  </div>

  <!-- SEARCH TAB -->
  <div id="tab-search" style="display:none">
    <div style="margin-bottom:16px">
      <div style="color:#6b83a8;font-size:11px;font-family:'Space Mono';letter-spacing:1.2px;margin-bottom:12px">SEARCH PATIENTS</div>
      <div class="search-grid">
        <input id="s-name"      type="text"   placeholder="Name (partial)" />
        <input id="s-insurance" type="text"   placeholder="Insurance" />
        <select id="s-gender"><option value="">Any Gender</option><option value="M">Male</option><option value="F">Female</option></select>
      </div>
      <button class="btn" onclick="doSearch('patients')">Search Patients</button>
    </div>
    <hr style="border-color:#1e2d4a;margin:20px 0">
    <div>
      <div style="color:#6b83a8;font-size:11px;font-family:'Space Mono';letter-spacing:1.2px;margin-bottom:12px">SEARCH VISITS</div>
      <div class="search-grid">
        <input id="s-diagnosis" type="text" placeholder="Diagnosis keyword" />
        <input id="s-provider"  type="text" placeholder="Provider / Doctor" />
        <select id="s-status"><option value="">Any Status</option><option>Paid</option><option>Pending</option><option>Insurance</option></select>
      </div>
      <div class="search-grid" style="margin-top:10px">
        <input id="s-date-from"    type="date" placeholder="Date from" />
        <input id="s-date-to"      type="date" placeholder="Date to" />
        <input id="s-billing-min"  type="number" placeholder="Min billing (₦)" />
      </div>
      <button class="btn" onclick="doSearch('visits')" style="margin-top:10px">Search Visits</button>
    </div>
    <div id="search-result" style="margin-top:20px"></div>
  </div>

  <!-- ANALYTICS TAB -->
  <div id="tab-analytics" style="display:none">
    <div style="display:flex;gap:8px;margin-bottom:20px;flex-wrap:wrap">
      <button class="btn btn-sec" onclick="loadAnalytics('overview')">Overview</button>
      <button class="btn btn-sec" onclick="loadAnalytics('diagnoses')">Diagnoses</button>
      <button class="btn btn-sec" onclick="loadAnalytics('billing')">Billing</button>
      <button class="btn btn-sec" onclick="loadAnalytics('patients')">Patients</button>
      <button class="btn btn-sec" onclick="loadAnalytics('clinical')">Clinical</button>
    </div>
    <div id="analytics-result"></div>
  </div>
</main>

<script>
const history = [];
let lastJson = "";

async function init() {
  try {
    const d = await (await fetch("/health")).json();
    const bar = document.getElementById("stats-bar");
    const cols = [["Patients",d.counts.patients,"#00c9a7"],["Visits",d.counts.visits,"#4da6ff"],["Clinical",d.counts.clinical,"#c084fc"]];
    bar.innerHTML = cols.map(([l,n,c])=>`<div><div class="sv" style="color:${c}">${Number(n).toLocaleString()}</div><div class="sl">${l}</div></div>`).join("");
  } catch(e) {}
}

function showTab(t) {
  ["lookup","search","analytics"].forEach(n => {
    document.getElementById("tab-"+n).style.display = n===t?"":"none";
    document.querySelectorAll(".tab").forEach((b,i)=>b.classList.toggle("active",["lookup","search","analytics"][i]===t));
  });
  if (t==="analytics") loadAnalytics("overview");
}

document.getElementById("q").addEventListener("keydown", e => { if(e.key==="Enter") doLookup(); });

async function doLookup() {
  const id = document.getElementById("q").value.trim().toUpperCase();
  if (!id) return;
  const area = document.getElementById("lookup-result");
  area.innerHTML = `<div class="loading">Querying database for ${id}...</div>`;
  try {
    const r = await fetch("/lookup/"+id);
    const d = await r.json();
    if (!r.ok) { area.innerHTML=`<div class="err">⚠️ ${d.detail||"Not found"}</div>`; return; }
    lastJson = JSON.stringify(d, null, 2);
    addHistory(id);
    renderLookup(id, d, area);
  } catch(e) { area.innerHTML=`<div class="err">⚠️ Cannot reach the database. Is PostgreSQL running?</div>`; }
}

function addHistory(id) {
  if (!history.includes(id)) history.unshift(id);
  if (history.length > 8) history.pop();
  const row = document.getElementById("history-row");
  row.style.display = "flex";
  row.innerHTML = `<span class="pill-lbl">Recent:</span>${history.map(h=>`<button class="pill" onclick="quickSearch('${h}')">${h}</button>`).join("")}`;
}
function quickSearch(id) { document.getElementById("q").value=id; doLookup(); }

function highlight(json) {
  return json.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;")
    .replace(/("(?:[^"\\\\]|\\\\.)*")\\s*:/g,`<span style="color:#4da6ff">$1</span>:`)
    .replace(/:\\s*("(?:[^"\\\\]|\\\\.)*")/g,`: <span style="color:#a8e6cf">$1</span>`)
    .replace(/:\\s*(-?\\d+\\.?\\d*)/g,`: <span style="color:#ffb347">$1</span>`)
    .replace(/:\\s*(true|false|null)/g,`: <span style="color:#c084fc">$1</span>`);
}

function jsonPanel(data, label) {
  const j = JSON.stringify(data, null, 2);
  const kb = (new TextEncoder().encode(j).length/1024).toFixed(1);
  return `<div class="json-wrap">
    <div class="jh"><span class="jt">${label}</span><span class="ok-b">200 OK</span>
      <button class="copy-btn" onclick="copyText(\`${j.replace(/`/g,"\\`")}\`,this)" style="margin-left:auto;padding:4px 12px;font-size:11px">⎘ Copy</button>
      <span class="jsz">${j.length.toLocaleString()} chars · ${kb} KB</span>
    </div>
    <pre>${highlight(j)}</pre>
  </div>`;
}

function copyText(text, btn) {
  navigator.clipboard.writeText(text).then(()=>{
    btn.textContent="✓ Copied!"; btn.classList.add("ok");
    setTimeout(()=>{btn.textContent="⎘ Copy";btn.classList.remove("ok");},2200);
  });
}

function renderLookup(id, d, area) {
  const tc = d.query.type==="patient"?"#00c9a7":d.query.type==="visit"?"#4da6ff":"#c084fc";
  const tl = d.query.type==="patient"?"Patient ID":d.query.type==="visit"?"Visit ID":"Record ID";
  const total = d.meta.total_records;
  let view = "json";
  area.innerHTML = `
    <div class="meta-bar">
      <span class="mid">${id}</span>
      <span class="badge" style="background:${tc}22;border:1px solid ${tc}55;color:${tc}">${tl}</span>
      <span class="mc">${total} record${total!==1?"s":""} found</span>
    </div>
    <div style="display:flex;align-items:center;gap:8px;margin-bottom:16px">
      <div class="toggle">
        <button class="tog active" id="btn-json" onclick="setLookupView('json')">{ } JSON</button>
        <button class="tog" id="btn-ui" onclick="setLookupView('ui')">🗂 UI View</button>
      </div>
      <button class="copy-btn" id="copy-main" onclick="copyText(\`${JSON.stringify(d,null,2).replace(/`/g,"\\`")}\`,this)">⎘ Copy JSON</button>
    </div>
    <div id="lv-json">${jsonPanel(d,"RESPONSE PAYLOAD")}</div>
    <div id="lv-ui" style="display:none">${renderUI(d)}</div>
  `;
}

function setLookupView(v) {
  document.getElementById("lv-json").style.display = v==="json"?"":"none";
  document.getElementById("lv-ui").style.display   = v==="ui"?"":"none";
  document.getElementById("btn-json").className = "tog"+(v==="json"?" active":"");
  document.getElementById("btn-ui").className   = "tog"+(v==="ui"?" active":"");
  document.getElementById("copy-main").style.display = v==="json"?"":"none";
}

function field(label, value) {
  return `<div style="margin-bottom:10px">
    <div style="font-size:10px;color:#6b83a8;letter-spacing:1.5px;text-transform:uppercase;margin-bottom:2px;font-family:'Space Mono'">${label}</div>
    <div style="color:#e2eaf6;font-size:13px;word-break:break-word">${value||'<span style="color:#6b83a8">—</span>'}</div>
  </div>`;
}
function grid2(f){return `<div style="display:grid;grid-template-columns:1fr 1fr;gap:0 24px">${f}</div>`;}
function section(title,color,content){
  return `<div style="background:#111d30;border:1px solid #1e2d4a;border-radius:12px;padding:18px 20px;margin-bottom:14px">
    <div style="color:${color};font-size:11px;font-family:'Space Mono';letter-spacing:2px;text-transform:uppercase;margin-bottom:14px;padding-bottom:10px;border-bottom:1px solid #1e2d4a">${title}</div>${content}</div>`;
}
function renderUI(d) {
  let html = "";
  if (d.patient) {
    const p=d.patient;const gc=p.gender==="M"?"#4da6ff":"#ffb347";const gl=p.gender==="M"?"Male":"Female";
    html+=section("👤 Patient Profile","#00c9a7",
      `<div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:16px">
        <div><div style="font-size:22px;font-weight:700">${p.name}</div><div style="color:#6b83a8;font-size:13px">${p.patient_id}</div></div>
        <span class="badge" style="background:${gc}22;border:1px solid ${gc}55;color:${gc}">${gl}</span></div>`+
      grid2(field("Date of Birth",p.dob)+field("Insurance",p.insurance)+field("Phone",p.phone)+field("Address",p.address)+field("Emergency Contact",p.emergency_contact)));
  }
  if (d.visits&&d.visits.length) {
    html+=section(`🏨 Visits (${d.visits.length})`,"#4da6ff",d.visits.map(v=>{
      const sc=v.status==="Paid"?"#00c9a7":v.status==="Pending"?"#ffb347":"#4da6ff";
      return `<div style="background:#0f1829;border:1px solid #1e2d4a;border-radius:10px;padding:14px;margin-bottom:10px">
        <div style="display:flex;justify-content:space-between;margin-bottom:10px">
          <span style="color:#4da6ff;font-family:'Space Mono';font-size:12px">${v.visit_id}</span>
          <span class="badge" style="background:${sc}22;border:1px solid ${sc}55;color:${sc}">${v.status}</span></div>`+
        grid2(field("Date",v.visit_date)+field("Provider",v.provider)+field("Diagnosis",v.diagnosis)+field("Procedure",v.procedure)+field("Prescription",v.prescription)+field("Billing","₦"+Number(v.billing_amount||0).toLocaleString()))+"</div>";
    }).join(""));
  }
  if (d.clinical&&d.clinical.length) {
    html+=section(`🧬 Clinical (${d.clinical.length})`,"#c084fc",d.clinical.map(c=>
      `<div style="background:#0f1829;border:1px solid #1e2d4a;border-radius:10px;padding:14px;margin-bottom:10px">
        <div style="display:flex;justify-content:space-between;margin-bottom:10px">
          <span style="color:#c084fc;font-family:'Space Mono';font-size:12px">${c.record_id}</span>
          <span style="color:#6b83a8;font-size:12px">${c.date_recorded}</span></div>`+
        grid2(field("BP",c.vitals_bp)+field("Temp °C",c.vitals_temp)+field("Allergies",c.allergies)+field("History",c.med_history)+field("Lab Results",c.lab_results)+field("Immunizations",c.immunizations))+"</div>"
    ).join(""));
  }
  return html||`<div class="empty" style="padding:30px">No data to display</div>`;
}

// ── search ─────────────────────────────────────────────────────────────────
async function doSearch(type) {
  const area = document.getElementById("search-result");
  area.innerHTML = `<div class="loading">Searching ${type}...</div>`;
  let url = type==="patients"
    ? `/search/patients?name=${encodeURIComponent(document.getElementById("s-name").value)}&gender=${document.getElementById("s-gender").value}&insurance=${encodeURIComponent(document.getElementById("s-insurance").value)}&limit=50`
    : `/search/visits?diagnosis=${encodeURIComponent(document.getElementById("s-diagnosis").value)}&provider=${encodeURIComponent(document.getElementById("s-provider").value)}&status=${document.getElementById("s-status").value}&date_from=${document.getElementById("s-date-from").value}&date_to=${document.getElementById("s-date-to").value}&billing_min=${document.getElementById("s-billing-min").value||""}&limit=50`;
  try {
    const d = await (await fetch(url)).json();
    const list = d.results || [];
    if (!list.length) { area.innerHTML=`<div class="err">No results found.</div>`; return; }
    const cols = Object.keys(list[0]);
    area.innerHTML = `
      <div style="color:#6b83a8;font-size:12px;margin-bottom:10px;font-family:'Space Mono'">${d.total||list.length} result${list.length!==1?"s":""} found</div>
      <div style="overflow-x:auto;border:1px solid #1e2d4a;border-radius:12px">
        <table><thead><tr>${cols.map(c=>`<th>${c}</th>`).join("")}</tr></thead>
        <tbody>${list.map(r=>`<tr>${cols.map(c=>`<td>${r[c]??""}</td>`).join("")}</tr>`).join("")}</tbody></table>
      </div>`;
  } catch(e) { area.innerHTML=`<div class="err">⚠️ Search failed. Check the server is running.</div>`; }
}

// ── analytics ───────────────────────────────────────────────────────────────
async function loadAnalytics(type) {
  const area = document.getElementById("analytics-result");
  area.innerHTML = `<div class="loading">Loading ${type} analytics...</div>`;
  try {
    const d = await (await fetch("/analytics/"+type)).json();
    area.innerHTML = renderAnalytics(type, d);
  } catch(e) { area.innerHTML=`<div class="err">⚠️ Failed to load analytics.</div>`; }
}

function statCard(label, value, color, sub) {
  return `<div class="a-card"><div class="a-title">${label}</div>
    <div class="a-big" style="color:${color||"#00c9a7"}">${value}</div>
    ${sub?`<div class="a-sub">${sub}</div>`:""}
  </div>`;
}

function barChart(data, labelKey, valueKey, color) {
  const max = Math.max(...data.map(d=>Number(d[valueKey])||0));
  return `<div class="bar-wrap">${data.map(d=>`
    <div class="bar-row">
      <span class="bar-label" title="${d[labelKey]}">${d[labelKey]}</span>
      <div class="bar-track"><div class="bar-fill" style="width:${max?Math.round(Number(d[valueKey])/max*100):0}%;background:${color||"#00c9a7"}"></div></div>
      <span class="bar-val">${Number(d[valueKey]).toLocaleString()}</span>
    </div>`).join("")}</div>`;
}

function tableCard(title, data, cols, color) {
  return `<div class="a-card"><div class="a-title">${title}</div>
    <div style="overflow-x:auto"><table><thead><tr>${cols.map(c=>`<th>${c[1]}</th>`).join("")}</tr></thead>
    <tbody>${data.map(r=>`<tr>${cols.map(c=>`<td>${c[2]?c[2](r[c[0]]):r[c[0]]??""}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
  </div>`;
}

function renderAnalytics(type, d) {
  if (type==="overview") {
    return `
      <div class="analytics-grid">
        ${statCard("Total Patients",Number(d.totals.patients).toLocaleString(),"#00c9a7")}
        ${statCard("Total Visits",Number(d.totals.visits).toLocaleString(),"#4da6ff")}
        ${statCard("Total Clinical Records",Number(d.totals.clinical).toLocaleString(),"#c084fc")}
        ${statCard("Total Billed","₦"+Number(d.billing.total_billed||0).toLocaleString(),"#ffb347",`Avg ₦${Number(d.billing.avg_per_visit||0).toLocaleString()} per visit`)}
      </div>
      <div class="analytics-grid">
        <div class="a-card"><div class="a-title">Gender Breakdown</div>${barChart(d.gender_breakdown,"gender","count","#4da6ff")}</div>
        <div class="a-card"><div class="a-title">Visit Status Breakdown</div>${barChart(d.visit_status_breakdown,"status","count","#00c9a7")}</div>
        <div class="a-card" style="grid-column:1/-1"><div class="a-title">Top Insurance Providers</div>${barChart(d.insurance_breakdown,"insurance","count","#c084fc")}</div>
      </div>`;
  }
  if (type==="diagnoses") {
    return `<div class="a-card">${tableCard("Top Diagnoses by Visit Count",d.diagnoses,
      [["diagnosis","Diagnosis"],["visit_count","Visits",v=>Number(v).toLocaleString()],["total_billed","Total Billed",v=>"₦"+Number(v||0).toLocaleString()],["avg_billed","Avg Billed",v=>"₦"+Number(v||0).toLocaleString()]])}</div>`;
  }
  if (type==="billing") {
    return `<div class="analytics-grid">
      <div class="a-card"><div class="a-title">By Status</div>${barChart(d.by_status,"status","total","#00c9a7")}</div>
      <div class="a-card"><div class="a-title">Top Providers by Revenue</div>${barChart(d.by_provider,"provider","total","#4da6ff")}</div>
      <div class="a-card" style="grid-column:1/-1">
        <div class="a-title">Monthly Billing Trend</div>${barChart(d.monthly_trend,"month","total","#ffb347")}
      </div>
    </div>`;
  }
  if (type==="patients") {
    return `<div class="analytics-grid">
      <div class="a-card"><div class="a-title">Age Distribution</div>${barChart(d.age_groups,"age_group","count","#c084fc")}</div>
      ${statCard("Avg Visits / Patient",d.avg_visits_per_patient?.avg_visits_per_patient,"#00c9a7")}
      <div class="a-card" style="grid-column:1/-1">
        ${tableCard("Top 10 Patients by Visit Count",d.top_patients_by_visits,
          [["patient_id","ID"],["name","Name"],["visit_count","Visits",v=>Number(v).toLocaleString()],["total_billed","Total Billed",v=>"₦"+Number(v||0).toLocaleString()]])}
      </div>
    </div>`;
  }
  if (type==="clinical") {
    return `<div class="analytics-grid">
      <div class="a-card"><div class="a-title">Top Allergies</div>${barChart(d.top_allergies,"allergies","count","#ff6b6b")}</div>
      <div class="a-card"><div class="a-title">Top Medical Conditions</div>${barChart(d.top_conditions,"med_history","count","#ffb347")}</div>
      <div class="a-card"><div class="a-title">Temperature Stats (°C)</div>
        <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px;margin-top:8px">
          ${["avg_temp","max_temp","min_temp"].map(k=>`<div><div style="font-size:10px;color:#6b83a8;letter-spacing:1px;text-transform:uppercase;margin-bottom:4px">${k.replace("_"," ")}</div><div style="font-size:22px;font-weight:700;font-family:'Space Mono';color:#00c9a7">${d.vitals_temperature?.[k]??"-"}</div></div>`).join("")}
        </div>
      </div>
      <div class="a-card"><div class="a-title">Immunization Status</div>${barChart(d.immunization_status,"immunizations","count","#00c9a7")}</div>
    </div>`;
  }
  return jsonPanel(d, type.toUpperCase());
}

init();
</script>
</body>
</html>"""
