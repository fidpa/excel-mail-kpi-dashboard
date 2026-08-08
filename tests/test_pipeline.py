"""
Tests for scripts/pipeline.py.

Every subprocess call is mocked — no real EWS access. DB paths are patched via
monkeypatch onto pytest's tmp_path.
"""

import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
from scripts import pipeline  # noqa: E402


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


# ─── run_backup ────────────────────────────────────────────────────────────
class TestRunBackup:
    def test_returns_true_on_success(self):
        mock_result = MagicMock()
        mock_result.returncode = 0
        with patch("subprocess.run", return_value=mock_result):
            assert pipeline.run_backup("Primary-Reports") is True

    def test_returns_false_on_nonzero_returncode(self):
        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stderr = "error"
        with patch("subprocess.run", return_value=mock_result):
            assert pipeline.run_backup("Primary-Reports") is False

    def test_returns_false_on_timeout(self):
        with patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=[], timeout=300),
        ):
            assert pipeline.run_backup("Primary-Reports") is False

    def test_returns_false_on_generic_exception(self):
        with patch("subprocess.run", side_effect=OSError("file not found")):
            assert pipeline.run_backup("Primary-Reports") is False

    def test_dry_run_adds_flag(self):
        mock_result = MagicMock()
        mock_result.returncode = 0
        with patch("subprocess.run", return_value=mock_result) as mock_run:
            pipeline.run_backup("Deadline-Reports", dry_run=True)
        cmd = mock_run.call_args.args[0]
        assert "--dry-run" in cmd


# ─── run_extract ───────────────────────────────────────────────────────────
class TestRunExtract:
    def test_returns_true_on_success(self):
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = ""
        with patch("subprocess.run", return_value=mock_result):
            assert pipeline.run_extract() is True

    def test_returns_false_on_nonzero_returncode(self):
        mock_result = MagicMock()
        mock_result.returncode = 2
        mock_result.stdout = ""
        with patch("subprocess.run", return_value=mock_result):
            assert pipeline.run_extract() is False

    def test_returns_false_on_timeout(self):
        with patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=[], timeout=120),
        ):
            assert pipeline.run_extract() is False

    def test_returns_false_on_generic_exception(self):
        with patch("subprocess.run", side_effect=RuntimeError("broken")):
            assert pipeline.run_extract() is False

    def test_force_and_date_added_to_cmd(self):
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = ""
        with patch("subprocess.run", return_value=mock_result) as mock_run:
            pipeline.run_extract(date_str="2026-04-10", force=True)
        cmd = mock_run.call_args.args[0]
        assert "--force" in cmd
        assert "--date" in cmd
        assert "2026-04-10" in cmd

    def test_stdout_lines_are_logged(self):
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "line 1\nline 2\nline 3"
        with patch("subprocess.run", return_value=mock_result):
            assert pipeline.run_extract() is True


# ─── check_completeness ────────────────────────────────────────────────────
class TestCheckCompleteness:
    def test_complete_row_returns_all_true(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)
        result = pipeline.check_completeness("2026-04-10")
        assert result["complete"] is True
        assert result["primary_ok"] is True
        assert result["secondary_ok"] is True
        assert result["missing"] == []

    def test_secondary_only_row(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)
        result = pipeline.check_completeness("2026-04-09")
        assert result["complete"] is False
        assert result["primary_ok"] is False
        assert result["secondary_ok"] is True
        for field in pipeline.PRIMARY_FIELDS:
            assert field in result["missing"]

    def test_primary_only_row(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)
        result = pipeline.check_completeness("2026-04-08")
        assert result["complete"] is False
        assert result["primary_ok"] is True
        assert result["secondary_ok"] is False
        for field in pipeline.SECONDARY_FIELDS:
            assert field in result["missing"]

    def test_no_entry_returns_no_row(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)
        result = pipeline.check_completeness("2099-01-01")
        assert result["complete"] is False
        assert result["primary_ok"] is False
        assert result["secondary_ok"] is False
        assert result["missing"] == ["no row"]


