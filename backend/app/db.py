"""SQLite storage for workspaces and contract rows.

Workspaces keep sample and real data strictly separate: the trial workspace
holds SAMPLE data only; a connected workspace holds real pulled data (Day 2:
the GA4 BigQuery feed). Rows carry is_sample so labelling survives every
layer, and every connector pull is recorded with its stats + quality report
so the dashboard can show exactly what was pulled and what was skipped.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import date
from typing import Iterable, Optional

from .contract import ContractRow
from .sample_data import SAMPLE_SOURCE, generate_sample_rows

SCHEMA = """
CREATE TABLE IF NOT EXISTS workspaces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('trial_sample', 'connected', 'simulated')),
    source_label TEXT NOT NULL,
    is_sample INTEGER NOT NULL DEFAULT 0,
    company_slug TEXT,
    lever_label TEXT,
    lever_unit TEXT,
    outcome_label TEXT
);
CREATE TABLE IF NOT EXISTS contract_rows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspaces(id),
    week_start TEXT NOT NULL,
    channel TEXT NOT NULL,
    state TEXT NOT NULL,
    spend_usd REAL,
    sales REAL,
    outcome_metric TEXT NOT NULL,
    source TEXT NOT NULL,
    is_sample INTEGER NOT NULL DEFAULT 0,
    UNIQUE (workspace_id, week_start, channel, state, source)
);
CREATE TABLE IF NOT EXISTS sample_ground_truth (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspaces(id),
    engine TEXT NOT NULL,
    fitted_at TEXT NOT NULL,
    runtime_seconds REAL NOT NULL,
    config_json TEXT NOT NULL,
    diagnostics_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    origin TEXT NOT NULL DEFAULT 'fit_job'
);
CREATE TABLE IF NOT EXISTS connector_pulls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspaces(id),
    connector TEXT NOT NULL,
    pulled_at TEXT NOT NULL,
    stats_json TEXT NOT NULL,
    quality_json TEXT NOT NULL
);
"""


def _migrate(conn: sqlite3.Connection) -> None:
    """In-place migrations for older databases. Data is preserved.

    Day 2: contract_rows.sales becomes nullable (spend-only connectors).
    Test tooling: workspaces.kind gains 'simulated' (realistic messy test
    data, is_sample=1, labelled SIMULATED — never presented as real).
    """
    ws_sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='workspaces'"
    ).fetchone()
    if ws_sql is not None and "'simulated'" not in ws_sql["sql"]:
        conn.executescript(
            """
            CREATE TABLE workspaces_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (
                    kind IN ('trial_sample', 'connected', 'simulated')),
                source_label TEXT NOT NULL,
                is_sample INTEGER NOT NULL DEFAULT 0
            );
            INSERT INTO workspaces_new SELECT * FROM workspaces;
            DROP TABLE workspaces;
            ALTER TABLE workspaces_new RENAME TO workspaces;
            """
        )
        conn.commit()
    # Day 3 fix: model_runs.origin distinguishes a fit run by the CLI job
    # ('fit_job') from a pre-computed demo run seeded on fresh deploys
    # ('precomputed_demo_seed'), so the UI never implies a live fit.
    mr_cols = conn.execute("PRAGMA table_info(model_runs)").fetchall()
    if mr_cols and not any(c["name"] == "origin" for c in mr_cols):
        conn.execute(
            "ALTER TABLE model_runs ADD COLUMN origin TEXT NOT NULL "
            "DEFAULT 'fit_job'"
        )
        conn.commit()
    # Phase 2: company-bound retail workspaces carry the Supabase company
    # slug plus honest lever/outcome labels (promotion item-days etc. —
    # the lever is not ad spend and the UI must not call it spend).
    ws_cols = conn.execute("PRAGMA table_info(workspaces)").fetchall()
    for col in ("company_slug", "lever_label", "lever_unit", "outcome_label"):
        if ws_cols and not any(c["name"] == col for c in ws_cols):
            conn.execute(f"ALTER TABLE workspaces ADD COLUMN {col} TEXT")
    conn.commit()
    cols = conn.execute("PRAGMA table_info(contract_rows)").fetchall()
    sales_col = next((c for c in cols if c["name"] == "sales"), None)
    if sales_col is not None and sales_col["notnull"]:
        conn.executescript(
            """
            CREATE TABLE contract_rows_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER NOT NULL REFERENCES workspaces(id),
                week_start TEXT NOT NULL,
                channel TEXT NOT NULL,
                state TEXT NOT NULL,
                spend_usd REAL,
                sales REAL,
                outcome_metric TEXT NOT NULL,
                source TEXT NOT NULL,
                is_sample INTEGER NOT NULL DEFAULT 0,
                UNIQUE (workspace_id, week_start, channel, state, source)
            );
            INSERT INTO contract_rows_new
                SELECT id, workspace_id, week_start, channel, state, spend_usd,
                       sales, outcome_metric, source, is_sample
                FROM contract_rows;
            DROP TABLE contract_rows;
            ALTER TABLE contract_rows_new RENAME TO contract_rows;
            """
        )
        conn.commit()


def connect(db_path: str) -> sqlite3.Connection:
    if db_path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def insert_rows(conn: sqlite3.Connection, workspace_id: int, rows: Iterable[ContractRow]) -> int:
    cur = conn.executemany(
        """INSERT OR REPLACE INTO contract_rows
           (workspace_id, week_start, channel, state, spend_usd, sales,
            outcome_metric, source, is_sample)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                workspace_id,
                r.week_start.isoformat(),
                r.channel,
                r.state,
                r.spend_usd,
                r.sales,
                r.outcome_metric,
                r.source,
                int(r.is_sample),
            )
            for r in rows
        ],
    )
    conn.commit()
    return cur.rowcount


