from __future__ import annotations

import json
import threading
from collections import deque
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from rich.console import Console

from peakpulse.client import StravaClient
from peakpulse.config import Settings
from peakpulse.storage import Storage
from peakpulse.sync import run_sync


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
        limit: int | None = None,
        wait_on_short_limit: bool = True,
    ) -> tuple[bool, str]:
        with self._lock:
            if self._state["running"]:
                return False, "A sync job is already running."
            self._stop_event.clear()
            self._state.update(
                {
                    "running": True,
                    "phase": "starting",
                    "current": 0,
                    "total": 0,
                    "message": "Starting Strava sync...",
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
                        f"Started sync (full={full}, details={include_details}, "
                        f"streams={include_streams}, photos={include_photos}, limit={limit or 'all'})"
                    ),
                }
            )

        def _worker() -> None:
            console = Console(quiet=True)
            try:
                self.settings.ensure_dirs()
                with Storage(self.settings.db_path, self.settings.streams_dir) as storage, StravaClient(
                    self.settings
                ) as client:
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
                        photo_suffix = (
                            f", {report.photos_downloaded} photos"
                            if report.photos_downloaded > 0
                            else ""
                        )
                        self._state["message"] = (
                            f"Sync completed: +{report.summaries_inserted} new, "
                            f"{report.details_synced} details, {report.streams_synced} streams"
                            f"{photo_suffix}."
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
