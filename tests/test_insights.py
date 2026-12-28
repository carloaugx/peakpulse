from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from peakpulse.coach import (
    CoachError,
    CoachResult,
    build_chat_prompt_payload,
    build_prompt_payload,
    discover_local_models,
    generate_coach_insight,
    list_providers,
    normalize_local_ai_base_url,
    stream_coach_chat,
)
from peakpulse.config import Settings
from peakpulse.storage import Storage
from peakpulse.web.app import create_app


def _make_activity(
    act_id: int,
    *,
    days_ago: float,
    ref_epoch: int,
    sport: str = "Run",
    distance_m: float = 10000.0,
    moving_time: int = 3000,
    elevation: float = 120.0,
    avg_hr: float = 152.0,
    name: str = "Morning Run",
    description: str | None = None,
    workout_type: int | None = None,
) -> dict:
    ts = ref_epoch - int(days_ago * 86400)
    iso = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "id": act_id,
        "name": name,
        "sport_type": sport,
        "type": sport,
        "start_date": iso,
        "start_date_local": iso,
        "distance": distance_m,
        "moving_time": moving_time,
        "elapsed_time": moving_time + 60,
        "total_elevation_gain": elevation,
        "average_speed": distance_m / moving_time,
        "max_speed": (distance_m / moving_time) * 1.25,
        "average_heartrate": avg_hr,
        "max_heartrate": avg_hr + 18,
        "workout_type": workout_type,
        "description": description,
    }


def _seed_storage(tmp_path: Path, ref_epoch: int) -> Storage:
    storage = Storage(tmp_path / "peakpulse.db", tmp_path / "streams")
    activities = [
        _make_activity(
            1,
            days_ago=2,
            ref_epoch=ref_epoch,
            sport="Run",
            distance_m=12000,
            moving_time=3400,
            name="Tempo Run",
            description="Felt strong on the last 4 km",
        ),
        _make_activity(
            2,
            days_ago=5,
            ref_epoch=ref_epoch,
            sport="Ride",
            distance_m=45000,
            moving_time=5400,
            name="Sunday Ride",
        ),
        _make_activity(
            3,
            days_ago=18,
            ref_epoch=ref_epoch,
            sport="Run",
            distance_m=21100,
            moving_time=6100,
            name="Spring Half Marathon",
            workout_type=1,
        ),
        _make_activity(
            4,
            days_ago=40,
            ref_epoch=ref_epoch,
            sport="Run",
            distance_m=10000,
            moving_time=3100,
            name="Easy 10k",
        ),
        _make_activity(
            5,
            days_ago=180,
            ref_epoch=ref_epoch,
            sport="Run",
            distance_m=15000,
            moving_time=4600,
            name="Autumn Long Run",
        ),
    ]
    for act in activities:
        storage.upsert_activity_summary(act)
    # Persist description, laps, and metric splits on activity 1 via detail upsert
    detail_act = dict(activities[0])
    detail_act["laps"] = [
        {"lap_index": 1, "distance": 2000, "moving_time": 620, "average_speed": 3.226, "average_heartrate": 145},
        {"lap_index": 2, "distance": 4000, "moving_time": 1100, "average_speed": 3.636, "average_heartrate": 162},
        {"lap_index": 3, "distance": 4000, "moving_time": 1080, "average_speed": 3.704, "average_heartrate": 168},
        {"lap_index": 4, "distance": 2000, "moving_time": 600, "average_speed": 3.333, "average_heartrate": 152},
    ]
    detail_act["splits_metric"] = [
        {"distance": 1000, "elapsed_time": 305, "moving_time": 305, "average_speed": 3.28, "average_heartrate": 146},
        {"distance": 1000, "elapsed_time": 300, "moving_time": 300, "average_speed": 3.33, "average_heartrate": 150},
        {"distance": 1000, "elapsed_time": 285, "moving_time": 285, "average_speed": 3.51, "average_heartrate": 158},
        {"distance": 1000, "elapsed_time": 275, "moving_time": 275, "average_speed": 3.64, "average_heartrate": 164},
    ]
    storage.upsert_activity_detail(detail_act)
    return storage


