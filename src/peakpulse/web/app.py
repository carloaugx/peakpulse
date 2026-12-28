from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
import httpx
from pydantic import BaseModel, Field

from peakpulse import __version__ as APP_VERSION
from peakpulse.auth import build_authorize_url, load_tokens, run_local_oauth_flow
from peakpulse.coach import (
    CoachError,
    discover_local_models,
    generate_coach_insight,
    list_providers,
    normalize_local_ai_base_url,
    stream_coach_chat,
)
from peakpulse.config import Settings, load_settings
from peakpulse.garmin_client import GarminAPIError, GarminPersonalClient
from peakpulse.secrets_store import SecretsStore, mask_secret
from peakpulse.storage import Storage
from peakpulse.sync_manager import SyncManager

STATIC_DIR = Path(__file__).parent / "static"
PACKAGED_ASSETS_DIR = STATIC_DIR / "assets"
REPO_ASSETS_DIR = Path(__file__).resolve().parents[3] / "assets"
GITHUB_REPO_URL = "https://github.com/carloaugx/peakpulse"
GITHUB_RELEASES_API_URL = "https://api.github.com/repos/carloaugx/peakpulse/releases/latest"
GITHUB_RELEASES_PAGE_URL = f"{GITHUB_REPO_URL}/releases/latest"
_UPDATE_CHECK_TTL_SEC = 6 * 3600.0
_UPDATE_CHECK_ERROR_TTL_SEC = 300.0


class OpenRepoRequest(BaseModel):
    url: Optional[str] = Field(default=None, max_length=512)


_SEMVER_RE = re.compile(r"^[vV]?(\d+(?:\.\d+)*)(?:([-+].*))?$")


def _parse_version(version_str: str) -> tuple[tuple[int, ...], bool] | None:
    """Parse a version tag like 'v0.9.0' or '0.8.0-rc.1' into ((major, minor, ...), is_stable)."""
    if not isinstance(version_str, str):
        return None
    m = _SEMVER_RE.match(version_str.strip())
    if not m:
        return None
    nums = tuple(int(part) for part in m.group(1).split("."))
    suffix = m.group(2) or ""
    is_stable = not suffix.startswith("-")
    return nums, is_stable


def is_newer_version(latest: str, current: str) -> bool:
    """Return True if `latest` represents a strictly newer version than `current`."""
    parsed_latest = _parse_version(latest)
    parsed_current = _parse_version(current)
    if parsed_latest is None or parsed_current is None:
        return False
    latest_nums, latest_stable = parsed_latest
    current_nums, current_stable = parsed_current
    max_len = max(len(latest_nums), len(current_nums))
    padded_latest = latest_nums + (0,) * (max_len - len(latest_nums))
    padded_current = current_nums + (0,) * (max_len - len(current_nums))
    if padded_latest != padded_current:
        return padded_latest > padded_current
    return latest_stable and not current_stable


def _sanitize_github_url(url: Optional[str], fallback: str = GITHUB_REPO_URL) -> str:
    """Only allow URLs pointing to the official PeakPulse GitHub repository."""
    if not isinstance(url, str):
        return fallback
    cleaned = url.strip()
    if cleaned == GITHUB_REPO_URL or cleaned.startswith(f"{GITHUB_REPO_URL}/"):
        return cleaned
    return fallback


def _fetch_latest_github_release(timeout: float = 4.0) -> dict[str, Any] | None:
    """Fetch latest GitHub release metadata; returns None on any network/API failure."""
    try:
        with httpx.Client(
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"PeakPulse/{APP_VERSION}",
            },
            timeout=timeout,
            follow_redirects=True,
        ) as client:
            resp = client.get(GITHUB_RELEASES_API_URL)
        if resp.status_code != 200:
            return None
        payload = resp.json()
        if not isinstance(payload, dict):
            return None
        if payload.get("draft") or payload.get("prerelease"):
            return None
        tag_name = str(payload.get("tag_name") or "").strip()
        if not tag_name:
            return None
        html_url = _sanitize_github_url(payload.get("html_url"), fallback=GITHUB_RELEASES_PAGE_URL)
        release_name = str(payload.get("name") or "").strip() or None
        return {
            "tag_name": tag_name,
            "version": tag_name.lstrip("vV"),
            "html_url": html_url,
            "release_name": release_name,
        }
    except Exception:
        return None


class SyncStartRequest(BaseModel):
    mode: Literal["delta", "full", "summary_only"] = "delta"
    lookback_days: int = Field(default=7, ge=0, le=365)
    limit: Optional[int] = Field(default=None, ge=1, le=5000)
    wait_on_short_limit: bool = True
    wellness_only: bool = False


