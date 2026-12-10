"""SQLite storage for workspaces and contract rows (Day 1).

Workspaces keep sample and real data strictly separate: the trial workspace
holds SAMPLE data only; a connected workspace will hold a client's real data.
Rows carry is_sample so labelling survives every layer.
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
    kind TEXT NOT NULL CHECK (kind IN ('trial_sample', 'connected')),
    source_label TEXT NOT NULL,
    is_sample INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS contract_rows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspaces(id),
    week_start TEXT NOT NULL,
    channel TEXT NOT NULL,
    state TEXT NOT NULL,
    spend_usd REAL,
    sales REAL NOT NULL,
    outcome_metric TEXT NOT NULL,
    source TEXT NOT NULL,
    is_sample INTEGER NOT NULL DEFAULT 0,
    UNIQUE (workspace_id, week_start, channel, state, source)
);
CREATE TABLE IF NOT EXISTS sample_ground_truth (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    payload TEXT NOT NULL
);
"""


def connect(db_path: str) -> sqlite3.Connection:
    if db_path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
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
