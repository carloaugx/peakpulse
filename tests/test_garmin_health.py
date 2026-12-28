from __future__ import annotations

import base64
import json
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient
from rich.console import Console

from peakpulse.coach import build_prompt_payload
from peakpulse.config import Settings
from peakpulse.garmin_client import GarminPersonalClient, merge_garmin_health_payloads
from peakpulse.storage import Storage
from peakpulse.sync import run_wellness_sync
from peakpulse.web.app import create_app


def _make_fake_jwt(exp_offset_sec: int = 86400) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode().rstrip("=")
    payload = base64.urlsafe_b64encode(
        json.dumps({"sub": "garmin-user", "exp": int(time.time()) + exp_offset_sec}).encode()
    ).decode().rstrip("=")
    return f"{hdr}.{payload}.signature"


def test_merge_garmin_health_payloads() -> None:
    merged = merge_garmin_health_payloads(
        hrv_items=[{"calendarDate": "2026-06-15", "lastNightAvg": 68, "status": "BALANCED"}],
        sleep_items=[
            {
                "calendarDate": "2026-06-15",
                "sleepTimeSeconds": 27600,
                "deepSleepSeconds": 5400,
                "remSleepSeconds": 6000,
                "lightSleepSeconds": 16200,
                "awakeSleepSeconds": 1200,
                "sleepScores": {"overall": {"value": 87}},
                "averageSpO2": 97.5,
                "averageRespiration": 14.1,
            }
        ],
        body_battery_items=[
            {
                "date": "2026-06-15",
                "charged": 2,
                "drained": 1,
                "bodyBatteryValuesArray": [[1798328340000, 12], [1798360380000, 92], [1798387200000, 55]],
            }
        ],
        daily_summary_items=[
            {
                "calendarDate": "2026-06-15",
                "heartRate": {"restingValue": 47, "minValue": 45, "maxValue": 140},
                "movement": {"steps": {"value": 10420, "goal": 12000}},
                "intensityMinutes": {"goal": 150, "moderate": 6, "vigorous": 58},
                "stress": {"avgLevel": 26},
            }
        ],
        stress_items=[{"calendarDate": "2026-06-16", "values": {"overallStressLevel": 31}}],
        steps_items=[{"calendarDate": "2026-06-16", "totalSteps": 8200, "stepGoal": 11500}],
        vo2max_items=[
            {
                "generic": {"calendarDate": "2026-06-15", "vo2MaxPreciseValue": 51.4, "vo2MaxValue": 51.0},
                "cycling": {"calendarDate": "2026-06-15", "vo2MaxPreciseValue": 53.2, "vo2MaxValue": 53.0},
            }
        ],
    )
    assert len(merged) == 2

    d1 = merged[0]
    assert d1["date"] == "2026-06-15"
    assert d1["source"] == "garmin"
    assert d1["hrv"] == 68.0
    assert d1["sleep_secs"] == 27600
    assert d1["sleep_score"] == 87.0
    assert d1["readiness"] == 92.0
    assert d1["resting_hr"] == 47.0
    assert d1["steps"] == 10420
    assert d1["step_goal"] == 12000
    assert d1["moderate_intensity_mins"] == 6
    assert d1["vigorous_intensity_mins"] == 58
    assert d1["stress"] == 26
    assert d1["sp_o2"] == 97.5
    assert d1["respiration"] == 14.1
    assert d1["vo2_max"] == 51.4
    assert d1["vo2_max_cycling"] == 53.2

    d2 = merged[1]
    assert d2["date"] == "2026-06-16"
    assert d2["stress"] == 31
    assert d2["steps"] == 8200
    assert d2["step_goal"] == 11500


