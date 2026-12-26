from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from peakpulse.config import Settings

RUN_LIKE_SPORTS = {"Run", "TrailRun", "Walk", "Hike", "VirtualRun"}

PROVIDER_SPECS: dict[str, dict[str, Any]] = {
    "gemini": {
        "id": "gemini",
        "label": "Google Gemini",
        "env_var": "GEMINI_API_KEY",
        "default_model": "gemini-3.8-flash",
        "models": [
            "gemini-3.8-flash",
            "gemini-3.6-flash",
            "gemini-3.1-pro-preview",
            "gemini-3.5-flash-lite",
            "gemini-2.5-flash",
            "gemini-2.5-pro",
        ],
    },
    "openai": {
        "id": "openai",
        "label": "OpenAI",
        "env_var": "OPENAI_API_KEY",
        "default_model": "gpt-6.2-sol",
        "models": [
            "gpt-6.2-sol",
            "gpt-6.3-astra",
            "gpt-6.1-terra",
            "gpt-6-luna",
            "gpt-5",
            "gpt-5-mini",
        ],
    },
    "anthropic": {
        "id": "anthropic",
        "label": "Anthropic Claude",
        "env_var": "ANTHROPIC_API_KEY",
        "default_model": "claude-sonnet-5-6",
        "models": [
            "claude-sonnet-5-6",
            "claude-opus-5-6",
            "claude-haiku-5-5",
            "claude-fable-5-2",
        ],
    },
}

_VALID_MODEL_RE = re.compile(r"^[A-Za-z0-9._-]{1,120}$")
_MODEL_LIST_CACHE_TTL_SEC = 600.0
_MODEL_LIST_CACHE: dict[tuple[str, str], tuple[float, list[str]]] = {}

_EXCLUDED_MODEL_TOKENS = (
    "embedding",
    "embed",
    "imagen",
    "image",
    "veo",
    "tts",
    "audio",
    "realtime",
    "transcribe",
    "whisper",
    "moderation",
    "dall-e",
    "sora",
    "aqa",
    "bison",
    "gecko",
    "learnlm",
    "robotics",
    "computer-use",
)

VALID_TONES = {"ok", "cyan", "warn", "err", "idle"}
VALID_PRIORITIES = {"high", "medium", "low"}


class CoachError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class CoachResult:
    provider: str
    model: str
    report: dict[str, Any]
    input_tokens: int | None
    output_tokens: int | None


def get_provider_api_key(settings: Settings, provider: str) -> str | None:
    if provider == "gemini":
        return settings.gemini_api_key
    if provider == "openai":
        return settings.openai_api_key
    if provider == "anthropic":
        return settings.anthropic_api_key
    return None


def _is_chat_text_model(model_id: str) -> bool:
    low = model_id.lower()
    return not any(tok in low for tok in _EXCLUDED_MODEL_TOKENS)


def _version_sort_key(model_id: str) -> tuple[tuple[int, ...], int, str]:
    nums = tuple(int(n) for n in re.findall(r"\d+", model_id)[:3])
    # Prefer stable releases slightly over preview/exp within the same version
    is_stable = 1 if ("preview" not in model_id.lower() and "exp" not in model_id.lower()) else 0
    return (nums, is_stable, model_id)