class ResolvePlaceRequest(BaseModel):
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)


class AppSettingsRequest(BaseModel):
    auto_sync_on_startup: Optional[bool] = None
    color_scheme: Optional[Literal["auto", "light", "dark"]] = None
    unit_system: Optional[Literal["metric", "imperial"]] = None
    photos_enabled: Optional[bool] = None
    update_check_enabled: Optional[bool] = None
    default_sport: Optional[str] = Field(default=None, max_length=80)
    coach_language: Optional[Literal["it", "en"]] = None
    ai_cloud_timeout_sec: Optional[int] = Field(default=None, ge=15, le=1800)
    ai_local_timeout_sec: Optional[int] = Field(default=None, ge=30, le=3600)


class IntegrationsUpdateRequest(BaseModel):
    strava_client_id: Optional[str] = Field(default=None, max_length=120)
    strava_client_secret: Optional[str] = Field(default=None, max_length=256)
    garmin_api_key: Optional[str] = Field(default=None, max_length=512)
    gemini_api_key: Optional[str] = Field(default=None, max_length=256)
    openai_api_key: Optional[str] = Field(default=None, max_length=256)
    anthropic_api_key: Optional[str] = Field(default=None, max_length=256)
    local_ai_base_url: Optional[str] = Field(default=None, max_length=300)
    local_ai_api_key: Optional[str] = Field(default=None, max_length=256)


class GarminTestRequest(BaseModel):
    api_key: Optional[str] = Field(default=None, max_length=512)


class LocalAiTestRequest(BaseModel):
    base_url: Optional[str] = Field(default=None, max_length=300)
    api_key: Optional[str] = Field(default=None, max_length=256)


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
    provider: Literal["gemini", "openai", "anthropic", "local"]
    model: Optional[str] = Field(default=None, max_length=160)
    language: Literal["it", "en"] = "it"
    goal: Optional[str] = Field(default=None, max_length=600)


class CoachChatStreamRequest(BaseModel):
    scope: Literal["training", "health", "activity"]
    message: str = Field(min_length=1, max_length=2000)
    provider: Literal["gemini", "openai", "anthropic", "local"]
    model: Optional[str] = Field(default=None, max_length=160)
    language: Literal["it", "en"] = "it"
    sport: Optional[str] = Field(default=None, max_length=80)
    days: Optional[int] = Field(default=None, ge=0, le=3650)
    month: Optional[str] = Field(default=None, max_length=7)
    activity_id: Optional[int] = Field(default=None, ge=1)


_NON_COMUNE_RE = re.compile(
    r"^(?:"
    r"unione\b|"
    r"comunit[àa]\b|"
    r"(?:libero\s+)?consorzio\b|"
    r"citt[àa]\s+metropolitana\b|"
    r"provinc(?:ia|e)\b|"
    r"comprensorio\b|"
    r"communaut[ée]\b|"
    r"verwaltungsgemeinschaft\b|"
    r"samtgemeinde\b|"
    r"verbandsgemeinde\b|"
    r"comarca\b|"
    r"mancomunidad\b"
    r")",
    re.IGNORECASE,
)


def _is_non_comune(value: Any) -> bool:
    return isinstance(value, str) and bool(_NON_COMUNE_RE.match(value.strip()))


def _extract_primary_locality(addr: dict[str, Any]) -> str | None:
    """Return a real city/town/municipality/village name, skipping inter-municipal unions."""
    for key in ("city", "town", "municipality", "village"):
        val = addr.get(key)
        if isinstance(val, str) and val.strip() and not _is_non_comune(val):
            return val.strip()
    return None


def _format_nominatim_label(payload: dict[str, Any]) -> str | None:
    addr = payload.get("address") or {}
    # Prefer municipality/town/city (comune) over village/hamlet/suburb (frazione),
    # while ignoring inter-municipal groups (e.g. Unione dei Comuni, Comunità Montana).
    locality = _extract_primary_locality(addr)
    if not locality:
        for key in ("county", "hamlet", "suburb"):
            val = addr.get(key)
            if isinstance(val, str) and val.strip() and not _is_non_comune(val):
                locality = val.strip()
                break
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


