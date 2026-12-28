from __future__ import annotations

import base64
import json
import re
import time
from datetime import date, timedelta
from typing import Any, Iterator

import httpx

from peakpulse import __version__ as APP_VERSION
from peakpulse.config import Settings

GARMIN_PERSONAL_API_BASE = "https://personal.connectapi.garmin.com"
GARMIN_TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_HEALTH_METRIC_KEYS = (
    "resting_hr",
    "hrv",
    "hrv_sdnn",
    "sleep_secs",
    "sleep_deep_secs",
    "sleep_rem_secs",
    "sleep_light_secs",
    "sleep_awake_secs",
    "sleep_score",
    "sleep_quality",
    "readiness",
    "stress",
    "fatigue",
    "soreness",
    "mood",
    "weight",
    "steps",
    "step_goal",
    "moderate_intensity_mins",
    "vigorous_intensity_mins",
    "sp_o2",
    "respiration",
    "vo2_max",
    "vo2_max_cycling",
)


class GarminAPIError(RuntimeError):
    """Raised when a Garmin Connect Personal API request fails."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num:  # NaN guard
        return None
    return num


def _to_int(value: Any) -> int | None:
    num = _to_float(value)
    if num is None:
        return None
    return int(round(num))


def _valid_date(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()[:10]
    return cleaned if _DATE_RE.match(cleaned) else None


def _parse_jwt_exp(token: str) -> int | None:
    """Best-effort extraction of JWT `exp` claim without external JWT dependencies."""
    parts = token.split(".")
    if len(parts) < 2:
        return None
    payload_b64 = parts[1]
    padding = "=" * (-len(payload_b64) % 4)
    try:
        decoded = base64.urlsafe_b64decode(payload_b64 + padding)
        data = json.loads(decoded.decode("utf-8"))
        exp = data.get("exp")
        return int(exp) if isinstance(exp, (int, float)) else None
    except Exception:
        return None


def merge_garmin_health_payloads(
    *,
    hrv_items: list[dict[str, Any]] | None = None,
    sleep_items: list[dict[str, Any]] | None = None,
    body_battery_items: list[dict[str, Any]] | None = None,
    daily_summary_items: list[dict[str, Any]] | None = None,
    stress_items: list[dict[str, Any]] | None = None,
    steps_items: list[dict[str, Any]] | None = None,
    vo2max_items: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Merge Garmin Connect Personal API endpoint payloads into daily PeakPulse wellness rows."""
    by_day: dict[str, dict[str, Any]] = {}
    raw_by_day: dict[str, dict[str, Any]] = {}

    def _slot(day: str) -> dict[str, Any]:
        if day not in by_day:
            by_day[day] = {"date": day, "source": "garmin"}
            raw_by_day[day] = {}
        return by_day[day]

    # 1. HRV daily summaries
    for item in hrv_items or []:
        if not isinstance(item, dict):
            continue
        day = _valid_date(item.get("calendarDate") or item.get("date"))
        if not day:
            continue
        rec = _slot(day)
        raw_by_day[day]["hrv"] = item
        hrv_val = _to_float(item.get("lastNightAvg") or item.get("hrv") or item.get("weeklyAvg"))
        if hrv_val is not None and hrv_val > 0:
            rec["hrv"] = hrv_val

    # 2. Sleep daily summaries
    for item in sleep_items or []:
        if not isinstance(item, dict):
            continue
        day = _valid_date(item.get("calendarDate") or item.get("date"))
        if not day:
            continue
        rec = _slot(day)
        raw_by_day[day]["sleep"] = item
        sleep_secs = _to_int(item.get("sleepTimeSeconds") or item.get("sleepDurationInSeconds"))
        if sleep_secs is not None and sleep_secs > 0:
            rec["sleep_secs"] = sleep_secs
        for src_key, dst_key in (
            ("deepSleepSeconds", "sleep_deep_secs"),
            ("remSleepSeconds", "sleep_rem_secs"),
            ("lightSleepSeconds", "sleep_light_secs"),
            ("awakeSleepSeconds", "sleep_awake_secs"),
        ):
            stage_val = _to_int(item.get(src_key))
            if stage_val is not None and stage_val >= 0:
                rec[dst_key] = stage_val
        sleep_scores = item.get("sleepScores")
        score_val: float | None = None
        if isinstance(sleep_scores, dict):
            overall = sleep_scores.get("overall")
            if isinstance(overall, dict):
                score_val = _to_float(overall.get("value"))
            elif overall is not None:
                score_val = _to_float(overall)
        if score_val is None:
            score_val = _to_float(item.get("overallSleepScore") or item.get("sleepScore"))
        if score_val is not None and score_val > 0:
            rec["sleep_score"] = score_val
        spo2 = _to_float(item.get("averageSpO2") or item.get("averageSpO2Value"))
        if spo2 is not None and spo2 > 0:
            rec["sp_o2"] = spo2
        resp = _to_float(item.get("averageRespiration") or item.get("averageRespirationValue"))
        if resp is not None and resp > 0:
            rec["respiration"] = resp
        # Fallback resting HR from overnight lowest HR if daily summary is absent
        low_hr = _to_float(item.get("lowestHeartRate") or item.get("restingHeartRate"))
        if low_hr is not None and low_hr > 0 and rec.get("resting_hr") is None:
            rec["resting_hr"] = low_hr

    # 3. Body Battery daily reports
    for item in body_battery_items or []:
        if not isinstance(item, dict):
            continue
        day = _valid_date(item.get("date") or item.get("calendarDate"))
        if not day:
            continue
        rec = _slot(day)
        raw_by_day[day]["body_battery"] = item
        bb_peak = _to_float(item.get("highest") or item.get("bodyBatteryHighestValue"))
        if bb_peak is None:
            arr = item.get("bodyBatteryValuesArray") or item.get("bodyBatteryValues")
            if isinstance(arr, list):
                vals = [
                    _to_float(pt[1])
                    for pt in arr
                    if isinstance(pt, (list, tuple)) and len(pt) >= 2
                ]
                valid_vals = [v for v in vals if v is not None and v > 0]
                if valid_vals:
                    bb_peak = max(valid_vals)
        if bb_peak is None:
            bb_peak = _to_float(item.get("charged"))
        if bb_peak is not None and bb_peak > 0:
            rec["readiness"] = bb_peak

    # 4. Daily user summaries (supports both flat legacy and nested v2/dailysummaries)
    for item in daily_summary_items or []:
        if not isinstance(item, dict):
            continue
        day = _valid_date(item.get("calendarDate") or item.get("date"))
        if not day:
            continue
        rec = _slot(day)
        raw_by_day[day]["summary"] = item
        hr_obj = item.get("heartRate") if isinstance(item.get("heartRate"), dict) else {}
        rhr = _to_float(
            hr_obj.get("restingValue")
            or item.get("restingHeartRate")
            or item.get("restingHeartRateInBeatsPerMinute")
            or hr_obj.get("minValue")
            or item.get("minHeartRate")
        )
        if rhr is not None and rhr > 0:
            rec["resting_hr"] = rhr

        mov_obj = item.get("movement") if isinstance(item.get("movement"), dict) else {}
        steps_obj = mov_obj.get("steps") if isinstance(mov_obj.get("steps"), dict) else {}
        steps = _to_int(steps_obj.get("value") or item.get("totalSteps") or item.get("steps"))
        if steps is not None and steps >= 0:
            rec["steps"] = steps
        step_goal = _to_int(steps_obj.get("goal") or item.get("dailyStepGoal") or item.get("stepGoal"))
        if step_goal is not None and step_goal > 0:
            rec["step_goal"] = step_goal

        im_obj = item.get("intensityMinutes") if isinstance(item.get("intensityMinutes"), dict) else {}
        mod_mins = _to_int(im_obj.get("moderate") if im_obj else item.get("moderateIntensityMinutes"))
        if mod_mins is not None and mod_mins >= 0:
            rec["moderate_intensity_mins"] = mod_mins
        vig_mins = _to_int(im_obj.get("vigorous") if im_obj else item.get("vigorousIntensityMinutes"))
        if vig_mins is not None and vig_mins >= 0:
            rec["vigorous_intensity_mins"] = vig_mins

        stress_obj = item.get("stress") if isinstance(item.get("stress"), dict) else {}
        stress = _to_int(
            stress_obj.get("avgLevel")
            or item.get("averageStressLevel")
            or item.get("overallStressLevel")
        )
        if stress is not None and stress > 0:
            rec["stress"] = stress

        bb_obj = item.get("bodyBattery") if isinstance(item.get("bodyBattery"), dict) else {}
        bb_high = _to_float(
            bb_obj.get("maxValue")
            or item.get("bodyBatteryHighestValue")
            or bb_obj.get("latestValue")
            or item.get("bodyBatteryMostRecentValue")
        )
        if bb_high is not None and bb_high > 0 and rec.get("readiness") is None:
            rec["readiness"] = bb_high

        spo2 = _to_float(item.get("averageSpo2") or item.get("averageSpO2"))
        if spo2 is not None and spo2 > 0 and rec.get("sp_o2") is None:
            rec["sp_o2"] = spo2
        resp = _to_float(item.get("avgWakingRespirationValue") or item.get("averageRespiration"))
        if resp is not None and resp > 0 and rec.get("respiration") is None:
            rec["respiration"] = resp

    # 5. Stress daily stats
    for item in stress_items or []:
        if not isinstance(item, dict):
            continue
        day = _valid_date(item.get("calendarDate") or item.get("date"))
        if not day:
            continue
        rec = _slot(day)
        raw_by_day[day]["stress"] = item
        vals_obj = item.get("values") if isinstance(item.get("values"), dict) else {}
        stress = _to_int(
            vals_obj.get("overallStressLevel")
            or vals_obj.get("averageStressLevel")
            or item.get("overallStressLevel")
            or item.get("averageStressLevel")
            or item.get("value")
        )
        if stress is not None and stress > 0 and rec.get("stress") is None:
            rec["stress"] = stress

    # 6. Steps daily stats
    for item in steps_items or []:
        if not isinstance(item, dict):
            continue
        day = _valid_date(item.get("calendarDate") or item.get("date"))
        if not day:
            continue
        rec = _slot(day)
        raw_by_day[day]["steps"] = item
        steps = _to_int(item.get("totalSteps") or item.get("steps") or item.get("value"))
        if steps is not None and steps >= 0 and rec.get("steps") is None:
            rec["steps"] = steps
        step_goal = _to_int(item.get("stepGoal") or item.get("dailyStepGoal"))
        if step_goal is not None and step_goal > 0 and rec.get("step_goal") is None:
            rec["step_goal"] = step_goal

    # 7. VO2 Max (metrics-service/metrics/maxmet/daily)
    for item in vo2max_items or []:
        if not isinstance(item, dict):
            continue
        gen = item.get("generic") if isinstance(item.get("generic"), dict) else None
        cyc = item.get("cycling") if isinstance(item.get("cycling"), dict) else None
        day = _valid_date(
            (gen.get("calendarDate") if gen else None)
            or (cyc.get("calendarDate") if cyc else None)
            or item.get("calendarDate")
            or item.get("date")
        )
        if not day:
            continue
        rec = _slot(day)
        raw_by_day[day]["vo2max"] = item
        v_gen = _to_float(
            (gen.get("vo2MaxPreciseValue") if gen else None)
            or (gen.get("vo2MaxValue") if gen else None)
            or item.get("vo2MaxPreciseValue")
            or item.get("vo2MaxValue")
        )
        if v_gen is not None and v_gen > 0:
            rec["vo2_max"] = round(v_gen, 1)
        v_cyc = _to_float(
            (cyc.get("vo2MaxPreciseValue") if cyc else None)
            or (cyc.get("vo2MaxValue") if cyc else None)
        )
        if v_cyc is not None and v_cyc > 0:
            rec["vo2_max_cycling"] = round(v_cyc, 1)

    results: list[dict[str, Any]] = []
    for day in sorted(by_day.keys()):
        rec = by_day[day]
        if any(rec.get(k) is not None for k in _HEALTH_METRIC_KEYS):
            rec["raw_json"] = json.dumps(raw_by_day.get(day) or {}, ensure_ascii=False)
            results.append(rec)
    return results


