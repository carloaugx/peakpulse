from __future__ import annotations

import json
import threading
from collections import deque
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rich.console import Console

from peakpulse.auth import load_tokens
from peakpulse.client import StravaClient
from peakpulse.config import Settings
from peakpulse.garmin_client import GarminPersonalClient
from peakpulse.storage import Storage
from peakpulse.strava_import import import_strava_export_zip
from peakpulse.sync import SyncReport, run_sync, run_wellness_sync


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SyncManager:
    """Thread-safe controller for running Strava syncs from the desktop UI."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._logs: deque[dict[str, str]] = deque(maxlen=150)

        self._state: dict[str, Any] = {
            "running": False,
            "phase": "idle",
            "current": 0,
            "total": 0,
            "message": "Ready",
            "waiting_seconds": 0,
            "wait_until_epoch": None,
            "rate_limit": self._load_persisted_rate_limit(),
            "last_report": None,
            "last_error": None,
            "last_started_at": None,
            "last_finished_at": None,
        }

    def _load_persisted_rate_limit(self) -> dict[str, int]:
        default = {
            "short_usage": 0,
            "short_limit": 100,
            "daily_usage": 0,
            "daily_limit": 1000,
        }
        if not self.settings.db_path.exists():
            return default
        try:
            with Storage(self.settings.db_path, self.settings.streams_dir) as storage:
                raw = storage.get_sync_state("last_rate_limit")
                if raw:
                    parsed = json.loads(raw)
                    return {**default, **parsed}
        except Exception:
            pass
        return default

    def _append_log(self, level: str, text: str) -> None:
        with self._lock:
            self._logs.append(
                {
                    "timestamp": _now_iso(),
                    "level": level,
                    "text": text,
                }
            )

    def _update_progress(self, payload: dict[str, Any]) -> None:
        with self._lock:
            for key, value in payload.items():
                self._state[key] = value

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            snap = dict(self._state)
            snap["logs"] = list(self._logs)
            return snap

    def start_sync(
        self,
        *,
        full: bool = False,
        lookback_days: int = 7,
        include_details: bool = True,
        include_streams: bool = True,
        include_photos: bool = False,
        include_wellness: bool = True,
        wellness_only: bool = False,
        limit: int | None = None,
        wait_on_short_limit: bool = True,
    ) -> tuple[bool, str]:
        strava_ready = bool(load_tokens(self.settings.tokens_path))
        garmin_ready = self.settings.has_garmin_credentials

        if wellness_only:
            if not garmin_ready:
                return False, "Garmin Connect Personal API Key is not configured in Settings → Integrations."
        else:
            if not strava_ready and not (include_wellness and garmin_ready):
                return False, "Connect Strava or configure Garmin Connect in Settings → Integrations first."

        with self._lock:
            if self._state["running"]:
                return False, "A sync job is already running."
            self._stop_event.clear()
            start_label = "Starting Health sync (Garmin Connect)..." if wellness_only else "Starting sync..."
            self._state.update(
                {
                    "running": True,
                    "phase": "starting",
                    "current": 0,
                    "total": 0,
                    "message": start_label,
                    "waiting_seconds": 0,
                    "wait_until_epoch": None,
                    "last_error": None,
                    "last_started_at": _now_iso(),
                }
            )
            self._logs.append(
                {
                    "timestamp": _now_iso(),
                    "level": "info",
                    "text": (
                        f"Started sync (wellness_only={wellness_only}, full={full}, "
                        f"details={include_details}, streams={include_streams}, "
                        f"photos={include_photos}, wellness={include_wellness}, limit={limit or 'all'})"
                    ),
                }
            )

        def _worker() -> None:
            console = Console(quiet=True)
            try:
                self.settings.ensure_dirs()
                report = SyncReport()
                with Storage(self.settings.db_path, self.settings.streams_dir) as storage:
                    if not wellness_only and strava_ready:
                        with StravaClient(self.settings) as client:
                            report = run_sync(
                                client=client,
                                storage=storage,
                                console=console,
                                full=full,
                                lookback_days=lookback_days,
                                include_details=include_details,
                                include_streams=include_streams,
                                include_photos=include_photos,
                                limit=limit,
                                wait_on_short_limit=wait_on_short_limit,
                                stop_event=self._stop_event,
                                on_progress=self._update_progress,
                                on_log=self._append_log,
                            )

                    should_run_wellness = (
                        (wellness_only or include_wellness)
                        and garmin_ready
                        and not report.cancelled
                    )
                    if should_run_wellness:
                        try:
                            with GarminPersonalClient(self.settings) as garmin_client:
                                w_ins, w_upd, w_cancelled = run_wellness_sync(
                                    client=garmin_client,
                                    storage=storage,
                                    console=console,
                                    full=full,
                                    lookback_days=max(lookback_days, 14),
                                    stop_event=self._stop_event,
                                    on_progress=self._update_progress,
                                    on_log=self._append_log,
                                )
                                report.wellness_days_inserted = w_ins
                                report.wellness_days_updated = w_upd
                                if w_cancelled:
                                    report.cancelled = True
                        except Exception as w_exc:
                            if wellness_only or not strava_ready:
                                raise
                            self._append_log("warning", f"Health sync (Garmin) error: {w_exc}")

                with self._lock:
                    self._state["last_report"] = asdict(report)
                    if report.cancelled:
                        self._state["phase"] = "stopped"
                        self._state["message"] = "Sync stopped by user. Progress saved."
                        self._logs.append(
                            {
                                "timestamp": _now_iso(),
                                "level": "warning",
                                "text": "Sync stopped by user. All fetched data was saved.",
                            }
                        )
                    elif report.stopped_by_rate_limit == "daily":
                        self._state["phase"] = "rate_limited"
                        self._state["message"] = (
                            "Daily Strava API limit reached. Resume after midnight UTC."
                        )
                        self._logs.append(
                            {
                                "timestamp": _now_iso(),
                                "level": "warning",
                                "text": "Daily Strava API limit reached. Progress saved.",
                            }
                        )
                    elif report.stopped_by_rate_limit == "short_term":
                        self._state["phase"] = "rate_limited"
                        self._state["message"] = "15-minute API rate limit reached."
                        self._logs.append(
                            {
                                "timestamp": _now_iso(),
                                "level": "warning",
                                "text": "15-minute API rate limit reached (--no-wait).",
                            }
                        )
                    else:
                        self._state["phase"] = "completed"
                        if wellness_only or not strava_ready:
                            self._state["message"] = (
                                f"Health sync completed: +{report.wellness_days_inserted} new days, "
                                f"{report.wellness_days_updated} updated."
                            )
                        else:
                            photo_suffix = (
                                f", {report.photos_downloaded} photos"
                                if report.photos_downloaded > 0
                                else ""
                            )
                            wellness_suffix = (
                                f", +{report.wellness_days_inserted} health days"
                                if report.wellness_days_inserted > 0
                                else (
                                    f", {report.wellness_days_updated} health days updated"
                                    if report.wellness_days_updated > 0
                                    else ""
                                )
                            )
                            self._state["message"] = (
                                f"Sync completed: +{report.summaries_inserted} new, "
                                f"{report.details_synced} details, {report.streams_synced} streams"
                                f"{photo_suffix}{wellness_suffix}."
                            )
                        self._logs.append(
                            {
                                "timestamp": _now_iso(),
                                "level": "success",
                                "text": self._state["message"],
                            }
                        )
            except Exception as exc:
                with self._lock:
                    self._state["phase"] = "error"
                    self._state["last_error"] = str(exc)
                    self._state["message"] = f"Sync error: {exc}"
                    self._logs.append(
                        {
                            "timestamp": _now_iso(),
                            "level": "error",
                            "text": str(exc),
                        }
                    )
            finally:
                with self._lock:
                    self._state["running"] = False
                    self._state["waiting_seconds"] = 0
                    self._state["wait_until_epoch"] = None
                    self._state["last_finished_at"] = _now_iso()

        self._thread = threading.Thread(target=_worker, name="peakpulse-sync", daemon=True)
        self._thread.start()
        return True, "Sync started."

    def start_strava_import(
        self,
        zip_path: Path,
        *,
        display_name: str | None = None,
        overwrite: bool = False,
        import_photos: bool = False,
        cleanup_zip: bool = False,
    ) -> tuple[bool, str]:
        """Run a Strava Bulk Export ZIP import in the background with live SSE progress."""
        label = display_name or zip_path.name
        with self._lock:
            if self._state["running"]:
                return False, "A sync or import job is already running."
            self._stop_event.clear()
            self._state.update(
                {
                    "running": True,
                    "phase": "import",
                    "current": 0,
                    "total": 0,
                    "message": f"Starting Strava export import ({label})...",
                    "waiting_seconds": 0,
                    "wait_until_epoch": None,
                    "last_error": None,
                    "last_started_at": _now_iso(),
                }
            )
            self._logs.append(
                {
                    "timestamp": _now_iso(),
                    "level": "info",
                    "text": (
                        f"Started Strava export import: {label} "
                        f"(overwrite={overwrite}, photos={import_photos})"
                    ),
                }
            )

        def _worker() -> None:
            console = Console(quiet=True)
            try:
                self.settings.ensure_dirs()
                with Storage(self.settings.db_path, self.settings.streams_dir) as storage:
                    report = import_strava_export_zip(
                        zip_path=zip_path,
                        storage=storage,
                        console=console,
                        overwrite=overwrite,
                        import_photos=import_photos,
                        stop_event=self._stop_event,
                        on_progress=self._update_progress,
                        on_log=self._append_log,
                    )

                with self._lock:
                    self._state["last_report"] = asdict(report)
                    if report.cancelled:
                        self._state["phase"] = "stopped"
                        self._state["message"] = (
                            f"Import stopped by user (+{report.activities_inserted} imported, "
                            f"{report.activities_skipped} skipped)."
                        )
                    else:
                        self._state["phase"] = "completed"
                        parts = [f"+{report.activities_inserted} new"]
                        if report.activities_updated > 0:
                            parts.append(f"{report.activities_updated} updated")
                        if report.activities_skipped > 0:
                            parts.append(f"{report.activities_skipped} skipped")
                        if report.streams_imported > 0:
                            parts.append(f"{report.streams_imported} streams")
                        if report.photos_imported > 0:
                            parts.append(f"{report.photos_imported} photos")
                        if report.errors > 0:
                            parts.append(f"{report.errors} errors")
                        self._state["message"] = "Strava export imported: " + ", ".join(parts) + "."
                        self._logs.append(
                            {
                                "timestamp": _now_iso(),
                                "level": "success",
                                "text": self._state["message"],
                            }
                        )
            except Exception as exc:
                with self._lock:
                    self._state["phase"] = "error"
                    self._state["last_error"] = str(exc)
                    self._state["message"] = f"Import error: {exc}"
                    self._logs.append(
                        {
                            "timestamp": _now_iso(),
                            "level": "error",
                            "text": str(exc),
                        }
                    )
            finally:
                if cleanup_zip:
                    try:
                        zip_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                with self._lock:
                    self._state["running"] = False
                    self._state["waiting_seconds"] = 0
                    self._state["wait_until_epoch"] = None
                    self._state["last_finished_at"] = _now_iso()

        self._thread = threading.Thread(target=_worker, name="peakpulse-import", daemon=True)
        self._thread.start()
        return True, "Strava export import started."

    def stop_sync(self) -> tuple[bool, str]:
        with self._lock:
            if not self._state["running"]:
                return False, "No sync job is currently running."
            self._stop_event.set()
            self._state["message"] = "Stopping sync cleanly..."
            self._logs.append(
                {
                    "timestamp": _now_iso(),
                    "level": "warning",
                    "text": "Stop requested. Finishing current item...",
                }
            )
        return True, "Stop requested."
