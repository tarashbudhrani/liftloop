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
First live GA4 pull verified (2,735 contract rows, $362,165 revenue,
338 null-revenue daily rows skipped + counted).

**Day 2 built and tested:** connector layer finished — Meta Marketing API
and Google Ads API connector skeletons (production-shaped, fixture-tested
transforms, honest pending-credentials status, claimed conversions never
ingested), "Connect your accounts" status flow (`GET /api/connectors`),
GA4 connected-workspace loading (`POST /api/connectors/ga4/pull` or
`python -m app.pull_ga4`) with pull stats + quality report stored, and a
switchable SAMPLE vs REAL workspace dashboard. Later steps (MMM engine,
watcher, test designer, monitor/calibration, memo copilot) are not built
yet — the nav shows them as upcoming, not as features.

## Architecture

```
Sources                         Backend (Python / FastAPI)              Frontend (Next.js)
─────────────────────────────   ────────────────────────────────────    ─────────────────────
Sample-company trial data  ──►  connectors/  → contract rows      ──►  Workspace screen
GA4 BigQuery (real feed)   ──►  contract.py  (validation, loud)         (SAMPLE/REAL tabs,
Meta Marketing API         ──►  db.py        (SQLite workspaces,        Connect-your-accounts,
  (pending App Review)          connector_pulls audit)                  all numbers from API)
Google Ads API             ──►  main.py      (REST API)
  (pending developer token)
```

**The data contract** is the one clean table everything speaks:
`week_start (Monday) × channel × state → spend_usd, sales`, plus
`outcome_metric`, `source`, and `is_sample`. `spend_usd` is null when the
source has no spend (GA4 revenue feed); `sales` is null when the source is
spend-only (Meta/Google ad accounts — we take the spend bill and deliberately
ignore claimed conversions). Null is never shown as a fake zero. Every source
converts into this shape; validation flags negative values, missing weeks,
unknown channels, unknown states, duplicates, and rows with no measures —
loudly, never silently. Sample and real rows can never share a workspace
(enforced in `db.replace_workspace_rows`).

## Honest data labelling

- **Sample data is labelled SAMPLE everywhere** — in the database
  (`is_sample`), in the API payload, and in a banner on the screen. The trial
  workspace is a generated "Sample Company" (2 years weekly, 5 channels ×
  12 states) built from a known recipe so later steps can validate against
  ground truth. It is not a real company.
- **The GA4 connector is real code against a real dataset**
  (`bigquery-public-data.ga4_obfuscated_sample_ecommerce`, Google Merchandise
  Store): real event data, obfuscated, ~Nov 2020–Jan 2021, revenue by
  source/medium × region (global, not US-only), **no ad spend** (rows carry
  `spend_usd = null`, never a fake zero). The live pull loads into its own
  REAL connected workspace, separate from the sample trial workspace, with
  pull stats (including skipped null-revenue rows) and the quality report
  stored and shown.
- **Meta / Google Ads connectors are production-shaped skeletons, honestly
  pending.** No credentials exist yet: Meta needs a developer app +
  `ads_read` App Review + business verification + a test ad account; Google
  Ads needs a developer token (approval can take days) + OAuth + a customer
  account (test accounts hold no serving data). Until then they report
  `pending_app_review` / `pending_developer_token` with the exact next step,
  raise typed not-configured errors, and **no live data is claimed**. Their
  transforms are tested against recorded-schema fixtures. Both are
  spend-only by design: platform-claimed conversions are never requested.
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

Live GA4 pull into the connected workspace (credentials via env only; the
service-account key file lives outside the repo and is never committed):

```bash
cd backend
GOOGLE_CLOUD_PROJECT=<project> \
GOOGLE_APPLICATION_CREDENTIALS=<path to key file> \
../.venv/bin/python -m app.pull_ga4
# or, with the backend running with the same env: POST /api/connectors/ga4/pull
```

Meta/Google Ads env (later, after app review / developer-token approval):
`META_ACCESS_TOKEN`, `META_AD_ACCOUNT_ID`, `GOOGLE_ADS_DEVELOPER_TOKEN`,
`GOOGLE_ADS_CUSTOMER_ID`.

## Tests

```bash
cd backend && ../.venv/bin/python -m pytest -q
cd frontend && npm run build
```

Tests cover contract validation (including deliberately messy data),
the sample loader + ground truth, GA4/Meta/Google Ads connector transforms
against recorded-schema fixtures, connected-workspace loading + sample/real
separation, honest connector statuses, and the API end to end.