def fetch_provider_models(
    provider: str,
    api_key: str,
    *,
    http_client: httpx.Client | None = None,
) -> list[str]:
    """Query the provider's live ListModels endpoint and return chat-capable model IDs."""
    key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]
    cache_key = (provider, key_hash)
    now = time.monotonic()
    cached = _MODEL_LIST_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _MODEL_LIST_CACHE_TTL_SEC:
        return list(cached[1])

    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=4.0)
    models: list[str] = []
    try:
        if provider == "gemini":
            resp = client.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                params={"pageSize": 100},
                headers={"x-goog-api-key": api_key},
            )
            if resp.status_code == 200:
                for item in resp.json().get("models") or []:
                    methods = item.get("supportedGenerationMethods") or []
                    name = str(item.get("name") or "").removeprefix("models/")
                    if (
                        "generateContent" in methods
                        and name.startswith("gemini-")
                        and _is_chat_text_model(name)
                    ):
                        models.append(name)
                models.sort(key=_version_sort_key, reverse=True)
        elif provider == "openai":
            resp = client.get(
                "https://api.openai.com/v1/models",
                headers={"Authorization": f"Bearer {api_key}"},
            )
            if resp.status_code == 200:
                for item in resp.json().get("data") or []:
                    mid = str(item.get("id") or "")
                    if (
                        (mid.startswith("gpt-") or mid.startswith(("o3", "o4")))
                        and _is_chat_text_model(mid)
                    ):
                        models.append(mid)
                models.sort(key=_version_sort_key, reverse=True)
        elif provider == "anthropic":
            resp = client.get(
                "https://api.anthropic.com/v1/models",
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                },
            )
            if resp.status_code == 200:
                for item in resp.json().get("data") or []:
                    mid = str(item.get("id") or "")
                    if mid.startswith("claude-") and _is_chat_text_model(mid):
                        models.append(mid)
    except Exception:
        models = []
    finally:
        if owns_client:
            client.close()

    # Deduplicate preserving order
    deduped = list(dict.fromkeys(models))
    if deduped:
        _MODEL_LIST_CACHE[cache_key] = (now, deduped)
    return deduped


def list_providers(
    settings: Settings,
    *,
    fetch_live: bool = False,
    http_client: httpx.Client | None = None,
) -> list[dict[str, Any]]:
    """Return provider metadata and whether each API key is configured (never exposing keys)."""
    result: list[dict[str, Any]] = []
    for key, spec in PROVIDER_SPECS.items():
        api_key = get_provider_api_key(settings, key)
        configured = bool(api_key)
        models = list(spec["models"])
        default_model = spec["default_model"]
        live_loaded = False

        if configured and fetch_live and api_key:
            live_models = fetch_provider_models(key, api_key, http_client=http_client)
            if live_models:
                models = live_models
                live_loaded = True
                if default_model not in models:
                    default_model = models[0]

        result.append(
            {
                "id": spec["id"],
                "label": spec["label"],
                "env_var": spec["env_var"],
                "configured": configured,
                "default_model": default_model,
                "models": models,
                "live_models": live_loaded,
            }
        )
    return result


def _fmt_speed(speed_mps: float | None, sport: str) -> str | None:
    if not speed_mps or speed_mps <= 0.1:
        return None
    if sport in RUN_LIKE_SPORTS:
        total_sec = round(1000.0 / speed_mps)
        mins, secs = divmod(total_sec, 60)
        return f"{mins}:{secs:02d} /km"
    return f"{speed_mps * 3.6:.1f} km/h"


def _fmt_duration(seconds: int | None) -> str:
    if not seconds:
        return "0m"
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m = rem // 60
    if h > 0:
        return f"{h}h {m:02d}m"
    return f"{m}m"


def _enrich_kpis_for_prompt(kpis: dict[str, Any], sport: str) -> dict[str, Any]:
    out = {
        "sessions": kpis["sessions"],
        "distance_km": kpis["distance_km"],
        "moving_hours": kpis["moving_hours"],
        "elevation_m": kpis["elevation_m"],
    }
    pace = _fmt_speed(kpis.get("avg_speed_mps"), sport)
    if pace:
        out["avg_pace_or_speed"] = pace
    if kpis.get("avg_hr"):
        out["avg_hr_bpm"] = kpis["avg_hr"]
    if kpis.get("max_hr"):
        out["max_hr_bpm"] = kpis["max_hr"]
    if kpis.get("avg_watts"):
        out["avg_watts"] = kpis["avg_watts"]
    if kpis.get("suffer_score"):
        out["suffer_score"] = kpis["suffer_score"]
    if kpis.get("races_count"):
        out["races_count"] = kpis["races_count"]
    if kpis.get("longest_km"):
        out["longest_km"] = kpis["longest_km"]
    return out