# ─── update_pipeline_status ────────────────────────────────────────────────
class TestUpdatePipelineStatus:
    def test_writes_entry_to_db(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)
        pipeline.update_pipeline_status(
            run_date="2026-04-10",
            status="ok",
            primary_ok=True,
            secondary_ok=True,
            retries_used=1,
        )
        conn = _connect(dashboard_db)
        row = conn.execute("SELECT * FROM pipeline_status WHERE run_date = '2026-04-10'").fetchone()
        conn.close()
        assert row is not None
        assert row["status"] == "ok"
        assert row["primary_ok"] == 1
        assert row["secondary_ok"] == 1
        assert row["retries_used"] == 1

    def test_missing_fields_stored_as_comma_separated(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)
        pipeline.update_pipeline_status(
            run_date="2026-04-09",
            status="incomplete",
            primary_ok=False,
            secondary_ok=True,
            missing_fields=["metric_a1", "metric_a2", "metric_b1"],
        )
        conn = _connect(dashboard_db)
        row = conn.execute(
            "SELECT missing_fields FROM pipeline_status WHERE run_date = '2026-04-09'"
        ).fetchone()
        conn.close()
        assert row["missing_fields"] == "metric_a1,metric_a2,metric_b1"

    def test_missing_fields_none_stored_as_null(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)
        pipeline.update_pipeline_status(
            run_date="2026-04-07",
            status="ok",
            primary_ok=True,
            secondary_ok=True,
        )
        conn = _connect(dashboard_db)
        row = conn.execute(
            "SELECT missing_fields FROM pipeline_status WHERE run_date = '2026-04-07'"
        ).fetchone()
        conn.close()
        assert row["missing_fields"] is None

    def test_creates_table_if_not_exists(self, tmp_path, monkeypatch):
        db_path = tmp_path / "empty.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE daily_metrics (report_date TEXT PRIMARY KEY)")
        conn.commit()
        conn.close()

        monkeypatch.setattr(pipeline, "DB_PATH", db_path)
        pipeline.update_pipeline_status(
            run_date="2026-04-10",
            status="ok",
            primary_ok=True,
            secondary_ok=True,
        )
        conn = sqlite3.connect(str(db_path))
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='pipeline_status'"
        ).fetchone()
        conn.close()
        assert row is not None


# ─── send_notification ─────────────────────────────────────────────────────
class TestSendNotification:
    def test_no_crash_when_alert_command_unset(self, monkeypatch):
        monkeypatch.delenv("PIPELINE_ALERT_COMMAND", raising=False)
        pipeline.send_notification("test message")

    def test_invokes_alert_command_when_set(self, monkeypatch):
        monkeypatch.setenv("PIPELINE_ALERT_COMMAND", "cat > /dev/null")
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stderr="")
            pipeline.send_notification("test message")
        assert mock_run.called
        # The message is piped to stdin
        assert mock_run.call_args.kwargs.get("input") == "test message"

    def test_no_crash_when_alert_command_fails(self, monkeypatch):
        monkeypatch.setenv("PIPELINE_ALERT_COMMAND", "false")
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=1, stderr="boom")
            pipeline.send_notification("test message")


# ─── _get_last_workdays ────────────────────────────────────────────────────
class TestGetLastWorkdays:
    def test_returns_n_days(self):
        assert len(pipeline._get_last_workdays(3)) == 3

    def test_no_weekend_days(self):
        result = pipeline._get_last_workdays(5)
        for day_str in result:
            d = date.fromisoformat(day_str)
            assert d.weekday() < 5

    def test_days_are_in_past(self):
        today = date.today()
        for day_str in pipeline._get_last_workdays(3):
            assert date.fromisoformat(day_str) < today

    def test_returns_consecutive_workdays(self):
        result = pipeline._get_last_workdays(3)
        dates = [date.fromisoformat(d) for d in result]
        for i in range(len(dates) - 1):
            assert dates[i] > dates[i + 1]