def seed_trial_workspace(conn: sqlite3.Connection) -> int:
    """Create the sample-company trial workspace if absent. Returns its id."""
    existing = conn.execute(
        "SELECT id FROM workspaces WHERE kind = 'trial_sample'"
    ).fetchone()
    if existing:
        return int(existing["id"])
    cur = conn.execute(
        "INSERT INTO workspaces (name, kind, source_label, is_sample) VALUES (?, ?, ?, 1)",
        (
            "Sample Company (trial)",
            "trial_sample",
            f"SAMPLE data — generated trial dataset ({SAMPLE_SOURCE}), not a real company",
        ),
    )
    workspace_id = int(cur.lastrowid)
    rows, ground_truth = generate_sample_rows()
    insert_rows(conn, workspace_id, rows)
    conn.execute(
        "INSERT OR REPLACE INTO sample_ground_truth (id, payload) VALUES (1, ?)",
        (json.dumps(ground_truth),),
    )
    conn.commit()
    return workspace_id


def list_workspaces(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for w in conn.execute("SELECT * FROM workspaces ORDER BY id"):
        count = conn.execute(
            "SELECT COUNT(*) AS c FROM contract_rows WHERE workspace_id = ?", (w["id"],)
        ).fetchone()["c"]
        out.append(
            {
                "id": w["id"],
                "name": w["name"],
                "kind": w["kind"],
                "source_label": w["source_label"],
                "is_sample": bool(w["is_sample"]),
                "company_slug": w["company_slug"],
                "lever_label": w["lever_label"],
                "lever_unit": w["lever_unit"],
                "outcome_label": w["outcome_label"],
                "row_count": count,
            }
        )
    return out


def fetch_rows(
    conn: sqlite3.Connection,
    workspace_id: int,
    channel: Optional[str] = None,
    state: Optional[str] = None,
    limit: int = 5000,
) -> list[ContractRow]:
    sql = "SELECT * FROM contract_rows WHERE workspace_id = ?"
    params: list[object] = [workspace_id]
    if channel:
        sql += " AND channel = ?"
        params.append(channel)
    if state:
        sql += " AND state = ?"
        params.append(state)
    sql += " ORDER BY week_start, channel, state LIMIT ?"
    params.append(limit)
    return [
        ContractRow(
            week_start=date.fromisoformat(r["week_start"]),
            channel=r["channel"],
            state=r["state"],
            spend_usd=r["spend_usd"],
            sales=r["sales"],
            outcome_metric=r["outcome_metric"],
            source=r["source"],
            is_sample=bool(r["is_sample"]),
        )
        for r in conn.execute(sql, params)
    ]


def get_or_create_connected_workspace(
    conn: sqlite3.Connection, name: str, source_label: str
) -> int:
    """Connected (real-data) workspace by name; is_sample always 0."""
    existing = conn.execute(
        "SELECT id FROM workspaces WHERE kind = 'connected' AND name = ?", (name,)
    ).fetchone()
    if existing:
        return int(existing["id"])
    cur = conn.execute(
        "INSERT INTO workspaces (name, kind, source_label, is_sample) "
        "VALUES (?, 'connected', ?, 0)",
        (name, source_label),
    )
    conn.commit()
    return int(cur.lastrowid)


def get_or_create_simulated_workspace(
    conn: sqlite3.Connection, name: str, source_label: str
) -> int:
    """Simulated (messy test-data) workspace by name; is_sample always 1.

    Simulated rows are labelled SIMULATED everywhere and, being is_sample,
    can never mix with real connected rows (replace_workspace_rows enforces).
    """
    existing = conn.execute(
        "SELECT id FROM workspaces WHERE kind = 'simulated' AND name = ?", (name,)
    ).fetchone()
    if existing:
        return int(existing["id"])
    cur = conn.execute(
        "INSERT INTO workspaces (name, kind, source_label, is_sample) "
        "VALUES (?, 'simulated', ?, 1)",
        (name, source_label),
    )
    conn.commit()
    return int(cur.lastrowid)


def replace_workspace_rows(
    conn: sqlite3.Connection, workspace_id: int, rows: Iterable[ContractRow]
) -> int:
    """Replace a workspace's rows wholesale (a fresh pull supersedes the old).

    Refuses to mix sample and real rows in one workspace — separation is a
    hard invariant, not a convention.
    """
    rows = list(rows)
    ws = conn.execute(
        "SELECT is_sample FROM workspaces WHERE id = ?", (workspace_id,)
    ).fetchone()
    if ws is None:
        raise ValueError(f"Workspace {workspace_id} does not exist")
    if any(r.is_sample != bool(ws["is_sample"]) for r in rows):
        raise ValueError(
            "Refusing to load rows whose is_sample does not match the "
            "workspace — sample and real data stay strictly separate."
        )
    conn.execute("DELETE FROM contract_rows WHERE workspace_id = ?", (workspace_id,))
    conn.commit()
    return insert_rows(conn, workspace_id, rows)


def record_pull(
    conn: sqlite3.Connection,
    workspace_id: int,
    connector: str,
    pulled_at_iso: str,
    stats: dict,
    quality: dict,
) -> int:
    cur = conn.execute(
        "INSERT INTO connector_pulls "
        "(workspace_id, connector, pulled_at, stats_json, quality_json) "
        "VALUES (?, ?, ?, ?, ?)",
        (workspace_id, connector, pulled_at_iso, json.dumps(stats), json.dumps(quality)),
    )
    conn.commit()
    return int(cur.lastrowid)


def latest_pull(conn: sqlite3.Connection, workspace_id: int) -> Optional[dict]:
    row = conn.execute(
        "SELECT * FROM connector_pulls WHERE workspace_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (workspace_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "connector": row["connector"],
        "pulled_at": row["pulled_at"],
        "stats": json.loads(row["stats_json"]),
        "quality": json.loads(row["quality_json"]),
    }


def record_model_run(
    conn: sqlite3.Connection,
    workspace_id: int,
    fitted_at_iso: str,
    result: dict,
    origin: str = "fit_job",
) -> int:
    """Store a completed MMM fit. Fitting is a CLI/job action; the API
    only ever serves stored runs, so a request never triggers MCMC.
    ``origin`` is 'fit_job' for a real fit run here,
    'precomputed_demo_seed' for a demo run fitted offline and seeded,
    or 'precomputed_seed' for a real-data run fitted offline (Favorita)
    and seeded for the ephemeral public host."""
    cur = conn.execute(
        "INSERT INTO model_runs "
        "(workspace_id, engine, fitted_at, runtime_seconds, config_json, "
        "diagnostics_json, result_json, origin) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            workspace_id,
            result["engine"],
            fitted_at_iso,
            result["runtime_seconds"],
            json.dumps(result["config"]),
            json.dumps(result["diagnostics"]),
            json.dumps(result),
            origin,
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def latest_model_run(conn: sqlite3.Connection, workspace_id: int) -> Optional[dict]:
    row = conn.execute(
        "SELECT * FROM model_runs WHERE workspace_id = ? ORDER BY id DESC LIMIT 1",
        (workspace_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "run_id": row["id"],
        "workspace_id": row["workspace_id"],
        "engine": row["engine"],
        "fitted_at": row["fitted_at"],
        "runtime_seconds": row["runtime_seconds"],
        "origin": row["origin"],
        "result": json.loads(row["result_json"]),
    }


def get_or_create_company_workspace(
    conn: sqlite3.Connection,
    company_slug: str,
    name: str,
    source_label: str,
    lever_label: str,
    lever_unit: str,
    outcome_label: str,
) -> int:
    """Company-bound real-data workspace (Phase 2 retail companies).

    One workspace per company slug; is_sample always 0. Access scoping
    (only members of that company) is enforced in the API layer using
    company_slug — the row itself carries the binding.
    """
    existing = conn.execute(
        "SELECT id FROM workspaces WHERE company_slug = ?", (company_slug,)
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE workspaces SET name = ?, source_label = ?, "
            "lever_label = ?, lever_unit = ?, outcome_label = ? WHERE id = ?",
            (name, source_label, lever_label, lever_unit, outcome_label,
             int(existing["id"])),
        )
        conn.commit()
        return int(existing["id"])
    cur = conn.execute(
        "INSERT INTO workspaces (name, kind, source_label, is_sample, "
        "company_slug, lever_label, lever_unit, outcome_label) "
        "VALUES (?, 'connected', ?, 0, ?, ?, ?, ?)",
        (name, source_label, company_slug, lever_label, lever_unit,
         outcome_label),
    )
    conn.commit()
    return int(cur.lastrowid)


def company_workspace(conn: sqlite3.Connection, company_slug: str) -> Optional[dict]:
    """Workspace dict for a company slug, or None if not loaded yet."""
    for w in list_workspaces(conn):
        if w.get("company_slug") == company_slug:
            return w
    return None
