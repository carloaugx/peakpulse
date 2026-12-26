from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import httpx

from peakpulse.config import Settings

STRAVA_AUTHORIZE_URL = "https://www.strava.com/oauth/authorize"
STRAVA_TOKEN_URL = "https://www.strava.com/oauth/token"
STRAVA_SCOPES = "read,activity:read_all,profile:read_all"


@dataclass
class TokenData:
    access_token: str
    refresh_token: str
    expires_at: int
    athlete_id: int | None = None
    athlete_name: str | None = None

    def is_expired(self, leeway_seconds: int = 120) -> bool:
        return time.time() >= (self.expires_at - leeway_seconds)


def load_tokens(path: Path) -> TokenData | None:
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    return TokenData(
        access_token=raw["access_token"],
        refresh_token=raw["refresh_token"],
        expires_at=int(raw["expires_at"]),
        athlete_id=raw.get("athlete_id"),
        athlete_name=raw.get("athlete_name"),
    )


def save_tokens(path: Path, tokens: TokenData) -> None:
    """Atomically write OAuth tokens with strict 0600 permissions (no TOCTOU window)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(asdict(tokens), indent=2, ensure_ascii=False).encode("utf-8")
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def build_authorize_url(client_id: str, port: int, state: str | None = None) -> str:
    params = {
        "client_id": client_id,
        "redirect_uri": f"http://localhost:{port}/callback",
        "response_type": "code",
        "approval_prompt": "auto",
        "scope": STRAVA_SCOPES,
    }
    if state:
        params["state"] = state
    return f"{STRAVA_AUTHORIZE_URL}?{urllib.parse.urlencode(params)}"


def _parse_token_response(payload: dict[str, Any], previous: TokenData | None = None) -> TokenData:
    athlete = payload.get("athlete") or {}
    athlete_id = athlete.get("id") or (previous.athlete_id if previous else None)
    first = athlete.get("firstname") or ""
    last = athlete.get("lastname") or ""
    full_name = f"{first} {last}".strip() or (previous.athlete_name if previous else None)
    return TokenData(
        access_token=payload["access_token"],
        refresh_token=payload["refresh_token"],
        expires_at=int(payload["expires_at"]),
        athlete_id=athlete_id,
        athlete_name=full_name,
    )


def exchange_code_for_tokens(settings: Settings, code: str) -> TokenData:
    client_id, client_secret = settings.require_credentials()
    resp = httpx.post(
        STRAVA_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "grant_type": "authorization_code",
        },
        timeout=30.0,
    )
    resp.raise_for_status()
    tokens = _parse_token_response(resp.json())
    save_tokens(settings.tokens_path, tokens)
    return tokens


def refresh_tokens(settings: Settings, tokens: TokenData) -> TokenData:
    client_id, client_secret = settings.require_credentials()
    resp = httpx.post(
        STRAVA_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "refresh_token",
            "refresh_token": tokens.refresh_token,
        },
        timeout=30.0,
    )
    resp.raise_for_status()
    updated = _parse_token_response(resp.json(), previous=tokens)
    save_tokens(settings.tokens_path, updated)
    return updated


def ensure_valid_tokens(settings: Settings, force_refresh: bool = False) -> TokenData:
    tokens = load_tokens(settings.tokens_path)
    if tokens is None:
        raise RuntimeError(
            "No OAuth tokens found. Run `uv run peakpulse auth` first."
        )
    if force_refresh or tokens.is_expired():
        tokens = refresh_tokens(settings, tokens)
    return tokens


class _ReusableHTTPServer(HTTPServer):
    allow_reuse_address = True


def _open_url_in_browser(url: str) -> None:
    xdg = shutil.which("xdg-open")
    if xdg:
        try:
            subprocess.Popen(
                [xdg, url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except OSError:
            pass
    webbrowser.open(url)


def run_local_oauth_flow(
    settings: Settings,
    open_browser: bool = True,
    state: str | None = None,
    *,
    timeout_seconds: float = 180.0,
    stop_event: threading.Event | None = None,
) -> tuple[str, TokenData]:
    """Start a temporary localhost callback server and complete Strava OAuth2."""
    client_id, _ = settings.require_credentials()
    expected_state = state or secrets.token_urlsafe(24)
    auth_url = build_authorize_url(client_id, settings.oauth_port, state=expected_state)
    result: dict[str, str | None] = {"code": None, "error": None}

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = urllib.parse.parse_qs(parsed.query)
            if "error" in qs:
                result["error"] = qs["error"][0]
                body = "<h1>Authorization Denied</h1><p>You can close this window.</p>"
                status = 400
            elif qs.get("state", [None])[0] != expected_state:
                result["error"] = "invalid_state"
                body = "<h1>Security Error</h1><p>Invalid OAuth state parameter.</p>"
                status = 400
            elif "code" in qs:
                result["code"] = qs["code"][0]
                body = (
                    "<h1>PeakPulse Authorized!</h1>"
                    "<p>OAuth tokens have been saved locally. You can close this window and return to PeakPulse.</p>"
                )
                status = 200
            else:
                result["error"] = "missing_code"
                body = "<h1>Error</h1><p>Missing authorization code parameter.</p>"
                status = 400

            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, format: str, *args: object) -> None:
            return

    server = _ReusableHTTPServer(("127.0.0.1", settings.oauth_port), CallbackHandler)
    server.timeout = 1.0
    deadline = time.monotonic() + max(5.0, timeout_seconds)
    try:
        if open_browser:
            _open_url_in_browser(auth_url)
        while result["code"] is None and result["error"] is None:
            if stop_event is not None and stop_event.is_set():
                raise RuntimeError("Strava authorization cancelled.")
            if time.monotonic() >= deadline:
                raise RuntimeError("Strava authorization timed out. Please try again.")
            server.handle_request()
    finally:
        server.server_close()

    if result["error"]:
        raise RuntimeError(f"Strava authorization failed: {result['error']}")
    assert result["code"] is not None
    tokens = exchange_code_for_tokens(settings, result["code"])
    return auth_url, tokens
