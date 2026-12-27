from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Callable

from rich.console import Console
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
)

from peakpulse.client import RateLimitExceeded, RateLimitInfo, StravaClient
from peakpulse.garmin_client import GarminPersonalClient
from peakpulse.storage import Storage

ProgressCallback = Callable[[dict[str, Any]], None]
LogCallback = Callable[[str, str], None]


@dataclass
class SyncReport:
    summaries_inserted: int = 0
    summaries_updated: int = 0
    details_synced: int = 0
    streams_synced: int = 0
    stream_points_saved: int = 0
    photos_synced: int = 0
    photos_downloaded: int = 0
    wellness_days_inserted: int = 0
    wellness_days_updated: int = 0
    stopped_by_rate_limit: str | None = None  # "short_term" | "daily" | None
    cancelled: bool = False


def _pick_best_photo_url(urls: Any) -> str | None:
    if not isinstance(urls, dict) or not urls:
        return None
    best_url: str | None = None
    best_size = -1
    for k, v in urls.items():
        if not isinstance(v, str) or not v.startswith(("http://", "https://")):
            continue
        try:
            size_num = int(str(k))
        except ValueError:
            size_num = 0
        if size_num >= best_size:
            best_size = size_num
            best_url = v
    return best_url


def _fallback_primary_photos(raw_detail_json: str | None, activity_id: int) -> list[dict[str, Any]]:
    if not raw_detail_json:
        return []
    try:
        detail = json.loads(raw_detail_json)
    except Exception:
        return []
    photos_obj = detail.get("photos")
    if not isinstance(photos_obj, dict):
        return []
    primary = photos_obj.get("primary")
    if not isinstance(primary, dict):
        return []
    uid = primary.get("unique_id") or f"primary_{activity_id}"
    return [
        {
            "unique_id": str(uid),
            "activity_id": activity_id,
            "source": primary.get("source"),
            "urls": primary.get("urls") or {},
            "default_photo": True,
            "created_at_local": detail.get("start_date_local"),
            "created_at": detail.get("start_date"),
        }
    ]


def _save_rate_limit(storage: Storage, rl: RateLimitInfo) -> None:
    storage.set_sync_state(
        "last_rate_limit",
        json.dumps(
            {
                "short_usage": rl.short_usage,
                "short_limit": rl.short_limit,
                "daily_usage": rl.daily_usage,
                "daily_limit": rl.daily_limit,
            }
        ),
    )


def _wait_for_rate_limit(
    console: Console,
    wait_seconds: int,
    *,
    stop_event: threading.Event | None = None,
    on_progress: ProgressCallback | None = None,
    on_log: LogCallback | None = None,
) -> bool:
    """Wait for the 15-minute quota reset. Returns False if cancelled."""
    msg = (
        f"15-minute rate limit reached. Waiting {wait_seconds}s "
        f"until the next Strava quota reset..."
    )
    console.print(f"[yellow]{msg}[/yellow]")
    if on_log:
        on_log("warning", msg)

    wait_until = int(time.time()) + wait_seconds
    if on_progress:
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            TimeElapsedColumn(),
            console=console,
            disable=True,
        ):
            for remaining in range(wait_seconds, 0, -1):
                if stop_event and stop_event.is_set():
                    return False
                on_progress(
                    {
                        "waiting_seconds": remaining,
                        "wait_until_epoch": wait_until,
                        "message": f"Waiting {remaining}s for 15-minute Strava quota reset",
                    }
                )
                time.sleep(1)
            on_progress({"waiting_seconds": 0, "wait_until_epoch": None})
        return True

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task = progress.add_task("Waiting for rate limit reset", total=wait_seconds)
        for _ in range(wait_seconds):
            if stop_event and stop_event.is_set():
                return False
            time.sleep(1)
            progress.advance(task, 1)
    return True


