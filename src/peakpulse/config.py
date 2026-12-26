from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    client_id: str | None
    client_secret: str | None
    data_dir: Path
    oauth_port: int = 8000
    gemini_api_key: str | None = None
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "peakpulse.db"

    @property
    def streams_dir(self) -> Path:
        return self.data_dir / "streams"

    @property
    def photos_dir(self) -> Path:
        return self.data_dir / "photos"

    @property
    def tokens_path(self) -> Path:
        return self.data_dir / "tokens.json"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.streams_dir.mkdir(parents=True, exist_ok=True)

    def require_credentials(self) -> tuple[str, str]:
        if not self.client_id or not self.client_secret:
            raise RuntimeError(
                "Missing Strava credentials. Copy .env.example to .env and "
                "set STRAVA_CLIENT_ID and STRAVA_CLIENT_SECRET."
            )
        return self.client_id, self.client_secret


def load_settings(data_dir: Path | None = None) -> Settings:
    load_dotenv()
    resolved_dir = data_dir or Path(
        os.getenv("PEAKPULSE_DATA_DIR") or os.getenv("STRAVA_DATA_DIR") or "data"
    )
    port = int(os.getenv("PEAKPULSE_OAUTH_PORT") or os.getenv("STRAVA_OAUTH_PORT") or "8000")
    return Settings(
        client_id=os.getenv("STRAVA_CLIENT_ID") or None,
        client_secret=os.getenv("STRAVA_CLIENT_SECRET") or None,
        data_dir=resolved_dir.resolve(),
        oauth_port=port,
        gemini_api_key=os.getenv("GEMINI_API_KEY") or None,
        openai_api_key=os.getenv("OPENAI_API_KEY") or None,
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or None,
    )
