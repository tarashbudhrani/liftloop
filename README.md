# Always-On Incrementality Agent

A **human-in-the-loop experiment agent** — an agentic orchestration layer over a
Bayesian MMM + incrementality (geo) testing platform. It watches each
channel's model uncertainty continuously, flags the channel worth testing,
auto-designs the geo test (matched states, duration, expected revenue loss),
waits at two human approval gates, monitors the live test, calibrates the
model with the proven number, and drafts the decision memo.

> Statistics for the truth, AI agents for the workflow around the truth,
> humans at the two gates. The agent never launches a test or moves budget
> by itself: Gate 1 is an internal human review of every figure; Gate 2 is
> named client approval. New channels with no history are escalated to a
> human (cold-start rule), never auto-tested.

## Status

**Day 1 built and tested:** project skeleton, data contract, GA4 BigQuery
connector, sample-company trial workspace, API + trial-workspace screen.
Later steps (MMM engine, watcher, test designer, monitor/calibration, memo
copilot) are not built yet — the nav shows them as upcoming, not as features.

## Architecture

```
Sources                         Backend (Python / FastAPI)              Frontend (Next.js)
─────────────────────────────   ────────────────────────────────────    ─────────────────────
Sample-company trial data  ──►  connectors/  → contract rows      ──►  Trial Workspace screen
GA4 BigQuery (real feed)   ──►  contract.py  (validation, loud)         (all numbers from API,
Meta/Google/TikTok APIs    ──►  db.py        (SQLite workspaces)         nothing hardcoded)
  (production, later steps)     main.py      (REST API)
```

**The data contract** is the one clean table everything speaks:
`week_start (Monday) × channel × state → spend_usd, sales`, plus
`outcome_metric`, `source`, and `is_sample`. Every source converts into this
shape; validation flags negative spend, missing weeks, unknown channels,
unknown states, and duplicates — loudly, never silently.

## Honest data labelling

- **Sample data is labelled SAMPLE everywhere** — in the database
  (`is_sample`), in the API payload, and in a banner on the screen. The trial
  workspace is a generated "Sample Company" (2 years weekly, 5 channels ×
  12 states) built from a known recipe so later steps can validate against
  ground truth. It is not a real company.
- **The GA4 connector is real code against a real dataset**
  (`bigquery-public-data.ga4_obfuscated_sample_ecommerce`, Google Merchandise
  Store): real event data, obfuscated, ~Nov 2020–Jan 2021, revenue by
  source/medium × state, **no ad spend** (rows carry `spend_usd = null`,
  never a fake zero). Running it requires a free-tier Google Cloud project;
  until one is configured the connector reports "pending credentials" and
  **no live data is claimed**. Its transformation logic is tested against
  recorded-schema responses.
- There is no public dataset with real weekly spend-by-channel + sales-by-state;
  that combination is commercially secret. In production both demo layers are
  replaced by the customer's own connected accounts — same screens, same
  model, only the source changes.

## Run it

```bash
# Backend
cd backend
python3 -m venv ../.venv && ../.venv/bin/pip install -r requirements-dev.txt
../.venv/bin/uvicorn app.main:app --port 8000

# Frontend (separate terminal)
cd frontend
npm install
AGENT_API_URL=http://localhost:8000 npm run dev   # http://localhost:3000
```

Optional, for the live GA4 pull: create a free-tier Google Cloud project,
enable the BigQuery API, authenticate, and set `GOOGLE_CLOUD_PROJECT`.

## Tests

```bash
cd backend && ../.venv/bin/python -m pytest -q
cd frontend && npm run build
```

Tests cover contract validation (including deliberately messy data),
the sample loader + ground truth, GA4 connector transformation against
recorded-schema responses, and the API end to end.