def build_prompt_payload(context: dict[str, Any], goal: str | None) -> dict[str, Any]:
    """Convert Storage.get_insight_context() into a compact, human-unit payload for the LLM."""
    sport = context["sport"]
    w7 = context["windows"]["last_7d"]
    w30 = context["windows"]["last_30d"]
    w365 = context["windows"]["last_365d"]

    sessions_7d = []
    for s in w7["sessions"]:
        item: dict[str, Any] = {
            "date": s["date"],
            "name": s["name"],
            "sport": s["sport"],
            "distance_km": s["distance_km"],
            "duration": _fmt_duration(s["moving_time_sec"]),
            "elevation_m": s["elevation_m"],
        }
        pace = _fmt_speed(s.get("avg_speed_mps"), s["sport"])
        if pace:
            item["pace_or_speed"] = pace
        if s.get("avg_hr"):
            item["avg_hr"] = s["avg_hr"]
        if s.get("max_hr"):
            item["max_hr"] = s["max_hr"]
        if s.get("avg_watts"):
            item["avg_watts"] = s["avg_watts"]
        if s.get("weighted_watts"):
            item["weighted_watts"] = s["weighted_watts"]
        if s.get("avg_cadence"):
            item["avg_cadence"] = s["avg_cadence"]
        if s.get("suffer_score"):
            item["suffer_score"] = s["suffer_score"]
        if s.get("is_race"):
            item["is_race"] = True
        if s.get("description"):
            item["notes"] = s["description"]
        if s.get("laps"):
            compact_laps: list[str] = []
            for lp in s["laps"]:
                lp_pace = _fmt_speed(lp.get("avg_speed_mps"), s["sport"])
                parts = [f"{lp['distance_km']}km"]
                if lp_pace:
                    parts.append(f"@{lp_pace}")
                if lp.get("avg_hr"):
                    parts.append(f"HR{round(lp['avg_hr'])}")
                if lp.get("avg_watts"):
                    parts.append(f"{round(lp['avg_watts'])}W")
                compact_laps.append(" ".join(parts))
            item["laps"] = compact_laps
        if s.get("splits_summary"):
            ss = s["splits_summary"]
            p1 = _fmt_speed(ss.get("first_half_speed_mps"), s["sport"])
            p2 = _fmt_speed(ss.get("second_half_speed_mps"), s["sport"])
            delta = ss.get("speed_delta_pct")
            pacing: dict[str, Any] = {}
            if p1 and p2:
                pacing["first_half"] = p1 + (f" ({ss['first_half_hr']} bpm)" if ss.get("first_half_hr") else "")
                pacing["second_half"] = p2 + (f" ({ss['second_half_hr']} bpm)" if ss.get("second_half_hr") else "")
            if delta is not None:
                if delta >= 1.5:
                    pacing["split_pattern"] = f"negative_split (+{delta}% faster 2nd half)"
                elif delta <= -1.5:
                    pacing["split_pattern"] = f"positive_split ({delta}% slower 2nd half)"
                else:
                    pacing["split_pattern"] = f"even_split ({delta:+}%)"
            if ss.get("hr_drift_bpm") is not None:
                pacing["hr_drift_bpm"] = ss["hr_drift_bpm"]
            if pacing:
                item["pacing_and_drift"] = pacing
        sessions_7d.append(item)

    weekly_30d = []
    for wk in w30["weekly_breakdown"]:
        row: dict[str, Any] = {
            "week": wk["week"],
            "week_start": wk["week_start"],
            "sessions": wk["sessions"],
            "distance_km": wk["distance_km"],
            "moving_hours": wk["moving_hours"],
            "elevation_m": wk["elevation_m"],
        }
        pace = _fmt_speed(wk.get("avg_speed_mps"), sport)
        if pace:
            row["avg_pace_or_speed"] = pace
        if wk.get("avg_hr"):
            row["avg_hr"] = wk["avg_hr"]
        weekly_30d.append(row)

    key_sessions_30d = []
    for ks in w30["key_sessions"]:
        row = {
            "date": ks["date"],
            "name": ks["name"],
            "sport": ks["sport"],
            "distance_km": ks["distance_km"],
            "duration": _fmt_duration(ks["moving_time_sec"]),
            "elevation_m": ks["elevation_m"],
        }
        pace = _fmt_speed(ks.get("avg_speed_mps"), ks["sport"])
        if pace:
            row["pace_or_speed"] = pace
        if ks.get("avg_hr"):
            row["avg_hr"] = ks["avg_hr"]
        if ks.get("is_race"):
            row["is_race"] = True
        key_sessions_30d.append(row)

    monthly_365d = []
    for m in w365["monthly_breakdown"]:
        row = {
            "month": m["month"],
            "sessions": m["sessions"],
            "distance_km": m["distance_km"],
            "moving_hours": m["moving_hours"],
            "elevation_m": m["elevation_m"],
        }
        pace = _fmt_speed(m.get("avg_speed_mps"), sport)
        if pace:
            row["avg_pace_or_speed"] = pace
        if m.get("avg_hr"):
            row["avg_hr"] = m["avg_hr"]
        monthly_365d.append(row)

    payload: dict[str, Any] = {
        "sport_scope": sport,
        "reference_date": context["generated_reference_date"],
        "latest_activity_date": context["latest_activity_date"],
        "total_activities_all_time": context["total_activities_all_time"],
        "athlete_goal_or_focus": (goal or "").strip() or None,
        "last_7_days": {
            "summary": _enrich_kpis_for_prompt(w7["kpis"], sport),
            "sessions": sessions_7d,
        },
        "last_30_days": {
            "summary": _enrich_kpis_for_prompt(w30["kpis"], sport),
            "previous_30_days_summary": _enrich_kpis_for_prompt(w30["prev_30d_kpis"], sport),
            "weekly_breakdown": weekly_30d,
            "key_sessions": key_sessions_30d,
        },
        "last_365_days": {
            "summary": _enrich_kpis_for_prompt(w365["kpis"], sport),
            "monthly_breakdown": monthly_365d,
        },
    }
    if w365.get("sport_breakdown"):
        payload["last_365_days"]["sport_breakdown"] = w365["sport_breakdown"]
    return payload


