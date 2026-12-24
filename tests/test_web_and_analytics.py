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