def _extract_list(payload: Any, *candidate_keys: str) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in candidate_keys:
            val = payload.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
        # Some Garmin endpoints return a single daily summary object
        if payload.get("calendarDate") or payload.get("date"):
            return [payload]
    return []


class GarminPersonalClient:
    """Official Garmin Connect Personal API client (Health & Recovery)."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        api_key: str | None = None,
        base_url: str = GARMIN_PERSONAL_API_BASE,
        timeout: float = 20.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        resolved_key = (
            api_key.strip()
            if isinstance(api_key, str) and api_key.strip()
            else (settings.garmin_api_key.strip() if settings and settings.garmin_api_key else "")
        )
        if not resolved_key:
            raise GarminAPIError(
                "Missing Garmin Connect Personal API Key. Configure it in Settings → Integrations.",
                status_code=400,
            )
        self.api_key = resolved_key
        self.base_url = base_url.rstrip("/")
        self._bearer_token: str | None = None
        self._token_expires_at: float = 0.0
        self._owns_client = http_client is None
        self._http = http_client or httpx.Client(
            headers={"Accept": "application/json", "User-Agent": f"PeakPulse/{APP_VERSION}"},
            timeout=timeout,
            follow_redirects=True,
        )

    def close(self) -> None:
        if self._owns_client:
            self._http.close()

    def __enter__(self) -> GarminPersonalClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _ensure_bearer_token(self, *, force_refresh: bool = False) -> str:
        now = time.time()
        if not force_refresh and self._bearer_token and now < (self._token_expires_at - 120):
            return self._bearer_token

        url = f"{self.base_url}{GARMIN_TOKEN_PATH}"
        try:
            resp = self._http.post(
                url,
                headers={
                    "Authorization": f"ApiKey {self.api_key}",
                    "Accept": "text/plain, application/json",
                },
            )
        except httpx.HTTPError as exc:
            raise GarminAPIError(
                f"Could not reach Garmin Connect Personal API: {exc}", status_code=502
            ) from exc

        if resp.status_code in (401, 403):
            raise GarminAPIError(
                "Garmin Connect rejected the Personal API Key (401/403). "
                "Verify the key or generate a new one in Garmin Connect → Settings → Personal API Key.",
                status_code=resp.status_code,
            )
        if resp.status_code >= 400:
            detail = resp.text.strip()[:200] or f"HTTP {resp.status_code}"
            raise GarminAPIError(
                f"Garmin token exchange failed ({resp.status_code}): {detail}",
                status_code=resp.status_code,
            )

        raw_text = resp.text.strip()
        token: str | None = None
        if raw_text.startswith("{"):
            try:
                parsed = json.loads(raw_text)
                if isinstance(parsed, dict):
                    token = str(
                        parsed.get("access_token")
                        or parsed.get("token")
                        or parsed.get("jwt")
                        or ""
                    ).strip()
            except ValueError:
                token = None
        else:
            token = raw_text.strip('"')

        if not token:
            raise GarminAPIError("Garmin token endpoint returned an empty token.", status_code=502)

        self._bearer_token = token
        jwt_exp = _parse_jwt_exp(token)
        self._token_expires_at = float(jwt_exp) if jwt_exp else (now + 23 * 3600)
        return token

    def _get_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        allow_404: bool = False,
    ) -> Any:
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        last_exc: Exception | None = None
        for attempt in range(3):
            token = self._ensure_bearer_token(force_refresh=(attempt > 0))
            try:
                resp = self._http.get(
                    url,
                    params=params,
                    headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                )
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt < 2:
                    time.sleep(0.6 * (attempt + 1))
                    continue
                raise GarminAPIError(
                    f"Could not reach Garmin Connect Personal API: {exc}", status_code=502
                ) from exc

            if resp.status_code == 401 and attempt == 0:
                self._bearer_token = None
                continue

            if resp.status_code == 429 and attempt < 2:
                retry_after = _to_float(resp.headers.get("Retry-After")) or 2.0
                time.sleep(min(max(retry_after, 0.5), 10.0))
                continue

            if resp.status_code >= 500 and attempt < 2:
                time.sleep(0.8 * (attempt + 1))
                continue

            if resp.status_code == 204 or (allow_404 and resp.status_code in (400, 404)):
                return None

            if resp.status_code in (401, 403):
                raise GarminAPIError(
                    "Garmin Connect authorization failed (401/403). Check your Personal API Key.",
                    status_code=resp.status_code,
                )

            if resp.status_code >= 400:
                detail = resp.text.strip()[:200] or f"HTTP {resp.status_code}"
                raise GarminAPIError(
                    f"Garmin Personal API error ({resp.status_code}): {detail}",
                    status_code=resp.status_code,
                )

            if not resp.text.strip():
                return None
            try:
                return resp.json()
            except ValueError as exc:
                raise GarminAPIError("Garmin returned invalid JSON.", status_code=502) from exc

        raise GarminAPIError(f"Garmin request failed: {last_exc}", status_code=502)

    def test_connection(self) -> dict[str, Any]:
        """Verify the Personal API Key by exchanging it for a Bearer JWT."""
        token = self._ensure_bearer_token(force_refresh=True)
        exp = _parse_jwt_exp(token)
        return {
            "authenticated": True,
            "token_expires_at": exp,
        }

    def fetch_health_range(self, start_date: date, end_date: date) -> list[dict[str, Any]]:
        """Fetch and merge HRV, Sleep, Body Battery, Resting HR, Stress & Steps for a date window."""
        s = start_date.isoformat()
        e = end_date.isoformat()

        hrv_raw = self._get_json(f"/hrv-service/hrv/daily/{s}/{e}", allow_404=True)
        sleep_raw = self._get_json(
            "/sleep-service/sleep/dailySleepSummariesByDate",
            params={"startDate": s, "endDate": e},
            allow_404=True,
        )
        bb_raw = self._get_json(
            "/wellness-service/wellness/bodyBattery/reports/daily",
            params={"startDate": s, "endDate": e},
            allow_404=True,
        )
        summary_raw = self._get_json(
            "/usersummary-service/v2/dailysummaries",
            params={"startDate": s, "endDate": e},
            allow_404=True,
        )
        stress_raw = self._get_json(
            f"/usersummary-service/stats/stress/daily/{s}/{e}", allow_404=True
        )
        steps_raw = self._get_json(
            f"/usersummary-service/stats/steps/daily/{s}/{e}", allow_404=True
        )
        vo2_raw = self._get_json(
            f"/metrics-service/metrics/maxmet/daily/{s}/{e}", allow_404=True
        )

        return merge_garmin_health_payloads(
            hrv_items=_extract_list(hrv_raw, "hrvSummaries", "items", "data"),
            sleep_items=_extract_list(sleep_raw, "dailySleepDTOs", "sleepSummaries", "items", "data"),
            body_battery_items=_extract_list(bb_raw, "bodyBatteryReports", "items", "data"),
            daily_summary_items=_extract_list(summary_raw, "dailySummaries", "items", "data"),
            stress_items=_extract_list(stress_raw, "stressValues", "items", "data"),
            steps_items=_extract_list(steps_raw, "values", "items", "data"),
            vo2max_items=_extract_list(vo2_raw, "items", "data"),
        )

    def fetch_vo2max_range(self, start_date: date, end_date: date) -> list[dict[str, Any]]:
        """Fetch daily VO2 Max estimates across up to 1 year in a single call."""
        vo2_raw = self._get_json(
            f"/metrics-service/metrics/maxmet/daily/{start_date.isoformat()}/{end_date.isoformat()}",
            allow_404=True,
        )
        return merge_garmin_health_payloads(vo2max_items=_extract_list(vo2_raw, "items", "data"))

    def iter_health_chunks(
        self,
        *,
        oldest_date: date,
        newest_date: date,
        chunk_days: int = 28,
        max_empty_chunks: int | None = None,
    ) -> Iterator[tuple[date, date, list[dict[str, Any]]]]:
        """Yield (chunk_start, chunk_end, records) walking backwards in 28-day Garmin-safe windows."""
        cursor_end = newest_date
        empty_streak = 0
        while cursor_end >= oldest_date:
            cursor_start = max(oldest_date, cursor_end - timedelta(days=chunk_days - 1))
            records = self.fetch_health_range(cursor_start, cursor_end)
            yield cursor_start, cursor_end, records

            if records:
                empty_streak = 0
            else:
                empty_streak += 1
                if max_empty_chunks is not None and empty_streak >= max_empty_chunks:
                    break

            cursor_end = cursor_start - timedelta(days=1)