def _needs_finer_nominatim_zoom(payload: dict[str, Any]) -> bool:
    """Return True if a zoom=10 response only found a country/union instead of a real comune."""
    addr = payload.get("address") or {}
    return _extract_primary_locality(addr) is None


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
    base_settings = settings or load_settings()
    base_settings.ensure_dirs()
    secrets_store = SecretsStore(base_settings.effective_config_dir)
    initial_stored = secrets_store.load()

    def _non_store_fallback(attr_val: str | None, secret_key: str) -> str | None:
        # If base_settings inherited this value from SecretsStore at startup (via load_settings),
        # fall back only to environment variables once the key is cleared from SecretsStore.
        if secret_key in initial_stored and attr_val == initial_stored[secret_key]:
            return os.getenv(secret_key) or None
        return attr_val

    fallback_settings = replace(
        base_settings,
        client_id=_non_store_fallback(base_settings.client_id, "STRAVA_CLIENT_ID"),
        client_secret=_non_store_fallback(base_settings.client_secret, "STRAVA_CLIENT_SECRET"),
        garmin_api_key=_non_store_fallback(base_settings.garmin_api_key, "GARMIN_API_KEY"),
        gemini_api_key=_non_store_fallback(base_settings.gemini_api_key, "GEMINI_API_KEY"),
        openai_api_key=_non_store_fallback(base_settings.openai_api_key, "OPENAI_API_KEY"),
        anthropic_api_key=_non_store_fallback(base_settings.anthropic_api_key, "ANTHROPIC_API_KEY"),
        local_ai_base_url=_non_store_fallback(base_settings.local_ai_base_url, "LOCAL_AI_BASE_URL"),
        local_ai_api_key=_non_store_fallback(base_settings.local_ai_api_key, "LOCAL_AI_API_KEY"),
    )

    settings_lock = threading.Lock()
    settings_ref: list[Settings] = [base_settings]
    sync_manager = SyncManager(base_settings)

    oauth_lock = threading.Lock()
    oauth_state: dict[str, Any] = {
        "running": False,
        "error": None,
        "authorize_url": None,
        "stop_event": None,
    }

    def _current_settings() -> Settings:
        with settings_lock:
            return settings_ref[0]

    def _reload_settings_from_store() -> Settings:
        stored = secrets_store.load()
        with settings_lock:
            updated = replace(
                fallback_settings,
                client_id=stored.get("STRAVA_CLIENT_ID") or fallback_settings.client_id,
                client_secret=stored.get("STRAVA_CLIENT_SECRET") or fallback_settings.client_secret,
                garmin_api_key=stored.get("GARMIN_API_KEY") or fallback_settings.garmin_api_key,
                gemini_api_key=stored.get("GEMINI_API_KEY") or fallback_settings.gemini_api_key,
                openai_api_key=stored.get("OPENAI_API_KEY") or fallback_settings.openai_api_key,
                anthropic_api_key=stored.get("ANTHROPIC_API_KEY") or fallback_settings.anthropic_api_key,
                local_ai_base_url=stored.get("LOCAL_AI_BASE_URL") or fallback_settings.local_ai_base_url,
                local_ai_api_key=stored.get("LOCAL_AI_API_KEY") or fallback_settings.local_ai_api_key,
            )
            settings_ref[0] = updated
            sync_manager.settings = updated
            return updated

    # Merge any secrets stored in the encrypted store on startup (preserving explicit base_settings fallback)
    _reload_settings_from_store()
    resolved_settings = _current_settings()

    # Start each app launch with fresh Ask Coach sessions so conversations always reflect current data
    with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as _init_storage:
        _init_storage.clear_all_coach_chat_messages()

    def _get_app_settings(storage: Storage) -> dict[str, Any]:
        auto_sync = storage.get_sync_state("auto_sync_on_startup") != "false"
        color_scheme = storage.get_sync_state("color_scheme")
        if color_scheme not in ("auto", "light", "dark"):
            color_scheme = "auto"
        unit_system = storage.get_sync_state("unit_system")
        if unit_system not in ("metric", "imperial"):
            unit_system = "metric"
        photos_enabled = storage.get_sync_state("photos_enabled") == "true"
        update_check_enabled = storage.get_sync_state("update_check_enabled") != "false"
        default_sport = (storage.get_sync_state("default_sport") or "").strip() or "All"
        coach_language = storage.get_sync_state("coach_language")
        if coach_language not in ("it", "en"):
            coach_language = "it"

        def _parse_timeout(key: str, default_val: int, lo: int, hi: int) -> int:
            raw = storage.get_sync_state(key)
            if raw is None:
                return default_val
            try:
                val = int(raw)
                return max(lo, min(hi, val))
            except (TypeError, ValueError):
                return default_val

        ai_cloud_timeout_sec = _parse_timeout("ai_cloud_timeout_sec", 150, 15, 1800)
        ai_local_timeout_sec = _parse_timeout("ai_local_timeout_sec", 600, 30, 3600)
        cur = _current_settings()
        return {
            "auto_sync_on_startup": auto_sync,
            "color_scheme": color_scheme,
            "unit_system": unit_system,
            "photos_enabled": photos_enabled,
            "garmin_configured": cur.has_garmin_credentials,
            "ai_configured": cur.has_ai_credentials,
            "update_check_enabled": update_check_enabled,
            "default_sport": default_sport,
            "coach_language": coach_language,
            "ai_cloud_timeout_sec": ai_cloud_timeout_sec,
            "ai_local_timeout_sec": ai_local_timeout_sec,
            "system_theme": _detect_system_theme(),
        }

    def _get_auto_sync_enabled() -> bool:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            return storage.get_sync_state("auto_sync_on_startup") != "false"  # Enabled by default

    def _get_photos_enabled() -> bool:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            return storage.get_sync_state("photos_enabled") == "true"

    if (
        enable_startup_sync
        and _get_auto_sync_enabled()
        and (load_tokens(resolved_settings.tokens_path) or resolved_settings.has_garmin_credentials)
    ):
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

    app = FastAPI(title="PeakPulse", version=APP_VERSION, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost", "testserver"],
    )
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    nominatim_client = httpx.Client(
        headers={"User-Agent": f"PeakPulse/{APP_VERSION} (local personal sports analytics app)"},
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

    def _resolve_asset(filename: str) -> Path:
        packaged = PACKAGED_ASSETS_DIR / filename
        if packaged.exists():
            return packaged
        return REPO_ASSETS_DIR / filename

    @app.get("/assets/icon.png")
    def icon_png() -> FileResponse:
        icon_path = _resolve_asset("icon.png")
        if not icon_path.exists():
            raise HTTPException(status_code=404, detail="Icon not found")
        return FileResponse(
            icon_path,
            media_type="image/png",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/assets/icon.svg")
    def icon_svg() -> FileResponse:
        icon_path = _resolve_asset("icon.svg")
        if not icon_path.exists():
            raise HTTPException(status_code=404, detail="Icon not found")
        return FileResponse(
            icon_path,
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-cache"},
        )

    update_check_lock = threading.Lock()
    update_check_cache: dict[str, Any] = {
        "expires_at": 0.0,
        "payload": None,
    }

    @app.post("/api/open-repo")
    def api_open_repo(req: Optional[OpenRepoRequest] = Body(default=None)) -> dict[str, Any]:
        target_url = _sanitize_github_url(req.url if req else None, fallback=GITHUB_REPO_URL)
        xdg = shutil.which("xdg-open")
        if xdg:
            subprocess.Popen(
                [xdg, target_url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            webbrowser.open(target_url)
        return {"ok": True, "url": target_url}

    @app.get("/api/update-check")
    def api_update_check(force: bool = Query(default=False)) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            enabled = storage.get_sync_state("update_check_enabled") != "false"
        if not enabled:
            return {
                "enabled": False,
                "current_version": APP_VERSION,
                "latest_version": None,
                "update_available": False,
                "release_url": GITHUB_RELEASES_PAGE_URL,
                "release_name": None,
            }

        now = time.monotonic()
        with update_check_lock:
            if (
                not force
                and update_check_cache["payload"] is not None
                and now < update_check_cache["expires_at"]
            ):
                return dict(update_check_cache["payload"])

        release = _fetch_latest_github_release()
        if release is None:
            result = {
                "enabled": True,
                "current_version": APP_VERSION,
                "latest_version": None,
                "update_available": False,
                "release_url": GITHUB_RELEASES_PAGE_URL,
                "release_name": None,
            }
            ttl = _UPDATE_CHECK_ERROR_TTL_SEC
        else:
            latest_version = release["version"]
            result = {
                "enabled": True,
                "current_version": APP_VERSION,
                "latest_version": latest_version,
                "update_available": is_newer_version(latest_version, APP_VERSION),
                "release_url": release["html_url"],
                "release_name": release["release_name"],
            }
            ttl = _UPDATE_CHECK_TTL_SEC

        with update_check_lock:
            update_check_cache["payload"] = result
            update_check_cache["expires_at"] = time.monotonic() + ttl
        return dict(result)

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

    @app.get("/api/wellness")
    def api_wellness(
        days: int = Query(default=90, ge=0, le=3650),
    ) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            return storage.get_wellness_analytics(days=days if days > 0 else None)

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
            "providers": list_providers(_current_settings(), fetch_live=True),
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
            app_settings = _get_app_settings(storage)

        if context["total_activities_all_time"] == 0:
            raise HTTPException(
                status_code=400,
                detail="No activities found for this sport yet. Sync some workouts first.",
            )

        effective_goal = req.goal if req.goal is not None else context["goal"]
        timeout_sec = float(
            app_settings["ai_local_timeout_sec"]
            if req.provider == "local"
            else app_settings["ai_cloud_timeout_sec"]
        )
        try:
            result = generate_coach_insight(
                settings=_current_settings(),
                context=context,
                provider=req.provider,
                model=req.model,
                language=req.language,
                goal=effective_goal,
                timeout_seconds=timeout_sec,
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

    @app.get("/api/coach/chat")
    def api_coach_chat_get(
        scope: Literal["training", "health", "activity"] = Query(...),
        sport: Optional[str] = Query(default=None),
        days: Optional[int] = Query(default=None, ge=0, le=3650),
        month: Optional[str] = Query(default=None, max_length=7),
        activity_id: Optional[int] = Query(default=None, ge=1),
    ) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            try:
                chat_ctx = storage.get_coach_chat_context(
                    scope=scope,
                    sport=sport,
                    days=days,
                    month=month,
                    activity_id=activity_id,
                )
            except LookupError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            messages = storage.list_coach_chat_messages(chat_ctx["context_key"])
        return {
            "scope": chat_ctx["scope"],
            "context_key": chat_ctx["context_key"],
            "context_badge": chat_ctx["context_badge"],
            "max_days_cap": chat_ctx.get("max_days_cap", 365),
            "providers": list_providers(_current_settings(), fetch_live=True),
            "messages": messages,
        }

    @app.delete("/api/coach/chat")
    def api_coach_chat_clear(
        scope: Literal["training", "health", "activity"] = Query(...),
        sport: Optional[str] = Query(default=None),
        activity_id: Optional[int] = Query(default=None, ge=1),
    ) -> dict[str, Any]:
        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            if scope == "training":
                norm_sport = storage._normalize_insight_sport(sport)
                context_key = f"training:{norm_sport}"
            elif scope == "health":
                context_key = "health"
            else:
                if activity_id is None:
                    raise HTTPException(status_code=400, detail="activity_id is required for activity scope")
                context_key = f"activity:{int(activity_id)}"
            deleted = storage.clear_coach_chat_messages(context_key)
        return {"ok": True, "context_key": context_key, "deleted": deleted}

    @app.post("/api/coach/chat/stream")
    def api_coach_chat_stream(req: CoachChatStreamRequest) -> StreamingResponse:
        cleaned_msg = req.message.strip()
        if not cleaned_msg:
            raise HTTPException(status_code=400, detail="Message cannot be empty.")

        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as storage:
            try:
                chat_ctx = storage.get_coach_chat_context(
                    scope=req.scope,
                    sport=req.sport,
                    days=req.days,
                    month=req.month,
                    activity_id=req.activity_id,
                )
            except LookupError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            app_settings = _get_app_settings(storage)
            context_key = chat_ctx["context_key"]
            user_saved = storage.append_coach_chat_message(context_key, "user", cleaned_msg)
            history = storage.list_coach_chat_messages(context_key, limit=12)

        timeout_sec = float(
            app_settings["ai_local_timeout_sec"]
            if req.provider == "local"
            else app_settings["ai_cloud_timeout_sec"]
        )
        cur_settings = _current_settings()

        def _event_gen():
            yield f"data: {json.dumps({'type': 'user', 'message': user_saved}, ensure_ascii=False)}\n\n"
            try:
                for ev in stream_coach_chat(
                    settings=cur_settings,
                    chat_context=chat_ctx,
                    messages=history,
                    provider=req.provider,
                    model=req.model,
                    language=req.language,
                    timeout_seconds=timeout_sec,
                ):
                    if ev["type"] == "delta":
                        yield f"data: {json.dumps({'type': 'delta', 'text': ev['text']}, ensure_ascii=False)}\n\n"
                    elif ev["type"] == "done":
                        with Storage(resolved_settings.db_path, resolved_settings.streams_dir) as st:
                            assistant_saved = st.append_coach_chat_message(
                                context_key,
                                "assistant",
                                ev["text"],
                                provider=ev["provider"],
                                model=ev["model"],
                            )
                        yield f"data: {json.dumps({'type': 'done', 'message': assistant_saved}, ensure_ascii=False)}\n\n"
            except CoachError as exc:
                yield f"data: {json.dumps({'type': 'error', 'detail': str(exc)}, ensure_ascii=False)}\n\n"
            except Exception as exc:
                yield f"data: {json.dumps({'type': 'error', 'detail': f'Coach chat error: {exc}'}, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            _event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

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
            # Start at zoom=10 (comune/city level) to avoid frazioni.
            resp = nominatim_client.get(
                "https://nominatim.openstreetmap.org/reverse",
                params={
                    "format": "jsonv2",
                    "lat": f"{req.lat:.5f}",
                    "lon": f"{req.lng:.5f}",
                    "zoom": "10",
                    "addressdetails": "1",
                },
            )
            payload = resp.json() if resp.status_code == 200 else {}
            if payload:
                label = _format_nominatim_label(payload)

            if not payload or _needs_finer_nominatim_zoom(payload):
                addr = payload.get("address") or {}
                is_offshore = not (
                    addr.get("state") or addr.get("province") or addr.get("region")
                )
                # Offshore points (e.g. sea swims) snap best to shoreline roads/beaches at zoom=18;
                # land points that hit an Unione/Comunità Montana resolve to the comune at zoom=12/14.
                fallback_zooms = ("18",) if is_offshore else ("12", "14", "18")
                for zoom_level in fallback_zooms:
                    time.sleep(1.05)
                    fb_resp = nominatim_client.get(
                        "https://nominatim.openstreetmap.org/reverse",
                        params={
                            "format": "jsonv2",
                            "lat": f"{req.lat:.5f}",
                            "lon": f"{req.lng:.5f}",
                            "zoom": zoom_level,
                            "addressdetails": "1",
                        },
                    )
                    if fb_resp.status_code != 200:
                        continue
                    fb_payload = fb_resp.json()
                    fb_addr = fb_payload.get("address") or {}
                    # If offshore snapped to a village/frazione node without city/town/municipality,
                    # re-query zoom=10 at the snapped land coordinates to get the parent comune.
                    if (
                        is_offshore
                        and not any(
                            fb_addr.get(k) and not _is_non_comune(fb_addr.get(k))
                            for k in ("city", "town", "municipality")
                        )
                        and fb_payload.get("lat")
                        and fb_payload.get("lon")
                    ):
                        time.sleep(1.05)
                        land_resp = nominatim_client.get(
                            "https://nominatim.openstreetmap.org/reverse",
                            params={
                                "format": "jsonv2",
                                "lat": str(fb_payload["lat"]),
                                "lon": str(fb_payload["lon"]),
                                "zoom": "10",
                                "addressdetails": "1",
                            },
                        )
                        if land_resp.status_code == 200:
                            land_payload = land_resp.json()
                            if not _needs_finer_nominatim_zoom(land_payload):
                                fb_payload = land_payload

                    candidate = _format_nominatim_label(fb_payload)
                    if candidate:
                        label = candidate
                    if not _needs_finer_nominatim_zoom(fb_payload):
                        break
        except Exception:
            pass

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
            "auth": _get_auth_status(_current_settings()),
            "sync": sync_manager.get_snapshot(),
            "settings": app_settings,
        }

    def _build_integrations_payload() -> dict[str, Any]:
        cur = _current_settings()
        stored = secrets_store.load()
        auth = _get_auth_status(cur)
        mode = secrets_store.storage_mode

        def _key_status(env_key: str, current_val: str | None, *, public_id: bool = False) -> dict[str, Any]:
            if env_key in stored:
                source = mode
            elif current_val:
                source = "env"
            else:
                source = "none"
            return {
                "configured": bool(current_val),
                "hint": mask_secret(current_val, public_id=public_id),
                "source": source,
            }

        with oauth_lock:
            oauth_running = bool(oauth_state["running"])
            oauth_error = oauth_state["error"]
            oauth_url = oauth_state["authorize_url"]

        return {
            "storage_mode": mode,
            "strava": {
                "client_id": _key_status("STRAVA_CLIENT_ID", cur.client_id, public_id=True),
                "client_secret": _key_status("STRAVA_CLIENT_SECRET", cur.client_secret, public_id=False),
                "oauth_port": cur.oauth_port,
                "authenticated": auth["authenticated"],
                "has_credentials": auth["has_credentials"],
                "athlete_id": auth["athlete_id"],
                "athlete_name": auth["athlete_name"],
                "expires_at": auth["expires_at"],
                "oauth_in_progress": oauth_running,
                "oauth_error": oauth_error,
                "authorize_url": oauth_url if oauth_running else None,
            },
            "garmin": {
                "configured": cur.has_garmin_credentials,
                "api_key": _key_status("GARMIN_API_KEY", cur.garmin_api_key, public_id=False),
            },
            "ai": {
                "configured": cur.has_ai_credentials,
                "gemini": _key_status("GEMINI_API_KEY", cur.gemini_api_key),
                "openai": _key_status("OPENAI_API_KEY", cur.openai_api_key),
                "anthropic": _key_status("ANTHROPIC_API_KEY", cur.anthropic_api_key),
                "local": {
                    "configured": bool(cur.local_ai_base_url),
                    "base_url": cur.local_ai_base_url,
                    "source": (
                        mode
                        if "LOCAL_AI_BASE_URL" in stored
                        else ("env" if cur.local_ai_base_url else "none")
                    ),
                    "api_key": _key_status("LOCAL_AI_API_KEY", cur.local_ai_api_key),
                },
            },
        }

    @app.get("/api/integrations")
    def api_get_integrations() -> dict[str, Any]:
        return _build_integrations_payload()

    @app.post("/api/integrations")
    def api_update_integrations(req: IntegrationsUpdateRequest) -> dict[str, Any]:
        updates: dict[str, str | None] = {}
        if req.strava_client_id is not None:
            updates["STRAVA_CLIENT_ID"] = req.strava_client_id
        if req.strava_client_secret is not None:
            updates["STRAVA_CLIENT_SECRET"] = req.strava_client_secret
        if req.garmin_api_key is not None:
            updates["GARMIN_API_KEY"] = req.garmin_api_key
        if req.gemini_api_key is not None:
            updates["GEMINI_API_KEY"] = req.gemini_api_key
        if req.openai_api_key is not None:
            updates["OPENAI_API_KEY"] = req.openai_api_key
        if req.anthropic_api_key is not None:
            updates["ANTHROPIC_API_KEY"] = req.anthropic_api_key
        if req.local_ai_base_url is not None:
            if req.local_ai_base_url.strip():
                try:
                    updates["LOCAL_AI_BASE_URL"] = normalize_local_ai_base_url(req.local_ai_base_url)
                except CoachError as exc:
                    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            else:
                updates["LOCAL_AI_BASE_URL"] = ""
        if req.local_ai_api_key is not None:
            updates["LOCAL_AI_API_KEY"] = req.local_ai_api_key

        if updates:
            secrets_store.save(updates)
            _reload_settings_from_store()

        return {"ok": True, **_build_integrations_payload()}

    @app.post("/api/integrations/garmin/test")
    def api_test_garmin(req: Optional[GarminTestRequest] = Body(default=None)) -> dict[str, Any]:
        cur = _current_settings()
        api_key = (
            req.api_key.strip()
            if (req is not None and req.api_key is not None and req.api_key.strip())
            else cur.garmin_api_key
        )
        if not api_key:
            raise HTTPException(
                status_code=400,
                detail="Enter a Garmin Connect Personal API Key first.",
            )
        try:
            with GarminPersonalClient(api_key=api_key) as client:
                info = client.test_connection()
            return {"ok": True, **info}
        except GarminAPIError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/api/integrations/local-ai/test")
    def api_test_local_ai(req: Optional[LocalAiTestRequest] = Body(default=None)) -> dict[str, Any]:
        cur = _current_settings()
        raw_url = (
            req.base_url.strip()
            if (req is not None and req.base_url is not None and req.base_url.strip())
            else cur.local_ai_base_url
        )
        if not raw_url:
            raise HTTPException(
                status_code=400,
                detail="Enter a Local AI Base URL (e.g. http://localhost:11434) first.",
            )
        try:
            normalized_url = normalize_local_ai_base_url(raw_url)
        except CoachError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        assert normalized_url is not None
        api_key = (
            req.api_key.strip()
            if (req is not None and req.api_key is not None and req.api_key.strip())
            else cur.local_ai_api_key
        )
        disc = discover_local_models(normalized_url, api_key, use_cache=False)
        return {"ok": bool(disc["reachable"]), **disc}

    @app.post("/api/integrations/strava/connect")
    def api_strava_connect() -> dict[str, Any]:
        cur = _current_settings()
        try:
            client_id, _ = cur.require_credentials()
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        with oauth_lock:
            if oauth_state["running"]:
                return {
                    "ok": True,
                    "authorize_url": oauth_state["authorize_url"],
                    "already_running": True,
                }
            stop_ev = threading.Event()
            oauth_token_state = secrets.token_urlsafe(24)
            auth_url = build_authorize_url(client_id, cur.oauth_port, state=oauth_token_state)
            oauth_state["running"] = True
            oauth_state["error"] = None
            oauth_state["authorize_url"] = auth_url
            oauth_state["stop_event"] = stop_ev

        def _worker() -> None:
            try:
                run_local_oauth_flow(
                    cur,
                    open_browser=True,
                    state=oauth_token_state,
                    timeout_seconds=180.0,
                    stop_event=stop_ev,
                )
                with oauth_lock:
                    oauth_state["error"] = None
            except Exception as exc:
                with oauth_lock:
                    oauth_state["error"] = str(exc)
            finally:
                with oauth_lock:
                    oauth_state["running"] = False
                    oauth_state["authorize_url"] = None
                    oauth_state["stop_event"] = None

        threading.Thread(target=_worker, name="peakpulse-oauth", daemon=True).start()
        return {"ok": True, "authorize_url": auth_url}

    @app.post("/api/integrations/strava/cancel")
    def api_strava_cancel() -> dict[str, Any]:
        with oauth_lock:
            ev = oauth_state.get("stop_event")
            if ev is not None:
                ev.set()
        return {"ok": True}

    @app.post("/api/integrations/strava/disconnect")
    def api_strava_disconnect() -> dict[str, Any]:
        cur = _current_settings()
        if cur.tokens_path.exists():
            try:
                cur.tokens_path.unlink()
            except OSError as exc:
                raise HTTPException(status_code=500, detail=f"Could not remove tokens: {exc}") from exc
        return {"ok": True, **_build_integrations_payload()}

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
            if req.update_check_enabled is not None:
                storage.set_sync_state(
                    "update_check_enabled", "true" if req.update_check_enabled else "false"
                )
            if req.default_sport is not None:
                cleaned = req.default_sport.strip() or "All"
                storage.set_sync_state("default_sport", cleaned)
            if req.coach_language is not None:
                storage.set_sync_state("coach_language", req.coach_language)
            if req.ai_cloud_timeout_sec is not None:
                storage.set_sync_state("ai_cloud_timeout_sec", str(int(req.ai_cloud_timeout_sec)))
            if req.ai_local_timeout_sec is not None:
                storage.set_sync_state("ai_local_timeout_sec", str(int(req.ai_local_timeout_sec)))
            updated = _get_app_settings(storage)
        return {"ok": True, **updated}

    @app.post("/api/sync/start")
    def api_sync_start(req: SyncStartRequest) -> dict[str, Any]:
        full = req.mode == "full"
        summary_only = req.mode == "summary_only"
        include_photos = not summary_only and not req.wellness_only and _get_photos_enabled()
        ok, message = sync_manager.start_sync(
            full=full,
            lookback_days=req.lookback_days,
            include_details=not summary_only,
            include_streams=not summary_only,
            include_photos=include_photos,
            include_wellness=True,
            wellness_only=req.wellness_only,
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

    @app.post("/api/import/strava-zip")
    async def api_import_strava_zip(
        request: Request,
        filename: str = Query(default="strava-export.zip", max_length=255),
        overwrite: bool = Query(default=False),
        import_photos: bool = Query(default=False),
    ) -> dict[str, Any]:
        """Accept a streamed Strava Bulk Export ZIP upload and import it in the background."""
        snap = sync_manager.get_snapshot()
        if snap.get("running"):
            raise HTTPException(status_code=409, detail="A sync or import job is already running.")

        safe_name = Path(filename).name or "strava-export.zip"
        if not safe_name.lower().endswith(".zip"):
            raise HTTPException(status_code=400, detail="Please upload a Strava export .zip archive.")

        max_upload_bytes = 4 * 1024 * 1024 * 1024  # 4 GB safety cap
        import_dir = resolved_settings.data_dir / ".imports"
        import_dir.mkdir(parents=True, exist_ok=True)
        tmp_zip = import_dir / f"strava_import_{secrets.token_hex(8)}.zip"

        total_bytes = 0
        header_buf = bytearray()
        try:
            with tmp_zip.open("wb") as out:
                async for chunk in request.stream():
                    if not chunk:
                        continue
                    if len(header_buf) < 4:
                        header_buf.extend(chunk[: 4 - len(header_buf)])
                        if len(header_buf) >= 4 and bytes(header_buf[:4]) not in (
                            b"PK\x03\x04",
                            b"PK\x05\x06",
                            b"PK\x07\x08",
                        ):
                            raise HTTPException(
                                status_code=400,
                                detail="Uploaded file is not a valid ZIP archive.",
                            )
                    total_bytes += len(chunk)
                    if total_bytes > max_upload_bytes:
                        raise HTTPException(
                            status_code=413,
                            detail="ZIP archive exceeds the 4 GB upload limit.",
                        )
                    out.write(chunk)
        except HTTPException:
            tmp_zip.unlink(missing_ok=True)
            raise
        except Exception as exc:
            tmp_zip.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail=f"Upload failed: {exc}") from exc

        if total_bytes < 22:
            tmp_zip.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail="Uploaded file is empty or not a valid ZIP archive.")

        ok, message = sync_manager.start_strava_import(
            tmp_zip,
            display_name=safe_name,
            overwrite=overwrite,
            import_photos=import_photos,
            cleanup_zip=True,
        )
        if not ok:
            tmp_zip.unlink(missing_ok=True)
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
                    "auth": _get_auth_status(_current_settings()),
                    "sync": snap,
                    "settings": cached_settings,
                }
                yield f"data: {json.dumps(payload)}\n\n"
                tick += 1
                await asyncio.sleep(1.0)

        return StreamingResponse(_stream(), media_type="text/event-stream")

    return app
