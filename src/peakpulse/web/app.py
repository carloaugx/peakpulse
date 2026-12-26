from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.parse
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
import httpx
from pydantic import BaseModel, Field

from peakpulse.auth import load_tokens
from peakpulse.coach import CoachError, generate_coach_insight, list_providers
from peakpulse.config import Settings, load_settings
from peakpulse.storage import Storage
from peakpulse.sync_manager import SyncManager

STATIC_DIR = Path(__file__).parent / "static"
REPO_ASSETS_DIR = Path(__file__).resolve().parents[3] / "assets"
GITHUB_REPO_URL = "https://github.com/carloaugx/peakpulse"


class SyncStartRequest(BaseModel):
    mode: Literal["delta", "full", "summary_only"] = "delta"
    lookback_days: int = Field(default=7, ge=0, le=365)
    limit: Optional[int] = Field(default=None, ge=1, le=5000)
    wait_on_short_limit: bool = True


class ResolvePlaceRequest(BaseModel):
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)


class AppSettingsRequest(BaseModel):
    auto_sync_on_startup: Optional[bool] = None
    color_scheme: Optional[Literal["auto", "light", "dark"]] = None
    unit_system: Optional[Literal["metric", "imperial"]] = None
    photos_enabled: Optional[bool] = None
    insights_enabled: Optional[bool] = None
    default_sport: Optional[str] = Field(default=None, max_length=80)
    coach_language: Optional[Literal["it", "en"]] = None


_SYSTEM_THEME_CACHE: tuple[float, Literal["light", "dark"] | None] | None = None
_SYSTEM_THEME_TTL_SEC = 15.0


def _detect_system_theme() -> Literal["light", "dark"] | None:
    """Best-effort OS color-scheme detection on Linux desktops (GNOME/GTK), cached briefly."""
    global _SYSTEM_THEME_CACHE
    now = time.monotonic()
    if _SYSTEM_THEME_CACHE is not None and (now - _SYSTEM_THEME_CACHE[0]) < _SYSTEM_THEME_TTL_SEC:
        return _SYSTEM_THEME_CACHE[1]

    detected: Literal["light", "dark"] | None = None
    gsettings = shutil.which("gsettings")
    if gsettings:
        try:
            proc = subprocess.run(
                [gsettings, "get", "org.gnome.desktop.interface", "color-scheme"],
                capture_output=True,
                text=True,
                timeout=0.5,
                check=False,
            )
            if proc.returncode == 0:
                val = proc.stdout.strip().strip("'\"").lower()
                if "dark" in val:
                    detected = "dark"
                elif "light" in val:
                    detected = "light"
                elif val == "default":
                    theme_proc = subprocess.run(
                        [gsettings, "get", "org.gnome.desktop.interface", "gtk-theme"],
                        capture_output=True,
                        text=True,
                        timeout=0.5,
                        check=False,
                    )
                    if theme_proc.returncode == 0 and "dark" in theme_proc.stdout.lower():
                        detected = "dark"
                    else:
                        detected = "light"
        except Exception:
            pass
    if detected is None:
        gtk_theme = (os.getenv("GTK_THEME") or "").lower()
        if gtk_theme:
            detected = "dark" if "dark" in gtk_theme else "light"
    _SYSTEM_THEME_CACHE = (now, detected)
    return detected


class CoachGoalRequest(BaseModel):
    sport: str = "All"
    goal: str = Field(default="", max_length=600)


class GenerateInsightRequest(BaseModel):
    sport: str = "All"
    provider: Literal["gemini", "openai", "anthropic"]
    model: Optional[str] = Field(default=None, max_length=120)
    language: Literal["it", "en"] = "it"
    goal: Optional[str] = Field(default=None, max_length=600)


