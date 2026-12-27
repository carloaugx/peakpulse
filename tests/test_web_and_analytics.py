from __future__ import annotations

from pathlib import Path
import stat

from fastapi.testclient import TestClient

from peakpulse.auth import TokenData, load_tokens, save_tokens
from peakpulse.config import Settings
from peakpulse.storage import Storage
from peakpulse.web.app import create_app
from tests.test_storage_and_sync import _sample_detail, _sample_streams, _sample_summary


def test_web_api_overview_activities_streams_and_status(tmp_path: Path) -> None:
    settings = Settings(
        client_id="123",
        client_secret="secret",
        data_dir=tmp_path,
    )
    settings.ensure_dirs()

    with Storage(settings.db_path, settings.streams_dir) as storage:
        race_summary = _sample_summary(501, "2025-04-10T07:00:00Z", "Spring Marathon")
        race_summary["workout_type"] = 1  # Strava Run Race tag
        storage.upsert_activity_summary(race_summary)
        storage.upsert_activity_detail(_sample_detail(502, "2026-06-15T08:00:00Z"))
        storage.save_activity_streams(502, "2026-06-15T08:00:00Z", _sample_streams())
        storage.set_cached_place_label(45.4642, 9.19, "Milano, Lombardia")

    app = create_app(settings, enable_startup_sync=False)
    client = TestClient(app)

    # Overview endpoint
    r = client.get("/api/overview")
    assert r.status_code == 200
    overview = r.json()
    assert overview["kpis"]["total_activities"] == 2
    assert overview["kpis"]["total_distance_km"] == 20.0
    assert 2026 in overview["filters"]["available_years"]
    assert "Run" in overview["filters"]["available_sports"]

    # Activities list with search by title, search by city, race filter, and sorting
    r = client.get("/api/activities", params={"search": "spring"})
    assert r.status_code == 200
    acts = r.json()
    assert acts["total"] == 1
    assert acts["items"][0]["id"] == 501
    assert acts["items"][0]["is_race"] is True
    assert acts["items"][0]["start_city"] == "Milano"

    r = client.get("/api/activities", params={"search": "milano", "sort_by": "name", "sort_dir": "asc"})
    assert r.status_code == 200
    by_city = r.json()
    assert by_city["total"] == 2
    assert by_city["items"][0]["name"] == "Morning Run"

    r = client.get("/api/activities", params={"races_only": "true"})
    assert r.status_code == 200
    races = r.json()
    assert races["total"] == 1
    assert races["items"][0]["id"] == 501

    r = client.get("/api/activities", params={"min_km": 5, "max_km": 15})
    assert r.status_code == 200
    assert r.json()["total"] == 2
    assert r.json()["max_available_km"] >= 10

    r = client.get("/api/activities", params={"min_km": 20})
    assert r.status_code == 200
    assert r.json()["total"] == 0

    # Activity detail
    r = client.get("/api/activities/502")
    assert r.status_code == 200
    detail = r.json()
    assert detail["id"] == 502
    assert len(detail["laps"]) == 2
    assert len(detail["splits_metric"]) == 2
    assert detail["gear_name"] == "Nike Pegasus 41"

    # Activity streams from Parquet
    r = client.get("/api/activities/502/streams")
    assert r.status_code == 200
    streams = r.json()
    assert streams["total_points"] == 3
    assert streams["heartrate"] == [130, 132, 135]
    assert len(streams["coords"]) == 3

    # Status & settings endpoints
    r = client.get("/api/status")
    assert r.status_code == 200
    status = r.json()
    assert status["archive"]["total_activities"] == 2
    assert status["archive"]["details_synced"] == 1
    assert status["archive"]["streams_synced"] == 1
    assert status["sync"]["running"] is False
    assert status["settings"]["auto_sync_on_startup"] is True

    r = client.post("/api/settings", json={"auto_sync_on_startup": False})
    assert r.status_code == 200
    assert r.json()["auto_sync_on_startup"] is False
    assert client.get("/api/status").json()["settings"]["auto_sync_on_startup"] is False
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert r.headers.get("X-Frame-Options") == "DENY"

    # Extended persistent settings (color_scheme, unit_system, insights_enabled, default_sport, coach_language)
    cfg = client.get("/api/settings").json()
    assert cfg["color_scheme"] == "auto"
    assert cfg["unit_system"] == "metric"
    assert cfg["insights_enabled"] is True
    assert cfg["default_sport"] == "All"
    assert cfg["coach_language"] == "it"
    assert cfg["available_sports"] == ["Run"]

    updated = client.post(
        "/api/settings",
        json={
            "color_scheme": "dark",
            "unit_system": "imperial",
            "insights_enabled": False,
            "default_sport": "Run",
            "coach_language": "en",
        },
    )
    assert updated.status_code == 200
    u = updated.json()
    assert u["color_scheme"] == "dark"
    assert u["unit_system"] == "imperial"
    assert u["insights_enabled"] is False
    assert u["default_sport"] == "Run"
    assert u["coach_language"] == "en"
    assert u["auto_sync_on_startup"] is False  # unchanged partial update preserved

    # Verify persistence across a fresh app instance (simulating restart)
    app_restarted = create_app(settings, enable_startup_sync=False)
    client2 = TestClient(app_restarted)
    persisted = client2.get("/api/settings").json()
    assert persisted["color_scheme"] == "dark"
    assert persisted["unit_system"] == "imperial"
    assert persisted["insights_enabled"] is False
    assert persisted["default_sport"] == "Run"
    assert persisted["coach_language"] == "en"
    assert persisted["auto_sync_on_startup"] is False

    # Cross-origin POST protection
    blocked = client.post(
        "/api/settings",
        json={"auto_sync_on_startup": True},
        headers={"Origin": "https://evil.example"},
    )
    assert blocked.status_code == 403

    # Atomic 0600 token storage check
    tok_path = tmp_path / "tokens.json"
    save_tokens(tok_path, TokenData("a", "r", 9999999999, 1, "Runner"))
    mode = stat.S_IMODE(tok_path.stat().st_mode)
    assert mode == 0o600
    assert load_tokens(tok_path) is not None

    # Monthly analytics endpoint
    r = client.get("/api/monthly", params={"month": "2026-06"})
    assert r.status_code == 200
    monthly = r.json()
    assert monthly["month"] == "2026-06"
    assert monthly["kpis"]["count"] == 1
    assert monthly["kpis"]["distance_km"] == 10.0
    assert len(monthly["daily"]) == 30
    assert len(monthly["sessions"]) == 1

    # Map & Places heatmap endpoint (unfiltered + filtered by year/sport)
    r = client.get("/api/map")
    assert r.status_code == 200
    map_data = r.json()
    assert map_data["stats"]["gps_activities"] == 2
    assert map_data["stats"]["places_count"] >= 1
    assert len(map_data["heat_points"]) >= 1
    assert len(map_data["routes"]) == 2

    r = client.get("/api/map", params={"year": 2026, "sport": "Run"})
    assert r.status_code == 200
    filtered_map = r.json()
    assert filtered_map["stats"]["gps_activities"] == 1
    assert len(filtered_map["routes"]) == 1
    assert filtered_map["routes"][0]["id"] == 502

    # Photos setting defaults to False and persists when toggled
    assert client.get("/api/settings").json()["photos_enabled"] is False
    toggled = client.post("/api/settings", json={"photos_enabled": True})
    assert toggled.status_code == 200
    assert toggled.json()["photos_enabled"] is True

    # Seed a cached place with province and a real high-res JPEG, verify city-only output & thumbnailing
    import io
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (1600, 1200), color=(20, 120, 220)).save(buf, format="JPEG", quality=90)
    full_jpeg_bytes = buf.getvalue()

    with Storage(settings.db_path, settings.streams_dir) as storage:
        storage.set_cached_place_label(45.4642, 9.19, "Siziano, Province of Pavia")
        _, rel_path, size = storage.save_photo_file(
            502, "2026-06-15T08:00:00Z", "uid-gal-1", full_jpeg_bytes, "image/jpeg"
        )
        storage.upsert_activity_photo(
            502,
            {
                "unique_id": "uid-gal-1",
                "caption": "Morning view",
                # Upload timestamp 5 days later: gallery must still use activity start date (2026-06-15)
                "created_at_local": "2026-06-20T18:20:00Z",
                "default_photo": True,
            },
            source_url="https://cdn.example/1.jpg",
            local_path=rel_path,
            file_size=size,
        )

    r = client.get("/api/photos")
    assert r.status_code == 200
    photos_payload = r.json()
    assert photos_payload["total"] == 1
    photo = photos_payload["items"][0]
    assert photo["unique_id"] == "uid-gal-1"
    assert photo["city"] == "Siziano"  # Only city, no province
    assert photo["day_key"] == "2026-06-15"
    assert photo["activity_id"] == 502
    assert photo["thumb_url"] == "/api/photos/thumb/uid-gal-1"
    assert photo["url"] == "/api/photos/file/uid-gal-1"

    # Sport & city search filters work on /api/photos
    assert client.get("/api/photos", params={"sport": "Ride"}).json()["total"] == 0
    assert client.get("/api/photos", params={"sport": "Run"}).json()["total"] == 1
    assert client.get("/api/photos", params={"search": "siziano"}).json()["total"] == 1
    assert client.get("/api/photos", params={"search": "roma"}).json()["total"] == 0

    # Thumbnail endpoint returns downscaled image (height 420), full endpoint returns original
    thumb_resp = client.get("/api/photos/thumb/uid-gal-1")
    assert thumb_resp.status_code == 200
    with Image.open(io.BytesIO(thumb_resp.content)) as thumb_img:
        assert thumb_img.size == (560, 420)

    file_resp = client.get("/api/photos/file/uid-gal-1")
    assert file_resp.status_code == 200
    assert file_resp.content == full_jpeg_bytes
    assert client.get("/api/photos/file/does-not-exist").status_code == 404
    assert client.get("/api/photos/thumb/does-not-exist").status_code == 404