def _build_system_prompt(language: str) -> str:
    lang_name = "Italian" if language == "it" else "English"
    return (
        "You are an experienced, data-driven endurance sports coach analyzing an athlete's "
        "local Strava training archive across three horizons: last 7 days, last 30 days (with "
        "previous 30-day comparison), and last 365 days.\n"
        f"Write ALL narrative text strictly in {lang_name}.\n"
        "Be specific, grounded in the provided numbers (volume, frequency, pace/speed, heart rate "
        "efficiency, elevation, power if present, race efforts, workout notes, and when available "
        "lap structure for intervals/progressions plus pacing_and_drift for negative/positive splits "
        "and cardiac drift). Do not invent "
        "numbers that are not in the data. If a window has zero or very few sessions, acknowledge it "
        "honestly and tailor your advice accordingly.\n"
        "Return ONLY a single valid JSON object (no markdown fences, no commentary outside JSON) "
        "matching this exact schema:\n"
        "{\n"
        '  "headline": "Short punchy coach headline (max 10 words)",\n'
        '  "status_label": "2-3 word training status label in the target language (e.g. Ottima Forma / In Costruzione / Carico Elevato / Recupero)",\n'
        '  "status_tone": "one of: ok, cyan, warn, err, idle",\n'
        '  "summary": "2-3 sentences summarizing current form, load balance, and alignment with the athlete goal.",\n'
        '  "week_review": {\n'
        '    "summary": "Focused analysis of the last 7 days workouts, intensity, recovery, and workout notes.",\n'
        '    "highlights": ["2 to 4 concise bullet points referencing actual sessions or metrics"]\n'
        "  },\n"
        '  "trends": {\n'
        '    "summary": "Analysis comparing 7d vs 30d vs previous 30d vs 365d: volume progression, consistency, pace/speed and HR efficiency.",\n'
        '    "metrics": [\n'
        '      {"label": "Metric name", "value": "Short value/delta", "note": "1-sentence interpretation"}\n'
        "    ]\n"
        "  },\n"
        '  "strengths": ["2 to 4 concrete strengths observed in the data"],\n'
        '  "watch_outs": ["1 to 4 risks, fatigue signs, load spikes, or gaps to watch"],\n'
        '  "next_steps": [\n'
        '    {"title": "Short action title", "detail": "Concrete actionable coaching recommendation for the next 7 days", "priority": "high | medium | low"}\n'
        "  ]\n"
        "}\n"
        "Include 3 to 4 items in trends.metrics and 3 to 4 items in next_steps."
    )


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fence_match:
        text = fence_match.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CoachError(f"AI model returned invalid JSON: {exc}", status_code=502) from exc
    if not isinstance(parsed, dict):
        raise CoachError("AI model returned a non-object JSON payload.", status_code=502)
    return parsed