def _format_nominatim_label(payload: dict[str, Any]) -> str | None:
    addr = payload.get("address") or {}
    locality = (
        addr.get("city")
        or addr.get("town")
        or addr.get("village")
        or addr.get("municipality")
        or addr.get("hamlet")
        or addr.get("suburb")
        or addr.get("county")
    )
    region = addr.get("state") or addr.get("province") or addr.get("region")
    country = addr.get("country")
    parts = [p for p in (locality, region) if p]
    if not parts and country:
        parts = [country]
    if parts:
        deduped: list[str] = []
        for p in parts:
            if not deduped or deduped[-1].lower() != p.lower():
                deduped.append(p)
        return ", ".join(deduped)
    display = payload.get("display_name")
    if isinstance(display, str) and display.strip():
        return ", ".join(s.strip() for s in display.split(",")[:2])
    return None


def _get_auth_status(settings: Settings) -> dict[str, Any]:
    tokens = load_tokens(settings.tokens_path)
    has_creds = bool(settings.client_id and settings.client_secret)
    if not tokens:
        return {
            "authenticated": False,
            "has_credentials": has_creds,
            "athlete_id": None,
            "athlete_name": None,
            "expires_at": None,
            "is_expired": True,
        }
    return {
        "authenticated": True,
        "has_credentials": has_creds,
        "athlete_id": tokens.athlete_id,
        "athlete_name": tokens.athlete_name,
        "expires_at": datetime.fromtimestamp(tokens.expires_at, tz=timezone.utc).isoformat(),
        "is_expired": tokens.is_expired(),
    }