def test_map_merges_same_locality_across_activity_types(tmp_path: Path) -> None:
    """Activities of different types in the same locality (>5 km apart) merge into one place."""
    settings = Settings(client_id="cid", client_secret="csec", data_dir=tmp_path)
    with Storage(settings.db_path, settings.streams_dir) as storage:
        # Two activities in Bronte, Sicilia starting ~7.5 km apart (separate 5 km clusters)
        storage.upsert_activity_summary(
            {
                "id": 901,
                "name": "Bronte Morning Run",
                "type": "Run",
                "sport_type": "Run",
                "start_date": "2025-08-10T07:00:00Z",
                "start_date_local": "2025-08-10T09:00:00Z",
                "distance": 12000.0,
                "moving_time": 3600,
                "elapsed_time": 3700,
                "total_elevation_gain": 250.0,
                "start_latlng": [37.787, 14.841],
            }
        )
        storage.upsert_activity_summary(
            {
                "id": 902,
                "name": "Bronte Trail Hike",
                "type": "Hike",
                "sport_type": "Hike",
                "start_date": "2026-04-12T08:00:00Z",
                "start_date_local": "2026-04-12T10:00:00Z",
                "distance": 18000.0,
                "moving_time": 10800,
                "elapsed_time": 12000,
                "total_elevation_gain": 900.0,
                "start_latlng": [37.855, 14.841],
            }
        )
        # Another activity in a different locality (Pavia, Lombardia)
        storage.upsert_activity_summary(
            {
                "id": 903,
                "name": "Pavia Ride",
                "type": "Ride",
                "sport_type": "Ride",
                "start_date": "2026-05-01T08:00:00Z",
                "start_date_local": "2026-05-01T10:00:00Z",
                "distance": 45000.0,
                "moving_time": 5400,
                "elapsed_time": 5600,
                "total_elevation_gain": 300.0,
                "start_latlng": [45.198, 9.171],
            }
        )
        storage.set_cached_place_label(37.787, 14.841, "Bronte, Sicilia")
        storage.set_cached_place_label(37.855, 14.841, "Bronte, Sicilia")
        storage.set_cached_place_label(45.198, 9.171, "Pavia, Lombardia")

    app = create_app(settings)
    client = TestClient(app)

    r = client.get("/api/map")
    assert r.status_code == 200
    data = r.json()

    assert data["stats"]["gps_activities"] == 3
    assert data["stats"]["places_count"] == 2
    assert len(data["places"]) == 2

    bronte = data["places"][0]
    assert bronte["place_name"] == "Bronte, Sicilia"
    assert bronte["count"] == 2
    assert bronte["distance_km"] == 30.0
    assert bronte["elevation_m"] == 1150.0
    assert bronte["first_date"] == "2025-08-10"
    assert bronte["last_date"] == "2026-04-12"
    assert set(bronte["activity_ids"]) == {901, 902}
    sports_by_name = {s["sport"]: s for s in bronte["sports"]}
    assert set(sports_by_name.keys()) == {"Run", "Hike"}
    assert sports_by_name["Run"]["count"] == 1
    assert sports_by_name["Run"]["distance_km"] == 12.0
    assert sports_by_name["Hike"]["count"] == 1
    assert sports_by_name["Hike"]["distance_km"] == 18.0

    pavia = data["places"][1]
    assert pavia["place_name"] == "Pavia, Lombardia"
    assert pavia["count"] == 1
    assert pavia["activity_ids"] == [903]