def test_storage_insight_context_and_history(tmp_path: Path) -> None:
    ref_epoch = int(time.time())
    with _seed_storage(tmp_path, ref_epoch) as storage:
        ctx_run = storage.get_insight_context(sport="Run", now_epoch=ref_epoch)
        assert ctx_run["sport"] == "Run"
        assert ctx_run["available_sports"] == ["Run", "Ride"]
        assert ctx_run["windows"]["last_7d"]["kpis"]["sessions"] == 1
        assert ctx_run["windows"]["last_7d"]["kpis"]["distance_km"] == 12.0
        assert ctx_run["windows"]["last_7d"]["sessions"][0]["description"] == "Felt strong on the last 4 km"
        assert len(ctx_run["windows"]["last_7d"]["sessions"][0]["laps"]) == 4
        splits_sum = ctx_run["windows"]["last_7d"]["sessions"][0]["splits_summary"]
        assert splits_sum is not None
        assert splits_sum["speed_delta_pct"] > 0
        assert splits_sum["hr_drift_bpm"] == 13.0
        assert ctx_run["windows"]["last_30d"]["kpis"]["sessions"] == 2
        assert ctx_run["windows"]["last_30d"]["kpis"]["races_count"] == 1
        assert ctx_run["windows"]["last_30d"]["prev_30d_kpis"]["sessions"] == 1
        assert ctx_run["windows"]["last_365d"]["kpis"]["sessions"] == 4

        ctx_all = storage.get_insight_context(sport="All", now_epoch=ref_epoch)
        assert ctx_all["windows"]["last_7d"]["kpis"]["sessions"] == 2
        assert len(ctx_all["windows"]["last_365d"]["sport_breakdown"]) == 2

        # Goal persistence per sport
        assert storage.set_coach_goal("Run", "Sub 1:35 half marathon") == "Sub 1:35 half marathon"
        assert storage.get_coach_goal("Run") == "Sub 1:35 half marathon"
        assert storage.get_coach_goal("Ride") == ""

        # Save, list, stale count, delete
        saved = storage.save_coach_insight(
            sport="Run",
            language="it",
            provider="gemini",
            model="gemini-2.5-flash",
            goal="Sub 1:35 half marathon",
            latest_activity_epoch=ctx_run["latest_activity_epoch"],
            latest_activity_date=ctx_run["latest_activity_date"],
            data_summary={"last_7d": ctx_run["windows"]["last_7d"]["kpis"]},
            report={"headline": "Ottima settimana", "status_label": "In forma", "status_tone": "ok"},
            input_tokens=850,
            output_tokens=420,
        )
        assert saved["input_tokens"] == 850
        assert storage.count_new_activities_since("Run", saved["latest_activity_epoch"]) == 0

        # Add a newer run -> stale counter becomes 1
        newer = _make_activity(99, days_ago=0.1, ref_epoch=ref_epoch, sport="Run", name="New Shakeout")
        storage.upsert_activity_summary(newer)
        assert storage.count_new_activities_since("Run", saved["latest_activity_epoch"]) == 1

        history = storage.list_coach_insights(sport="Run")
        assert len(history) == 1
        assert history[0]["id"] == saved["id"]
        assert storage.delete_coach_insight(saved["id"]) is True
        assert storage.list_coach_insights(sport="Run") == []


SAMPLE_REPORT_JSON = {
    "headline": "Solid aerobic build with strong tempo control",
    "status_label": "In Costruzione",
    "status_tone": "ok",
    "summary": "Your recent 12 km tempo shows good progression.",
    "week_review": {
        "summary": "One quality tempo run logged in the last 7 days.",
        "highlights": ["12 km tempo run at controlled HR"],
    },
    "trends": {
        "summary": "Monthly volume is up compared to the previous 30 days.",
        "metrics": [
            {"label": "30d Volume", "value": "33.1 km", "note": "Up from 10 km previous 30d"}
        ],
    },
    "strengths": ["Strong finishing pace"],
    "watch_outs": ["Keep easy days truly easy"],
    "next_steps": [
        {"title": "Add an easy aerobic run", "detail": "45 min in Z2 mid-week.", "priority": "high"}
    ],
}