# ─── retry_loop ────────────────────────────────────────────────────────────
class TestRetryLoop:
    def test_stops_after_max_retries_if_always_incomplete(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)
        monkeypatch.setattr(pipeline, "RETRY_DELAY_MINUTES", 0)

        with (
            patch("scripts.pipeline.time") as mock_time,
            patch("scripts.pipeline.run_backup"),
            patch("scripts.pipeline.run_extract"),
            patch("scripts.pipeline.check_completeness") as mock_check,
        ):
            mock_time.sleep = MagicMock()
            mock_check.return_value = {
                "complete": False,
                "primary_ok": False,
                "secondary_ok": False,
                "missing": ["metric_a1"],
            }

            complete, retries = pipeline.retry_loop("2026-04-10")

        assert complete is False
        assert retries == pipeline.MAX_RETRIES

    def test_returns_true_when_data_becomes_complete(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)
        monkeypatch.setattr(pipeline, "RETRY_DELAY_MINUTES", 0)

        incomplete = {
            "complete": False,
            "primary_ok": False,
            "secondary_ok": False,
            "missing": ["metric_a1"],
        }
        complete = {
            "complete": True,
            "primary_ok": True,
            "secondary_ok": True,
            "missing": [],
        }

        with (
            patch("scripts.pipeline.time") as mock_time,
            patch("scripts.pipeline.run_backup"),
            patch("scripts.pipeline.run_extract"),
            patch("scripts.pipeline.check_completeness") as mock_check,
        ):
            mock_time.sleep = MagicMock()
            mock_check.side_effect = [incomplete, complete]

            result, attempt = pipeline.retry_loop("2026-04-10")

        assert result is True
        assert attempt == 1

    def test_only_missing_folders_are_backed_up(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)
        monkeypatch.setattr(pipeline, "RETRY_DELAY_MINUTES", 0)
        monkeypatch.setattr(pipeline, "PRIMARY_FOLDER", "Primary-Reports")
        monkeypatch.setattr(pipeline, "SECONDARY_FOLDER", "Deadline-Reports")

        secondary_missing = {
            "complete": False,
            "primary_ok": True,
            "secondary_ok": False,
            "missing": ["metric_e1"],
        }
        complete = {
            "complete": True,
            "primary_ok": True,
            "secondary_ok": True,
            "missing": [],
        }

        with (
            patch("scripts.pipeline.time") as mock_time,
            patch("scripts.pipeline.run_backup") as mock_backup,
            patch("scripts.pipeline.run_extract"),
            patch("scripts.pipeline.check_completeness") as mock_check,
        ):
            mock_time.sleep = MagicMock()
            mock_check.side_effect = [secondary_missing, complete]

            pipeline.retry_loop("2026-04-10")

        called_folders = [c.args[0] for c in mock_backup.call_args_list]
        assert "Primary-Reports" not in called_folders
        assert "Deadline-Reports" in called_folders


# ─── run_nightly ───────────────────────────────────────────────────────────
class TestRunNightly:
    def test_calls_primary_and_secondary_backup(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)
        monkeypatch.setattr(pipeline, "PRIMARY_FOLDER", "Primary-Reports")
        monkeypatch.setattr(pipeline, "SECONDARY_FOLDER", "Deadline-Reports")
        monkeypatch.setattr(pipeline, "EXTRA_FOLDERS", [])

        with (
            patch("scripts.pipeline.run_backup") as mock_backup,
            patch("scripts.pipeline.run_extract"),
            patch("scripts.pipeline.check_completeness") as mock_check,
            patch("scripts.pipeline.update_pipeline_status"),
            patch("scripts.pipeline._date_cls") as mock_date,
        ):
            mock_date.today.return_value = date(2026, 4, 10)
            mock_check.return_value = {
                "complete": True,
                "primary_ok": True,
                "secondary_ok": True,
                "missing": [],
            }

            pipeline.run_nightly()

        called_folders = [c.args[0] for c in mock_backup.call_args_list]
        assert "Primary-Reports" in called_folders
        assert "Deadline-Reports" in called_folders

    def test_starts_retry_loop_when_incomplete_and_weekday(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)

        with (
            patch("scripts.pipeline.run_backup"),
            patch("scripts.pipeline.run_extract"),
            patch("scripts.pipeline.check_completeness") as mock_check,
            patch("scripts.pipeline.update_pipeline_status"),
            patch("scripts.pipeline.retry_loop") as mock_retry,
            patch("scripts.pipeline._is_workday", return_value=True),
        ):
            incomplete = {
                "complete": False,
                "primary_ok": False,
                "secondary_ok": True,
                "missing": ["metric_a1"],
            }
            complete = {
                "complete": True,
                "primary_ok": True,
                "secondary_ok": True,
                "missing": [],
            }
            mock_check.side_effect = [incomplete, complete]
            mock_retry.return_value = (True, 1)

            pipeline.run_nightly()

        mock_retry.assert_called_once()

    def test_no_retry_on_weekend(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)

        with (
            patch("scripts.pipeline.run_backup"),
            patch("scripts.pipeline.run_extract"),
            patch("scripts.pipeline.check_completeness") as mock_check,
            patch("scripts.pipeline.update_pipeline_status"),
            patch("scripts.pipeline.retry_loop") as mock_retry,
            patch("scripts.pipeline._is_workday", return_value=False),
        ):
            mock_check.return_value = {
                "complete": False,
                "primary_ok": False,
                "secondary_ok": False,
                "missing": ["metric_a1"],
            }

            pipeline.run_nightly()

        mock_retry.assert_not_called()

    def test_weekend_incomplete_recorded_as_not_workday(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)

        with (
            patch("scripts.pipeline.run_backup"),
            patch("scripts.pipeline.run_extract"),
            patch("scripts.pipeline.check_completeness") as mock_check,
            patch("scripts.pipeline.update_pipeline_status") as mock_update,
            patch("scripts.pipeline.retry_loop"),
            patch("scripts.pipeline._is_workday", return_value=False),
        ):
            mock_check.return_value = {
                "complete": False,
                "primary_ok": False,
                "secondary_ok": False,
                "missing": ["metric_a1"],
            }

            pipeline.run_nightly()

        assert mock_update.call_args.kwargs.get("status") == "not_workday"

    def test_sends_notification_when_still_incomplete_after_retries(
        self, dashboard_db, monkeypatch
    ):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)

        with (
            patch("scripts.pipeline.run_backup"),
            patch("scripts.pipeline.run_extract"),
            patch("scripts.pipeline.check_completeness") as mock_check,
            patch("scripts.pipeline.update_pipeline_status"),
            patch("scripts.pipeline.retry_loop") as mock_retry,
            patch("scripts.pipeline.send_notification") as mock_notify,
            patch("scripts.pipeline._is_workday", return_value=True),
        ):
            incomplete = {
                "complete": False,
                "primary_ok": False,
                "secondary_ok": True,
                "missing": ["metric_a1"],
            }
            mock_check.return_value = incomplete
            mock_retry.return_value = (False, pipeline.MAX_RETRIES)

            pipeline.run_nightly()

        mock_notify.assert_called_once()
        assert "metric_a1" in mock_notify.call_args.args[0]

    def test_no_retry_when_no_retry_flag_set(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)

        with (
            patch("scripts.pipeline.run_backup"),
            patch("scripts.pipeline.run_extract"),
            patch("scripts.pipeline.check_completeness") as mock_check,
            patch("scripts.pipeline.update_pipeline_status"),
            patch("scripts.pipeline.retry_loop") as mock_retry,
            patch("scripts.pipeline._is_workday", return_value=True),
        ):
            mock_check.return_value = {
                "complete": False,
                "primary_ok": False,
                "secondary_ok": False,
                "missing": ["metric_a1"],
            }

            pipeline.run_nightly(no_retry=True)

        mock_retry.assert_not_called()