def create_app(settings: Settings | None = None, *, enable_startup_sync: bool = True) -> FastAPI:
    resolved_settings = settings or load_settings()
    resolved_settings.ensure_dirs()
    sync_manager = SyncManager(resolved_settings)

    def _get_app_settings(storage: Storage) -> dict[str, Any]:
        auto_sync = storage.get_sync_state("auto_sync_on_startup") != "false"
        color_scheme = storage.get_sync_state("color_scheme")
        if color_scheme not in ("auto", "light", "dark"):
            color_scheme = "auto"
        unit_system = storage.get_sync_state("unit_system")
        if unit_system not in ("metric", "imperial"):
            unit_system = "metric"
        photos_enabled = storage.get_sync_state("photos_enabled") == "true"
        insights_enabled = storage.get_sync_state("insights_enabled") != "false"
        default_sport = (storage.get_sync_state("default_sport") or "").strip() or "All"
        coach_language = storage.get_sync_state("coach_language")
        if coach_language not in ("it", "en"):
            coach_language = "it"
        return {
            "auto_sync_on_startup": auto_sync,
            "color_scheme": color_scheme,
            "unit_system": unit_system,
            "photos_enabled": photos_enabled,
            "insights_enabled": insights_enabled,
            "default_sport": default_sport,
            "coach_language": coach_language,
            "system_theme": _detect_system_theme(),
        }

    def _get_auto_sync_enabled() -> bool:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            return storage.get_sync_state("auto_sync_on_startup") != "false"  # Enabled by default

    def _get_photos_enabled() -> bool:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            return storage.get_sync_state("photos_enabled") == "true"

    if enable_startup_sync and _get_auto_sync_enabled() and load_tokens(resolved_settings.tokens_path):
        def _delayed_startup_sync() -> None:
            time.sleep(2.0)
            if _get_auto_sync_enabled():
                sync_manager.start_sync(
                    full=False,
                    lookback_days=7,
                    include_details=True,
                    include_streams=True,
                    include_photos=_get_photos_enabled(),
                    limit=50,
                    wait_on_short_limit=False,
                )

        threading.Thread(target=_delayed_startup_sync, name="peakpulse-autosync", daemon=True).start()

    app = FastAPI(title="PeakPulse", version="0.7.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost", "testserver"],
    )
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    nominatim_client = httpx.Client(
        headers={"User-Agent": "PeakPulse/0.7 (local personal sports analytics app)"},
        timeout=8.0,
    )

    @app.middleware("http")
    async def security_and_cache_headers(request, call_next):
        # Reject cross-origin POST requests from arbitrary external websites
        if request.method in ("POST", "PUT", "DELETE", "PATCH"):
            origin = request.headers.get("origin")
            if origin:
                parsed = urllib.parse.urlparse(origin)
                if parsed.hostname not in ("127.0.0.1", "localhost", "testserver"):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "Cross-origin state-changing request blocked."},
                    )

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path == "/" or request.url.path.startswith(("/static/", "/assets/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/", response_class=HTMLResponse)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/assets/icon.png")
    def icon_png() -> FileResponse:
        icon_path = REPO_ASSETS_DIR / "icon.png"
        if not icon_path.exists():
            raise HTTPException(status_code=404, detail="Icon not found")
        return FileResponse(
            icon_path,
            media_type="image/png",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/assets/icon.svg")
    def icon_svg() -> FileResponse:
        icon_path = REPO_ASSETS_DIR / "icon.svg"
        if not icon_path.exists():
            raise HTTPException(status_code=404, detail="Icon not found")
        return FileResponse(
            icon_path,
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-cache"},
        )

    @app.post("/api/open-repo")
    def api_open_repo() -> dict[str, Any]:
        xdg = shutil.which("xdg-open")
        if xdg:
            subprocess.Popen(
                [xdg, GITHUB_REPO_URL],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            webbrowser.open(GITHUB_REPO_URL)
        return {"ok": True, "url": GITHUB_REPO_URL}

    @app.get("/api/overview")
    def api_overview(
        sport: Optional[str] = Query(default=None),
        year: Optional[int] = Query(default=None),
    ) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            return storage.get_overview_analytics(sport=sport, year=year)

    @app.get("/api/records")
    def api_records(
        sport: Optional[str] = Query(default=None),
        year: Optional[int] = Query(default=None),
    ) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            return storage.get_records_analytics(sport=sport, year=year)

    @app.get("/api/insights")
    def api_insights(
        sport: Optional[str] = Query(default=None),
    ) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            context = storage.get_insight_context(sport=sport)
            history = storage.list_coach_insights(sport=context["sport"], limit=25)
            new_since_latest = 0
            if history:
                new_since_latest = storage.count_new_activities_since(
                    context["sport"], history[0].get("latest_activity_epoch")
                )
        return {
            "context": context,
            "providers": list_providers(resolved_settings, fetch_live=True),
            "history": history,
            "new_activities_since_latest": new_since_latest,
        }

    @app.post("/api/insights/goal")
    def api_insights_goal(req: CoachGoalRequest) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            saved_goal = storage.set_coach_goal(req.sport, req.goal)
        return {"ok": True, "sport": req.sport, "goal": saved_goal}

    @app.post("/api/insights/generate")
    def api_insights_generate(req: GenerateInsightRequest) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            if req.goal is not None:
                storage.set_coach_goal(req.sport, req.goal)
            context = storage.get_insight_context(sport=req.sport)

        if context["total_activities_all_time"] == 0:
            raise HTTPException(
                status_code=400,
                detail="No activities found for this sport yet. Sync some workouts first.",
            )

        effective_goal = req.goal if req.goal is not None else context["goal"]
        try:
            result = generate_coach_insight(
                settings=resolved_settings,
                context=context,
                provider=req.provider,
                model=req.model,
                language=req.language,
                goal=effective_goal,
            )
        except CoachError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        data_summary = {
            "reference_date": context["generated_reference_date"],
            "latest_activity_date": context["latest_activity_date"],
            "latest_activity_name": context["latest_activity_name"],
            "last_7d": context["windows"]["last_7d"]["kpis"],
            "last_30d": context["windows"]["last_30d"]["kpis"],
            "last_365d": context["windows"]["last_365d"]["kpis"],
        }

        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            saved = storage.save_coach_insight(
                sport=context["sport"],
                language=req.language,
                provider=result.provider,
                model=result.model,
                goal=effective_goal,
                latest_activity_epoch=context["latest_activity_epoch"],
                latest_activity_date=context["latest_activity_date"],
                data_summary=data_summary,
                report=result.report,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
            )
            history = storage.list_coach_insights(sport=context["sport"], limit=25)

        return {
            "insight": saved,
            "history": history,
            "new_activities_since_latest": 0,
        }

    @app.delete("/api/insights/{insight_id}")
    def api_insights_delete(insight_id: int) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            deleted = storage.delete_coach_insight(insight_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Insight not found")
        return {"ok": True, "deleted_id": insight_id}

    @app.get("/api/monthly")
    def api_monthly(
        month: Optional[str] = Query(default=None),
        sport: Optional[str] = Query(default=None),
    ) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            return storage.get_monthly_analytics(month=month, sport=sport)

    @app.get("/api/map")
    def api_map(
        sport: Optional[str] = Query(default=None),
        year: Optional[int] = Query(default=None),
    ) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            return storage.get_map_analytics(sport=sport, year=year)

    @app.post("/api/map/resolve-place")
    def api_resolve_place(req: ResolvePlaceRequest) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            cached = storage.get_cached_place_label(req.lat, req.lng)
            if cached:
                return {"label": cached, "cached": True}

        label: str | None = None
        try:
            resp = nominatim_client.get(
                "https://nominatim.openstreetmap.org/reverse",
                params={
                    "format": "jsonv2",
                    "lat": f"{req.lat:.5f}",
                    "lon": f"{req.lng:.5f}",
                    "zoom": "14",
                    "addressdetails": "1",
                },
            )
            if resp.status_code == 200:
                label = _format_nominatim_label(resp.json())
        except Exception:
            label = None

        if label:
            with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
                storage.set_cached_place_label(req.lat, req.lng, label)
            return {"label": label, "cached": False}

        return {"label": f"{req.lat:.2f}, {req.lng:.2f}", "cached": False}

    @app.get("/api/activities")
    def api_activities(
        sport: Optional[str] = Query(default=None),
        year: Optional[int] = Query(default=None),
        search: Optional[str] = Query(default=None),
        races_only: bool = Query(default=False),
        min_km: Optional[float] = Query(default=None, ge=0.0),
        max_km: Optional[float] = Query(default=None, ge=0.0),
        sort_by: str = Query(default="date"),
        sort_dir: str = Query(default="desc"),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            return storage.list_activities(
                sport=sport,
                year=year,
                search=search,
                races_only=races_only,
                min_distance_km=min_km,
                max_distance_km=max_km,
                sort_by=sort_by,
                sort_dir=sort_dir,
                limit=limit,
                offset=offset,
            )

    @app.get("/api/activities/{activity_id}")
    def api_activity_detail(activity_id: int) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            record = storage.get_activity_detail_record(activity_id)
        if not record:
            raise HTTPException(status_code=404, detail="Activity not found")
        return record

    @app.get("/api/photos")
    def api_photos(
        sport: Optional[str] = Query(default=None),
        year: Optional[int] = Query(default=None),
        search: Optional[str] = Query(default=None),
    ) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            return storage.list_photos(sport=sport, year=year, search=search)

    @app.get("/api/photos/thumb/{unique_id}")
    def api_photo_thumb(unique_id: str) -> FileResponse:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            thumb_path = storage.get_or_create_photo_thumbnail(unique_id)
        if not thumb_path:
            raise HTTPException(status_code=404, detail="Photo not found")
        return FileResponse(
            thumb_path,
            headers={"Cache-Control": "private, max-age=86400"},
        )

    @app.get("/api/photos/file/{unique_id}")
    def api_photo_file(unique_id: str) -> FileResponse:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            file_path = storage.get_photo_file_path(unique_id)
        if not file_path:
            raise HTTPException(status_code=404, detail="Photo not found")
        return FileResponse(
            file_path,
            headers={"Cache-Control": "private, max-age=86400"},
        )

    @app.get("/api/activities/{activity_id}/streams")
    def api_activity_streams(
        activity_id: int,
        max_points: int = Query(default=1200, ge=100, le=5000),
    ) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            streams = storage.get_activity_streams_data(activity_id, max_points=max_points)
        if not streams:
            raise HTTPException(status_code=404, detail="No telemetry streams available for this activity")
        return streams

    @app.get("/api/status")
    def api_status() -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            stats = storage.get_stats()
            app_settings = _get_app_settings(storage)
        return {
            "archive": stats,
            "data_dir": str(resolved_settings.data_dir),
            "auth": _get_auth_status(resolved_settings),
            "sync": sync_manager.get_snapshot(),
            "settings": app_settings,
        }

    @app.get("/api/settings")
    def api_get_settings() -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            app_settings = _get_app_settings(storage)
            sports = [
                r["sport"]
                for r in storage.conn.execute(
                    """
                    SELECT COALESCE(sport_type, type, 'Unknown') AS sport, COUNT(*) AS cnt
                    FROM activities
                    GROUP BY sport
                    ORDER BY cnt DESC, sport ASC
                    """
                ).fetchall()
                if r["sport"]
            ]
        return {
            **app_settings,
            "available_sports": sports,
        }

    @app.post("/api/settings")
    def api_update_settings(req: AppSettingsRequest) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            if req.auto_sync_on_startup is not None:
                storage.set_sync_state(
                    "auto_sync_on_startup", "true" if req.auto_sync_on_startup else "false"
                )
            if req.color_scheme is not None:
                storage.set_sync_state("color_scheme", req.color_scheme)
            if req.unit_system is not None:
                storage.set_sync_state("unit_system", req.unit_system)
            if req.photos_enabled is not None:
                storage.set_sync_state(
                    "photos_enabled", "true" if req.photos_enabled else "false"
                )
            if req.insights_enabled is not None:
                storage.set_sync_state(
                    "insights_enabled", "true" if req.insights_enabled else "false"
                )
            if req.default_sport is not None:
                cleaned = req.default_sport.strip() or "All"
                storage.set_sync_state("default_sport", cleaned)
            if req.coach_language is not None:
                storage.set_sync_state("coach_language", req.coach_language)
            updated = _get_app_settings(storage)
        return {"ok": True, **updated}

    @app.post("/api/sync/start")
    def api_sync_start(req: SyncStartRequest) -> dict[str, Any]:
        full = req.mode == "full"
        summary_only = req.mode == "summary_only"
        include_photos = not summary_only and _get_photos_enabled()
        ok, message = sync_manager.start_sync(
            full=full,
            lookback_days=req.lookback_days,
            include_details=not summary_only,
            include_streams=not summary_only,
            include_photos=include_photos,
            limit=req.limit,
            wait_on_short_limit=req.wait_on_short_limit,
        )
        if not ok:
            raise HTTPException(status_code=409, detail=message)
        return {"ok": True, "message": message, "sync": sync_manager.get_snapshot()}

    @app.post("/api/sync/stop")
    def api_sync_stop() -> dict[str, Any]:
        ok, message = sync_manager.stop_sync()
        if not ok:
            raise HTTPException(status_code=409, detail=message)
        return {"ok": True, "message": message, "sync": sync_manager.get_snapshot()}

    @app.get("/api/sync/events")
    async def api_sync_events() -> StreamingResponse:
        async def _stream():
            tick = 0
            cached_stats: dict[str, Any] | None = None
            cached_settings: dict[str, Any] | None = None
            while True:
                snap = sync_manager.get_snapshot()
                if cached_stats is None or cached_settings is None or snap["running"] or tick % 5 == 0:
                    with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
                        cached_stats = storage.get_stats()
                        cached_settings = _get_app_settings(storage)
                payload = {
                    "archive": cached_stats,
                    "auth": _get_auth_status(resolved_settings),
                    "sync": snap,
                    "settings": cached_settings,
                }
                yield f"data: {json.dumps(payload)}\n\n"
                tick += 1
                await asyncio.sleep(1.0)

        return StreamingResponse(_stream(), media_type="text/event-stream")

    return app