def test_format_nominatim_label_prefers_municipality_over_frazione() -> None:
    from peakpulse.web.app import _format_nominatim_label, _needs_finer_nominatim_zoom

    # Frazione tagged as village while parent comune is in municipality
    assert (
        _format_nominatim_label(
            {
                "address": {
                    "village": "Dal Pozzo",
                    "municipality": "Ceriano Laghetto",
                    "state": "Lombardia",
                    "country": "Italia",
                }
            }
        )
        == "Ceriano Laghetto, Lombardia"
    )
    # Frazione tagged as hamlet/suburb while parent comune is in town
    assert (
        _format_nominatim_label(
            {
                "address": {
                    "hamlet": "Chianchitta",
                    "town": "Giardini-Naxos",
                    "state": "Sicilia",
                    "country": "Italia",
                }
            }
        )
        == "Giardini-Naxos, Sicilia"
    )
    # Small standalone comune tagged only as village still resolves to its name
    assert (
        _format_nominatim_label(
            {
                "address": {
                    "village": "Siziano",
                    "state": "Lombardia",
                    "country": "Italia",
                }
            }
        )
        == "Siziano, Lombardia"
    )
    # Inter-municipal unions (Unione dei Comuni / Comunità Montana) are skipped in favor of actual comune
    assert (
        _format_nominatim_label(
            {
                "address": {
                    "municipality": "Unione dei Comuni I Fontanili",
                    "village": "Gaggiano",
                    "state": "Lombardia",
                    "country": "Italia",
                }
            }
        )
        == "Gaggiano, Lombardia"
    )
    assert (
        _format_nominatim_label(
            {
                "address": {
                    "municipality": "Comunità Montana Parco Alto Garda Bresciano",
                    "village": "Limone sul Garda",
                    "state": "Lombardia",
                    "country": "Italia",
                }
            }
        )
        == "Limone sul Garda, Lombardia"
    )
    # zoom=10 returning only an inter-municipal union or country-only (offshore swim) triggers finer zoom
    assert _needs_finer_nominatim_zoom(
        {"address": {"municipality": "Unione dei Comuni I Fontanili", "state": "Lombardia"}}
    )
    assert _needs_finer_nominatim_zoom({"address": {"country": "Italia"}})
    assert not _needs_finer_nominatim_zoom(
        {"address": {"town": "Avola", "state": "Sicilia", "country": "Italia"}}
    )