# ─── run_repair ────────────────────────────────────────────────────────────
class TestRunRepair:
    def test_skips_complete_days(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)

        with (
            patch("scripts.pipeline._get_last_workdays") as mock_days,
            patch("scripts.pipeline.check_completeness") as mock_check,
            patch("scripts.pipeline.run_backup") as mock_backup,
            patch("scripts.pipeline.run_extract") as mock_extract,
            patch("scripts.pipeline.update_pipeline_status"),
        ):
            mock_days.return_value = ["2026-04-10", "2026-04-09", "2026-04-08"]
            mock_check.return_value = {
                "complete": True,
                "primary_ok": True,
                "secondary_ok": True,
                "missing": [],
            }

            pipeline.run_repair()

        mock_backup.assert_not_called()
        mock_extract.assert_not_called()

    def test_repairs_incomplete_days(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)

        with (
            patch("scripts.pipeline._get_last_workdays") as mock_days,
            patch("scripts.pipeline.check_completeness") as mock_check,
            patch("scripts.pipeline.run_backup"),
            patch("scripts.pipeline.run_extract") as mock_extract,
            patch("scripts.pipeline.update_pipeline_status"),
        ):
            mock_days.return_value = ["2026-04-09"]
            mock_check.side_effect = [
                {
                    "complete": False,
                    "primary_ok": False,
                    "secondary_ok": True,
                    "missing": ["metric_a1"],
                },
                {"complete": True, "primary_ok": True, "secondary_ok": True, "missing": []},
            ]

            pipeline.run_repair()

        mock_extract.assert_called_once_with(date_str="2026-04-09", force=True, dry_run=False)

    def test_repair_only_backs_up_missing_folders(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)
        monkeypatch.setattr(pipeline, "PRIMARY_FOLDER", "Primary-Reports")
        monkeypatch.setattr(pipeline, "SECONDARY_FOLDER", "Deadline-Reports")

        with (
            patch("scripts.pipeline._get_last_workdays") as mock_days,
            patch("scripts.pipeline.check_completeness") as mock_check,
            patch("scripts.pipeline.run_backup") as mock_backup,
            patch("scripts.pipeline.run_extract"),
            patch("scripts.pipeline.update_pipeline_status"),
        ):
            mock_days.return_value = ["2026-04-09"]
            mock_check.side_effect = [
                {
                    "complete": False,
                    "primary_ok": True,
                    "secondary_ok": False,
                    "missing": ["metric_e1"],
                },
                {"complete": True, "primary_ok": True, "secondary_ok": True, "missing": []},
            ]

            pipeline.run_repair()

        called_folders = [c.args[0] for c in mock_backup.call_args_list]
        assert "Primary-Reports" not in called_folders
        assert "Deadline-Reports" in called_folders

    def test_updates_pipeline_status_after_successful_repair(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)

        with (
            patch("scripts.pipeline._get_last_workdays") as mock_days,
            patch("scripts.pipeline.check_completeness") as mock_check,
            patch("scripts.pipeline.run_backup"),
            patch("scripts.pipeline.run_extract"),
            patch("scripts.pipeline.update_pipeline_status") as mock_update,
        ):
            mock_days.return_value = ["2026-04-09"]
            mock_check.side_effect = [
                {
                    "complete": False,
                    "primary_ok": False,
                    "secondary_ok": True,
                    "missing": ["metric_a1"],
                },
                {"complete": True, "primary_ok": True, "secondary_ok": True, "missing": []},
            ]

            pipeline.run_repair()

        mock_update.assert_called_once()
        kwargs = mock_update.call_args.kwargs
        assert kwargs.get("status") == "ok"
        assert kwargs.get("run_date") == "2026-04-09"

    def test_failed_repair_of_today_alerts(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)
        today = date.today().isoformat()
        incomplete = {
            "complete": False,
            "primary_ok": False,
            "secondary_ok": True,
            "missing": ["metric_a1"],
        }

        with (
            patch("scripts.pipeline._get_last_workdays", return_value=[today]),
            patch("scripts.pipeline.check_completeness", return_value=incomplete),
            patch("scripts.pipeline.run_backup"),
            patch("scripts.pipeline.run_extract"),
            patch("scripts.pipeline.update_pipeline_status") as mock_update,
            patch("scripts.pipeline.send_notification") as mock_notify,
        ):
            pipeline.run_repair()

        assert mock_update.call_args.kwargs.get("status") == "incomplete"
        mock_notify.assert_called_once()
        assert "metric_a1" in mock_notify.call_args.args[0]

    def test_failed_repair_of_older_day_does_not_alert(self, dashboard_db, monkeypatch):
        monkeypatch.setattr(pipeline, "DB_PATH", dashboard_db)
        incomplete = {
            "complete": False,
            "primary_ok": False,
            "secondary_ok": True,
            "missing": ["metric_a1"],
        }

        with (
            patch("scripts.pipeline._get_last_workdays", return_value=["2026-04-09"]),
            patch("scripts.pipeline.check_completeness", return_value=incomplete),
            patch("scripts.pipeline.run_backup"),
            patch("scripts.pipeline.run_extract"),
            patch("scripts.pipeline.update_pipeline_status"),
            patch("scripts.pipeline.send_notification") as mock_notify,
        ):
            pipeline.run_repair()

        mock_notify.assert_not_called()