def _normalize_report(raw: dict[str, Any]) -> dict[str, Any]:
    tone = str(raw.get("status_tone") or "cyan").strip().lower()
    if tone not in VALID_TONES:
        tone = "cyan"

    week_raw = raw.get("week_review")
    if not isinstance(week_raw, dict):
        week_raw = {}
    trends_raw = raw.get("trends")
    if not isinstance(trends_raw, dict):
        trends_raw = {}

    metrics: list[dict[str, str]] = []
    for item in trends_raw.get("metrics") or []:
        if isinstance(item, dict):
            metrics.append(
                {
                    "label": str(item.get("label") or "").strip(),
                    "value": str(item.get("value") or "").strip(),
                    "note": str(item.get("note") or "").strip(),
                }
            )

    next_steps: list[dict[str, str]] = []
    for item in raw.get("next_steps") or []:
        if isinstance(item, dict):
            prio = str(item.get("priority") or "medium").strip().lower()
            if prio not in VALID_PRIORITIES:
                prio = "medium"
            next_steps.append(
                {
                    "title": str(item.get("title") or "").strip(),
                    "detail": str(item.get("detail") or "").strip(),
                    "priority": prio,
                }
            )
        elif isinstance(item, str) and item.strip():
            next_steps.append({"title": item.strip(), "detail": "", "priority": "medium"})

    def _str_list(val: Any) -> list[str]:
        if not isinstance(val, list):
            return []
        return [str(x).strip() for x in val if str(x).strip()]

    return {
        "headline": str(raw.get("headline") or "Coach Analysis").strip(),
        "status_label": str(raw.get("status_label") or "Analyzed").strip(),
        "status_tone": tone,
        "summary": str(raw.get("summary") or "").strip(),
        "week_review": {
            "summary": str(week_raw.get("summary") or "").strip(),
            "highlights": _str_list(week_raw.get("highlights")),
        },
        "trends": {
            "summary": str(trends_raw.get("summary") or "").strip(),
            "metrics": metrics,
        },
        "strengths": _str_list(raw.get("strengths")),
        "watch_outs": _str_list(raw.get("watch_outs")),
        "next_steps": next_steps,
    }


def _call_gemini(
    client: httpx.Client,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
) -> tuple[str, int | None, int | None]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    resp = client.post(
        url,
        headers={
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        },
        json={
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.4,
                "responseMimeType": "application/json",
            },
        },
    )
    if resp.status_code >= 400:
        detail = _extract_api_error(resp)
        raise CoachError(f"Gemini API error ({resp.status_code}): {detail}", status_code=502)
    data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        raise CoachError("Gemini API returned no candidates.", status_code=502)
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
    if not text:
        raise CoachError("Gemini API returned an empty response.", status_code=502)
    usage = data.get("usageMetadata") or {}
    return text, usage.get("promptTokenCount"), usage.get("candidatesTokenCount")