def test_secrets_store_aes_gcm_and_integrations_api(tmp_path: Path, monkeypatch) -> None:
    from peakpulse.secrets_store import SecretsStore

    # 1. Encrypted AES-256-GCM round-trip with 0600 permissions & no plaintext on disk
    fake_master = b"0123456789abcdef0123456789abcdef"
    store = SecretsStore(tmp_path, key_provider=lambda: fake_master)
    assert store.storage_mode == "keyring_encrypted"

    store.save(
        {
            "STRAVA_CLIENT_ID": "998877",
            "STRAVA_CLIENT_SECRET": "super_secret_strava_value",
            "GEMINI_API_KEY": "AIzaSySecretKey123456789",
            "IGNORED_KEY": "should_not_persist",
        }
    )
    assert store.enc_path.exists()
    assert not store.plain_path.exists()
    assert stat.S_IMODE(store.enc_path.stat().st_mode) == 0o600
    raw_disk = store.enc_path.read_text(encoding="utf-8")
    assert "super_secret_strava_value" not in raw_disk
    assert "AIzaSySecretKey123456789" not in raw_disk

    loaded = store.load()
    assert loaded == {
        "STRAVA_CLIENT_ID": "998877",
        "STRAVA_CLIENT_SECRET": "super_secret_strava_value",
        "GEMINI_API_KEY": "AIzaSySecretKey123456789",
    }

    # Partial clear removes only targeted key
    store.save({"GEMINI_API_KEY": ""})
    assert "GEMINI_API_KEY" not in store.load()
    assert store.load()["STRAVA_CLIENT_SECRET"] == "super_secret_strava_value"

    # 2. Integrations API never leaks raw secrets and reloads live
    monkeypatch.setenv("PEAKPULSE_DISABLE_KEYRING", "1")
    api_dir = tmp_path / "api_data"
    settings = Settings(client_id=None, client_secret=None, data_dir=api_dir)
    app = create_app(settings, enable_startup_sync=False)
    client = TestClient(app)

    r0 = client.get("/api/integrations")
    assert r0.status_code == 200
    d0 = r0.json()
    assert d0["storage_mode"] == "file_0600"
    assert d0["strava"]["has_credentials"] is False
    assert d0["ai"]["gemini"]["configured"] is False

    r1 = client.post(
        "/api/integrations",
        json={
            "strava_client_id": "123456",
            "strava_client_secret": "my_strava_secret_9876",
            "gemini_api_key": "gemini_test_key_abcd",
        },
    )
    assert r1.status_code == 200
    body_text = r1.text
    assert "my_strava_secret_9876" not in body_text
    assert "gemini_test_key_abcd" not in body_text
    d1 = r1.json()
    assert d1["strava"]["has_credentials"] is True
    assert d1["strava"]["client_id"]["hint"] == "123456"
    assert d1["strava"]["client_secret"]["hint"] == "••••9876"
    assert d1["ai"]["gemini"]["configured"] is True
    assert d1["ai"]["gemini"]["hint"] == "••••abcd"

    # Packaged icons & vendored JS assets are served locally (offline-ready)
    assert client.get("/assets/icon.png").status_code == 200
    assert client.get("/assets/icon.svg").status_code == 200
    assert client.get("/static/vendor/echarts.min.js").status_code == 200
    assert client.get("/static/vendor/leaflet.js").status_code == 200