@pytest.mark.parametrize("provider", ["gemini", "openai", "anthropic"])
def test_coach_multi_provider_mocked(tmp_path: Path, provider: str) -> None:
    ref_epoch = int(time.time())
    with _seed_storage(tmp_path, ref_epoch) as storage:
        ctx = storage.get_insight_context(sport="Run", now_epoch=ref_epoch)

    payload = build_prompt_payload(ctx, "Prepare for 10k PB")
    first_s = payload["last_7_days"]["sessions"][0]
    assert first_s["pace_or_speed"].endswith("/km")
    assert len(first_s["laps"]) == 4
    assert "negative_split" in first_s["pacing_and_drift"]["split_pattern"]
    assert first_s["pacing_and_drift"]["hr_drift_bpm"] == 13.0

    def handler(request: httpx.Request) -> httpx.Response:
        if provider == "gemini":
            assert request.headers["x-goog-api-key"] == "test-gem"
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {"content": {"parts": [{"text": json.dumps(SAMPLE_REPORT_JSON)}]}}
                    ],
                    "usageMetadata": {"promptTokenCount": 700, "candidatesTokenCount": 310},
                },
            )
        if provider == "openai":
            assert request.headers["authorization"] == "Bearer test-oai"
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps(SAMPLE_REPORT_JSON)}}],
                    "usage": {"prompt_tokens": 710, "completion_tokens": 320},
                },
            )
        assert request.headers["x-api-key"] == "test-ant"
        fenced = f"```json\n{json.dumps(SAMPLE_REPORT_JSON)}\n```"
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": fenced}],
                "usage": {"input_tokens": 720, "output_tokens": 330},
            },
        )

    settings = Settings(
        client_id=None,
        client_secret=None,
        data_dir=tmp_path,
        gemini_api_key="test-gem",
        openai_api_key="test-oai",
        anthropic_api_key="test-ant",
        local_ai_base_url="http://localhost:11434",
    )
    providers = list_providers(settings)
    assert all(p["configured"] for p in providers)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res = generate_coach_insight(
            settings=settings,
            context=ctx,
            provider=provider,
            language="it",
            goal="Prepare for 10k PB",
            http_client=client,
        )

    assert res.provider == provider
    assert res.report["headline"] == SAMPLE_REPORT_JSON["headline"]
    assert res.report["status_tone"] == "ok"
    assert res.input_tokens is not None and res.input_tokens >= 700
    assert res.output_tokens is not None and res.output_tokens >= 310


def test_coach_missing_api_key_raises(tmp_path: Path) -> None:
    ref_epoch = int(time.time())
    with _seed_storage(tmp_path, ref_epoch) as storage:
        ctx = storage.get_insight_context(sport="Run", now_epoch=ref_epoch)

    settings = Settings(client_id=None, client_secret=None, data_dir=tmp_path)
    with pytest.raises(CoachError) as exc_info:
        generate_coach_insight(settings=settings, context=ctx, provider="gemini")
    assert exc_info.value.status_code == 400
    assert "GEMINI_API_KEY" in str(exc_info.value)


