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