def test_window_geometry_persistence(tmp_path: Path) -> None:
    from peakpulse.desktop import _load_window_geometry, _save_window_geometry

    geom_path = tmp_path / "window.json"
    # Missing file falls back to monitor-derived defaults
    initial = _load_window_geometry(geom_path, fallback_w=1440, fallback_h=900)
    assert initial == {"version": 6, "width": 1440, "height": 900, "maximized": False}

    # Save floating resize and reload
    _save_window_geometry(geom_path, 1220, 780, maximized=False)
    reloaded = _load_window_geometry(geom_path, fallback_w=1440, fallback_h=900)
    assert reloaded == {"version": 6, "width": 1220, "height": 780, "maximized": False}

    # Save maximized state preserving floating dimensions
    _save_window_geometry(geom_path, 1220, 780, maximized=True)
    reloaded_max = _load_window_geometry(geom_path, fallback_w=1440, fallback_h=900)
    assert reloaded_max == {"version": 6, "width": 1220, "height": 780, "maximized": True}

    # Legacy schema versions are ignored cleanly
    geom_path.write_text('{"version": 5, "width": 1830, "height": 947, "maximized": true}', encoding="utf-8")
    migrated = _load_window_geometry(geom_path, fallback_w=1280, fallback_h=820)
    assert migrated == {"version": 6, "width": 1280, "height": 820, "maximized": False}