def test_insights_api_endpoints(tmp_path: Path) -> None:
    ref_epoch = int(time.time())
    with _seed_storage(tmp_path, ref_epoch):
        pass

    settings = Settings(
        client_id=None,
        client_secret=None,
        data_dir=tmp_path,
        gemini_api_key="secret-should-never-leak",
    )
    app = create_app(settings=settings, enable_startup_sync=False)
    client = TestClient(app)

    # 1. GET /api/insights
    with patch("peakpulse.coach.fetch_provider_models", return_value=["gemini-3.8-flash", "gemini-2.5-flash"]):
        resp = client.get("/api/insights", params={"sport": "Run"})
    assert resp.status_code == 200
    data = resp.json()
    assert "secret-should-never-leak" not in resp.text
    assert data["context"]["sport"] == "Run"
    assert data["history"] == []
    gem = next(p for p in data["providers"] if p["id"] == "gemini")
    assert gem["configured"] is True
    assert gem["models"] == ["gemini-3.8-flash", "gemini-2.5-flash"]
    assert gem["live_models"] is True

    # 2. POST /api/insights/goal
    resp_goal = client.post("/api/insights/goal", json={"sport": "Run", "goal": "Run a 10k under 45m"})
    assert resp_goal.status_code == 200
    assert resp_goal.json()["goal"] == "Run a 10k under 45m"

    # 3. POST /api/insights/generate (mocked coach)
    fake_res = CoachResult(
        provider="gemini",
        model="gemini-3.8-flash",
        report=SAMPLE_REPORT_JSON,
        input_tokens=640,
        output_tokens=290,
    )
    with patch("peakpulse.web.app.generate_coach_insight", return_value=fake_res):
        gen_resp = client.post(
            "/api/insights/generate",
            json={
                "sport": "Run",
                "provider": "gemini",
                "model": "gemini-3.8-flash",
                "language": "it",
                "goal": "Run a 10k under 45m",
            },
        )
    assert gen_resp.status_code == 200
    gen_body = gen_resp.json()
    insight_id = gen_body["insight"]["id"]
    assert gen_body["insight"]["input_tokens"] == 640
    assert len(gen_body["history"]) == 1

    # 4. GET /api/insights now returns saved history
    with patch("peakpulse.coach.fetch_provider_models", return_value=[]):
        resp2 = client.get("/api/insights", params={"sport": "Run"})
    assert resp2.status_code == 200
    assert len(resp2.json()["history"]) == 1
    assert resp2.json()["context"]["goal"] == "Run a 10k under 45m"

    # 5. DELETE /api/insights/{id}
    del_resp = client.delete(f"/api/insights/{insight_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted_id"] == insight_id

    # Deleting again returns 404
    assert client.delete(f"/api/insights/{insight_id}").status_code == 404


def test_monthly_hr_zones_streams_and_fallback(tmp_path: Path) -> None:
    ref_epoch = int(time.time())
    ym = datetime.fromtimestamp(ref_epoch, tz=timezone.utc).strftime("%Y-%m")
    with _seed_storage(tmp_path, ref_epoch) as storage:
        # Save a per-second HR stream on activity 1 (days_ago=2 -> same month unless day 1-2)
        act1_month = storage.conn.execute(
            "SELECT substr(start_date_local, 1, 7) AS ym, start_date FROM activities WHERE id = 1"
        ).fetchone()
        target_ym = act1_month["ym"]
        # 10s in Z1 (<60%), 30s in Z2 (60-70%), 10s in Z4 (80-90%) for max_hr ~170
        storage.save_activity_streams(
            activity_id=1,
            start_date=act1_month["start_date"],
            streams={
                "time": {"data": list(range(50))},
                "heartrate": {"data": [95] * 10 + [110] * 30 + [145] * 10},
                "moving": {"data": [True] * 50},
            },
        )
        monthly = storage.get_monthly_analytics(month=target_ym, sport="Run")
        hz = monthly["hr_zones"]
        assert hz["max_hr_ref"] >= 140
        assert hz["stream_sessions"] >= 1
        assert hz["total_seconds"] >= 50
        assert len(hz["zones"]) == 5
        assert sum(z["seconds"] for z in hz["zones"]) == hz["total_seconds"]
        pol = hz["polarization"]
        assert pol["easy_pct"] + pol["tempo_pct"] + pol["hard_pct"] == 100

        # Also verify Annual Relative Effort in overview
        ov = storage.get_overview_analytics(sport="Run")
        re_data = ov["relative_effort"]
        assert len(re_data["months"]) == 12
        assert re_data["total_effort"] > 0


