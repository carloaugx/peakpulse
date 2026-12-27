from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from peakpulse.secrets_store import SecretsStore


def is_flatpak() -> bool:
    return bool(os.getenv("FLATPAK_ID"))


def _default_data_and_config_dirs(data_dir: Path | None = None) -> tuple[Path, Path]:
    if data_dir is not None:
        resolved = data_dir.resolve()
        return resolved, resolved

    env_data = os.getenv("PEAKPULSE_DATA_DIR") or os.getenv("STRAVA_DATA_DIR")
    env_config = os.getenv("PEAKPULSE_CONFIG_DIR")

    if env_data:
        resolved_data = Path(env_data).resolve()
    elif is_flatpak():
        xdg_data = Path(os.getenv("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
        resolved_data = (xdg_data / "peakpulse").resolve()
    elif (Path.cwd() / "data").exists() or (Path.cwd() / ".env").exists() or (Path.cwd() / "pyproject.toml").exists():
        resolved_data = Path("data").resolve()
    else:
        xdg_data = Path(os.getenv("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
        resolved_data = (xdg_data / "peakpulse").resolve()

    if env_config:
        resolved_config = Path(env_config).resolve()
    elif is_flatpak():
        xdg_config = Path(os.getenv("XDG_CONFIG_HOME") or (Path.home() / ".config"))
        resolved_config = (xdg_config / "peakpulse").resolve()
    else:
        resolved_config = resolved_data

    return resolved_data, resolved_config


@dataclass(frozen=True)
class Settings:
    client_id: str | None
    client_secret: str | None
    data_dir: Path
    oauth_port: int = 8000
    garmin_api_key: str | None = None
    gemini_api_key: str | None = None
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    local_ai_base_url: str | None = None
    local_ai_api_key: str | None = None
    config_dir: Path | None = None

    @property
    def has_garmin_credentials(self) -> bool:
        return bool(self.garmin_api_key and self.garmin_api_key.strip())

    @property
    def has_ai_credentials(self) -> bool:
        return bool(
            self.gemini_api_key
            or self.openai_api_key
            or self.anthropic_api_key
            or self.local_ai_base_url
        )

    @property
    def effective_config_dir(self) -> Path:
        return self.config_dir or self.data_dir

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
        self.effective_config_dir.mkdir(parents=True, exist_ok=True)

    def require_credentials(self) -> tuple[str, str]:
        if not self.client_id or not self.client_secret:
            raise RuntimeError(
                "Missing Strava credentials. Configure STRAVA_CLIENT_ID and "
                "STRAVA_CLIENT_SECRET in Settings → Integrations (or in .env)."
            )
        return self.client_id, self.client_secret


def load_settings(data_dir: Path | None = None) -> Settings:
    load_dotenv()
    resolved_data, resolved_config = _default_data_and_config_dirs(data_dir=data_dir)
    stored = SecretsStore(resolved_config).load()

    def _pick(key: str) -> str | None:
        return stored.get(key) or os.getenv(key) or None

    port = int(os.getenv("PEAKPULSE_OAUTH_PORT") or os.getenv("STRAVA_OAUTH_PORT") or "8000")
    return Settings(
        client_id=_pick("STRAVA_CLIENT_ID"),
        client_secret=_pick("STRAVA_CLIENT_SECRET"),
        data_dir=resolved_data,
        oauth_port=port,
        garmin_api_key=_pick("GARMIN_API_KEY"),
        gemini_api_key=_pick("GEMINI_API_KEY"),
        openai_api_key=_pick("OPENAI_API_KEY"),
        anthropic_api_key=_pick("ANTHROPIC_API_KEY"),
        local_ai_base_url=_pick("LOCAL_AI_BASE_URL"),
        local_ai_api_key=_pick("LOCAL_AI_API_KEY"),
        config_dir=resolved_config,
    )