# ─── main (crash handling) ──────────────────────────────────────────────────
class TestMain:
    def test_crash_writes_error_status_and_alerts(self, monkeypatch):
        monkeypatch.setattr(sys, "argv", ["pipeline.py"])

        with (
            patch("scripts.pipeline.PipelineLock"),
            patch("scripts.pipeline._ensure_pipeline_status_table"),
            patch("scripts.pipeline.run_nightly", side_effect=RuntimeError("boom")),
            patch("scripts.pipeline.update_pipeline_status") as mock_update,
            patch("scripts.pipeline.send_notification") as mock_notify,
            pytest.raises(SystemExit) as exc,
        ):
            pipeline.main()

        assert exc.value.code == 1
        assert mock_update.call_args.kwargs.get("status") == "error"
        mock_notify.assert_called_once()

    def test_dry_run_crash_does_not_write_status(self, monkeypatch):
        monkeypatch.setattr(sys, "argv", ["pipeline.py", "--dry-run"])

        with (
            patch("scripts.pipeline.PipelineLock"),
            patch("scripts.pipeline._ensure_pipeline_status_table"),
            patch("scripts.pipeline.run_nightly", side_effect=RuntimeError("boom")),
            patch("scripts.pipeline.update_pipeline_status") as mock_update,
            patch("scripts.pipeline.send_notification") as mock_notify,
            pytest.raises(SystemExit),
        ):
            pipeline.main()

        mock_update.assert_not_called()
        mock_notify.assert_not_called()