def test_records_analytics_and_api(tmp_path: Path) -> None:
    ref_epoch = int(time.time())
    with _seed_storage(tmp_path, ref_epoch) as storage:
        # Attach Strava best_efforts to two different runs (one faster, one slower)
        act1 = _make_activity(1, days_ago=2, ref_epoch=ref_epoch, sport="Run", distance_m=12000, moving_time=3400, name="Tempo Run")
        act1["best_efforts"] = [
            {"name": "1K", "distance": 1000, "elapsed_time": 245, "moving_time": 245},
            {"name": "5K", "distance": 5000, "elapsed_time": 1280, "moving_time": 1280},
        ]
        act3 = _make_activity(3, days_ago=18, ref_epoch=ref_epoch, sport="Run", distance_m=21100, moving_time=6100, name="Spring Half Marathon", workout_type=1)
        act3["best_efforts"] = [
            {"name": "5K", "distance": 5000, "elapsed_time": 1250, "moving_time": 1250},
            {"name": "Half-Marathon", "distance": 21097.5, "elapsed_time": 5700, "moving_time": 5700},
        ]
        storage.upsert_activity_detail(act1)
        storage.upsert_activity_detail(act3)

    settings = Settings(client_id=None, client_secret=None, data_dir=tmp_path)
    app = create_app(settings=settings, enable_startup_sync=False)
    client = TestClient(app)

    # Default without sport picks the most practiced sport (Run)
    resp = client.get("/api/records")
    assert resp.status_code == 200
    body = resp.json()
    assert body["filters"]["sport"] == "Run"
    assert body["filters"]["available_sports"] == ["Run", "Ride"]
    assert body["session_records"]["longest_distance"]["activity_id"] == 3
    assert body["volume_records"]["best_month"] is not None
    assert body["volume_records"]["longest_streak"]["days"] >= 1

    efforts = {e["distance_name"]: e for e in body["best_efforts"]}
    assert list(efforts.keys()) == ["1K", "5K", "Half-Marathon"]
    assert efforts["5K"]["all_time_best"]["elapsed_time"] == 1250
    assert len(efforts["5K"]["all_time_top3"]) == 2
    assert efforts["5K"]["all_time_top3"][1]["elapsed_time"] == 1280


def test_local_ai_discovery_ollama_and_openai_compat() -> None:
    # URL validation
    assert normalize_local_ai_base_url("http://localhost:11434/") == "http://localhost:11434"
    with pytest.raises(CoachError):
        normalize_local_ai_base_url("ftp://localhost:11434")

    # 1. Ollama /api/tags discovery (filters out embedding models)
    def ollama_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/tags"
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "nomic-embed-text:latest"},
                    {"name": "llama3.2:latest"},
                    {"name": "qwen2.5:14b-instruct"},
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(ollama_handler)) as client:
        res = discover_local_models("http://localhost:11434", http_client=client, use_cache=False)
    assert res["reachable"] is True
    assert res["backend"] == "ollama"
    assert res["models"] == ["llama3.2:latest", "qwen2.5:14b-instruct"]

    # 2. OpenAI-compatible /v1/models discovery (e.g. LM Studio with optional Bearer key)
    def lmstudio_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/models"
        assert request.headers["authorization"] == "Bearer local-secret"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "lmstudio-community/Meta-Llama-3.1-8B-Instruct-GGUF"},
                    {"id": "text-embedding-nomic-embed-text-v1.5"},
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(lmstudio_handler)) as client:
        res2 = discover_local_models(
            "http://localhost:1234/v1",
            api_key="local-secret",
            http_client=client,
            use_cache=False,
        )
    assert res2["reachable"] is True
    assert res2["backend"] == "openai_compat"
    assert res2["models"] == ["lmstudio-community/Meta-Llama-3.1-8B-Instruct-GGUF"]


