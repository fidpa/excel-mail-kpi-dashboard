"""
Shared test fixtures.

All tests use temporary SQLite databases in pytest's tmp_path — no contact
with the real production data and no network access.
"""

import os
import sqlite3
import sys
from pathlib import Path

import pytest

# Make `src` and `scripts` importable.
_PROJECT_ROOT = Path(__file__).parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

# Set the env vars that src/app.py validates at import time.
os.environ.setdefault(
    "DASHBOARD_SECRET",
    "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
)
os.environ.setdefault(
    "DASHBOARD_PASSWORD_HASH",
    # bcrypt hash of "test-password", work factor 4 for fast tests.
    "$2b$04$wm3eO6KP6vy4eb.IfHpRGOIGtnHbBnTctgL/J7P/E3wPx2gPLwsB6",
)
os.environ.setdefault("DASHBOARD_TOTP_SECRET", "")


# ─── DB schemas ────────────────────────────────────────────────────────────
DAILY_METRICS_SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_metrics (
    report_date     TEXT PRIMARY KEY,
    metric_a1       INTEGER,
    metric_a2       INTEGER,
    metric_b1       INTEGER,
    metric_b2       INTEGER,
    metric_b3       INTEGER,
    metric_c1       INTEGER,
    metric_c2       INTEGER,
    metric_c3       INTEGER,
    metric_c4       INTEGER,
    metric_d1       REAL,
    metric_d2       REAL,
    metric_d3       INTEGER,
    metric_e1       INTEGER,
    metric_e2       INTEGER,
    metric_e3       INTEGER,
    import_errors   TEXT
);
"""

PIPELINE_STATUS_SCHEMA = """
CREATE TABLE IF NOT EXISTS pipeline_status (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date        TEXT NOT NULL,
    run_timestamp   TEXT NOT NULL,
    status          TEXT NOT NULL,
    primary_ok      INTEGER NOT NULL,
    secondary_ok    INTEGER NOT NULL,
    retries_used    INTEGER DEFAULT 0,
    missing_fields  TEXT,
    error_message   TEXT
);
CREATE INDEX IF NOT EXISTS idx_ps_date ON pipeline_status(run_date);
"""


# ─── Reference rows ────────────────────────────────────────────────────────
COMPLETE_ROW = {
    "report_date": "2026-04-10",
    "metric_a1": 120,
    "metric_a2": 350,
    "metric_b1": 80,
    "metric_b2": 200,
    "metric_b3": 450,
    "metric_c1": 95,
    "metric_c2": 280,
    "metric_c3": 510,
    "metric_c4": 900,
    "metric_d1": 125000.50,
    "metric_d2": 112500.00,
    "metric_d3": 310,
    "metric_e1": 21,
    "metric_e2": 5,
    "metric_e3": 12,
    "import_errors": None,
}

# Only the secondary report's fields are populated.
SECONDARY_ONLY_ROW = {
    "report_date": "2026-04-09",
    "metric_a1": None,
    "metric_a2": None,
    "metric_b1": None,
    "metric_b2": None,
    "metric_b3": None,
    "metric_c1": None,
    "metric_c2": None,
    "metric_c3": None,
    "metric_c4": None,
    "metric_d1": None,
    "metric_d2": None,
    "metric_d3": None,
    "metric_e1": 21,
    "metric_e2": 5,
    "metric_e3": 12,
    "import_errors": None,
}

# Only the primary report's fields are populated.
PRIMARY_ONLY_ROW = {
    "report_date": "2026-04-08",
    "metric_a1": 110,
    "metric_a2": 330,
    "metric_b1": 75,
    "metric_b2": 190,
    "metric_b3": 430,
    "metric_c1": 88,
    "metric_c2": 270,
    "metric_c3": 495,
    "metric_c4": 870,
    "metric_d1": 118000.00,
    "metric_d2": 106000.00,
    "metric_d3": 295,
    "metric_e1": None,
    "metric_e2": None,
    "metric_e3": None,
    "import_errors": None,
}


def _insert_row(conn: sqlite3.Connection, row: dict) -> None:
    columns = ", ".join(row.keys())
    placeholders = ", ".join("?" * len(row))
    conn.execute(
        f"INSERT INTO daily_metrics ({columns}) VALUES ({placeholders})",
        list(row.values()),
    )
    conn.commit()


@pytest.fixture
def dashboard_db(tmp_path):
    """A temporary SQLite DB pre-populated with three reference rows."""
    db_path = tmp_path / "dashboard.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(DAILY_METRICS_SCHEMA + PIPELINE_STATUS_SCHEMA)
    _insert_row(conn, COMPLETE_ROW)
    _insert_row(conn, SECONDARY_ONLY_ROW)
    _insert_row(conn, PRIMARY_ONLY_ROW)
    conn.close()
    return db_path


@pytest.fixture
def test_client(dashboard_db):
    """A starlette TestClient with the DB path patched onto the temporary DB."""
    from starlette.testclient import TestClient

    from src import app as app_module

    original_db_path = app_module.DB_PATH
    app_module.DB_PATH = dashboard_db

    client = TestClient(app_module.app, raise_server_exceptions=True)

    yield client, dashboard_db

    app_module.DB_PATH = original_db_path
