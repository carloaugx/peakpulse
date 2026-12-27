from __future__ import annotations

import ipaddress
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterator

import httpx

from peakpulse import __version__ as APP_VERSION
from peakpulse.auth import TokenData, ensure_valid_tokens
from peakpulse.config import Settings

STRAVA_API_BASE = "https://www.strava.com/api/v3"
_MAX_PHOTO_BYTES = 25 * 1024 * 1024


def _validate_external_https_url(url: str) -> None:
    """Ensure a photo URL uses HTTPS and does not target loopback/private literals."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError(f"Refusing non-HTTPS photo URL: {url}")
    host = parsed.hostname.lower()
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise ValueError(f"Refusing local photo URL host: {host}")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return
    if not ip.is_global:
        raise ValueError(f"Refusing non-global photo URL IP: {host}")

STREAM_KEYS = [
    "time",
    "distance",
    "latlng",
    "altitude",
    "velocity_smooth",
    "heartrate",
    "cadence",
    "watts",
    "temp",
    "moving",
    "grade_smooth",
]


@dataclass
class RateLimitInfo:
    short_usage: int = 0
    short_limit: int = 200
    daily_usage: int = 0
    daily_limit: int = 2000

    @classmethod
    def from_headers(cls, headers: httpx.Headers, current: RateLimitInfo | None = None) -> RateLimitInfo:
        info = current or cls()
        usage_hdr = headers.get("X-ReadRateLimit-Usage") or headers.get("X-RateLimit-Usage")
        limit_hdr = headers.get("X-ReadRateLimit-Limit") or headers.get("X-RateLimit-Limit")
        if usage_hdr and "," in usage_hdr:
            parts = [int(p.strip()) for p in usage_hdr.split(",")[:2]]
            info = RateLimitInfo(
                short_usage=parts[0],
                short_limit=info.short_limit,
                daily_usage=parts[1],
                daily_limit=info.daily_limit,
            )
        if limit_hdr and "," in limit_hdr:
            parts = [int(p.strip()) for p in limit_hdr.split(",")[:2]]
            info = RateLimitInfo(
                short_usage=info.short_usage,
                short_limit=parts[0],
                daily_usage=info.daily_usage,
                daily_limit=parts[1],
            )
        return info


class RateLimitExceeded(Exception):
    def __init__(self, window: str, wait_seconds: int, info: RateLimitInfo) -> None:
        self.window = window  # "short_term" or "daily"
        self.wait_seconds = wait_seconds
        self.info = info
        super().__init__(
            f"Strava {window} rate limit reached "
            f"(15m: {info.short_usage}/{info.short_limit}, "
            f"day: {info.daily_usage}/{info.daily_limit})"
        )


def seconds_until_next_quarter_hour(buffer_seconds: int = 10) -> int:
    now = datetime.now(timezone.utc)
    seconds_in_quarter = (now.minute % 15) * 60 + now.second
    remaining = (15 * 60) - seconds_in_quarter
    return max(remaining + buffer_seconds, buffer_seconds)


class StravaClient:
    def __init__(
        self,
        settings: Settings,
        short_safety_margin: int = 3,
        daily_safety_margin: int = 10,
    ) -> None:
        self.settings = settings
        self.short_safety_margin = short_safety_margin
        self.daily_safety_margin = daily_safety_margin
        self.rate_limit = RateLimitInfo()
        self._tokens: TokenData | None = None
        self._http = httpx.Client(base_url=STRAVA_API_BASE, timeout=30.0)
        self._cdn_http = httpx.Client(
            headers={"User-Agent": f"Mozilla/5.0 (X11; Linux x86_64) PeakPulse/{APP_VERSION}"},
            timeout=30.0,
            follow_redirects=True,
        )

    def close(self) -> None:
        self._http.close()
        self._cdn_http.close()

    def __enter__(self) -> StravaClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def reset_short_term_usage(self) -> None:
        """Reset tracked 15-minute usage after waiting for a quota window reset."""
        self.rate_limit = RateLimitInfo(
            short_usage=0,
            short_limit=self.rate_limit.short_limit,
            daily_usage=self.rate_limit.daily_usage,
            daily_limit=self.rate_limit.daily_limit,
        )

    def _get_access_token(self, force_refresh: bool = False) -> str:
        if self._tokens is None or force_refresh or self._tokens.is_expired():
            self._tokens = ensure_valid_tokens(self.settings, force_refresh=force_refresh)
        return self._tokens.access_token

    def _check_budget_before_request(self) -> None:
        rl = self.rate_limit
        if rl.daily_limit > 0 and rl.daily_usage >= (rl.daily_limit - self.daily_safety_margin):
            raise RateLimitExceeded("daily", wait_seconds=0, info=rl)
        if rl.short_limit > 0 and rl.short_usage >= (rl.short_limit - self.short_safety_margin):
            raise RateLimitExceeded(
                "short_term",
                wait_seconds=seconds_until_next_quarter_hour(),
                info=rl,
            )

    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        allow_404: bool = False,
    ) -> Any:
        self._check_budget_before_request()

        for attempt in range(2):
            token = self._get_access_token(force_refresh=(attempt == 1))
            try:
                resp = self._http.request(
                    method,
                    path,
                    params=params,
                    headers={"Authorization": f"Bearer {token}"},
                )
            except httpx.TransportError:
                if attempt == 0:
                    time.sleep(2.0)
                    continue
                raise
            self.rate_limit = RateLimitInfo.from_headers(resp.headers, self.rate_limit)

            if resp.status_code == 401 and attempt == 0:
                continue

            if resp.status_code == 429:
                rl = self.rate_limit
                if rl.daily_limit > 0 and rl.daily_usage >= rl.daily_limit:
                    raise RateLimitExceeded("daily", wait_seconds=0, info=rl)
                raise RateLimitExceeded(
                    "short_term",
                    wait_seconds=seconds_until_next_quarter_hour(),
                    info=rl,
                )

            if allow_404 and resp.status_code == 404:
                return None

            if resp.status_code >= 500 and attempt == 0:
                time.sleep(2.0)
                continue

            resp.raise_for_status()
            return resp.json()

        raise RuntimeError(f"Request failed after retry: {method} {path}")

    def iter_activities(
        self,
        after: int | None = None,
        before: int | None = None,
        per_page: int = 200,
    ) -> Iterator[list[dict[str, Any]]]:
        """Yield pages of summary activities."""
        page = 1
        while True:
            params: dict[str, Any] = {"page": page, "per_page": per_page}
            if after is not None:
                params["after"] = after
            if before is not None:
                params["before"] = before
            batch = self._request("GET", "/athlete/activities", params=params)
            if not batch:
                break
            yield batch
            if len(batch) < per_page:
                break
            page += 1

    def get_activity_detail(self, activity_id: int) -> dict[str, Any]:
        return self._request("GET", f"/activities/{activity_id}")

    def get_activity_streams(self, activity_id: int) -> dict[str, dict[str, Any]] | None:
        params = {
            "keys": ",".join(STREAM_KEYS),
            "key_by_type": "true",
        }
        return self._request(
            "GET",
            f"/activities/{activity_id}/streams",
            params=params,
            allow_404=True,
        )

    def get_activity_photos(self, activity_id: int, size: int = 2048) -> list[dict[str, Any]] | None:
        """Fetch all photos for an activity via Strava's v3 activity photos endpoint."""
        params = {
            "size": str(size),
            "photo_sources": "true",
        }
        result = self._request(
            "GET",
            f"/activities/{activity_id}/photos",
            params=params,
            allow_404=True,
        )
        return result if isinstance(result, list) else None

    def download_photo_bytes(self, url: str) -> tuple[bytes, str | None]:
        """Download a photo binary from Strava's CDN (does not count toward Strava API quota)."""
        _validate_external_https_url(url)
        chunks: list[bytes] = []
        total = 0
        with self._cdn_http.stream("GET", url) as resp:
            _validate_external_https_url(str(resp.url))
            resp.raise_for_status()
            content_type = resp.headers.get("content-type")
            for chunk in resp.iter_bytes(chunk_size=65536):
                total += len(chunk)
                if total > _MAX_PHOTO_BYTES:
                    raise ValueError(f"Photo exceeds {_MAX_PHOTO_BYTES} bytes limit")
                chunks.append(chunk)
        return b"".join(chunks), content_type