def test_local_ai_generation_openai_retry_and_ollama_fallback(tmp_path: Path) -> None:
    ref_epoch = int(time.time())
    with _seed_storage(tmp_path, ref_epoch) as storage:
        ctx = storage.get_insight_context(sport="Run", now_epoch=ref_epoch)

    settings = Settings(
        client_id=None,
        client_secret=None,
        data_dir=tmp_path,
        local_ai_base_url="http://localhost:11434",
    )

    # Case A: /v1/chat/completions rejects response_format with 400, retry without succeeds
    calls: list[dict] = []

    def retry_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": {"message": "response_format not supported"}})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(SAMPLE_REPORT_JSON)}}],
                "usage": {"prompt_tokens": 500, "completion_tokens": 200},
            },
        )

    with httpx.Client(transport=httpx.MockTransport(retry_handler)) as client:
        res = generate_coach_insight(
            settings=settings,
            context=ctx,
            provider="local",
            model="qwen2.5:14b-instruct",
            language="it",
            http_client=client,
        )
    assert len(calls) == 3
    assert calls[0]["response_format"]["type"] == "json_schema"
    assert calls[1]["response_format"]["type"] == "json_object"
    assert "response_format" not in calls[2]
    assert res.provider == "local"
    assert res.model == "qwen2.5:14b-instruct"
    assert res.report["headline"] == SAMPLE_REPORT_JSON["headline"]

    # Case B: /v1/chat/completions returns 404 -> falls back to Ollama /api/chat
    def ollama_fallback_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/chat/completions":
            return httpx.Response(404, text="Not Found")
        assert request.url.path == "/api/chat"
        return httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": json.dumps(SAMPLE_REPORT_JSON)},
                "prompt_eval_count": 420,
                "eval_count": 180,
            },
        )

    with httpx.Client(transport=httpx.MockTransport(ollama_fallback_handler)) as client:
        res2 = generate_coach_insight(
            settings=settings,
            context=ctx,
            provider="local",
            model="llama3.2:latest",
            language="en",
            http_client=client,
        )
    assert res2.provider == "local"
    assert res2.input_tokens == 420
    assert res2.output_tokens == 180