def test_garmin_personal_client_token_exchange_and_wellness_sync(tmp_path: Path) -> None:
    fake_jwt = _make_fake_jwt()
    token_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls
        if request.url.path.endswith("/personal-api-key/token"):
            token_calls += 1
            assert request.headers.get("Authorization") == "ApiKey my-garmin-personal-key"
            return httpx.Response(200, text=fake_jwt, headers={"Content-Type": "text/plain"})

        assert request.headers.get("Authorization") == f"Bearer {fake_jwt}"
        today_s = date.today().isoformat()
        yest_s = (date.today() - timedelta(days=1)).isoformat()

        if "/hrv-service/hrv/daily/" in request.url.path:
            if today_s in request.url.path:
                return httpx.Response(
                    200,
                    json={
                        "hrvSummaries": [
                            {"calendarDate": yest_s, "lastNightAvg": 64},
                            {"calendarDate": today_s, "lastNightAvg": 71},
                        ]
                    },
                )
            return httpx.Response(200, json={"hrvSummaries": []})
        if "/sleep-service/sleep/dailySleepSummariesByDate" in request.url.path:
            if request.url.params.get("endDate") == today_s:
                return httpx.Response(
                    200,
                    json=[
                        {
                            "calendarDate": today_s,
                            "sleepTimeSeconds": 28800,
                            "sleepScores": {"overall": {"value": 89}},
                        }
                    ],
                )
            return httpx.Response(200, json=[])
        if "/bodyBattery/reports/daily" in request.url.path:
            if request.url.params.get("endDate") == today_s:
                return httpx.Response(200, json=[{"date": today_s, "highest": 94}])
            return httpx.Response(200, json=[])
        if "/usersummary-service/v2/dailysummaries" in request.url.path:
            if request.url.params.get("endDate") == today_s:
                return httpx.Response(
                    200,
                    json=[
                        {
                            "calendarDate": today_s,
                            "restingHeartRate": 46,
                            "totalSteps": 11200,
                            "averageStressLevel": 24,
                        }
                    ],
                )
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    settings = Settings(
        client_id=None,
        client_secret=None,
        data_dir=tmp_path,
        garmin_api_key="my-garmin-personal-key",
    )

    with Storage(settings.db_path, settings.streams_dir) as storage, GarminPersonalClient(
        settings, http_client=http_client
    ) as client:
        info = client.test_connection()
        assert info["authenticated"] is True
        assert info["token_expires_at"] is not None

        ins, upd, cancelled = run_wellness_sync(
            client=client,
            storage=storage,
            console=Console(quiet=True),
            full=False,
        )
        assert cancelled is False
        assert ins == 2
        assert upd == 0
        assert token_calls == 1  # Token reused across all endpoints

        analytics = storage.get_wellness_analytics(days=30)
        assert analytics["coverage"]["total_days"] == 2
        assert analytics["kpis"]["hrv"]["latest"] == 71.0
        assert analytics["kpis"]["readiness"]["latest"] == 94.0
        assert analytics["kpis"]["resting_hr"]["latest"] == 46.0
        assert analytics["kpis"]["stress"]["latest"] == 24.0
    http_client.close()


