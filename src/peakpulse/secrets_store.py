from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path
from typing import Callable

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

APP_ID = "io.github.carloaugx.PeakPulse"
AAD = b"peakpulse-secrets-v1"

ALLOWED_SECRET_KEYS: tuple[str, ...] = (
    "STRAVA_CLIENT_ID",
    "STRAVA_CLIENT_SECRET",
    "GARMIN_API_KEY",
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "LOCAL_AI_BASE_URL",
    "LOCAL_AI_API_KEY",
)


def mask_secret(value: str | None, *, public_id: bool = False) -> str | None:
    """Return a safe display hint without exposing secret material."""
    if not value:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if public_id:
        return cleaned
    if len(cleaned) >= 8:
        return f"••••{cleaned[-4:]}"
    return "••••"


def _atomic_write_0600(path: Path, payload: bytes) -> None:
    """Atomically write a file with strict 0600 POSIX permissions (no TOCTOU window)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}")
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


def _derive_aes_key(master_key: bytes) -> bytes:
    return hashlib.sha256(master_key + b":peakpulse-secrets-v1").digest()


def _get_or_create_libsecret_master_key() -> bytes | None:
    """Retrieve or generate a 256-bit master key stored in the OS keyring via libsecret."""
    if os.getenv("PEAKPULSE_DISABLE_KEYRING", "").strip().lower() in ("1", "true", "yes"):
        return None

    # Allow isolated Python virtualenvs on Debian/Ubuntu to see system PyGObject/libsecret
    dist_packages = Path("/usr/lib/python3/dist-packages")
    if dist_packages.is_dir() and str(dist_packages) not in sys.path:
        sys.path.append(str(dist_packages))

    try:
        import gi  # type: ignore[import-untyped]

        gi.require_version("Secret", "1")
        from gi.repository import Secret  # type: ignore[import-untyped]

        schema = Secret.Schema.new(
            f"{APP_ID}.MasterKey",
            Secret.SchemaFlags.NONE,
            {"application": Secret.SchemaAttributeType.STRING},
        )
        attrs = {"application": APP_ID}

        existing = Secret.password_lookup_sync(schema, attrs, None)
        if existing:
            try:
                raw = base64.b64decode(existing.encode("ascii"))
                if len(raw) >= 32:
                    return raw
            except Exception:
                pass

        new_key = secrets.token_bytes(32)
        encoded = base64.b64encode(new_key).decode("ascii")
        stored = Secret.password_store_sync(
            schema,
            attrs,
            Secret.COLLECTION_DEFAULT,
            "PeakPulse API Secrets Master Key",
            encoded,
            None,
        )
        if stored:
            return new_key
    except Exception:
        return None
    return None


class SecretsStore:
    """Encrypted local secrets store backed by OS keyring (AES-256-GCM) with 0600 fallback."""

    def __init__(
        self,
        config_dir: Path,
        *,
        key_provider: Callable[[], bytes | None] | None = None,
    ) -> None:
        self.config_dir = config_dir
        self.enc_path = config_dir / "secrets.enc"
        self.plain_path = config_dir / "secrets.json"
        self._key_provider = key_provider or _get_or_create_libsecret_master_key
        self._cached_master_key: bytes | None = None
        self._keyring_checked = False

    def _master_key(self) -> bytes | None:
        if not self._keyring_checked:
            self._cached_master_key = self._key_provider()
            self._keyring_checked = True
        return self._cached_master_key

    @property
    def storage_mode(self) -> str:
        """Return 'keyring_encrypted' if OS keyring AES-256-GCM is active, else 'file_0600'."""
        return "keyring_encrypted" if self._master_key() is not None else "file_0600"

    def load(self) -> dict[str, str]:
        """Load stored secrets (allowlisted keys only)."""
        result: dict[str, str] = {}

        # 1. Try encrypted store first
        if self.enc_path.exists():
            master = self._master_key()
            if master is not None:
                try:
                    envelope = json.loads(self.enc_path.read_text(encoding="utf-8"))
                    nonce = base64.b64decode(envelope["nonce"])
                    ciphertext = base64.b64decode(envelope["ciphertext"])
                    aes = AESGCM(_derive_aes_key(master))
                    plaintext = aes.decrypt(nonce, ciphertext, AAD)
                    raw = json.loads(plaintext.decode("utf-8"))
                    if isinstance(raw, dict):
                        for k in ALLOWED_SECRET_KEYS:
                            v = raw.get(k)
                            if isinstance(v, str) and v.strip():
                                result[k] = v.strip()
                    return result
                except Exception:
                    # Corrupted or undecryptable envelope; do not crash app startup
                    return {}

        # 2. Fallback to 0600 JSON file (only if no encrypted file exists)
        if self.plain_path.exists():
            try:
                raw = json.loads(self.plain_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k in ALLOWED_SECRET_KEYS:
                        v = raw.get(k)
                        if isinstance(v, str) and v.strip():
                            result[k] = v.strip()
            except Exception:
                return {}

        return result

    def save(self, updates: dict[str, str | None]) -> dict[str, str]:
        """Merge updates into the store (empty string or None removes a key) and persist."""
        current = self.load()
        for key, value in updates.items():
            if key not in ALLOWED_SECRET_KEYS:
                continue
            if value is None or not value.strip():
                current.pop(key, None)
            else:
                current[key] = value.strip()

        payload_bytes = json.dumps(current, sort_keys=True, ensure_ascii=False).encode("utf-8")
        master = self._master_key()

        if master is not None:
            nonce = secrets.token_bytes(12)
            aes = AESGCM(_derive_aes_key(master))
            ciphertext = aes.encrypt(nonce, payload_bytes, AAD)
            envelope = {
                "version": 1,
                "alg": "AES-256-GCM",
                "nonce": base64.b64encode(nonce).decode("ascii"),
                "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
            }
            _atomic_write_0600(
                self.enc_path,
                json.dumps(envelope, indent=2).encode("utf-8"),
            )
            # Remove any legacy plaintext fallback file once encrypted store is written
            if self.plain_path.exists():
                try:
                    self.plain_path.unlink()
                except OSError:
                    pass
        else:
            _atomic_write_0600(self.plain_path, payload_bytes)

        return current