def _run_with_rate_limit(
    fn: Callable[[], object],
    client: StravaClient,
    console: Console,
    wait_on_short_limit: bool,
    *,
    stop_event: threading.Event | None = None,
    on_progress: ProgressCallback | None = None,
    on_log: LogCallback | None = None,
) -> tuple[object | None, str | None, bool]:
    """Execute a Strava API call, optionally waiting on 15-minute limits.

    Returns (result, stopped_window, cancelled).
    """
    while True:
        if stop_event and stop_event.is_set():
            return None, None, True
        try:
            return fn(), None, False
        except RateLimitExceeded as exc:
            if exc.window == "short_term" and wait_on_short_limit:
                completed = _wait_for_rate_limit(
                    console,
                    exc.wait_seconds,
                    stop_event=stop_event,
                    on_progress=on_progress,
                    on_log=on_log,
                )
                if not completed:
                    return None, None, True
                client.reset_short_term_usage()
                continue
            return None, exc.window, False


def run_sync(
    client: StravaClient,
    storage: Storage,
    console: Console,
    *,
    full: bool = False,
    lookback_days: int = 7,
    include_details: bool = True,
    include_streams: bool = True,
    include_photos: bool = False,
    limit: int | None = None,
    wait_on_short_limit: bool = True,
    stop_event: threading.Event | None = None,
    on_progress: ProgressCallback | None = None,
    on_log: LogCallback | None = None,
) -> SyncReport:
    report = SyncReport()
    total_phases = 4 if include_photos else 3

    def _emit_log(level: str, text: str) -> None:
        if on_log:
            on_log(level, text)

    def _emit_progress(payload: dict[str, Any]) -> None:
        _save_rate_limit(storage, client.rate_limit)
        if on_progress:
            payload["rate_limit"] = {
                "short_usage": client.rate_limit.short_usage,
                "short_limit": client.rate_limit.short_limit,
                "daily_usage": client.rate_limit.daily_usage,
                "daily_limit": client.rate_limit.daily_limit,
            }
            on_progress(payload)

    # Phase 1: Delta (or full) activity summaries
    latest_epoch = None if full else storage.get_latest_activity_epoch()
    after_epoch: int | None = None
    if latest_epoch is not None:
        after_epoch = max(0, latest_epoch - lookback_days * 86400)
        msg = f"Phase 1/{total_phases} — Incremental activity sync ({lookback_days}-day lookback)"
        console.print(f"[cyan]{msg}[/cyan]")
        _emit_log("info", msg)
    else:
        msg = f"Phase 1/{total_phases} — Full activity list import"
        console.print(f"[cyan]{msg}[/cyan]")
        _emit_log("info", msg)

    _emit_progress({"phase": "summaries", "current": 0, "total": 0, "message": msg})

    page_iter = client.iter_activities(after=after_epoch, per_page=200)
    while True:
        if stop_event and stop_event.is_set():
            report.cancelled = True
            return report
        try:
            batch = next(page_iter)
        except StopIteration:
            break
        except RateLimitExceeded as exc:
            if exc.window == "short_term" and wait_on_short_limit:
                completed = _wait_for_rate_limit(
                    console,
                    exc.wait_seconds,
                    stop_event=stop_event,
                    on_progress=_emit_progress,
                    on_log=_emit_log,
                )
                if not completed:
                    report.cancelled = True
                    return report
                client.reset_short_term_usage()
                continue
            report.stopped_by_rate_limit = exc.window
            _emit_progress({"phase": "rate_limited", "message": f"Stopped by {exc.window} rate limit"})
            return report

        for act in batch:
            inserted = storage.upsert_activity_summary(act, commit=False)
            if inserted:
                report.summaries_inserted += 1
            else:
                report.summaries_updated += 1
        storage.conn.commit()

        batch_msg = (
            f"Fetched {len(batch)} activities "
            f"(new: {report.summaries_inserted}, updated: {report.summaries_updated}) "
            f"[15m: {client.rate_limit.short_usage}/{client.rate_limit.short_limit}, "
            f"daily: {client.rate_limit.daily_usage}/{client.rate_limit.daily_limit}]"
        )
        console.print(f"  {batch_msg}")
        _emit_log("info", batch_msg)
        _emit_progress(
            {
                "phase": "summaries",
                "current": report.summaries_inserted + report.summaries_updated,
                "total": 0,
                "message": batch_msg,
            }
        )

    # Phase 2: Detailed activity metadata, laps, splits, and gear
    if include_details:
        missing_details = storage.get_activities_missing_details(limit=limit)
        if missing_details:
            msg = f"Phase 2/{total_phases} — Details, laps, splits, and gear ({len(missing_details)} activities)"
            console.print(f"[cyan]{msg}[/cyan]")
            _emit_log("info", msg)
            _emit_progress(
                {
                    "phase": "details",
                    "current": 0,
                    "total": len(missing_details),
                    "message": msg,
                }
            )
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                TaskProgressColumn(),
                TimeElapsedColumn(),
                console=console,
                disable=on_progress is not None,
            ) as progress:
                task = progress.add_task("Activity details", total=len(missing_details))
                for idx, item in enumerate(missing_details, start=1):
                    act_id = int(item["id"])
                    detail, stopped, cancelled = _run_with_rate_limit(
                        lambda aid=act_id: client.get_activity_detail(aid),
                        client=client,
                        console=console,
                        wait_on_short_limit=wait_on_short_limit,
                        stop_event=stop_event,
                        on_progress=_emit_progress,
                        on_log=_emit_log,
                    )
                    if cancelled:
                        report.cancelled = True
                        return report
                    if stopped:
                        report.stopped_by_rate_limit = stopped
                        _emit_progress(
                            {"phase": "rate_limited", "message": f"Stopped by {stopped} rate limit"}
                        )
                        return report
                    assert isinstance(detail, dict)
                    storage.upsert_activity_detail(detail)
                    report.details_synced += 1
                    progress.advance(task, 1)
                    _emit_progress(
                        {
                            "phase": "details",
                            "current": idx,
                            "total": len(missing_details),
                            "message": f"Synced details ({idx}/{len(missing_details)}): {item.get('name') or act_id}",
                        }
                    )
        else:
            msg = f"Phase 2/{total_phases} — All activity details are already synced."
            console.print(f"[green]{msg}[/green]")
            _emit_log("success", msg)

    # Phase 3: Per-second streams saved as Parquet
    if include_streams:
        missing_streams = storage.get_activities_missing_streams(limit=limit)
        if missing_streams:
            msg = f"Phase 3/{total_phases} — Per-second streams (Parquet) ({len(missing_streams)} activities)"
            console.print(f"[cyan]{msg}[/cyan]")
            _emit_log("info", msg)
            _emit_progress(
                {
                    "phase": "streams",
                    "current": 0,
                    "total": len(missing_streams),
                    "message": msg,
                }
            )
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                TaskProgressColumn(),
                TimeElapsedColumn(),
                console=console,
                disable=on_progress is not None,
            ) as progress:
                task = progress.add_task("Parquet streams", total=len(missing_streams))
                for idx, item in enumerate(missing_streams, start=1):
                    act_id = int(item["id"])
                    streams, stopped, cancelled = _run_with_rate_limit(
                        lambda aid=act_id: client.get_activity_streams(aid),
                        client=client,
                        console=console,
                        wait_on_short_limit=wait_on_short_limit,
                        stop_event=stop_event,
                        on_progress=_emit_progress,
                        on_log=_emit_log,
                    )
                    if cancelled:
                        report.cancelled = True
                        return report
                    if stopped:
                        report.stopped_by_rate_limit = stopped
                        _emit_progress(
                            {"phase": "rate_limited", "message": f"Stopped by {stopped} rate limit"}
                        )
                        return report
                    _, n_points = storage.save_activity_streams(
                        activity_id=act_id,
                        start_date=item.get("start_date"),
                        streams=streams if isinstance(streams, dict) else None,
                    )
                    report.streams_synced += 1
                    report.stream_points_saved += n_points
                    progress.advance(task, 1)
                    _emit_progress(
                        {
                            "phase": "streams",
                            "current": idx,
                            "total": len(missing_streams),
                            "message": f"Synced streams ({idx}/{len(missing_streams)}): {item.get('name') or act_id} ({n_points:,} pts)",
                        }
                    )
        else:
            msg = f"Phase 3/{total_phases} — All activity streams are already synced."
            console.print(f"[green]{msg}[/green]")
            _emit_log("success", msg)

    # Phase 4: Activity photos (optional, controlled by photos_enabled setting)
    if include_photos:
        missing_photos = storage.get_activities_missing_photos(limit=limit)
        if missing_photos:
            msg = f"Phase 4/4 — Activity photos ({len(missing_photos)} activities)"
            console.print(f"[cyan]{msg}[/cyan]")
            _emit_log("info", msg)
            _emit_progress(
                {
                    "phase": "photos",
                    "current": 0,
                    "total": len(missing_photos),
                    "message": msg,
                }
            )
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                TaskProgressColumn(),
                TimeElapsedColumn(),
                console=console,
                disable=on_progress is not None,
            ) as progress:
                task = progress.add_task("Activity photos", total=len(missing_photos))
                for idx, item in enumerate(missing_photos, start=1):
                    act_id = int(item["id"])
                    try:
                        photos_list, stopped, cancelled = _run_with_rate_limit(
                            lambda aid=act_id: client.get_activity_photos(aid),
                            client=client,
                            console=console,
                            wait_on_short_limit=wait_on_short_limit,
                            stop_event=stop_event,
                            on_progress=_emit_progress,
                            on_log=_emit_log,
                        )
                    except Exception as exc:
                        _emit_log(
                            "warning",
                            f"Photos endpoint error for activity {act_id}, trying primary photo fallback: {exc}",
                        )
                        photos_list = _fallback_primary_photos(item.get("raw_detail_json"), act_id)
                        stopped = None
                        cancelled = False

                    if cancelled:
                        report.cancelled = True
                        return report
                    if stopped:
                        report.stopped_by_rate_limit = stopped
                        _emit_progress(
                            {"phase": "rate_limited", "message": f"Stopped by {stopped} rate limit"}
                        )
                        return report

                    resolved_photos = (
                        photos_list
                        if isinstance(photos_list, list) and photos_list
                        else _fallback_primary_photos(item.get("raw_detail_json"), act_id)
                    )
                    existing_paths = storage.get_existing_photo_paths(act_id)
                    downloaded_here = 0

                    for photo in resolved_photos:
                        if stop_event and stop_event.is_set():
                            report.cancelled = True
                            return report
                        uid = str(photo.get("unique_id") or "").strip()
                        if not uid:
                            continue
                        best_url = _pick_best_photo_url(photo.get("urls"))
                        local_path = existing_paths.get(uid)
                        file_size: int | None = None

                        if not local_path and best_url:
                            try:
                                raw_bytes, content_type = client.download_photo_bytes(best_url)
                                if raw_bytes:
                                    _, local_path, file_size = storage.save_photo_file(
                                        activity_id=act_id,
                                        start_date=item.get("start_date_local") or item.get("start_date"),
                                        unique_id=uid,
                                        data=raw_bytes,
                                        content_type=content_type,
                                    )
                                    downloaded_here += 1
                            except Exception as exc:
                                _emit_log(
                                    "warning",
                                    f"Failed downloading photo {uid} for activity {act_id}: {exc}",
                                )

                        storage.upsert_activity_photo(
                            act_id,
                            photo,
                            source_url=best_url,
                            local_path=local_path,
                            file_size=file_size,
                            commit=False,
                        )

                    storage.mark_activity_photos_synced(act_id)
                    report.photos_synced += 1
                    report.photos_downloaded += downloaded_here
                    progress.advance(task, 1)
                    _emit_progress(
                        {
                            "phase": "photos",
                            "current": idx,
                            "total": len(missing_photos),
                            "message": (
                                f"Synced photos ({idx}/{len(missing_photos)}): "
                                f"{item.get('name') or act_id} (+{downloaded_here} saved)"
                            ),
                        }
                    )
        else:
            msg = "Phase 4/4 — All activity photos are already synced."
            console.print(f"[green]{msg}[/green]")
            _emit_log("success", msg)

    _emit_progress({"phase": "idle", "message": "Sync completed"})
    return report