def test_coach_enrichment_and_web_garmin_auto_visibility(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setenv("PEAKPULSE_DISABLE_KEYRING", "1")
    settings = Settings(
        client_id=None,
        client_secret=None,
        data_dir=tmp_path,
        config_dir=tmp_path,
    )
    app = create_app(settings, enable_startup_sync=False)
    client = TestClient(app)

    # Initially hidden
    s0 = client.get("/api/settings").json()
    assert s0["garmin_configured"] is False
    assert s0["ai_configured"] is False
    assert "insights_enabled" not in s0

    # Save Garmin Personal API Key -> Health tab enabled, key masked
    r = client.post("/api/integrations", json={"garmin_api_key": "gmn_secret_123456789"})
    assert r.status_code == 200
    body = r.json()
    assert body["garmin"]["configured"] is True
    assert body["garmin"]["api_key"]["hint"] == "••••6789"
    assert "gmn_secret_123456789" not in str(body)
    assert client.get("/api/settings").json()["garmin_configured"] is True

    # Seed one Strava activity + Garmin health day -> verify AI Coach includes wellness_recovery
    with Storage(settings.db_path, settings.streams_dir) as storage:
        storage.upsert_activity_summary(
            {
                "id": 9100,
                "name": "Evening Run",
                "sport_type": "Run",
                "type": "Run",
                "start_date": "2026-06-20T17:00:00Z",
                "start_date_local": "2026-06-20T19:00:00Z",
                "distance": 8000.0,
                "moving_time": 2400,
                "elapsed_time": 2420,
                "total_elevation_gain": 60.0,
                "average_speed": 3.33,
                "average_heartrate": 148.0,
            }
        )
        storage.upsert_wellness_day(
            {
                "date": "2026-06-20",
                "source": "garmin",
                "hrv": 72.0,
                "resting_hr": 47.0,
                "sleep_secs": 28000,
                "readiness": 91.0,
                "stress": 22,
            }
        )
        ctx = storage.get_insight_context(sport="Run")
        prompt = build_prompt_payload(ctx, goal="10K PR")
        assert "wellness_recovery" in prompt
        assert prompt["wellness_recovery"]["metrics_7d_vs_30d"]["readiness"]["latest"] == 91.0

    # Clear Garmin key -> Health tab hidden again
    client.post("/api/integrations", json={"garmin_api_key": ""})
    assert client.get("/api/settings").json()["garmin_configured"] is False

    # Wellness API endpoint works
    w = client.get("/api/wellness?days=90")
    assert w.status_code == 200
    assert w.json()["kpis"]["readiness"]["latest"] == 91.0


def test_clearing_preloaded_secrets_updates_immediately_without_restart(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Regression: keys already saved in SecretsStore before app launch must clear live."""
    from peakpulse.config import load_settings
    from peakpulse.secrets_store import SecretsStore

    monkeypatch.setenv("PEAKPULSE_DISABLE_KEYRING", "1")
    for env_key in ("LOCAL_AI_BASE_URL", "LOCAL_AI_API_KEY", "GARMIN_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(env_key, raising=False)

    # Pre-seed SecretsStore BEFORE app startup (simulating a real restart)
    SecretsStore(tmp_path).save(
        {
            "LOCAL_AI_BASE_URL": "http://localhost:11434",
            "LOCAL_AI_API_KEY": "tok-12345678",
            "GARMIN_API_KEY": "gmn-12345678",
            "GEMINI_API_KEY": "gem-12345678",
        }
    )

    loaded = load_settings(data_dir=tmp_path)
    app = create_app(loaded, enable_startup_sync=False)
    client = TestClient(app)

    # Confirm all start configured
    initial = client.get("/api/integrations").json()
    assert initial["ai"]["local"]["configured"] is True
    assert initial["ai"]["gemini"]["configured"] is True
    assert initial["garmin"]["configured"] is True

    # Clear Local AI -> must immediately reflect configured=False without restart
    r1 = client.post("/api/integrations", json={"local_ai_base_url": "", "local_ai_api_key": ""})
    assert r1.status_code == 200
    assert r1.json()["ai"]["local"]["configured"] is False
    assert r1.json()["ai"]["local"]["base_url"] is None
    assert r1.json()["ai"]["local"]["api_key"]["configured"] is False

    # Clear Gemini & Garmin -> both immediately False and sidebar flags flip to False
    r2 = client.post("/api/integrations", json={"gemini_api_key": "", "garmin_api_key": ""})
    assert r2.status_code == 200
    assert r2.json()["ai"]["gemini"]["configured"] is False
    assert r2.json()["ai"]["configured"] is False
    assert r2.json()["garmin"]["configured"] is False

    cfg = client.get("/api/settings").json()
    assert cfg["ai_configured"] is False
    assert cfg["garmin_configured"] is False