def test_update_notifier_version_comparison_and_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from peakpulse.web import app as web_app_mod
    from peakpulse.web.app import (
        GITHUB_RELEASES_PAGE_URL,
        GITHUB_REPO_URL,
        _sanitize_github_url,
        is_newer_version,
    )

    # 1. Version comparison edge cases
    assert is_newer_version("v0.9.0", "0.8.0") is True
    assert is_newer_version("0.8.1", "0.8.0") is True
    assert is_newer_version("v1.0", "0.8.0") is True
    assert is_newer_version("0.8.0", "0.8.0") is False
    assert is_newer_version("v0.8.0", "0.8.0") is False
    assert is_newer_version("0.7.9", "0.8.0") is False
    assert is_newer_version("0.9.0", "0.9.0-rc.1") is True
    assert is_newer_version("0.9.0-rc.1", "0.9.0") is False
    assert is_newer_version("invalid", "0.8.0") is False

    # 2. URL sanitization blocks arbitrary external hosts
    release_url = f"{GITHUB_REPO_URL}/releases/tag/v0.9.0"
    assert _sanitize_github_url(GITHUB_REPO_URL) == GITHUB_REPO_URL
    assert _sanitize_github_url(release_url) == release_url
    assert _sanitize_github_url("https://evil.example/peakpulse") == GITHUB_REPO_URL
    assert _sanitize_github_url(f"{GITHUB_REPO_URL}.evil.com/releases") == GITHUB_REPO_URL

    # 3. /api/update-check with mocked GitHub release + cache behavior
    monkeypatch.setenv("PEAKPULSE_DISABLE_KEYRING", "1")
    monkeypatch.setattr(web_app_mod, "APP_VERSION", "0.8.0")
    calls = {"count": 0}
    mock_release: dict[str, object] | None = {
        "tag_name": "v0.9.0",
        "version": "0.9.0",
        "html_url": release_url,
        "release_name": "PeakPulse v0.9.0",
    }

    def fake_fetch(timeout: float = 4.0):
        calls["count"] += 1
        return mock_release

    monkeypatch.setattr(web_app_mod, "_fetch_latest_github_release", fake_fetch)

    settings = Settings(client_id=None, client_secret=None, data_dir=tmp_path / "upd_data")
    app = create_app(settings, enable_startup_sync=False)
    client = TestClient(app)

    r1 = client.get("/api/update-check")
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["current_version"] == "0.8.0"
    assert d1["latest_version"] == "0.9.0"
    assert d1["update_available"] is True
    assert d1["release_url"] == release_url
    assert calls["count"] == 1

    # Cached response does not re-fetch
    r2 = client.get("/api/update-check")
    assert r2.status_code == 200
    assert r2.json() == d1
    assert calls["count"] == 1

    # Same version -> update_available is False (force refresh)
    mock_release = {
        "tag_name": "v0.8.0",
        "version": "0.8.0",
        "html_url": f"{GITHUB_REPO_URL}/releases/tag/v0.8.0",
        "release_name": "PeakPulse v0.8.0",
    }
    r3 = client.get("/api/update-check?force=true")
    assert r3.status_code == 200
    assert r3.json()["update_available"] is False
    assert calls["count"] == 2

    # Offline / network failure -> fails gracefully
    mock_release = None
    r4 = client.get("/api/update-check?force=true")
    assert r4.status_code == 200
    d4 = r4.json()
    assert d4["update_available"] is False
    assert d4["latest_version"] is None
    assert d4["release_url"] == GITHUB_RELEASES_PAGE_URL
    assert calls["count"] == 3

    # Settings toggle: default ON, disabling skips GitHub fetch completely
    assert client.get("/api/settings").json()["update_check_enabled"] is True
    mock_release = {
        "tag_name": "v0.9.0",
        "version": "0.9.0",
        "html_url": release_url,
        "release_name": "PeakPulse v0.9.0",
    }
    s_off = client.post("/api/settings", json={"update_check_enabled": False})
    assert s_off.status_code == 200
    assert s_off.json()["update_check_enabled"] is False
    r_disabled = client.get("/api/update-check?force=true")
    assert r_disabled.status_code == 200
    assert r_disabled.json()["enabled"] is False
    assert r_disabled.json()["update_available"] is False
    assert calls["count"] == 3  # no outbound request made when disabled

    s_on = client.post("/api/settings", json={"update_check_enabled": True})
    assert s_on.status_code == 200
    assert s_on.json()["update_check_enabled"] is True
    r_reenabled = client.get("/api/update-check?force=true")
    assert r_reenabled.status_code == 200
    assert r_reenabled.json()["enabled"] is True
    assert r_reenabled.json()["update_available"] is True
    assert calls["count"] == 4

    # 4. /api/open-repo opens release URL when valid, sanitizes untrusted URLs
    opened: list[str] = []
    monkeypatch.setattr(web_app_mod.shutil, "which", lambda _name: None)
    monkeypatch.setattr(web_app_mod.webbrowser, "open", lambda u: opened.append(u) or True)

    assert client.post("/api/open-repo").json()["url"] == GITHUB_REPO_URL
    assert client.post("/api/open-repo", json={"url": release_url}).json()["url"] == release_url
    assert (
        client.post("/api/open-repo", json={"url": "https://evil.example/phish"}).json()["url"]
        == GITHUB_REPO_URL
    )
    assert opened == [GITHUB_REPO_URL, release_url, GITHUB_REPO_URL]
