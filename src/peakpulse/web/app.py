from __future__ import annotations

import asyncio
import json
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
    auto_sync_on_startup: bool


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

    def _get_auto_sync_enabled() -> bool:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            val = storage.get_sync_state("auto_sync_on_startup")
            return val != "false"  # Enabled by default

    if enable_startup_sync and _get_auto_sync_enabled() and load_tokens(resolved_settings.tokens_path):
        def _delayed_startup_sync() -> None:
            time.sleep(2.0)
            if _get_auto_sync_enabled():
                sync_manager.start_sync(
                    full=False,
                    lookback_days=7,
                    include_details=True,
                    include_streams=True,
                    limit=50,
                    wait_on_short_limit=False,
                )

        threading.Thread(target=_delayed_startup_sync, name="peakpulse-autosync", daemon=True).start()

    app = FastAPI(title="PeakPulse", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost", "testserver"],
    )
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    nominatim_client = httpx.Client(
        headers={"User-Agent": "PeakPulse/0.1 (local personal sports analytics app)"},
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
        return {
            "archive": stats,
            "data_dir": str(resolved_settings.data_dir),
            "auth": _get_auth_status(resolved_settings),
            "sync": sync_manager.get_snapshot(),
            "settings": {"auto_sync_on_startup": _get_auto_sync_enabled()},
        }

    @app.post("/api/settings")
    def api_update_settings(req: AppSettingsRequest) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            storage.set_sync_state(
                "auto_sync_on_startup", "true" if req.auto_sync_on_startup else "false"
            )
        return {"ok": True, "auto_sync_on_startup": req.auto_sync_on_startup}

    @app.post("/api/sync/start")
    def api_sync_start(req: SyncStartRequest) -> dict[str, Any]:
        full = req.mode == "full"
        summary_only = req.mode == "summary_only"
        ok, message = sync_manager.start_sync(
            full=full,
            lookback_days=req.lookback_days,
            include_details=not summary_only,
            include_streams=not summary_only,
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
            while True:
                snap = sync_manager.get_snapshot()
                # Query SQLite every second while syncing, and every 5 seconds while idle
                if cached_stats is None or snap["running"] or tick % 5 == 0:
                    with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
                        cached_stats = storage.get_stats()
                payload = {
                    "archive": cached_stats,
                    "auth": _get_auth_status(resolved_settings),
                    "sync": snap,
                    "settings": {"auto_sync_on_startup": _get_auto_sync_enabled()},
                }
                yield f"data: {json.dumps(payload)}\n\n"
                tick += 1
                await asyncio.sleep(1.0)

        return StreamingResponse(_stream(), media_type="text/event-stream")

    return app