def run_wellness_sync(
    client: GarminPersonalClient,
    storage: Storage,
    console: Console,
    *,
    full: bool = False,
    lookback_days: int = 14,
    stop_event: threading.Event | None = None,
    on_progress: ProgressCallback | None = None,
    on_log: LogCallback | None = None,
) -> tuple[int, int, bool]:
    """Sync daily Health/Recovery records from Garmin Connect Personal API.

    Returns (inserted_count, updated_count, cancelled).
    """

    def _emit_log(level: str, text: str) -> None:
        if on_log:
            on_log(level, text)

    def _emit_progress(payload: dict[str, Any]) -> None:
        if on_progress:
            on_progress(payload)

    today = date.today()
    latest_str = None if full else storage.get_latest_wellness_date()
    if latest_str:
        try:
            latest_dt = date.fromisoformat(latest_str)
            oldest_date = min(latest_dt - timedelta(days=max(lookback_days, 1)), today - timedelta(days=27))
        except ValueError:
            oldest_date = today - timedelta(days=365)
        max_empty: int | None = None
        msg = f"Health sync (Garmin) — Incremental from {oldest_date.isoformat()} to {today.isoformat()}"
    else:
        oldest_date = today - timedelta(days=365)
        max_empty = 3
        msg = "Health sync (Garmin) — Importing last 12 months of daily health metrics"

    console.print(f"[cyan]{msg}[/cyan]")
    _emit_log("info", msg)
    _emit_progress({"phase": "health", "current": 0, "total": 0, "message": msg})

    inserted = 0
    updated = 0
    for chunk_start, chunk_end, records in client.iter_health_chunks(
        oldest_date=oldest_date,
        newest_date=today,
        chunk_days=28,
        max_empty_chunks=max_empty,
    ):
        if stop_event and stop_event.is_set():
            return inserted, updated, True

        for rec in records:
            if storage.upsert_wellness_day(rec, commit=False):
                inserted += 1
            else:
                updated += 1
        storage.conn.commit()

        chunk_msg = (
            f"Garmin Health ({chunk_start.isoformat()} → {chunk_end.isoformat()}): "
            f"{len(records)} days (+{inserted} new, {updated} updated)"
        )
        console.print(f"  {chunk_msg}")
        _emit_log("info", chunk_msg)
        _emit_progress(
            {
                "phase": "health",
                "current": inserted + updated,
                "total": 0,
                "message": chunk_msg,
            }
        )

    # One-time 12-month VO2 Max backfill for existing archives
    if not (stop_event and stop_event.is_set()) and storage.get_sync_state("garmin_vo2max_backfilled") != "true":
        try:
            vo2_records = client.fetch_vo2max_range(today - timedelta(days=365), today)
            for rec in vo2_records:
                if storage.upsert_wellness_day(rec, commit=False):
                    inserted += 1
                else:
                    updated += 1
            storage.conn.commit()
            if vo2_records:
                _emit_log("info", f"Garmin VO2 Max backfill: {len(vo2_records)} estimates imported.")
            storage.set_sync_state("garmin_vo2max_backfilled", "true")
        except Exception as exc:
            _emit_log("warning", f"Garmin VO2 Max backfill skipped: {exc}")

    done_msg = f"Garmin Health sync completed: +{inserted} new days, {updated} updated."
    console.print(f"[green]{done_msg}[/green]")
    _emit_log("success", done_msg)
    return inserted, updated, False
