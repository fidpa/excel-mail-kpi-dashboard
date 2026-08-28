"""
Tests for GET /api/pipeline/status in src/app.py.

The endpoint is in AUTH_SKIP, so no auth cookie is required.
DB_PATH is patched onto the temporary fixture DB.
"""

import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))
from src import app as app_module  # noqa: E402


@pytest.fixture
def pipeline_db(tmp_path):
    """Fresh SQLite DB with `daily_metrics` and `pipeline_status`, no rows."""
    db_path = tmp_path / "test_pipeline_status.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript("""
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
    """)
    conn.commit()
    conn.close()
    return db_path


@pytest.fixture
def client(pipeline_db, monkeypatch):
    monkeypatch.setattr(app_module, "DB_PATH", pipeline_db)
    return TestClient(app_module.app, raise_server_exceptions=True), pipeline_db


# ─── Helpers ───────────────────────────────────────────────────────────────
def _insert_complete_metrics(db_path: Path, report_date: str) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        INSERT INTO daily_metrics VALUES (
            ?, 120, 350, 80, 200, 450, 95, 280, 510, 900,
            125000.50, 112500.00, 310, 21, 5, 12, NULL
        )
        """,
        (report_date,),
    )
    conn.commit()
    conn.close()


def _insert_incomplete_metrics(db_path: Path, report_date: str) -> None:
    """Insert a row where only the secondary report's fields are populated."""
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        INSERT INTO daily_metrics
            (report_date, metric_e1, metric_e2, metric_e3)
        VALUES (?, 21, 5, 12)
        """,
        (report_date,),
    )
    conn.commit()
    conn.close()


def _insert_pipeline_status_row(db_path: Path, run_date: str) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        INSERT INTO pipeline_status
            (run_date, run_timestamp, status, primary_ok, secondary_ok, retries_used)
        VALUES (?, '2026-04-10T02:00:00', 'ok', 1, 1, 0)
        """,
        (run_date,),
    )
    conn.commit()
    conn.close()