def _call_openai(
    client: httpx.Client,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
) -> tuple[str, int | None, int | None]:
    resp = client.post(
        "https://api.openai.com/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "temperature": 0.4,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        },
    )
    if resp.status_code >= 400:
        detail = _extract_api_error(resp)
        raise CoachError(f"OpenAI API error ({resp.status_code}): {detail}", status_code=502)
    data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        raise CoachError("OpenAI API returned no choices.", status_code=502)
    text = str((choices[0].get("message") or {}).get("content") or "").strip()
    if not text:
        raise CoachError("OpenAI API returned an empty response.", status_code=502)
    usage = data.get("usage") or {}
    return text, usage.get("prompt_tokens"), usage.get("completion_tokens")


def _call_anthropic(
    client: httpx.Client,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
) -> tuple[str, int | None, int | None]:
    resp = client.post(
        "https://api.anthropic.com/v1/messages",
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "max_tokens": 2048,
            "temperature": 0.4,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        },
    )
    if resp.status_code >= 400:
        detail = _extract_api_error(resp)
        raise CoachError(f"Anthropic API error ({resp.status_code}): {detail}", status_code=502)
    data = resp.json()
    content = data.get("content") or []
    text = "".join(
        str(block.get("text") or "")
        for block in content
        if isinstance(block, dict) and block.get("type") == "text"
    ).strip()
    if not text:
        raise CoachError("Anthropic API returned an empty response.", status_code=502)
    usage = data.get("usage") or {}
    return text, usage.get("input_tokens"), usage.get("output_tokens")


def _extract_api_error(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if isinstance(err, str):
                return err
            if body.get("message"):
                return str(body["message"])
    except Exception:
        pass
    return resp.text[:300] or resp.reason_phrase or "Unknown error"


def generate_coach_insight(
    *,
    settings: Settings,
    context: dict[str, Any],
    provider: str,
    model: str | None = None,
    language: str = "it",
    goal: str | None = None,
    http_client: httpx.Client | None = None,
) -> CoachResult:
    if provider not in PROVIDER_SPECS:
        raise CoachError(f"Unsupported AI provider: {provider}", status_code=400)

    api_key = get_provider_api_key(settings, provider)
    if not api_key:
        env_var = PROVIDER_SPECS[provider]["env_var"]
        raise CoachError(
            f"Missing {env_var} in .env. Add it to .env and restart PeakPulse to use {PROVIDER_SPECS[provider]['label']}.",
            status_code=400,
        )

    resolved_model = (model or "").strip() or PROVIDER_SPECS[provider]["default_model"]
    if not _VALID_MODEL_RE.match(resolved_model):
        raise CoachError("Invalid AI model identifier.", status_code=400)
    resolved_lang = "en" if language == "en" else "it"
    system_prompt = _build_system_prompt(resolved_lang)
    prompt_payload = build_prompt_payload(context, goal)
    user_prompt = (
        "Analyze the following athlete training dataset and return the coaching report JSON:\n\n"
        + json.dumps(prompt_payload, ensure_ascii=False)
    )

    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=60.0)
    try:
        try:
            if provider == "gemini":
                raw_text, in_tok, out_tok = _call_gemini(
                    client, api_key, resolved_model, system_prompt, user_prompt
                )
            elif provider == "openai":
                raw_text, in_tok, out_tok = _call_openai(
                    client, api_key, resolved_model, system_prompt, user_prompt
                )
            else:
                raw_text, in_tok, out_tok = _call_anthropic(
                    client, api_key, resolved_model, system_prompt, user_prompt
                )
        except httpx.TimeoutException as exc:
            raise CoachError(
                f"{PROVIDER_SPECS[provider]['label']} request timed out. Please try again.",
                status_code=504,
            ) from exc
        except httpx.HTTPError as exc:
            raise CoachError(
                f"Network error contacting {PROVIDER_SPECS[provider]['label']}: {exc}",
                status_code=502,
            ) from exc
    finally:
        if owns_client:
            client.close()

    parsed = _extract_json_object(raw_text)
    report = _normalize_report(parsed)
    return CoachResult(
        provider=provider,
        model=resolved_model,
        report=report,
        input_tokens=int(in_tok) if in_tok is not None else None,
        output_tokens=int(out_tok) if out_tok is not None else None,
    )