def test_local_ai_integrations_and_insights_api(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PEAKPULSE_DISABLE_KEYRING", "1")
    ref_epoch = int(time.time())
    with _seed_storage(tmp_path, ref_epoch):
        pass

    settings = Settings(client_id=None, client_secret=None, data_dir=tmp_path)
    app = create_app(settings=settings, enable_startup_sync=False)
    client = TestClient(app)

    # Save Local AI URL via /api/integrations
    r_save = client.post(
        "/api/integrations",
        json={"local_ai_base_url": "http://localhost:11434/"},
    )
    assert r_save.status_code == 200
    body = r_save.json()
    assert body["ai"]["local"]["configured"] is True
    assert body["ai"]["local"]["base_url"] == "http://localhost:11434"

    # Invalid URL is rejected with 400
    r_bad = client.post("/api/integrations", json={"local_ai_base_url": "not-a-url"})
    assert r_bad.status_code == 400

    # Test & Discover endpoint
    fake_disc = {
        "reachable": True,
        "base_url": "http://localhost:11434",
        "backend": "ollama",
        "models": ["llama3.2:latest"],
        "error": None,
    }
    with patch("peakpulse.web.app.discover_local_models", return_value=fake_disc):
        r_test = client.post("/api/integrations/local-ai/test", json={})
    assert r_test.status_code == 200
    assert r_test.json()["ok"] is True
    assert r_test.json()["models"] == ["llama3.2:latest"]

    # GET /api/insights includes configured local provider with discovered models
    with patch("peakpulse.coach.discover_local_models", return_value=fake_disc):
        r_ins = client.get("/api/insights", params={"sport": "Run"})
    assert r_ins.status_code == 200
    local_prov = next(p for p in r_ins.json()["providers"] if p["id"] == "local")
    assert local_prov["configured"] is True
    assert local_prov["models"] == ["llama3.2:latest"]
    assert local_prov["default_model"] == "llama3.2:latest"

    # Clear Local AI URL
    r_clr = client.post("/api/integrations", json={"local_ai_base_url": ""})
    assert r_clr.status_code == 200
    assert r_clr.json()["ai"]["local"]["configured"] is False

    # Configurable AI timeouts in /api/settings (defaults 150s cloud / 600s local)
    r_set0 = client.get("/api/settings")
    assert r_set0.status_code == 200
    assert r_set0.json()["ai_cloud_timeout_sec"] == 150
    assert r_set0.json()["ai_local_timeout_sec"] == 600

    r_set1 = client.post(
        "/api/settings",
        json={"ai_cloud_timeout_sec": 240, "ai_local_timeout_sec": 900},
    )
    assert r_set1.status_code == 200
    assert r_set1.json()["ai_cloud_timeout_sec"] == 240
    assert r_set1.json()["ai_local_timeout_sec"] == 900

    # Verify /api/insights/generate passes the configured timeout_seconds
    fake_res = CoachResult(
        provider="local",
        model="llama3.2:latest",
        report=SAMPLE_REPORT_JSON,
        input_tokens=500,
        output_tokens=200,
    )
    with patch("peakpulse.web.app.generate_coach_insight", return_value=fake_res) as mock_gen:
        r_gen = client.post(
            "/api/insights/generate",
            json={"sport": "Run", "provider": "local", "model": "llama3.2:latest", "language": "it"},
        )
    assert r_gen.status_code == 200
    assert mock_gen.call_args.kwargs["timeout_seconds"] == 900.0


def test_coach_chat_contexts_365d_cap_and_streaming(tmp_path: Path) -> None:
    ref_epoch = int(time.time())
    with _seed_storage(tmp_path, ref_epoch) as storage:
        # Add wellness rows (recent + older than 365 days to verify strict 365d cap)
        today_str = datetime.fromtimestamp(ref_epoch, tz=timezone.utc).strftime("%Y-%m-%d")
        act1_row = storage.conn.execute(
            "SELECT substr(start_date_local, 1, 10) AS d FROM activities WHERE id = 1"
        ).fetchone()
        act1_date = str(act1_row["d"])
        storage.upsert_wellness_day(
            {"date": today_str, "hrv": 62.0, "resting_hr": 49.0, "sleep_secs": 27000, "readiness": 81.0, "stress": 24}
        )
        storage.upsert_wellness_day(
            {"date": act1_date, "hrv": 58.0, "resting_hr": 51.0, "sleep_secs": 25200, "readiness": 74.0, "stress": 31}
        )
        storage.upsert_wellness_day(
            {"date": "2020-01-01", "hrv": 40.0, "resting_hr": 65.0, "sleep_secs": 18000}
        )

        # 1. Training context includes health_overview
        ctx_tr = storage.get_coach_chat_context(scope="training", sport="Run", now_epoch=ref_epoch)
        assert ctx_tr["context_key"] == "training:Run"
        assert ctx_tr["max_days_cap"] == 365
        assert ctx_tr["health_overview"] is not None
        assert ctx_tr["health_overview"]["days_with_data"] == 2  # 2020-01-01 excluded by 365d cap

        # 2. Health context with days=0 ("All Time") is strictly capped to 365 days and includes training_overview
        ctx_hl = storage.get_coach_chat_context(scope="health", days=0, now_epoch=ref_epoch)
        assert ctx_hl["context_key"] == "health"
        assert ctx_hl["window_days"] == 365
        assert ctx_hl["max_days_cap"] == 365
        assert ctx_hl["health"]["days_with_data"] == 2  # 2020-01-01 excluded
        assert ctx_hl["training_overview"]["sessions"] >= 4

        # 3. Single activity context includes laps, splits, and health around that activity
        ctx_act = storage.get_coach_chat_context(scope="activity", activity_id=1, now_epoch=ref_epoch)
        assert ctx_act["context_key"] == "activity:1"
        payload_act = build_chat_prompt_payload(ctx_act)
        assert payload_act["activity"]["name"] == "Tempo Run"
        assert len(payload_act["activity"]["laps"]) == 4
        assert len(payload_act["activity"]["splits_km"]) == 4
        assert payload_act["health_around_activity"] is not None

    # 4. Streaming chat with mocked Local AI SSE
    sse_body = (
        'data: {"choices":[{"delta":{"content":"Ottima "}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"sessione!"}}]}\n\n'
        "data: [DONE]\n\n"
    )

    def local_stream_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        req_json = json.loads(request.content.decode("utf-8"))
        assert req_json["stream"] is True
        return httpx.Response(200, text=sse_body, headers={"Content-Type": "text/event-stream"})

    settings = Settings(
        client_id=None,
        client_secret=None,
        data_dir=tmp_path,
        local_ai_base_url="http://localhost:1234/v1",
    )
    with httpx.Client(transport=httpx.MockTransport(local_stream_handler)) as http_client:
        events = list(
            stream_coach_chat(
                settings=settings,
                chat_context=ctx_act,
                messages=[{"role": "user", "content": "Come sono andato?"}],
                provider="local",
                model="gemma-3-4b-it",
                language="it",
                http_client=http_client,
            )
        )
    deltas = [e["text"] for e in events if e["type"] == "delta"]
    assert "".join(deltas) == "Ottima sessione!"
    assert events[-1]["type"] == "done"
    assert events[-1]["text"] == "Ottima sessione!"

    # 5. FastAPI /api/coach/chat GET, POST stream, and DELETE endpoints
    app = create_app(settings=settings, enable_startup_sync=False)
    client = TestClient(app)

    with patch("peakpulse.coach.discover_local_models", return_value={
        "reachable": True, "base_url": "http://localhost:1234/v1", "backend": "openai_compat",
        "models": ["gemma-3-4b-it"], "error": None,
    }):
        r_get = client.get("/api/coach/chat", params={"scope": "activity", "activity_id": 1})
    assert r_get.status_code == 200
    assert r_get.json()["context_key"] == "activity:1"
    assert r_get.json()["messages"] == []

    def fake_stream(**kwargs):
        yield {"type": "delta", "text": "Ottima "}
        yield {"type": "delta", "text": "progressione!"}
        yield {"type": "done", "provider": "local", "model": "gemma-3-4b-it", "text": "Ottima progressione!"}

    with patch("peakpulse.web.app.stream_coach_chat", side_effect=fake_stream):
        r_stream = client.post(
            "/api/coach/chat/stream",
            json={
                "scope": "activity",
                "activity_id": 1,
                "message": "Analizza i miei lap",
                "provider": "local",
                "model": "gemma-3-4b-it",
                "language": "it",
            },
        )
    assert r_stream.status_code == 200
    assert '"type": "delta"' in r_stream.text
    assert '"type": "done"' in r_stream.text

    # Messages persisted in SQLite
    with patch("peakpulse.coach.discover_local_models", return_value={
        "reachable": True, "base_url": "http://localhost:1234/v1", "backend": "openai_compat",
        "models": ["gemma-3-4b-it"], "error": None,
    }):
        r_get2 = client.get("/api/coach/chat", params={"scope": "activity", "activity_id": 1})
    assert len(r_get2.json()["messages"]) == 2
    assert r_get2.json()["messages"][0]["role"] == "user"
    assert r_get2.json()["messages"][1]["content"] == "Ottima progressione!"

    # Restarting the app clears previous session's Ask Coach messages automatically
    app_restarted = create_app(settings=settings, enable_startup_sync=False)
    client_restarted = TestClient(app_restarted)
    with patch("peakpulse.coach.discover_local_models", return_value={
        "reachable": True, "base_url": "http://localhost:1234/v1", "backend": "openai_compat",
        "models": ["gemma-3-4b-it"], "error": None,
    }):
        r_get3 = client_restarted.get("/api/coach/chat", params={"scope": "activity", "activity_id": 1})
    assert r_get3.status_code == 200
    assert r_get3.json()["messages"] == []

    # Clear chat endpoint still works cleanly on empty history
    r_del = client_restarted.delete("/api/coach/chat", params={"scope": "activity", "activity_id": 1})
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] == 0






