# MedRecord API — Docker (API only, Mac PostgreSQL)

Runs the FastAPI server in a Docker container.
PostgreSQL stays on your Mac — Docker connects to it via host.docker.internal.

---

## Before you start

Make sure your Mac PostgreSQL is running and the database is loaded:

```bash
# Check PostgreSQL is running
brew services list | grep postgresql

# If it's stopped, start it
brew services start postgresql@16

# Confirm the medrecord database exists
psql postgres -c "\l" | grep medrecord
```

If `medrecord` database doesn't exist yet, run setup first:
```bash
cd ~/Documents/Solina/medrecord_pg
psql postgres -c "CREATE DATABASE medrecord;"
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python setup_db.py
```

---

## Allow PostgreSQL to accept Docker connections

By default, Mac PostgreSQL only accepts connections from localhost.
You need to allow connections from Docker (one-time setup):

```bash
# Find your PostgreSQL config file
psql postgres -c "SHOW hba_file;"
```

Open that file in a text editor, e.g.:
```bash
open /opt/homebrew/var/postgresql@16/pg_hba.conf
```

Add this line at the top of the file (before other rules):
```
host    all    all    172.16.0.0/12    trust
```

Save it, then reload PostgreSQL:
```bash
brew services restart postgresql@16
```

---

## Build and run the API container

```bash
cd ~/Documents/Solina/medrecord_pg

# Build the image
docker build -t medrecord-api .

# Run the container
docker compose up
```

You'll see:
```
medrecord_api  | INFO: Uvicorn running on http://0.0.0.0:8000
```

Open: **http://localhost:8000** ✅

---

## Daily use

**Start:**
```bash
docker compose up
```

**Start in background:**
```bash
docker compose up -d
```

**Stop:**
```bash
docker compose down
```

**View logs:**
```bash
docker compose logs -f api
```

**Rebuild after code changes:**
```bash
docker compose up --build
```

---

## How it works

```
┌─────────────────────────────────────┐
│           Your Mac                  │
│                                     │
│  ┌──────────────────┐               │
│  │  Docker Desktop  │               │
│  │                  │               │
│  │  ┌────────────┐  │               │
│  │  │ medrecord  │  │               │
│  │  │   _api     │──┼──────────┐    │
│  │  │ :8000      │  │          │    │
│  │  └────────────┘  │          ▼    │
│  └──────────────────┘  PostgreSQL   │
│                         :5432       │
│                        (your Mac)   │
└─────────────────────────────────────┘

API connects via: host.docker.internal:5432
```

---

## API Endpoints

| Endpoint | Description |
|---|---|
| `GET /lookup/{id}` | Any ID — P#####, V#####, R##### |
| `GET /patient/{id}` | Patient profile only |
| `GET /visit/{id}` | Single visit + patient + clinical |
| `GET /record/{id}` | Clinical record + patient + visits |
| `GET /search/patients` | Search by name, gender, insurance, DOB |
| `GET /search/visits` | Search by diagnosis, provider, status, billing |
| `GET /analytics/overview` | Totals, billing, gender breakdown |
| `GET /analytics/diagnoses` | Top diagnoses |
| `GET /analytics/billing` | Billing trends |
| `GET /analytics/patients` | Age groups, top patients |
| `GET /analytics/clinical` | Allergies, conditions, vitals |
| `GET /health` | Connection status |
| `GET /docs` | Swagger UI |

---

## Troubleshooting

**`connection refused` or `could not connect`**
```bash
# Make sure PostgreSQL is running on your Mac
brew services restart postgresql@16

# Make sure pg_hba.conf has the Docker network rule
# (see "Allow PostgreSQL to accept Docker connections" above)
```

**`role does not exist`**
Edit `docker-compose.yml` and set `DB_USER` to your Mac username:
```bash
whoami   # prints your username
```

**Port 8000 already in use**
Change the port in `docker-compose.yml`:
```yaml
ports:
  - "8001:8000"    # use 8001 instead
```
Then open http://localhost:8001

**Rebuild after changing main.py**
```bash
docker compose up --build
```