# ─── Tests ─────────────────────────────────────────────────────────────────
class TestGetPipelineStatus:
    def test_complete_data_today(self, client, monkeypatch):
        # Force workday so the status doesn't short-circuit to "not_workday".
        monkeypatch.setattr(app_module, "_is_workday", lambda d: True)
        test_client, db_path = client
        today = date.today().isoformat()
        _insert_complete_metrics(db_path, today)

        response = test_client.get("/api/pipeline/status")
        assert response.status_code == 200
        data = response.json()
        assert data["data_status"] == "complete"
        assert data["missing_fields"] == []
        assert data["today"] == today

    def test_incomplete_data_today(self, client, monkeypatch):
        monkeypatch.setattr(app_module, "_is_workday", lambda d: True)
        test_client, db_path = client
        today = date.today().isoformat()
        _insert_incomplete_metrics(db_path, today)

        response = test_client.get("/api/pipeline/status")
        assert response.status_code == 200
        data = response.json()
        assert data["data_status"] == "incomplete"
        assert len(data["missing_fields"]) > 0
        assert "metric_a1" in data["missing_fields"]
        assert "metric_d1" in data["missing_fields"]

    def test_no_entry_today(self, client, monkeypatch):
        monkeypatch.setattr(app_module, "_is_workday", lambda d: True)
        test_client, _ = client

        response = test_client.get("/api/pipeline/status")
        assert response.status_code == 200
        data = response.json()
        assert data["data_status"] == "missing"
        assert len(data["missing_fields"]) > 0

    def test_weekend_returns_not_workday(self, client, monkeypatch):
        monkeypatch.setattr(app_module, "_is_workday", lambda d: False)
        test_client, _ = client

        response = test_client.get("/api/pipeline/status")
        assert response.status_code == 200
        data = response.json()
        assert data["data_status"] == "not_workday"
        assert data["missing_fields"] == []
        assert data["is_workday"] is False

    def test_pipeline_status_table_missing(self, tmp_path, monkeypatch):
        db_path = tmp_path / "no_pipeline_status.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("""
            CREATE TABLE daily_metrics (
                report_date     TEXT PRIMARY KEY,
                metric_a1       INTEGER, metric_a2 INTEGER,
                metric_b1       INTEGER, metric_b2 INTEGER, metric_b3 INTEGER,
                metric_c1       INTEGER, metric_c2 INTEGER,
                metric_c3       INTEGER, metric_c4 INTEGER,
                metric_d1       REAL,    metric_d2 REAL, metric_d3 INTEGER,
                metric_e1       INTEGER, metric_e2 INTEGER, metric_e3 INTEGER,
                import_errors   TEXT
            )
        """)
        conn.commit()
        conn.close()

        monkeypatch.setattr(app_module, "DB_PATH", db_path)
        monkeypatch.setattr(app_module, "_is_workday", lambda d: True)
        test_client = TestClient(app_module.app, raise_server_exceptions=True)

        response = test_client.get("/api/pipeline/status")
        assert response.status_code == 200
        data = response.json()
        assert data["last_pipeline_run"] is None

    def test_last_pipeline_run_present(self, client, monkeypatch):
        monkeypatch.setattr(app_module, "_is_workday", lambda d: True)
        test_client, db_path = client
        today = date.today().isoformat()
        _insert_complete_metrics(db_path, today)
        _insert_pipeline_status_row(db_path, today)

        response = test_client.get("/api/pipeline/status")
        assert response.status_code == 200
        data = response.json()
        assert data["last_pipeline_run"] is not None
        assert data["last_pipeline_run"]["status"] == "ok"

    def test_no_auth_required(self, client):
        test_client, _ = client
        response = test_client.get("/api/pipeline/status", cookies={})
        assert response.status_code == 200

    def test_response_contains_today_field(self, client):
        test_client, _ = client
        response = test_client.get("/api/pipeline/status")
        assert response.status_code == 200
        data = response.json()
        assert "today" in data
        assert data["today"] == date.today().isoformat()

    def test_pipeline_stale_true_when_no_run(self, client, monkeypatch):
        monkeypatch.setattr(app_module, "_is_workday", lambda d: True)
        test_client, _ = client
        response = test_client.get("/api/pipeline/status")
        data = response.json()
        assert data["last_pipeline_run"] is None
        assert data["pipeline_stale"] is True

    def test_pipeline_stale_true_for_old_run(self, client, monkeypatch):
        monkeypatch.setattr(app_module, "_is_workday", lambda d: True)
        test_client, db_path = client
        today = date.today().isoformat()
        _insert_complete_metrics(db_path, today)
        _insert_pipeline_status_row(db_path, today)  # timestamp fixed in 2026-04

        response = test_client.get("/api/pipeline/status")
        assert response.json()["pipeline_stale"] is True

    def test_pipeline_stale_false_for_recent_run(self, client, monkeypatch):
        monkeypatch.setattr(app_module, "_is_workday", lambda d: True)
        test_client, db_path = client
        today = date.today().isoformat()
        _insert_complete_metrics(db_path, today)
        recent = datetime.now(timezone.utc).isoformat()
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            """
            INSERT INTO pipeline_status
                (run_date, run_timestamp, status, primary_ok, secondary_ok, retries_used)
            VALUES (?, ?, 'ok', 1, 1, 0)
            """,
            (today, recent),
        )
        conn.commit()
        conn.close()

        response = test_client.get("/api/pipeline/status")
        assert response.json()["pipeline_stale"] is False


class TestIsPipelineStale:
    def test_none_is_stale(self):
        assert app_module._is_pipeline_stale(None) is True

    def test_missing_timestamp_is_stale(self):
        assert app_module._is_pipeline_stale({"status": "ok"}) is True

    def test_unparseable_timestamp_is_stale(self):
        assert app_module._is_pipeline_stale({"run_timestamp": "not-a-date"}) is True

    def test_recent_timestamp_not_stale(self):
        ts = datetime.now(timezone.utc).isoformat()
        assert app_module._is_pipeline_stale({"run_timestamp": ts}) is False

    def test_old_timestamp_is_stale(self):
        ts = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat()
        assert app_module._is_pipeline_stale({"run_timestamp": ts}) is True

    def test_naive_recent_timestamp_not_stale(self):
        # Rows written before 0.3.1 carry no offset and must keep working.
        ts = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        assert app_module._is_pipeline_stale({"run_timestamp": ts}) is False

    def test_naive_old_timestamp_is_stale(self):
        ts = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=30)).isoformat()
        assert app_module._is_pipeline_stale({"run_timestamp": ts}) is True
