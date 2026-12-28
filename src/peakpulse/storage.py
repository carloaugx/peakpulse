from __future__ import annotations

import calendar
import json
import math
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

_DB_INIT_LOCK = threading.Lock()
_INITIALIZED_DBS: set[Path] = set()
_PARQUET_SIZE_CACHE: dict[Path, tuple[float, int]] = {}
_PHOTOS_SIZE_CACHE: dict[Path, tuple[float, int]] = {}
_POLYLINE_CACHE: dict[int, list[list[float]]] = {}
_HR_ZONES_CACHE: dict[tuple[int, int], tuple[int, int, int, int, int]] = {}
_BEST_EFFORTS_CACHE: dict[tuple[int, str], list[dict[str, Any]]] = {}

_CANONICAL_EFFORT_ORDER: list[tuple[str, float]] = [
    ("400m", 400.0),
    ("1/2 mile", 804.672),
    ("1K", 1000.0),
    ("1 mile", 1609.344),
    ("2 mile", 3218.688),
    ("5K", 5000.0),
    ("10K", 10000.0),
    ("15K", 15000.0),
    ("10 mile", 16093.44),
    ("20K", 20000.0),
    ("Half-Marathon", 21097.5),
    ("30K", 30000.0),
    ("Marathon", 42195.0),
    ("50K", 50000.0),
]
_CANONICAL_EFFORT_MAP: dict[str, tuple[str, float]] = {
    name.lower().replace("-", " ").strip(): (name, dist)
    for name, dist in _CANONICAL_EFFORT_ORDER
}
_CANONICAL_EFFORT_MAP.update(
    {
        "1k": ("1K", 1000.0),
        "1 km": ("1K", 1000.0),
        "5k": ("5K", 5000.0),
        "5 km": ("5K", 5000.0),
        "10k": ("10K", 10000.0),
        "10 km": ("10K", 10000.0),
        "15k": ("15K", 15000.0),
        "20k": ("20K", 20000.0),
        "half marathon": ("Half-Marathon", 21097.5),
        "30k": ("30K", 30000.0),
        "50k": ("50K", 50000.0),
    }
)

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS activities (
    id INTEGER PRIMARY KEY,
    name TEXT,
    sport_type TEXT,
    type TEXT,
    start_date TEXT,
    start_date_local TEXT,
    start_epoch INTEGER,
    timezone TEXT,
    distance REAL,
    moving_time INTEGER,
    elapsed_time INTEGER,
    total_elevation_gain REAL,
    elev_high REAL,
    elev_low REAL,
    average_speed REAL,
    max_speed REAL,
    average_heartrate REAL,
    max_heartrate REAL,
    average_cadence REAL,
    average_watts REAL,
    weighted_average_watts REAL,
    max_watts REAL,
    kilojoules REAL,
    calories REAL,
    suffer_score REAL,
    average_temp REAL,
    gear_id TEXT,
    device_name TEXT,
    commute INTEGER,
    trainer INTEGER,
    manual INTEGER,
    private INTEGER,
    workout_type INTEGER,
    description TEXT,
    start_lat REAL,
    start_lng REAL,
    end_lat REAL,
    end_lng REAL,
    map_summary_polyline TEXT,
    map_polyline TEXT,
    raw_summary_json TEXT,
    raw_detail_json TEXT,
    detail_synced_at TEXT,
    streams_synced_at TEXT,
    streams_path TEXT,
    streams_point_count INTEGER,
    total_photo_count INTEGER,
    photos_synced_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_activities_start_epoch ON activities(start_epoch);
CREATE INDEX IF NOT EXISTS idx_activities_start_date_local ON activities(start_date_local);
CREATE INDEX IF NOT EXISTS idx_activities_sport_type ON activities(sport_type);
CREATE INDEX IF NOT EXISTS idx_activities_distance ON activities(distance);
CREATE INDEX IF NOT EXISTS idx_activities_workout_type ON activities(workout_type);
CREATE INDEX IF NOT EXISTS idx_activities_detail_synced ON activities(detail_synced_at);
CREATE INDEX IF NOT EXISTS idx_activities_streams_synced ON activities(streams_synced_at);

CREATE TABLE IF NOT EXISTS laps (
    activity_id INTEGER NOT NULL,
    lap_index INTEGER NOT NULL,
    id INTEGER,
    name TEXT,
    start_date TEXT,
    elapsed_time INTEGER,
    moving_time INTEGER,
    distance REAL,
    average_speed REAL,
    max_speed REAL,
    average_heartrate REAL,
    max_heartrate REAL,
    average_cadence REAL,
    average_watts REAL,
    total_elevation_gain REAL,
    pace_zone INTEGER,
    raw_json TEXT,
    PRIMARY KEY (activity_id, lap_index),
    FOREIGN KEY (activity_id) REFERENCES activities(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS splits_metric (
    activity_id INTEGER NOT NULL,
    split INTEGER NOT NULL,
    distance REAL,
    elapsed_time INTEGER,
    moving_time INTEGER,
    elevation_difference REAL,
    average_speed REAL,
    average_heartrate REAL,
    pace_zone INTEGER,
    PRIMARY KEY (activity_id, split),
    FOREIGN KEY (activity_id) REFERENCES activities(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS gear (
    id TEXT PRIMARY KEY,
    name TEXT,
    primary_gear INTEGER,
    distance REAL,
    raw_json TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS place_cache (
    cell_key TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS coach_insights (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sport TEXT NOT NULL,
    language TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    goal TEXT,
    generated_at TEXT NOT NULL,
    latest_activity_epoch INTEGER,
    latest_activity_date TEXT,
    data_summary_json TEXT NOT NULL,
    report_json TEXT NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER
);

CREATE INDEX IF NOT EXISTS idx_coach_insights_sport_generated
    ON coach_insights(sport, generated_at DESC);

CREATE TABLE IF NOT EXISTS coach_goals (
    sport TEXT PRIMARY KEY,
    goal TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS activity_photos (
    unique_id TEXT PRIMARY KEY,
    activity_id INTEGER NOT NULL,
    caption TEXT,
    created_at TEXT,
    created_at_local TEXT,
    source INTEGER,
    is_primary INTEGER DEFAULT 0,
    media_type INTEGER DEFAULT 1,
    lat REAL,
    lng REAL,
    source_url TEXT,
    local_path TEXT,
    file_size INTEGER,
    raw_json TEXT,
    downloaded_at TEXT,
    FOREIGN KEY (activity_id) REFERENCES activities(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_activity_photos_activity ON activity_photos(activity_id);
CREATE INDEX IF NOT EXISTS idx_activity_photos_created ON activity_photos(created_at_local);

CREATE TABLE IF NOT EXISTS wellness_daily (
    date TEXT PRIMARY KEY,
    source TEXT NOT NULL DEFAULT 'garmin',
    resting_hr REAL,
    hrv REAL,
    hrv_sdnn REAL,
    sleep_secs INTEGER,
    sleep_deep_secs INTEGER,
    sleep_rem_secs INTEGER,
    sleep_light_secs INTEGER,
    sleep_awake_secs INTEGER,
    sleep_score REAL,
    sleep_quality INTEGER,
    readiness REAL,
    stress INTEGER,
    fatigue INTEGER,
    soreness INTEGER,
    mood INTEGER,
    weight REAL,
    steps INTEGER,
    step_goal INTEGER,
    moderate_intensity_mins INTEGER,
    vigorous_intensity_mins INTEGER,
    ctl REAL,
    atl REAL,
    ramp_rate REAL,
    sp_o2 REAL,
    respiration REAL,
    vo2_max REAL,
    vo2_max_cycling REAL,
    raw_json TEXT,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_wellness_daily_date ON wellness_daily(date);

CREATE TABLE IF NOT EXISTS coach_chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    context_key TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    provider TEXT,
    model TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_coach_chat_context_id
    ON coach_chat_messages(context_key, id ASC);
"""

STREAM_SCHEMA = pa.schema(
    [
        ("activity_id", pa.int64()),
        ("time", pa.int32()),
        ("distance", pa.float32()),
        ("lat", pa.float64()),
        ("lng", pa.float64()),
        ("altitude", pa.float32()),
        ("velocity_smooth", pa.float32()),
        ("heartrate", pa.int16()),
        ("cadence", pa.int16()),
        ("watts", pa.int16()),
        ("temp", pa.int16()),
        ("moving", pa.bool_()),
        ("grade_smooth", pa.float32()),
    ]
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso_epoch(value: str | None) -> int | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return int(dt.timestamp())


def _split_latlng(pair: Any) -> tuple[float | None, float | None]:
    if isinstance(pair, (list, tuple)) and len(pair) == 2:
        return float(pair[0]), float(pair[1])
    return None, None


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    earth_radius_km = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlng / 2) ** 2
    )
    return 2 * earth_radius_km * math.asin(min(1.0, math.sqrt(a)))


def _decode_polyline(encoded: str) -> list[list[float]]:
    coords: list[list[float]] = []
    idx = 0
    lat = 0
    lng = 0
    length = len(encoded)
    while idx < length:
        shift = 0
        result = 0
        while idx < length:
            b = ord(encoded[idx]) - 63
            idx += 1
            result |= (b & 0x1F) << shift
            shift += 5
            if b < 0x20:
                break
        lat += ~(result >> 1) if (result & 1) else (result >> 1)

        shift = 0
        result = 0
        while idx < length:
            b = ord(encoded[idx]) - 63
            idx += 1
            result |= (b & 0x1F) << shift
            shift += 5
            if b < 0x20:
                break
        lng += ~(result >> 1) if (result & 1) else (result >> 1)
        coords.append([round(lat / 1e5, 5), round(lng / 1e5, 5)])
    return coords


class Storage:
    def __init__(self, db_path: Path, streams_dir: Path, photos_dir: Path | None = None) -> None:
        self.db_path = db_path
        self.streams_dir = streams_dir
        self.photos_dir = photos_dir or (self.db_path.parent / "photos")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.streams_dir.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, timeout=10.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self.conn.execute("PRAGMA synchronous = NORMAL;")
        self.conn.execute("PRAGMA temp_store = MEMORY;")
        self.conn.execute("PRAGMA busy_timeout = 5000;")

        resolved_db = self.db_path.resolve()
        with _DB_INIT_LOCK:
            if resolved_db not in _INITIALIZED_DBS or not resolved_db.exists() or resolved_db.stat().st_size == 0:
                self.conn.executescript(SCHEMA_SQL)
                self._run_migrations()
                _INITIALIZED_DBS.add(resolved_db)

    def _run_migrations(self) -> None:
        cols = {
            r["name"]
            for r in self.conn.execute("PRAGMA table_info(activities)").fetchall()
        }
        if "workout_type" not in cols:
            self.conn.execute("ALTER TABLE activities ADD COLUMN workout_type INTEGER")
            self.conn.execute(
                """
                UPDATE activities
                SET workout_type = CAST(json_extract(raw_summary_json, '$.workout_type') AS INTEGER)
                WHERE raw_summary_json IS NOT NULL
                """
            )
            self.conn.commit()

        if "total_photo_count" not in cols:
            self.conn.execute("ALTER TABLE activities ADD COLUMN total_photo_count INTEGER")
            self.conn.execute(
                """
                UPDATE activities
                SET total_photo_count = COALESCE(
                    CAST(json_extract(raw_detail_json, '$.total_photo_count') AS INTEGER),
                    CAST(json_extract(raw_summary_json, '$.total_photo_count') AS INTEGER),
                    0
                )
                WHERE raw_detail_json IS NOT NULL OR raw_summary_json IS NOT NULL
                """
            )
            self.conn.commit()

        if "photos_synced_at" not in cols:
            self.conn.execute("ALTER TABLE activities ADD COLUMN photos_synced_at TEXT")
            self.conn.commit()
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_activities_photos_synced ON activities(photos_synced_at)"
        )
        self.conn.commit()

        # Invalidate older place_cache entries once (v5: offshore zoom=18 + parent comune lookup)
        if self.get_sync_state("place_cache_version") != "5":
            self.conn.execute("DELETE FROM place_cache")
            self.set_sync_state("place_cache_version", "5")

        # Wellness table migrations: add vo2_max columns and re-parse nested Garmin fields once
        w_cols = {
            r["name"]
            for r in self.conn.execute("PRAGMA table_info(wellness_daily)").fetchall()
        }
        if "vo2_max" not in w_cols:
            self.conn.execute("ALTER TABLE wellness_daily ADD COLUMN vo2_max REAL")
            self.conn.commit()
        if "vo2_max_cycling" not in w_cols:
            self.conn.execute("ALTER TABLE wellness_daily ADD COLUMN vo2_max_cycling REAL")
            self.conn.commit()
        if "step_goal" not in w_cols:
            self.conn.execute("ALTER TABLE wellness_daily ADD COLUMN step_goal INTEGER")
            self.conn.commit()
        for col_name in (
            "sleep_deep_secs",
            "sleep_rem_secs",
            "sleep_light_secs",
            "sleep_awake_secs",
            "moderate_intensity_mins",
            "vigorous_intensity_mins",
        ):
            if col_name not in w_cols:
                self.conn.execute(f"ALTER TABLE wellness_daily ADD COLUMN {col_name} INTEGER")
                self.conn.commit()

        if self.get_sync_state("garmin_health_reparse_v5") != "true":
            rows = self.conn.execute(
                "SELECT date, raw_json FROM wellness_daily WHERE source = 'garmin' AND raw_json IS NOT NULL"
            ).fetchall()
            if rows:
                from peakpulse.garmin_client import merge_garmin_health_payloads

                for r in rows:
                    try:
                        raw = json.loads(r["raw_json"])
                    except Exception:
                        continue
                    if not isinstance(raw, dict):
                        continue
                    reparsed = merge_garmin_health_payloads(
                        hrv_items=[raw["hrv"]] if isinstance(raw.get("hrv"), dict) else None,
                        sleep_items=[raw["sleep"]] if isinstance(raw.get("sleep"), dict) else None,
                        body_battery_items=[raw["body_battery"]] if isinstance(raw.get("body_battery"), dict) else None,
                        daily_summary_items=[raw["summary"]] if isinstance(raw.get("summary"), dict) else None,
                        stress_items=[raw["stress"]] if isinstance(raw.get("stress"), dict) else None,
                        steps_items=[raw["steps"]] if isinstance(raw.get("steps"), dict) else None,
                        vo2max_items=[raw["vo2max"]] if isinstance(raw.get("vo2max"), dict) else None,
                    )
                    if reparsed:
                        item = reparsed[0]
                        self.conn.execute(
                            """
                            UPDATE wellness_daily
                            SET resting_hr = COALESCE(?, resting_hr),
                                stress = COALESCE(?, stress),
                                readiness = COALESCE(?, readiness),
                                step_goal = COALESCE(?, step_goal),
                                sleep_deep_secs = COALESCE(?, sleep_deep_secs),
                                sleep_rem_secs = COALESCE(?, sleep_rem_secs),
                                sleep_light_secs = COALESCE(?, sleep_light_secs),
                                sleep_awake_secs = COALESCE(?, sleep_awake_secs),
                                moderate_intensity_mins = COALESCE(?, moderate_intensity_mins),
                                vigorous_intensity_mins = COALESCE(?, vigorous_intensity_mins),
                                vo2_max = COALESCE(?, vo2_max),
                                vo2_max_cycling = COALESCE(?, vo2_max_cycling)
                            WHERE date = ?
                            """,
                            (
                                item.get("resting_hr"),
                                item.get("stress"),
                                item.get("readiness"),
                                item.get("step_goal"),
                                item.get("sleep_deep_secs"),
                                item.get("sleep_rem_secs"),
                                item.get("sleep_light_secs"),
                                item.get("sleep_awake_secs"),
                                item.get("moderate_intensity_mins"),
                                item.get("vigorous_intensity_mins"),
                                item.get("vo2_max"),
                                item.get("vo2_max_cycling"),
                                r["date"],
                            ),
                        )
                self.conn.commit()
            self.set_sync_state("garmin_health_reparse_v5", "true")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Storage:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def get_latest_activity_epoch(self) -> int | None:
        row = self.conn.execute(
            "SELECT MAX(start_epoch) AS max_epoch FROM activities"
        ).fetchone()
        return int(row["max_epoch"]) if row and row["max_epoch"] is not None else None

    def set_sync_state(self, key: str, value: str) -> None:
        self.conn.execute(
            """
            INSERT INTO sync_state (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (key, value, _utc_now_iso()),
        )
        self.conn.commit()

    def get_sync_state(self, key: str) -> str | None:
        row = self.conn.execute(
            "SELECT value FROM sync_state WHERE key = ?", (key,)
        ).fetchone()
        return str(row["value"]) if row else None

    @staticmethod
    def place_cell_key(lat: float, lng: float) -> str:
        return f"{round(lat, 2):.2f},{round(lng, 2):.2f}"

    def get_cached_place_label(self, lat: float, lng: float) -> str | None:
        key = self.place_cell_key(lat, lng)
        row = self.conn.execute(
            "SELECT label FROM place_cache WHERE cell_key = ?", (key,)
        ).fetchone()
        return str(row["label"]) if row else None

    def set_cached_place_label(self, lat: float, lng: float, label: str) -> None:
        key = self.place_cell_key(lat, lng)
        self.conn.execute(
            """
            INSERT INTO place_cache (cell_key, label, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(cell_key) DO UPDATE SET
                label = excluded.label,
                updated_at = excluded.updated_at
            """,
            (key, label, _utc_now_iso()),
        )
        self.conn.commit()

    def _load_place_lookup(self) -> tuple[dict[str, str], list[tuple[float, float, str]]]:
        exact: dict[str, str] = {}
        points: list[tuple[float, float, str]] = []
        for r in self.conn.execute("SELECT cell_key, label FROM place_cache").fetchall():
            key = str(r["cell_key"])
            label = str(r["label"])
            exact[key] = label
            try:
                lat_s, lng_s = key.split(",", 1)
                points.append((float(lat_s), float(lng_s), label))
            except ValueError:
                continue
        return exact, points

    def _match_place_label(
        self,
        lat: float | None,
        lng: float | None,
        exact: dict[str, str],
        points: list[tuple[float, float, str]],
        max_km: float = 1.5,
    ) -> str | None:
        if lat is None or lng is None:
            return None
        key = self.place_cell_key(lat, lng)
        if key in exact:
            return exact[key]
        best_label: str | None = None
        best_d2 = float("inf")
        # Only match very close cached cells (~1.5 km) so neighboring towns never bleed into each other
        for p_lat, p_lng, label in points:
            if abs(lat - p_lat) > 0.02 or abs(lng - p_lng) > 0.03:
                continue
            dlat = (lat - p_lat) * 111.0
            dlng = (lng - p_lng) * 111.0 * math.cos(math.radians(lat))
            d2 = dlat * dlat + dlng * dlng
            if d2 <= max_km * max_km and d2 < best_d2:
                best_d2 = d2
                best_label = label
        return best_label

    @staticmethod
    def _city_from_label(label: str | None) -> str | None:
        if not label:
            return None
        return label.split(",")[0].strip() or label

    def upsert_activity_summary(self, activity: dict[str, Any], *, commit: bool = True) -> bool:
        """Insert or update an activity from Strava's summary endpoint.

        Returns True if the activity was newly inserted, False if updated.
        """
        activity_id = int(activity["id"])
        existed = (
            self.conn.execute(
                "SELECT 1 FROM activities WHERE id = ?", (activity_id,)
            ).fetchone()
            is not None
        )

        start_lat, start_lng = _split_latlng(activity.get("start_latlng"))
        end_lat, end_lng = _split_latlng(activity.get("end_latlng"))
        activity_map = activity.get("map") or {}
        now = _utc_now_iso()

        self.conn.execute(
            """
            INSERT INTO activities (
                id, name, sport_type, type, start_date, start_date_local, start_epoch,
                timezone, distance, moving_time, elapsed_time, total_elevation_gain,
                elev_high, elev_low, average_speed, max_speed,
                average_heartrate, max_heartrate, average_cadence,
                average_watts, weighted_average_watts, max_watts,
                kilojoules, suffer_score, average_temp, gear_id,
                commute, trainer, manual, private, workout_type,
                start_lat, start_lng, end_lat, end_lng,
                map_summary_polyline, raw_summary_json, total_photo_count, updated_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?
            )
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                sport_type = excluded.sport_type,
                type = excluded.type,
                start_date = excluded.start_date,
                start_date_local = excluded.start_date_local,
                start_epoch = excluded.start_epoch,
                timezone = excluded.timezone,
                distance = excluded.distance,
                moving_time = excluded.moving_time,
                elapsed_time = excluded.elapsed_time,
                total_elevation_gain = excluded.total_elevation_gain,
                elev_high = excluded.elev_high,
                elev_low = excluded.elev_low,
                average_speed = excluded.average_speed,
                max_speed = excluded.max_speed,
                average_heartrate = excluded.average_heartrate,
                max_heartrate = excluded.max_heartrate,
                average_cadence = excluded.average_cadence,
                average_watts = excluded.average_watts,
                weighted_average_watts = excluded.weighted_average_watts,
                max_watts = excluded.max_watts,
                kilojoules = excluded.kilojoules,
                suffer_score = excluded.suffer_score,
                average_temp = excluded.average_temp,
                gear_id = COALESCE(excluded.gear_id, activities.gear_id),
                commute = excluded.commute,
                trainer = excluded.trainer,
                manual = excluded.manual,
                private = excluded.private,
                workout_type = COALESCE(excluded.workout_type, activities.workout_type),
                start_lat = excluded.start_lat,
                start_lng = excluded.start_lng,
                end_lat = excluded.end_lat,
                end_lng = excluded.end_lng,
                map_summary_polyline = excluded.map_summary_polyline,
                raw_summary_json = excluded.raw_summary_json,
                total_photo_count = COALESCE(excluded.total_photo_count, activities.total_photo_count),
                photos_synced_at = CASE
                    WHEN COALESCE(excluded.total_photo_count, 0) > COALESCE(activities.total_photo_count, 0)
                    THEN NULL
                    ELSE activities.photos_synced_at
                END,
                updated_at = excluded.updated_at
            """,
            (
                activity_id,
                activity.get("name"),
                activity.get("sport_type") or activity.get("type"),
                activity.get("type"),
                activity.get("start_date"),
                activity.get("start_date_local"),
                _parse_iso_epoch(activity.get("start_date")),
                activity.get("timezone"),
                activity.get("distance"),
                activity.get("moving_time"),
                activity.get("elapsed_time"),
                activity.get("total_elevation_gain"),
                activity.get("elev_high"),
                activity.get("elev_low"),
                activity.get("average_speed"),
                activity.get("max_speed"),
                activity.get("average_heartrate"),
                activity.get("max_heartrate"),
                activity.get("average_cadence"),
                activity.get("average_watts"),
                activity.get("weighted_average_watts"),
                activity.get("max_watts"),
                activity.get("kilojoules"),
                activity.get("suffer_score"),
                activity.get("average_temp"),
                activity.get("gear_id"),
                int(bool(activity.get("commute"))),
                int(bool(activity.get("trainer"))),
                int(bool(activity.get("manual"))),
                int(bool(activity.get("private"))),
                activity.get("workout_type"),
                start_lat,
                start_lng,
                end_lat,
                end_lng,
                activity_map.get("summary_polyline"),
                json.dumps(activity, ensure_ascii=False),
                activity.get("total_photo_count"),
                now,
            ),
        )
        if commit:
            self.conn.commit()
        return not existed

    def upsert_activity_detail(self, activity: dict[str, Any]) -> None:
        """Save detailed activity metadata, laps, metric splits, and gear."""
        activity_id = int(activity["id"])
        activity_map = activity.get("map") or {}
        now = _utc_now_iso()

        # Ensure the activity row exists even if called directly.
        self.upsert_activity_summary(activity)

        self.conn.execute(
            """
            UPDATE activities SET
                calories = ?,
                device_name = ?,
                description = ?,
                map_polyline = ?,
                raw_detail_json = ?,
                detail_synced_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                activity.get("calories"),
                activity.get("device_name"),
                activity.get("description"),
                activity_map.get("polyline"),
                json.dumps(activity, ensure_ascii=False),
                now,
                now,
                activity_id,
            ),
        )

        # Replace laps
        self.conn.execute("DELETE FROM laps WHERE activity_id = ?", (activity_id,))
        for idx, lap in enumerate(activity.get("laps") or [], start=1):
            self.conn.execute(
                """
                INSERT INTO laps (
                    activity_id, lap_index, id, name, start_date,
                    elapsed_time, moving_time, distance,
                    average_speed, max_speed, average_heartrate, max_heartrate,
                    average_cadence, average_watts, total_elevation_gain,
                    pace_zone, raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    activity_id,
                    idx,
                    lap.get("id"),
                    lap.get("name"),
                    lap.get("start_date"),
                    lap.get("elapsed_time"),
                    lap.get("moving_time"),
                    lap.get("distance"),
                    lap.get("average_speed"),
                    lap.get("max_speed"),
                    lap.get("average_heartrate"),
                    lap.get("max_heartrate"),
                    lap.get("average_cadence"),
                    lap.get("average_watts"),
                    lap.get("total_elevation_gain"),
                    lap.get("pace_zone"),
                    json.dumps(lap, ensure_ascii=False),
                ),
            )

        # Replace metric splits
        self.conn.execute(
            "DELETE FROM splits_metric WHERE activity_id = ?", (activity_id,)
        )
        for idx, split in enumerate(activity.get("splits_metric") or [], start=1):
            self.conn.execute(
                """
                INSERT INTO splits_metric (
                    activity_id, split, distance, elapsed_time, moving_time,
                    elevation_difference, average_speed, average_heartrate, pace_zone
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    activity_id,
                    idx,
                    split.get("distance"),
                    split.get("elapsed_time"),
                    split.get("moving_time"),
                    split.get("elevation_difference"),
                    split.get("average_speed"),
                    split.get("average_heartrate"),
                    split.get("pace_zone"),
                ),
            )

        # Upsert gear if present
        gear = activity.get("gear")
        if isinstance(gear, dict) and gear.get("id"):
            self.conn.execute(
                """
                INSERT INTO gear (id, name, primary_gear, distance, raw_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    primary_gear = excluded.primary_gear,
                    distance = excluded.distance,
                    raw_json = excluded.raw_json,
                    updated_at = excluded.updated_at
                """,
                (
                    str(gear["id"]),
                    gear.get("name"),
                    int(bool(gear.get("primary"))),
                    gear.get("distance"),
                    json.dumps(gear, ensure_ascii=False),
                    now,
                ),
            )

        self.conn.commit()

    def save_activity_streams(
        self,
        activity_id: int,
        start_date: str | None,
        streams: dict[str, dict[str, Any]] | None,
    ) -> tuple[Path | None, int]:
        """Write per-second streams to Parquet (ZSTD) and mark activity synced."""
        now = _utc_now_iso()
        if not streams:
            self.conn.execute(
                """
                UPDATE activities
                SET streams_synced_at = ?, streams_path = NULL, streams_point_count = 0, updated_at = ?
                WHERE id = ?
                """,
                (now, now, activity_id),
            )
            self.conn.commit()
            return None, 0

        # Determine number of points from the longest available stream
        n_points = max(
            (len(s.get("data") or []) for s in streams.values() if isinstance(s, dict)),
            default=0,
        )
        if n_points == 0:
            self.conn.execute(
                """
                UPDATE activities
                SET streams_synced_at = ?, streams_path = NULL, streams_point_count = 0, updated_at = ?
                WHERE id = ?
                """,
                (now, now, activity_id),
            )
            self.conn.commit()
            return None, 0

        def _col(key: str) -> list[Any]:
            entry = streams.get(key)
            if isinstance(entry, dict) and isinstance(entry.get("data"), list):
                data = entry["data"]
                if len(data) == n_points:
                    return data
                if len(data) < n_points:
                    return data + [None] * (n_points - len(data))
                return data[:n_points]
            return [None] * n_points

        latlng_raw = _col("latlng")
        lats = [p[0] if isinstance(p, (list, tuple)) and len(p) == 2 else None for p in latlng_raw]
        lngs = [p[1] if isinstance(p, (list, tuple)) and len(p) == 2 else None for p in latlng_raw]

        def _int_col(key: str) -> list[int | None]:
            return [int(round(v)) if v is not None else None for v in _col(key)]

        table = pa.table(
            {
                "activity_id": pa.array([activity_id] * n_points, type=pa.int64()),
                "time": pa.array(_int_col("time"), type=pa.int32()),
                "distance": pa.array(_col("distance"), type=pa.float32()),
                "lat": pa.array(lats, type=pa.float64()),
                "lng": pa.array(lngs, type=pa.float64()),
                "altitude": pa.array(_col("altitude"), type=pa.float32()),
                "velocity_smooth": pa.array(_col("velocity_smooth"), type=pa.float32()),
                "heartrate": pa.array(_int_col("heartrate"), type=pa.int16()),
                "cadence": pa.array(_int_col("cadence"), type=pa.int16()),
                "watts": pa.array(_int_col("watts"), type=pa.int16()),
                "temp": pa.array(_int_col("temp"), type=pa.int16()),
                "moving": pa.array(_col("moving"), type=pa.bool_()),
                "grade_smooth": pa.array(_col("grade_smooth"), type=pa.float32()),
            },
            schema=STREAM_SCHEMA,
        )

        year = (start_date or "unknown")[:4]
        year_dir = self.streams_dir / year
        year_dir.mkdir(parents=True, exist_ok=True)
        out_path = year_dir / f"{activity_id}.parquet"
        pq.write_table(table, out_path, compression="zstd")

        rel_path = str(out_path.relative_to(self.db_path.parent))
        self.conn.execute(
            """
            UPDATE activities
            SET streams_synced_at = ?, streams_path = ?, streams_point_count = ?, updated_at = ?
            WHERE id = ?
            """,
            (now, rel_path, n_points, now, activity_id),
        )
        self.conn.commit()
        _PARQUET_SIZE_CACHE.pop(self.streams_dir.resolve(), None)
        return out_path, n_points

    def get_activities_missing_details(self, limit: int | None = None) -> list[dict[str, Any]]:
        sql = """
            SELECT id, name, start_date
            FROM activities
            WHERE detail_synced_at IS NULL
            ORDER BY start_epoch DESC, id DESC
        """
        params: tuple[Any, ...] = ()
        if limit is not None:
            sql += " LIMIT ?"
            params = (limit,)
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def get_activities_missing_streams(self, limit: int | None = None) -> list[dict[str, Any]]:
        sql = """
            SELECT id, name, start_date, manual
            FROM activities
            WHERE streams_synced_at IS NULL
            ORDER BY start_epoch DESC, id DESC
        """
        params: tuple[Any, ...] = ()
        if limit is not None:
            sql += " LIMIT ?"
            params = (limit,)
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def get_activities_missing_photos(self, limit: int | None = None) -> list[dict[str, Any]]:
        sql = """
            SELECT id, name, start_date, start_date_local, total_photo_count, raw_detail_json
            FROM activities
            WHERE COALESCE(total_photo_count, 0) > 0
              AND photos_synced_at IS NULL
            ORDER BY start_epoch DESC, id DESC
        """
        params: tuple[Any, ...] = ()
        if limit is not None:
            sql += " LIMIT ?"
            params = (limit,)
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    @staticmethod
    def _safe_photo_id(unique_id: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9_-]", "_", str(unique_id).strip())
        return cleaned[:120] or "photo"

    @staticmethod
    def _ext_from_content_type(content_type: str | None) -> str:
        ct = (content_type or "").split(";")[0].strip().lower()
        if ct == "image/png":
            return ".png"
        if ct == "image/webp":
            return ".webp"
        if ct == "image/gif":
            return ".gif"
        return ".jpg"

    def save_photo_file(
        self,
        activity_id: int,
        start_date: str | None,
        unique_id: str,
        data: bytes,
        content_type: str | None = None,
    ) -> tuple[Path, str, int]:
        """Write downloaded photo bytes to disk and return (abs_path, rel_path, size)."""
        year = (start_date or "unknown")[:4]
        if not year.isdigit():
            year = "unknown"
        safe_id = self._safe_photo_id(unique_id)
        ext = self._ext_from_content_type(content_type)
        act_dir = self.photos_dir / year / str(activity_id)
        act_dir.mkdir(parents=True, exist_ok=True)
        out_path = act_dir / f"{safe_id}{ext}"
        tmp_path = act_dir / f".{safe_id}{ext}.tmp"
        tmp_path.write_bytes(data)
        tmp_path.replace(out_path)
        rel_path = str(out_path.relative_to(self.db_path.parent))
        _PHOTOS_SIZE_CACHE.pop(self.photos_dir.resolve(), None)
        return out_path, rel_path, len(data)

    def get_existing_photo_paths(self, activity_id: int) -> dict[str, str]:
        rows = self.conn.execute(
            """
            SELECT unique_id, local_path
            FROM activity_photos
            WHERE activity_id = ? AND local_path IS NOT NULL
            """,
            (activity_id,),
        ).fetchall()
        result: dict[str, str] = {}
        for r in rows:
            rel = str(r["local_path"])
            if (self.db_path.parent / rel).exists():
                result[str(r["unique_id"])] = rel
        return result

    def upsert_activity_photo(
        self,
        activity_id: int,
        photo: dict[str, Any],
        *,
        source_url: str | None,
        local_path: str | None,
        file_size: int | None,
        commit: bool = True,
    ) -> None:
        unique_id = str(photo.get("unique_id") or "").strip()
        if not unique_id:
            return
        lat, lng = _split_latlng(photo.get("location"))
        now = _utc_now_iso()
        self.conn.execute(
            """
            INSERT INTO activity_photos (
                unique_id, activity_id, caption, created_at, created_at_local,
                source, is_primary, media_type, lat, lng,
                source_url, local_path, file_size, raw_json, downloaded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(unique_id) DO UPDATE SET
                caption = COALESCE(excluded.caption, activity_photos.caption),
                created_at = COALESCE(excluded.created_at, activity_photos.created_at),
                created_at_local = COALESCE(excluded.created_at_local, activity_photos.created_at_local),
                source = COALESCE(excluded.source, activity_photos.source),
                is_primary = excluded.is_primary,
                media_type = COALESCE(excluded.media_type, activity_photos.media_type),
                lat = COALESCE(excluded.lat, activity_photos.lat),
                lng = COALESCE(excluded.lng, activity_photos.lng),
                source_url = COALESCE(excluded.source_url, activity_photos.source_url),
                local_path = COALESCE(excluded.local_path, activity_photos.local_path),
                file_size = COALESCE(excluded.file_size, activity_photos.file_size),
                raw_json = excluded.raw_json,
                downloaded_at = COALESCE(excluded.downloaded_at, activity_photos.downloaded_at)
            """,
            (
                unique_id,
                activity_id,
                (photo.get("caption") or "").strip() or None,
                photo.get("created_at"),
                photo.get("created_at_local"),
                photo.get("source"),
                int(bool(photo.get("default_photo"))),
                photo.get("type") if isinstance(photo.get("type"), int) else 1,
                lat,
                lng,
                source_url,
                local_path,
                file_size,
                json.dumps(photo, ensure_ascii=False),
                now if local_path else None,
            ),
        )
        if commit:
            self.conn.commit()

    def mark_activity_photos_synced(self, activity_id: int) -> None:
        now = _utc_now_iso()
        self.conn.execute(
            "UPDATE activities SET photos_synced_at = ?, updated_at = ? WHERE id = ?",
            (now, now, activity_id),
        )
        self.conn.commit()

    def get_photo_file_path(self, unique_id: str) -> Path | None:
        row = self.conn.execute(
            "SELECT local_path FROM activity_photos WHERE unique_id = ?",
            (unique_id,),
        ).fetchone()
        if not row or not row["local_path"]:
            return None
        file_path = (self.db_path.parent / row["local_path"]).resolve()
        photos_root = self.photos_dir.resolve()
        if not file_path.is_relative_to(photos_root) or not file_path.exists():
            return None
        return file_path

    def get_or_create_photo_thumbnail(
        self, unique_id: str, max_height: int = 420
    ) -> Path | None:
        """Return a cached JPEG thumbnail for the gallery grid (or generate it lazily)."""
        orig_path = self.get_photo_file_path(unique_id)
        if not orig_path:
            return None

        thumbs_dir = self.photos_dir / ".thumbs"
        safe_id = self._safe_photo_id(unique_id)
        thumb_path = thumbs_dir / f"{safe_id}.jpg"
        try:
            if thumb_path.exists() and thumb_path.stat().st_mtime >= orig_path.stat().st_mtime:
                return thumb_path
        except OSError:
            pass

        tmp_path = thumbs_dir / f".{safe_id}.jpg.tmp.{threading.get_ident()}"
        try:
            from PIL import Image, ImageOps

            Image.MAX_IMAGE_PIXELS = 80_000_000
            thumbs_dir.mkdir(parents=True, exist_ok=True)
            with Image.open(orig_path) as img:
                img = ImageOps.exif_transpose(img)
                if img.mode != "RGB":
                    img = img.convert("RGB")
                w, h = img.size
                if h > max_height and h > 0:
                    new_w = max(1, int(round(w * (max_height / h))))
                    img = img.resize((new_w, max_height), Image.Resampling.LANCZOS)
                img.save(tmp_path, format="JPEG", quality=82, optimize=True)
                tmp_path.replace(thumb_path)
            _PHOTOS_SIZE_CACHE.pop(self.photos_dir.resolve(), None)
            return thumb_path
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            return orig_path

    def list_photos(
        self,
        sport: str | None = None,
        year: int | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        """Return locally cached activity photos for the Google Photos-style gallery."""
        available_sports = [
            r["sport"]
            for r in self.conn.execute(
                """
                SELECT COALESCE(a.sport_type, a.type, 'Unknown') AS sport, COUNT(*) AS cnt
                FROM activity_photos p
                JOIN activities a ON a.id = p.activity_id
                WHERE p.local_path IS NOT NULL
                GROUP BY sport
                ORDER BY cnt DESC, sport ASC
                """
            ).fetchall()
        ]
        available_years = [
            int(r["yr"])
            for r in self.conn.execute(
                """
                SELECT DISTINCT substr(COALESCE(a.start_date_local, p.created_at_local), 1, 4) AS yr
                FROM activity_photos p
                JOIN activities a ON a.id = p.activity_id
                WHERE p.local_path IS NOT NULL
                  AND COALESCE(a.start_date_local, p.created_at_local) IS NOT NULL
                  AND length(COALESCE(a.start_date_local, p.created_at_local)) >= 4
                ORDER BY yr DESC
                """
            ).fetchall()
            if r["yr"] and str(r["yr"]).isdigit()
        ]

        clauses = ["p.local_path IS NOT NULL"]
        params: list[Any] = []
        if sport and sport != "All":
            clauses.append("COALESCE(a.sport_type, a.type, 'Unknown') = ?")
            params.append(sport)
        if year:
            clauses.append("substr(COALESCE(a.start_date_local, p.created_at_local), 1, 4) = ?")
            params.append(str(year))

        where_sql = " AND ".join(clauses)
        rows = self.conn.execute(
            f"""
            SELECT
                p.unique_id,
                p.activity_id,
                p.caption,
                p.created_at_local,
                p.is_primary,
                p.lat AS photo_lat,
                p.lng AS photo_lng,
                a.name AS activity_name,
                COALESCE(a.sport_type, a.type, 'Unknown') AS sport,
                a.start_date_local AS activity_date_local,
                a.start_lat,
                a.start_lng,
                a.distance,
                a.moving_time
            FROM activity_photos p
            JOIN activities a ON a.id = p.activity_id
            WHERE {where_sql}
            ORDER BY COALESCE(a.start_date_local, p.created_at_local) DESC,
                     a.id DESC,
                     p.is_primary DESC,
                     p.created_at_local ASC,
                     p.unique_id ASC
            """,
            params,
        ).fetchall()

        exact_places, point_places = self._load_place_lookup()
        search_q = (search or "").strip().lower()
        items: list[dict[str, Any]] = []
        for r in rows:
            act_lat = r["start_lat"]
            act_lng = r["start_lng"]
            # Prefer activity start location for city name (as requested), fallback to photo GPS
            lat = act_lat if act_lat is not None and act_lng is not None else r["photo_lat"]
            lng = act_lng if act_lat is not None and act_lng is not None else r["photo_lng"]
            place_label = self._match_place_label(lat, lng, exact_places, point_places)
            city = self._city_from_label(place_label)
            if search_q:
                haystack = " ".join(
                    s for s in (city, r["activity_name"], r["caption"]) if s
                ).lower()
                if search_q not in haystack:
                    continue
            taken_at = r["activity_date_local"] or r["created_at_local"]
            items.append(
                {
                    "unique_id": r["unique_id"],
                    "activity_id": r["activity_id"],
                    "activity_name": r["activity_name"],
                    "sport": r["sport"],
                    "caption": r["caption"],
                    "taken_at_local": taken_at,
                    "day_key": taken_at[:10] if taken_at and len(taken_at) >= 10 else "unknown",
                    "is_primary": bool(r["is_primary"]),
                    "city": city,
                    "lat": lat,
                    "lng": lng,
                    "distance": r["distance"],
                    "moving_time": r["moving_time"],
                    "thumb_url": f"/api/photos/thumb/{r['unique_id']}",
                    "url": f"/api/photos/file/{r['unique_id']}",
                }
            )

        pending_activities = self.conn.execute(
            """
            SELECT COUNT(*) FROM activities
            WHERE COALESCE(total_photo_count, 0) > 0 AND photos_synced_at IS NULL
            """
        ).fetchone()[0]

        return {
            "total": len(items),
            "pending_activities": pending_activities,
            "available_sports": available_sports,
            "available_years": available_years,
            "items": items,
        }

    def get_stats(self) -> dict[str, Any]:
        row = self.conn.execute(
            """
            SELECT
                COUNT(*) AS total_activities,
                SUM(CASE WHEN detail_synced_at IS NOT NULL THEN 1 ELSE 0 END) AS details_synced,
                SUM(CASE WHEN streams_synced_at IS NOT NULL THEN 1 ELSE 0 END) AS streams_synced,
                SUM(CASE WHEN streams_point_count > 0 THEN 1 ELSE 0 END) AS streams_with_data,
                COALESCE(SUM(streams_point_count), 0) AS total_stream_points,
                MIN(start_date_local) AS oldest_activity,
                MAX(start_date_local) AS newest_activity
            FROM activities
            """
        ).fetchone()

        sports = self.conn.execute(
            """
            SELECT COALESCE(sport_type, type, 'Unknown') AS sport, COUNT(*) AS cnt
            FROM activities
            GROUP BY sport
            ORDER BY cnt DESC
            LIMIT 10
            """
        ).fetchall()

        laps_count = self.conn.execute("SELECT COUNT(*) FROM laps").fetchone()[0]
        gear_count = self.conn.execute("SELECT COUNT(*) FROM gear").fetchone()[0]
        photos_count = self.conn.execute(
            "SELECT COUNT(*) FROM activity_photos WHERE local_path IS NOT NULL"
        ).fetchone()[0]
        activities_with_photos = self.conn.execute(
            "SELECT COUNT(*) FROM activities WHERE COALESCE(total_photo_count, 0) > 0"
        ).fetchone()[0]
        wellness_row = self.conn.execute(
            "SELECT COUNT(*) AS cnt, MAX(date) AS latest FROM wellness_daily"
        ).fetchone()
        wellness_days = int(wellness_row["cnt"] or 0) if wellness_row else 0
        latest_wellness_date = wellness_row["latest"] if wellness_row else None

        db_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
        resolved_streams = self.streams_dir.resolve()
        now_mono = time.monotonic()
        cached_pq = _PARQUET_SIZE_CACHE.get(resolved_streams)
        if cached_pq is not None and (now_mono - cached_pq[0]) < 15.0:
            parquet_bytes = cached_pq[1]
        else:
            parquet_bytes = sum(
                p.stat().st_size for p in self.streams_dir.rglob("*.parquet")
            )
            _PARQUET_SIZE_CACHE[resolved_streams] = (now_mono, parquet_bytes)

        resolved_photos = self.photos_dir.resolve()
        cached_ph = _PHOTOS_SIZE_CACHE.get(resolved_photos)
        if cached_ph is not None and (now_mono - cached_ph[0]) < 15.0:
            photos_bytes = cached_ph[1]
        else:
            photos_bytes = (
                sum(p.stat().st_size for p in self.photos_dir.rglob("*") if p.is_file())
                if self.photos_dir.exists()
                else 0
            )
            _PHOTOS_SIZE_CACHE[resolved_photos] = (now_mono, photos_bytes)

        return {
            "total_activities": row["total_activities"] or 0,
            "details_synced": row["details_synced"] or 0,
            "streams_synced": row["streams_synced"] or 0,
            "streams_with_data": row["streams_with_data"] or 0,
            "total_stream_points": row["total_stream_points"] or 0,
            "oldest_activity": row["oldest_activity"],
            "newest_activity": row["newest_activity"],
            "laps_count": laps_count,
            "gear_count": gear_count,
            "photos_count": photos_count,
            "activities_with_photos": activities_with_photos,
            "wellness_days": wellness_days,
            "latest_wellness_date": latest_wellness_date,
            "top_sports": [(r["sport"], r["cnt"]) for r in sports],
            "db_bytes": db_bytes,
            "parquet_bytes": parquet_bytes,
            "photos_bytes": photos_bytes,
        }

    def get_overview_analytics(
        self,
        sport: str | None = None,
        year: int | None = None,
    ) -> dict[str, Any]:
        """Compute dashboard overview KPIs, monthly/yearly series, heatmap, and trends."""
        available_sports = [
            r["sport"]
            for r in self.conn.execute(
                """
                SELECT COALESCE(sport_type, type, 'Unknown') AS sport, COUNT(*) AS cnt
                FROM activities
                GROUP BY sport
                ORDER BY cnt DESC
                """
            ).fetchall()
        ]
        available_years = [
            int(r["yr"])
            for r in self.conn.execute(
                """
                SELECT DISTINCT substr(start_date_local, 1, 4) AS yr
                FROM activities
                WHERE start_date_local IS NOT NULL AND length(start_date_local) >= 4
                ORDER BY yr DESC
                """
            ).fetchall()
            if r["yr"] and str(r["yr"]).isdigit()
        ]

        clauses: list[str] = []
        params: list[Any] = []
        if sport and sport != "All":
            clauses.append("COALESCE(sport_type, type, 'Unknown') = ?")
            params.append(sport)
        if year is not None:
            clauses.append("substr(start_date_local, 1, 4) = ?")
            params.append(str(year))

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        kpi_row = self.conn.execute(
            f"""
            SELECT
                COUNT(*) AS total_activities,
                COALESCE(SUM(distance), 0.0) AS total_distance_m,
                COALESCE(SUM(total_elevation_gain), 0.0) AS total_elevation_m,
                COALESCE(SUM(moving_time), 0) AS total_moving_time_s,
                AVG(CASE WHEN average_heartrate > 0 THEN average_heartrate END) AS avg_heartrate,
                AVG(CASE WHEN average_speed > 0 THEN average_speed END) AS avg_speed_mps,
                MAX(distance) AS longest_distance_m
            FROM activities
            {where_sql}
            """,
            params,
        ).fetchone()

        # Monthly volume (last 24 months if all years, or all 12 months if a specific year)
        monthly_rows = self.conn.execute(
            f"""
            SELECT
                substr(start_date_local, 1, 7) AS month,
                COUNT(*) AS count,
                COALESCE(SUM(distance), 0.0) / 1000.0 AS distance_km,
                COALESCE(SUM(total_elevation_gain), 0.0) AS elevation_m,
                COALESCE(SUM(moving_time), 0) / 3600.0 AS moving_hours
            FROM activities
            {where_sql}
            GROUP BY month
            HAVING month IS NOT NULL AND length(month) = 7
            ORDER BY month ASC
            """,
            params,
        ).fetchall()
        monthly = [
            {
                "month": r["month"],
                "count": r["count"],
                "distance_km": round(r["distance_km"], 2),
                "elevation_m": round(r["elevation_m"], 1),
                "moving_hours": round(r["moving_hours"], 2),
            }
            for r in monthly_rows
        ]
        if year is None and len(monthly) > 24:
            monthly = monthly[-24:]

        # Yearly totals (filtered by sport only, so user always sees multi-year progression)
        sport_where = ""
        sport_params: list[Any] = []
        if sport and sport != "All":
            sport_where = "WHERE COALESCE(sport_type, type, 'Unknown') = ?"
            sport_params = [sport]

        yearly_rows = self.conn.execute(
            f"""
            SELECT
                substr(start_date_local, 1, 4) AS yr,
                COUNT(*) AS count,
                COALESCE(SUM(distance), 0.0) / 1000.0 AS distance_km,
                COALESCE(SUM(total_elevation_gain), 0.0) AS elevation_m,
                COALESCE(SUM(moving_time), 0) / 3600.0 AS moving_hours
            FROM activities
            {sport_where}
            GROUP BY yr
            HAVING yr IS NOT NULL AND length(yr) = 4
            ORDER BY yr ASC
            """,
            sport_params,
        ).fetchall()
        yearly = [
            {
                "year": r["yr"],
                "count": r["count"],
                "distance_km": round(r["distance_km"], 2),
                "elevation_m": round(r["elevation_m"], 1),
                "moving_hours": round(r["moving_hours"], 2),
            }
            for r in yearly_rows
        ]

        # Sport breakdown (for selected year or all-time)
        year_where = ""
        year_params: list[Any] = []
        if year is not None:
            year_where = "WHERE substr(start_date_local, 1, 4) = ?"
            year_params = [str(year)]
        sport_rows = self.conn.execute(
            f"""
            SELECT
                COALESCE(sport_type, type, 'Unknown') AS sport,
                COUNT(*) AS count,
                COALESCE(SUM(distance), 0.0) / 1000.0 AS distance_km,
                COALESCE(SUM(moving_time), 0) / 3600.0 AS moving_hours
            FROM activities
            {year_where}
            GROUP BY sport
            ORDER BY count DESC
            """,
            year_params,
        ).fetchall()
        sport_breakdown = [
            {
                "sport": r["sport"],
                "count": r["count"],
                "distance_km": round(r["distance_km"], 2),
                "moving_hours": round(r["moving_hours"], 2),
            }
            for r in sport_rows
        ]

        # Calendar heatmap (selected year, or most recent available year)
        heatmap_year = year or (available_years[0] if available_years else datetime.now().year)
        hm_clauses = ["substr(start_date_local, 1, 4) = ?"]
        hm_params: list[Any] = [str(heatmap_year)]
        if sport and sport != "All":
            hm_clauses.append("COALESCE(sport_type, type, 'Unknown') = ?")
            hm_params.append(sport)
        hm_rows = self.conn.execute(
            f"""
            SELECT
                substr(start_date_local, 1, 10) AS day,
                COUNT(*) AS count,
                COALESCE(SUM(distance), 0.0) / 1000.0 AS distance_km,
                COALESCE(SUM(moving_time), 0) / 60.0 AS moving_min
            FROM activities
            WHERE {' AND '.join(hm_clauses)}
            GROUP BY day
            ORDER BY day ASC
            """,
            hm_params,
        ).fetchall()
        heatmap = [
            {
                "date": r["day"],
                "count": r["count"],
                "distance_km": round(r["distance_km"], 2),
                "moving_min": round(r["moving_min"], 1),
            }
            for r in hm_rows
        ]

        # Recent trend (last 60 activities with speed/HR)
        trend_rows = self.conn.execute(
            f"""
            SELECT
                id, name, substr(start_date_local, 1, 10) AS day,
                COALESCE(sport_type, type, 'Unknown') AS sport,
                distance, moving_time, average_speed, average_heartrate
            FROM activities
            {where_sql}
            ORDER BY start_epoch DESC
            LIMIT 60
            """,
            params,
        ).fetchall()
        trend = [
            {
                "id": r["id"],
                "name": r["name"],
                "date": r["day"],
                "sport": r["sport"],
                "distance_km": round((r["distance"] or 0.0) / 1000.0, 2),
                "speed_kmh": round((r["average_speed"] or 0.0) * 3.6, 2) if r["average_speed"] else None,
                "pace_min_km": round(1000.0 / (r["average_speed"] * 60.0), 2)
                if r["average_speed"] and r["average_speed"] > 0.2
                else None,
                "avg_hr": round(r["average_heartrate"], 1) if r["average_heartrate"] else None,
            }
            for r in reversed(trend_rows)
        ]

        # Annual Relative Effort (monthly buckets for heatmap_year: Strava suffer_score + local TRIMP fallback)
        max_hr_ref = self._get_reference_max_hr()
        rest_hr_ref = 55.0
        hr_span = max(60.0, float(max_hr_ref) - rest_hr_ref)
        eff_rows = self.conn.execute(
            f"""
            SELECT
                CAST(substr(start_date_local, 6, 2) AS INTEGER) AS mo,
                suffer_score,
                average_heartrate,
                moving_time
            FROM activities
            WHERE {' AND '.join(hm_clauses)}
            """,
            hm_params,
        ).fetchall()

        month_effort = [0.0] * 12
        month_sessions = [0] * 12
        strava_effort_count = 0
        trimp_effort_count = 0
        for r in eff_rows:
            mo_idx = int(r["mo"] or 0) - 1
            if not (0 <= mo_idx < 12):
                continue
            ss = r["suffer_score"]
            avg_hr = r["average_heartrate"]
            mv_sec = int(r["moving_time"] or 0)
            if ss is not None and float(ss) > 0:
                val = float(ss)
                strava_effort_count += 1
            elif avg_hr is not None and float(avg_hr) > 40 and mv_sec > 0:
                hr_r = max(0.1, min(1.05, (float(avg_hr) - rest_hr_ref) / hr_span))
                val = (mv_sec / 60.0) * hr_r * 0.64 * math.exp(1.92 * hr_r) * 0.55
                trimp_effort_count += 1
            elif mv_sec > 0:
                val = (mv_sec / 3600.0) * 28.0
                trimp_effort_count += 1
            else:
                val = 0.0
            month_effort[mo_idx] += val
            month_sessions[mo_idx] += 1

        month_abbr = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        effort_months: list[dict[str, Any]] = []
        for idx in range(12):
            eff_val = round(month_effort[idx])
            win_start = max(0, idx - 2)
            win_vals = [month_effort[j] for j in range(win_start, idx + 1) if month_sessions[j] > 0]
            rolling = round(sum(win_vals) / len(win_vals)) if win_vals else 0
            avg_sess = round(month_effort[idx] / month_sessions[idx], 1) if month_sessions[idx] > 0 else 0.0
            effort_months.append(
                {
                    "month": f"{heatmap_year}-{idx + 1:02d}",
                    "label": month_abbr[idx],
                    "effort": eff_val,
                    "sessions": month_sessions[idx],
                    "avg_per_session": avg_sess,
                    "rolling_3m": rolling if month_sessions[idx] > 0 or eff_val > 0 else None,
                }
            )

        if strava_effort_count > 0 and trimp_effort_count == 0:
            effort_source = "Strava Relative Effort"
        elif strava_effort_count > 0:
            effort_source = "Strava Relative Effort + Local TRIMP"
        else:
            effort_source = "Local TRIMP estimate"

        relative_effort = {
            "year": heatmap_year,
            "total_effort": round(sum(month_effort)),
            "source": effort_source,
            "months": effort_months,
        }

        return {
            "filters": {
                "sport": sport or "All",
                "year": year,
                "available_sports": available_sports,
                "available_years": available_years,
                "heatmap_year": heatmap_year,
            },
            "kpis": {
                "total_activities": kpi_row["total_activities"] or 0,
                "total_distance_km": round((kpi_row["total_distance_m"] or 0.0) / 1000.0, 1),
                "total_elevation_m": round(kpi_row["total_elevation_m"] or 0.0, 0),
                "total_moving_hours": round((kpi_row["total_moving_time_s"] or 0) / 3600.0, 1),
                "avg_heartrate": round(kpi_row["avg_heartrate"], 1) if kpi_row["avg_heartrate"] else None,
                "longest_distance_km": round((kpi_row["longest_distance_m"] or 0.0) / 1000.0, 2),
            },
            "monthly": monthly,
            "yearly": yearly,
            "sport_breakdown": sport_breakdown,
            "heatmap": heatmap,
            "relative_effort": relative_effort,
            "trend": trend,
        }

    def get_monthly_analytics(
        self,
        month: str | None = None,
        sport: str | None = None,
    ) -> dict[str, Any]:
        """Compute current/selected month dashboard with MoM and YoY cumulative comparison."""
        available_months = [
            str(r["m"])
            for r in self.conn.execute(
                """
                SELECT DISTINCT substr(start_date_local, 1, 7) AS m
                FROM activities
                WHERE start_date_local IS NOT NULL AND length(start_date_local) >= 7
                ORDER BY m DESC
                """
            ).fetchall()
            if r["m"]
        ]

        now_ym = datetime.now().strftime("%Y-%m")
        if month and len(month) == 7 and month[4] == "-":
            selected_month = month
        elif now_ym in available_months:
            selected_month = now_ym
        elif available_months:
            selected_month = available_months[0]
        else:
            selected_month = now_ym

        yr = int(selected_month[:4])
        mo = int(selected_month[5:7])
        days_in_month = calendar.monthrange(yr, mo)[1]

        prev_yr, prev_mo = (yr - 1, 12) if mo == 1 else (yr, mo - 1)
        prev_month = f"{prev_yr:04d}-{prev_mo:02d}"
        yoy_month = f"{yr - 1:04d}-{mo:02d}"

        sport_clause = ""
        sport_params: list[Any] = []
        if sport and sport != "All":
            sport_clause = "AND COALESCE(sport_type, type, 'Unknown') = ?"
            sport_params = [sport]

        def _month_kpis(ym: str) -> dict[str, Any]:
            r = self.conn.execute(
                f"""
                SELECT
                    COUNT(*) AS count,
                    COALESCE(SUM(distance), 0.0) / 1000.0 AS distance_km,
                    COALESCE(SUM(total_elevation_gain), 0.0) AS elevation_m,
                    COALESCE(SUM(moving_time), 0) / 3600.0 AS moving_hours,
                    AVG(CASE WHEN average_heartrate > 0 THEN average_heartrate END) AS avg_hr
                FROM activities
                WHERE substr(start_date_local, 1, 7) = ? {sport_clause}
                """,
                [ym, *sport_params],
            ).fetchone()
            return {
                "count": r["count"] or 0,
                "distance_km": round(r["distance_km"] or 0.0, 2),
                "elevation_m": round(r["elevation_m"] or 0.0, 0),
                "moving_hours": round(r["moving_hours"] or 0.0, 2),
                "avg_hr": round(r["avg_hr"], 1) if r["avg_hr"] else None,
            }

        def _daily_distance_map(ym: str) -> dict[int, dict[str, Any]]:
            rows = self.conn.execute(
                f"""
                SELECT
                    CAST(substr(start_date_local, 9, 2) AS INTEGER) AS day_num,
                    COUNT(*) AS count,
                    COALESCE(SUM(distance), 0.0) / 1000.0 AS distance_km,
                    COALESCE(SUM(total_elevation_gain), 0.0) AS elevation_m,
                    COALESCE(SUM(moving_time), 0) / 60.0 AS moving_min
                FROM activities
                WHERE substr(start_date_local, 1, 7) = ? {sport_clause}
                GROUP BY day_num
                """,
                [ym, *sport_params],
            ).fetchall()
            return {
                int(r["day_num"]): {
                    "count": r["count"],
                    "distance_km": round(r["distance_km"], 2),
                    "elevation_m": round(r["elevation_m"], 0),
                    "moving_min": round(r["moving_min"], 1),
                }
                for r in rows
                if r["day_num"] is not None
            }

        curr_kpis = _month_kpis(selected_month)
        prev_kpis = _month_kpis(prev_month)
        yoy_kpis = _month_kpis(yoy_month)

        curr_days = _daily_distance_map(selected_month)
        prev_days = _daily_distance_map(prev_month)
        yoy_days = _daily_distance_map(yoy_month)

        daily_series = []
        cum_curr = 0.0
        cum_prev = 0.0
        cum_yoy = 0.0
        for d in range(1, days_in_month + 1):
            c_info = curr_days.get(d, {"count": 0, "distance_km": 0.0, "elevation_m": 0.0, "moving_min": 0.0})
            p_info = prev_days.get(d, {"distance_km": 0.0})
            y_info = yoy_days.get(d, {"distance_km": 0.0})
            cum_curr = round(cum_curr + c_info["distance_km"], 2)
            cum_prev = round(cum_prev + p_info["distance_km"], 2)
            cum_yoy = round(cum_yoy + y_info["distance_km"], 2)
            daily_series.append(
                {
                    "day": d,
                    "label": f"{d:02d}",
                    "count": c_info["count"],
                    "distance_km": c_info["distance_km"],
                    "elevation_m": c_info["elevation_m"],
                    "moving_min": c_info["moving_min"],
                    "cum_distance_km": cum_curr,
                    "prev_cum_distance_km": cum_prev,
                    "yoy_cum_distance_km": cum_yoy,
                }
            )

        # Weekly buckets (W1: days 1-7, W2: 8-14, W3: 15-21, W4: 22-28, W5: 29-31)
        weekly_buckets: list[dict[str, Any]] = []
        for w_idx, start_d in enumerate(range(1, days_in_month + 1, 7), start=1):
            end_d = min(start_d + 6, days_in_month)
            w_slice = daily_series[start_d - 1 : end_d]
            weekly_buckets.append(
                {
                    "week": f"W{w_idx} ({start_d}–{end_d})",
                    "count": sum(x["count"] for x in w_slice),
                    "distance_km": round(sum(x["distance_km"] for x in w_slice), 2),
                    "elevation_m": round(sum(x["elevation_m"] for x in w_slice), 0),
                    "moving_hours": round(sum(x["moving_min"] for x in w_slice) / 60.0, 2),
                }
            )

        # Sport breakdown within the selected month
        sport_rows = self.conn.execute(
            """
            SELECT
                COALESCE(sport_type, type, 'Unknown') AS sport,
                COUNT(*) AS count,
                COALESCE(SUM(distance), 0.0) / 1000.0 AS distance_km,
                COALESCE(SUM(moving_time), 0) / 3600.0 AS moving_hours
            FROM activities
            WHERE substr(start_date_local, 1, 7) = ?
            GROUP BY sport
            ORDER BY count DESC
            """,
            (selected_month,),
        ).fetchall()
        sport_breakdown = [
            {
                "sport": r["sport"],
                "count": r["count"],
                "distance_km": round(r["distance_km"], 2),
                "moving_hours": round(r["moving_hours"], 2),
            }
            for r in sport_rows
        ]

        # Sessions in the selected month
        exact_places, point_places = self._load_place_lookup()
        session_rows = self.conn.execute(
            f"""
            SELECT
                id, name, COALESCE(sport_type, type, 'Unknown') AS sport,
                start_date_local, distance, moving_time, total_elevation_gain,
                average_speed, average_heartrate, start_lat, start_lng,
                streams_path,
                detail_synced_at IS NOT NULL AS has_details,
                streams_point_count > 0 AS has_streams
            FROM activities
            WHERE substr(start_date_local, 1, 7) = ? {sport_clause}
            ORDER BY start_epoch DESC, id DESC
            """,
            [selected_month, *sport_params],
        ).fetchall()

        hr_zones = self._compute_monthly_hr_zones(session_rows)

        sessions = []
        for r in session_rows:
            place_label = self._match_place_label(
                r["start_lat"], r["start_lng"], exact_places, point_places
            )
            sessions.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "sport": r["sport"],
                    "start_date_local": r["start_date_local"],
                    "start_lat": r["start_lat"],
                    "start_lng": r["start_lng"],
                    "start_place": place_label,
                    "start_city": self._city_from_label(place_label),
                    "distance_km": round((r["distance"] or 0.0) / 1000.0, 2),
                    "moving_time": r["moving_time"] or 0,
                    "elevation_m": round(r["total_elevation_gain"] or 0.0, 0),
                    "average_speed": r["average_speed"],
                    "speed_kmh": round((r["average_speed"] or 0.0) * 3.6, 2) if r["average_speed"] else None,
                    "average_heartrate": round(r["average_heartrate"], 1) if r["average_heartrate"] else None,
                    "has_details": bool(r["has_details"]),
                    "has_streams": bool(r["has_streams"]),
                }
            )

        return {
            "month": selected_month,
            "prev_month": prev_month,
            "yoy_month": yoy_month,
            "available_months": available_months,
            "sport": sport or "All",
            "kpis": curr_kpis,
            "prev_kpis": prev_kpis,
            "yoy_kpis": yoy_kpis,
            "daily": daily_series,
            "weekly": weekly_buckets,
            "hr_zones": hr_zones,
            "sport_breakdown": sport_breakdown,
            "sessions": sessions,
        }

    def _get_reference_max_hr(self) -> int:
        """Estimate athlete's reference max HR robustly from archive (ignoring isolated sensor spikes)."""
        saved = self.get_sync_state("athlete_max_hr")
        if saved and saved.isdigit():
            val = int(saved)
            if 130 <= val <= 220:
                return val

        rows = self.conn.execute(
            """
            SELECT max_heartrate
            FROM activities
            WHERE max_heartrate IS NOT NULL AND max_heartrate BETWEEN 140 AND 215
            ORDER BY max_heartrate DESC
            LIMIT 5
            """
        ).fetchall()
        if not rows:
            return 190
        # Use 2nd-highest value when >= 3 activities exist to avoid a single optical HR spike
        idx = 1 if len(rows) >= 3 else 0
        return int(round(float(rows[idx]["max_heartrate"])))

    def _compute_monthly_hr_zones(self, session_rows: list[sqlite3.Row]) -> dict[str, Any]:
        """Compute time spent in HR zones Z1-Z5 from Parquet streams (with avg HR fallback)."""
        max_hr = self._get_reference_max_hr()
        b1 = round(max_hr * 0.60)
        b2 = round(max_hr * 0.70)
        b3 = round(max_hr * 0.80)
        b4 = round(max_hr * 0.90)

        def _zone_idx(hr_val: float) -> int:
            if hr_val < b1:
                return 0
            if hr_val < b2:
                return 1
            if hr_val < b3:
                return 2
            if hr_val < b4:
                return 3
            return 4

        totals = [0, 0, 0, 0, 0]
        stream_sessions = 0
        fallback_sessions = 0
        streams_root = self.streams_dir.resolve()

        for r in session_rows:
            aid = int(r["id"])
            sp = r["streams_path"]
            used_stream = False

            if sp:
                cache_key = (aid, max_hr)
                cached = _HR_ZONES_CACHE.get(cache_key)
                if cached is not None:
                    if sum(cached) > 0:
                        for i in range(5):
                            totals[i] += cached[i]
                        stream_sessions += 1
                        used_stream = True
                else:
                    pq_path = (self.db_path.parent / sp).resolve()
                    if pq_path.is_relative_to(streams_root) and pq_path.exists():
                        try:
                            table = pq.read_table(pq_path, columns=["time", "heartrate", "moving"])
                            times = table.column("time").to_pylist()
                            hrs = table.column("heartrate").to_pylist()
                            movs = table.column("moving").to_pylist()
                            z_sec = [0, 0, 0, 0, 0]
                            prev_t: int | None = None
                            for t, hr, mv in zip(times, hrs, movs):
                                dt = 1
                                if t is not None and prev_t is not None:
                                    diff = int(t) - prev_t
                                    dt = diff if 1 <= diff <= 30 else 1
                                if t is not None:
                                    prev_t = int(t)
                                if mv is False or hr is None or hr <= 30:
                                    continue
                                z_sec[_zone_idx(float(hr))] += dt
                            _HR_ZONES_CACHE[cache_key] = tuple(z_sec)  # type: ignore[assignment]
                            if sum(z_sec) > 0:
                                for i in range(5):
                                    totals[i] += z_sec[i]
                                stream_sessions += 1
                                used_stream = True
                        except Exception:
                            pass

            if not used_stream:
                avg_hr = r["average_heartrate"]
                mv_time = int(r["moving_time"] or 0)
                if avg_hr and float(avg_hr) > 30 and mv_time > 0:
                    totals[_zone_idx(float(avg_hr))] += mv_time
                    fallback_sessions += 1

        total_sec = sum(totals)
        zone_defs = [
            ("Z1", "Recovery", f"< {b1} bpm", "#94a3b8"),
            ("Z2", "Aerobic", f"{b1}–{b2 - 1} bpm", "#06a7c7"),
            ("Z3", "Tempo", f"{b2}–{b3 - 1} bpm", "#16a34a"),
            ("Z4", "Threshold", f"{b3}–{b4 - 1} bpm", "#f59e0b"),
            ("Z5", "Anaerobic", f"≥ {b4} bpm", "#dc2626"),
        ]
        zones = []
        for idx, (code, name, bpm_range, color) in enumerate(zone_defs):
            sec = totals[idx]
            pct = round((sec / total_sec) * 100.0, 1) if total_sec > 0 else 0.0
            zones.append(
                {
                    "zone": code,
                    "name": name,
                    "bpm_range": bpm_range,
                    "color": color,
                    "seconds": sec,
                    "pct": pct,
                }
            )

        easy_pct = round(((totals[0] + totals[1]) / total_sec) * 100.0) if total_sec > 0 else 0
        tempo_pct = round((totals[2] / total_sec) * 100.0) if total_sec > 0 else 0
        hard_pct = max(0, 100 - easy_pct - tempo_pct) if total_sec > 0 else 0

        return {
            "max_hr_ref": max_hr,
            "total_seconds": total_sec,
            "sessions_with_hr": stream_sessions + fallback_sessions,
            "stream_sessions": stream_sessions,
            "fallback_sessions": fallback_sessions,
            "polarization": {
                "easy_pct": easy_pct,
                "tempo_pct": tempo_pct,
                "hard_pct": hard_pct,
            },
            "zones": zones,
        }

    def get_map_analytics(
        self,
        sport: str | None = None,
        year: int | None = None,
    ) -> dict[str, Any]:
        """Return decoded GPS routes, heatmap grid points, and clustered places."""
        clauses = [
            "((map_summary_polyline IS NOT NULL AND map_summary_polyline != '') "
            "OR (start_lat IS NOT NULL AND start_lng IS NOT NULL))"
        ]
        params: list[Any] = []
        if sport and sport != "All":
            clauses.append("COALESCE(sport_type, type, 'Unknown') = ?")
            params.append(sport)
        if year is not None:
            clauses.append("substr(start_date_local, 1, 4) = ?")
            params.append(str(year))

        rows = self.conn.execute(
            f"""
            SELECT
                id, name, COALESCE(sport_type, type, 'Unknown') AS sport,
                start_date_local, distance, total_elevation_gain,
                start_lat, start_lng, map_summary_polyline
            FROM activities
            WHERE {' AND '.join(clauses)}
            ORDER BY start_epoch ASC, id ASC
            """,
            params,
        ).fetchall()

        routes: list[dict[str, Any]] = []
        heat_buckets: dict[tuple[int, int], int] = {}
        clusters: list[dict[str, Any]] = []
        exact_places, point_places = self._load_place_lookup()

        for r in rows:
            act_id = int(r["id"])
            sampled = _POLYLINE_CACHE.get(act_id)
            if sampled is None:
                poly = r["map_summary_polyline"] or ""
                coords = _decode_polyline(poly) if poly else []
                if not coords and r["start_lat"] is not None and r["start_lng"] is not None:
                    coords = [[round(float(r["start_lat"]), 5), round(float(r["start_lng"]), 5)]]
                if not coords:
                    continue
                # Downsample summary polylines to <= 50 points for fast JSON transfer & rendering
                if len(coords) > 50:
                    step = max(1, len(coords) // 50)
                    sampled = coords[::step]
                    if sampled[-1] != coords[-1]:
                        sampled.append(coords[-1])
                else:
                    sampled = coords
                _POLYLINE_CACHE[act_id] = sampled

            # Aggregate into ~55m grid cells for fast, smooth Leaflet.heat rendering
            for pt_lat, pt_lng in sampled:
                key = (round(pt_lat * 2000), round(pt_lng * 2000))
                heat_buckets[key] = heat_buckets.get(key, 0) + 1

            dist_km = round((r["distance"] or 0.0) / 1000.0, 2)
            elev_m = round(r["total_elevation_gain"] or 0.0, 0)
            date_str = (r["start_date_local"] or "")[:10]
            yr_str = date_str[:4]

            s_lat, s_lng = sampled[0][0], sampled[0][1]
            route_place = self._match_place_label(s_lat, s_lng, exact_places, point_places)
            routes.append(
                {
                    "id": r["id"],
                    "name": r["name"] or "Untitled",
                    "sport": r["sport"],
                    "date": date_str,
                    "year": int(yr_str) if yr_str.isdigit() else None,
                    "distance_km": dist_km,
                    "start_city": self._city_from_label(route_place),
                    "coords": sampled,
                }
            )

            # Cluster start point into geographic areas (~5 km radius to keep nearby towns/valleys distinct)
            matched = None
            for cl in clusters:
                if _haversine_km(s_lat, s_lng, cl["lat"], cl["lng"]) <= 5.0:
                    matched = cl
                    break
            if matched is None:
                clusters.append(
                    {
                        "lat": s_lat,
                        "lng": s_lng,
                        "lat_sum": s_lat,
                        "lng_sum": s_lng,
                        "count": 1,
                        "distance_km": dist_km,
                        "elevation_m": elev_m,
                        "sports": {r["sport"]: 1},
                        "sport_distances": {r["sport"]: dist_km},
                        "activity_ids": [act_id],
                        "first_date": date_str,
                        "last_date": date_str,
                        "sample_name": r["name"] or "Activity",
                        "min_lat": s_lat,
                        "max_lat": s_lat,
                        "min_lng": s_lng,
                        "max_lng": s_lng,
                    }
                )
            else:
                matched["count"] += 1
                matched["lat_sum"] += s_lat
                matched["lng_sum"] += s_lng
                matched["lat"] = matched["lat_sum"] / matched["count"]
                matched["lng"] = matched["lng_sum"] / matched["count"]
                matched["distance_km"] = round(matched["distance_km"] + dist_km, 1)
                matched["elevation_m"] = round(matched["elevation_m"] + elev_m, 0)
                matched["sports"][r["sport"]] = matched["sports"].get(r["sport"], 0) + 1
                matched["sport_distances"][r["sport"]] = round(
                    matched["sport_distances"].get(r["sport"], 0.0) + dist_km, 1
                )
                matched["activity_ids"].append(act_id)
                if date_str and (not matched["first_date"] or date_str < matched["first_date"]):
                    matched["first_date"] = date_str
                if date_str and date_str > matched["last_date"]:
                    matched["last_date"] = date_str
                matched["min_lat"] = min(matched["min_lat"], s_lat)
                matched["max_lat"] = max(matched["max_lat"], s_lat)
                matched["min_lng"] = min(matched["min_lng"], s_lng)
                matched["max_lng"] = max(matched["max_lng"], s_lng)

        clusters.sort(key=lambda c: (c["count"], c["distance_km"]), reverse=True)

        # Resolve cached reverse-geocoded place labels for each cluster
        for cl in clusters:
            r_lat = round(cl["lat"], 5)
            r_lng = round(cl["lng"], 5)
            cl["place_name"] = self._match_place_label(r_lat, r_lng, exact_places, point_places)

        # Merge clusters that resolve to the same locality (e.g., different activity types
        # starting > 5 km apart within the same municipality/area)
        merged_clusters: list[dict[str, Any]] = []
        for cl in clusters:
            norm_name = cl["place_name"].strip().lower() if cl["place_name"] else None
            target = None
            if norm_name:
                for existing in merged_clusters:
                    ex_name = (
                        existing["place_name"].strip().lower()
                        if existing["place_name"]
                        else None
                    )
                    if (
                        ex_name == norm_name
                        and _haversine_km(cl["lat"], cl["lng"], existing["lat"], existing["lng"]) <= 80.0
                    ):
                        target = existing
                        break
            if target is None:
                merged_clusters.append(cl)
            else:
                target["count"] += cl["count"]
                target["lat_sum"] += cl["lat_sum"]
                target["lng_sum"] += cl["lng_sum"]
                target["lat"] = target["lat_sum"] / target["count"]
                target["lng"] = target["lng_sum"] / target["count"]
                target["distance_km"] = round(target["distance_km"] + cl["distance_km"], 1)
                target["elevation_m"] = round(target["elevation_m"] + cl["elevation_m"], 0)
                for sp, cnt in cl["sports"].items():
                    target["sports"][sp] = target["sports"].get(sp, 0) + cnt
                for sp, d_km in cl["sport_distances"].items():
                    target["sport_distances"][sp] = round(
                        target["sport_distances"].get(sp, 0.0) + d_km, 1
                    )
                target["activity_ids"].extend(cl["activity_ids"])
                if cl["first_date"] and (
                    not target["first_date"] or cl["first_date"] < target["first_date"]
                ):
                    target["first_date"] = cl["first_date"]
                if cl["last_date"] and cl["last_date"] > target["last_date"]:
                    target["last_date"] = cl["last_date"]
                target["min_lat"] = min(target["min_lat"], cl["min_lat"])
                target["max_lat"] = max(target["max_lat"], cl["max_lat"])
                target["min_lng"] = min(target["min_lng"], cl["min_lng"])
                target["max_lng"] = max(target["max_lng"], cl["max_lng"])

        merged_clusters.sort(key=lambda c: (c["count"], c["distance_km"]), reverse=True)
        home = merged_clusters[0] if merged_clusters else None

        places = []
        max_from_home = 0.0
        for idx, cl in enumerate(merged_clusters, start=1):
            dist_from_home = (
                round(_haversine_km(home["lat"], home["lng"], cl["lat"], cl["lng"]), 1)
                if home
                else 0.0
            )
            max_from_home = max(max_from_home, dist_from_home)
            sports_breakdown = [
                {
                    "sport": sp,
                    "count": cnt,
                    "distance_km": round(cl["sport_distances"].get(sp, 0.0), 1),
                }
                for sp, cnt in sorted(
                    cl["sports"].items(),
                    key=lambda kv: (-kv[1], -cl["sport_distances"].get(kv[0], 0.0), kv[0]),
                )
            ]
            top_sport = sports_breakdown[0]["sport"]
            last_yr_str = (cl["last_date"] or "")[:4]
            r_lat = round(cl["lat"], 5)
            r_lng = round(cl["lng"], 5)
            cell_key = self.place_cell_key(r_lat, r_lng)
            places.append(
                {
                    "rank": idx,
                    "lat": r_lat,
                    "lng": r_lng,
                    "cell_key": cell_key,
                    "place_name": cl["place_name"],
                    "count": cl["count"],
                    "distance_km": cl["distance_km"],
                    "elevation_m": cl["elevation_m"],
                    "top_sport": top_sport,
                    "sports": sports_breakdown,
                    "activity_ids": cl["activity_ids"],
                    "bounds": [
                        round(cl["min_lat"], 5),
                        round(cl["min_lng"], 5),
                        round(cl["max_lat"], 5),
                        round(cl["max_lng"], 5),
                    ],
                    "last_year": int(last_yr_str) if last_yr_str.isdigit() else None,
                    "first_date": cl["first_date"],
                    "last_date": cl["last_date"],
                    "sample_name": cl["sample_name"],
                    "distance_from_home_km": dist_from_home,
                }
            )

        # Normalize heatmap intensity (log-scaled so both frequent home routes and rare trips glow nicely)
        max_bucket = max(heat_buckets.values(), default=1)
        log_max = math.log1p(max_bucket) or 1.0
        heat_points = [
            [round(k[0] / 2000.0, 5), round(k[1] / 2000.0, 5), round(math.log1p(v) / log_max, 3)]
            for k, v in heat_buckets.items()
        ]

        return {
            "stats": {
                "gps_activities": len(routes),
                "places_count": len(places),
                "furthest_from_home_km": round(max_from_home, 1),
                "heat_cells": len(heat_points),
                "home_lat": places[0]["lat"] if places else None,
                "home_lng": places[0]["lng"] if places else None,
            },
            "places": places,
            "heat_points": heat_points,
            "routes": routes,
        }

    def list_activities(
        self,
        *,
        sport: str | None = None,
        year: int | None = None,
        search: str | None = None,
        races_only: bool = False,
        min_distance_km: float | None = None,
        max_distance_km: float | None = None,
        sort_by: str = "date",
        sort_dir: str = "desc",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return a paginated, filterable, sortable list of activities."""
        base_clauses: list[str] = []
        base_params: list[Any] = []
        if sport and sport != "All":
            base_clauses.append("COALESCE(sport_type, type, 'Unknown') = ?")
            base_params.append(sport)
        if year is not None:
            base_clauses.append("substr(start_date_local, 1, 4) = ?")
            base_params.append(str(year))

        base_where = f"WHERE {' AND '.join(base_clauses)}" if base_clauses else ""
        max_row = self.conn.execute(
            f"SELECT COALESCE(MAX(distance), 0.0) AS max_d FROM activities {base_where}",
            base_params,
        ).fetchone()
        max_available_km = max(10, math.ceil((max_row["max_d"] or 0.0) / 1000.0))

        clauses = list(base_clauses)
        params = list(base_params)
        if races_only:
            # Strava workout_type: 1 = Run Race, 11 = Ride Race
            clauses.append("workout_type IN (1, 11)")
        if min_distance_km is not None and min_distance_km > 0:
            clauses.append("COALESCE(distance, 0) >= ?")
            params.append(min_distance_km * 1000.0)
        if max_distance_km is not None:
            clauses.append("COALESCE(distance, 0) <= ?")
            params.append(max_distance_km * 1000.0)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        direction = "ASC" if sort_dir.lower() == "asc" else "DESC"
        sort_columns = {
            "date": "start_epoch",
            "name": "LOWER(COALESCE(name, ''))",
            "sport": "LOWER(COALESCE(sport_type, type, ''))",
            "distance": "COALESCE(distance, 0)",
            "time": "COALESCE(moving_time, 0)",
            "speed": "COALESCE(average_speed, 0)",
            "elevation": "COALESCE(total_elevation_gain, 0)",
            "hr": "COALESCE(average_heartrate, 0)",
        }

        exact_places, point_places = self._load_place_lookup()
        query_str = (search or "").strip().lower()
        needs_python_post = bool(query_str) or sort_by == "city"

        order_expr = sort_columns.get(sort_by, "start_epoch")
        order_sql = f"ORDER BY {order_expr} {direction}, id DESC"

        base_select = f"""
            SELECT
                id, name, COALESCE(sport_type, type, 'Unknown') AS sport,
                start_date_local, start_epoch, distance, moving_time, elapsed_time,
                total_elevation_gain, average_speed, average_heartrate,
                max_heartrate, average_watts, calories, start_lat, start_lng,
                workout_type,
                detail_synced_at IS NOT NULL AS has_details,
                streams_point_count > 0 AS has_streams,
                streams_point_count
            FROM activities
            {where_sql}
            {order_sql}
        """

        if needs_python_post:
            rows = self.conn.execute(base_select, params).fetchall()
        else:
            total = self.conn.execute(
                f"SELECT COUNT(*) FROM activities {where_sql}", params
            ).fetchone()[0]
            rows = self.conn.execute(
                f"{base_select} LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()

        items = []
        for r in rows:
            place_label = self._match_place_label(
                r["start_lat"], r["start_lng"], exact_places, point_places
            )
            city = self._city_from_label(place_label)
            if query_str:
                name_l = (r["name"] or "").lower()
                place_l = (place_label or "").lower()
                city_l = (city or "").lower()
                if query_str not in name_l and query_str not in place_l and query_str not in city_l:
                    continue
            wt = r["workout_type"]
            items.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "sport": r["sport"],
                    "start_date_local": r["start_date_local"],
                    "start_lat": r["start_lat"],
                    "start_lng": r["start_lng"],
                    "start_place": place_label,
                    "start_city": city,
                    "workout_type": wt,
                    "is_race": wt in (1, 11),
                    "distance_km": round((r["distance"] or 0.0) / 1000.0, 2),
                    "moving_time": r["moving_time"] or 0,
                    "elapsed_time": r["elapsed_time"] or 0,
                    "elevation_m": round(r["total_elevation_gain"] or 0.0, 0),
                    "average_speed": r["average_speed"],
                    "average_heartrate": round(r["average_heartrate"], 1) if r["average_heartrate"] else None,
                    "max_heartrate": round(r["max_heartrate"], 1) if r["max_heartrate"] else None,
                    "average_watts": round(r["average_watts"], 1) if r["average_watts"] else None,
                    "calories": round(r["calories"], 0) if r["calories"] else None,
                    "has_details": bool(r["has_details"]),
                    "has_streams": bool(r["has_streams"]),
                    "streams_point_count": r["streams_point_count"] or 0,
                }
            )

        if needs_python_post:
            if sort_by == "city":
                items.sort(
                    key=lambda x: (x["start_city"] or "").lower(),
                    reverse=(direction == "DESC"),
                )
            total = len(items)
            items = items[offset : offset + limit]

        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "max_available_km": max_available_km,
            "items": items,
        }

    def get_activity_detail_record(self, activity_id: int) -> dict[str, Any] | None:
        """Return full metadata, laps, metric splits, and gear for a single activity."""
        row = self.conn.execute(
            """
            SELECT
                a.id, a.name, COALESCE(a.sport_type, a.type, 'Unknown') AS sport,
                a.start_date_local, a.timezone, a.distance, a.moving_time, a.elapsed_time,
                a.total_elevation_gain, a.elev_high, a.elev_low,
                a.average_speed, a.max_speed, a.average_heartrate, a.max_heartrate,
                a.average_cadence, a.average_watts, a.weighted_average_watts, a.max_watts,
                a.calories, a.suffer_score, a.average_temp, a.device_name, a.description,
                a.start_lat, a.start_lng, a.end_lat, a.end_lng,
                a.map_summary_polyline, a.map_polyline,
                a.detail_synced_at, a.streams_synced_at, a.streams_path, a.streams_point_count,
                g.name AS gear_name
            FROM activities a
            LEFT JOIN gear g ON g.id = a.gear_id
            WHERE a.id = ?
            """,
            (activity_id,),
        ).fetchone()
        if not row:
            return None

        laps = [
            dict(r)
            for r in self.conn.execute(
                """
                SELECT lap_index, name, elapsed_time, moving_time, distance,
                       average_speed, max_speed, average_heartrate, max_heartrate,
                       average_cadence, average_watts, total_elevation_gain
                FROM laps
                WHERE activity_id = ?
                ORDER BY lap_index ASC
                """,
                (activity_id,),
            ).fetchall()
        ]

        splits = [
            dict(r)
            for r in self.conn.execute(
                """
                SELECT split, distance, elapsed_time, moving_time,
                       elevation_difference, average_speed, average_heartrate, pace_zone
                FROM splits_metric
                WHERE activity_id = ?
                ORDER BY split ASC
                """,
                (activity_id,),
            ).fetchall()
        ]

        data = dict(row)
        exact_places, point_places = self._load_place_lookup()
        place_label = self._match_place_label(
            data.get("start_lat"), data.get("start_lng"), exact_places, point_places
        )
        data["start_place"] = place_label
        data["start_city"] = self._city_from_label(place_label)
        data["laps"] = laps
        data["splits_metric"] = splits
        return data

    def get_activity_streams_data(
        self, activity_id: int, max_points: int = 1200
    ) -> dict[str, Any] | None:
        """Read per-second telemetry from Parquet, downsampling evenly if needed."""
        row = self.conn.execute(
            "SELECT streams_path FROM activities WHERE id = ?", (activity_id,)
        ).fetchone()
        if not row or not row["streams_path"]:
            return None

        parquet_path = (self.db_path.parent / row["streams_path"]).resolve()
        streams_root = self.streams_dir.resolve()
        if not parquet_path.is_relative_to(streams_root) or not parquet_path.exists():
            return None

        stream_cols = [
            "time",
            "distance",
            "lat",
            "lng",
            "altitude",
            "velocity_smooth",
            "heartrate",
            "cadence",
            "watts",
            "temp",
            "grade_smooth",
        ]
        table = pq.read_table(parquet_path, columns=stream_cols)
        n = table.num_rows
        if n == 0:
            return None

        step = max(1, (n + max_points - 1) // max_points)

        def _col(name: str) -> list[Any]:
            vals = table.column(name).to_pylist()
            return vals[::step] if step > 1 else vals

        times = _col("time")
        lats = _col("lat")
        lngs = _col("lng")
        coords = [
            [round(lat, 6), round(lng, 6)]
            for lat, lng in zip(lats, lngs)
            if lat is not None and lng is not None
        ]

        return {
            "activity_id": activity_id,
            "total_points": n,
            "sampled_points": len(times),
            "time": times,
            "distance": [round(v / 1000.0, 3) if v is not None else None for v in _col("distance")],
            "altitude": [round(v, 1) if v is not None else None for v in _col("altitude")],
            "velocity_smooth": [round(v, 3) if v is not None else None for v in _col("velocity_smooth")],
            "heartrate": _col("heartrate"),
            "cadence": _col("cadence"),
            "watts": _col("watts"),
            "temp": _col("temp"),
            "grade_smooth": [round(v, 1) if v is not None else None for v in _col("grade_smooth")],
            "coords": coords,
        }

    # ---------- Coach Insights & Aggregations ----------

    @staticmethod
    def _normalize_insight_sport(sport: str | None) -> str:
        if not sport or sport.strip() == "" or sport.strip().lower() == "all":
            return "All"
        return sport.strip()

    def get_coach_goal(self, sport: str | None) -> str:
        norm = self._normalize_insight_sport(sport)
        row = self.conn.execute(
            "SELECT goal FROM coach_goals WHERE sport = ?", (norm,)
        ).fetchone()
        return str(row["goal"]) if row and row["goal"] else ""

    def set_coach_goal(self, sport: str | None, goal: str) -> str:
        norm = self._normalize_insight_sport(sport)
        cleaned = goal.strip()
        if not cleaned:
            self.conn.execute("DELETE FROM coach_goals WHERE sport = ?", (norm,))
            self.conn.commit()
            return ""
        self.conn.execute(
            """
            INSERT INTO coach_goals (sport, goal, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(sport) DO UPDATE SET
                goal = excluded.goal,
                updated_at = excluded.updated_at
            """,
            (norm, cleaned, _utc_now_iso()),
        )
        self.conn.commit()
        return cleaned

    def count_new_activities_since(
        self, sport: str | None, since_epoch: int | None
    ) -> int:
        norm = self._normalize_insight_sport(sport)
        where = ["start_epoch IS NOT NULL"]
        params: list[Any] = []
        if norm != "All":
            where.append("COALESCE(sport_type, type, 'Unknown') = ?")
            params.append(norm)
        if since_epoch is not None:
            where.append("start_epoch > ?")
            params.append(int(since_epoch))
        row = self.conn.execute(
            f"SELECT COUNT(*) AS cnt FROM activities WHERE {' AND '.join(where)}",
            params,
        ).fetchone()
        return int(row["cnt"] or 0) if row else 0

    def get_insight_context(
        self, sport: str | None = None, now_epoch: int | None = None
    ) -> dict[str, Any]:
        """Build compact 7d / 30d / 365d training analytics for the AI Coach and UI KPIs."""
        norm_sport = self._normalize_insight_sport(sport)
        ref_epoch = int(now_epoch if now_epoch is not None else time.time())
        cutoff_7d = ref_epoch - 7 * 86400
        cutoff_30d = ref_epoch - 30 * 86400
        cutoff_60d = ref_epoch - 60 * 86400
        cutoff_365d = ref_epoch - 365 * 86400

        available_sports = [
            r["sport"]
            for r in self.conn.execute(
                """
                SELECT COALESCE(sport_type, type, 'Unknown') AS sport, COUNT(*) AS cnt
                FROM activities
                GROUP BY sport
                ORDER BY cnt DESC, sport ASC
                """
            ).fetchall()
            if r["sport"]
        ]

        where = ["start_epoch IS NOT NULL"]
        params: list[Any] = []
        if norm_sport != "All":
            where.append("COALESCE(sport_type, type, 'Unknown') = ?")
            params.append(norm_sport)
        where_sql = " AND ".join(where)

        latest_row = self.conn.execute(
            f"""
            SELECT
                COUNT(*) AS total_count,
                MAX(start_epoch) AS latest_epoch
            FROM activities
            WHERE {where_sql}
            """,
            params,
        ).fetchone()
        total_all_time = int(latest_row["total_count"] or 0) if latest_row else 0
        latest_epoch = (
            int(latest_row["latest_epoch"])
            if latest_row and latest_row["latest_epoch"] is not None
            else None
        )
        latest_date: str | None = None
        latest_name: str | None = None
        if latest_epoch is not None:
            lr = self.conn.execute(
                f"""
                SELECT start_date_local, name
                FROM activities
                WHERE {where_sql} AND start_epoch = ?
                ORDER BY id DESC LIMIT 1
                """,
                [*params, latest_epoch],
            ).fetchone()
            if lr:
                latest_date = str(lr["start_date_local"] or "")[:10] or None
                latest_name = lr["name"]

        def _window_kpis(start_ep: int, end_ep: int | None = None) -> dict[str, Any]:
            w_clauses = [where_sql, "start_epoch >= ?"]
            w_params: list[Any] = [*params, start_ep]
            if end_ep is not None:
                w_clauses.append("start_epoch < ?")
                w_params.append(end_ep)
            r = self.conn.execute(
                f"""
                SELECT
                    COUNT(*) AS sessions,
                    COALESCE(SUM(distance), 0) / 1000.0 AS distance_km,
                    COALESCE(SUM(moving_time), 0) AS moving_time_sec,
                    COALESCE(SUM(total_elevation_gain), 0) AS elevation_m,
                    AVG(CASE WHEN average_speed > 0.1 THEN average_speed END) AS avg_speed_mps,
                    AVG(CASE WHEN average_heartrate > 0 THEN average_heartrate END) AS avg_hr,
                    MAX(CASE WHEN max_heartrate > 0 THEN max_heartrate END) AS max_hr,
                    AVG(CASE WHEN average_watts > 0 THEN average_watts END) AS avg_watts,
                    COALESCE(SUM(CASE WHEN suffer_score > 0 THEN suffer_score ELSE 0 END), 0) AS suffer_score,
                    SUM(CASE WHEN workout_type IN (1, 11) THEN 1 ELSE 0 END) AS races_count,
                    MAX(distance) / 1000.0 AS longest_km
                FROM activities
                WHERE {' AND '.join(w_clauses)}
                """,
                w_params,
            ).fetchone()
            sessions = int(r["sessions"] or 0) if r else 0
            return {
                "sessions": sessions,
                "distance_km": round(float(r["distance_km"] or 0.0), 1) if r else 0.0,
                "moving_time_sec": int(r["moving_time_sec"] or 0) if r else 0,
                "moving_hours": round(float(r["moving_time_sec"] or 0) / 3600.0, 1) if r else 0.0,
                "elevation_m": round(float(r["elevation_m"] or 0.0)) if r else 0,
                "avg_speed_mps": round(float(r["avg_speed_mps"]), 3) if r and r["avg_speed_mps"] else None,
                "avg_hr": round(float(r["avg_hr"]), 1) if r and r["avg_hr"] else None,
                "max_hr": round(float(r["max_hr"])) if r and r["max_hr"] else None,
                "avg_watts": round(float(r["avg_watts"]), 1) if r and r["avg_watts"] else None,
                "suffer_score": round(float(r["suffer_score"] or 0.0), 1) if r else 0.0,
                "races_count": int(r["races_count"] or 0) if r else 0,
                "longest_km": round(float(r["longest_km"] or 0.0), 1) if r and r["longest_km"] else 0.0,
            }

        kpis_7d = _window_kpis(cutoff_7d)
        kpis_30d = _window_kpis(cutoff_30d)
        kpis_prev_30d = _window_kpis(cutoff_60d, cutoff_30d)
        kpis_365d = _window_kpis(cutoff_365d)

        # Last 7 days detailed sessions (including Strava descriptions)
        recent_rows = self.conn.execute(
            f"""
            SELECT
                id, name, COALESCE(sport_type, type, 'Unknown') AS sport,
                start_date_local, distance, moving_time, total_elevation_gain,
                average_speed, average_heartrate, max_heartrate,
                average_cadence, average_watts, weighted_average_watts,
                suffer_score, workout_type, description
            FROM activities
            WHERE {where_sql} AND start_epoch >= ?
            ORDER BY start_epoch DESC
            LIMIT 25
            """,
            [*params, cutoff_7d],
        ).fetchall()

        sessions_7d: list[dict[str, Any]] = []
        session_ids_7d = [int(r["id"]) for r in recent_rows]

        laps_by_act: dict[int, list[dict[str, Any]]] = {}
        splits_by_act: dict[int, list[dict[str, Any]]] = {}
        if session_ids_7d:
            placeholders = ",".join("?" for _ in session_ids_7d)
            for lr in self.conn.execute(
                f"""
                SELECT activity_id, lap_index, distance, moving_time,
                       average_speed, average_heartrate, average_watts
                FROM laps
                WHERE activity_id IN ({placeholders})
                ORDER BY activity_id ASC, lap_index ASC
                """,
                session_ids_7d,
            ).fetchall():
                aid = int(lr["activity_id"])
                laps_by_act.setdefault(aid, []).append(
                    {
                        "lap": int(lr["lap_index"]),
                        "distance_km": round(float(lr["distance"] or 0.0) / 1000.0, 2),
                        "moving_time_sec": int(lr["moving_time"] or 0),
                        "avg_speed_mps": round(float(lr["average_speed"]), 3) if lr["average_speed"] else None,
                        "avg_hr": round(float(lr["average_heartrate"]), 1) if lr["average_heartrate"] else None,
                        "avg_watts": round(float(lr["average_watts"]), 1) if lr["average_watts"] else None,
                    }
                )

            for sr in self.conn.execute(
                f"""
                SELECT activity_id, split, distance, moving_time,
                       average_speed, average_heartrate
                FROM splits_metric
                WHERE activity_id IN ({placeholders})
                ORDER BY activity_id ASC, split ASC
                """,
                session_ids_7d,
            ).fetchall():
                aid = int(sr["activity_id"])
                splits_by_act.setdefault(aid, []).append(
                    {
                        "split": int(sr["split"]),
                        "distance": float(sr["distance"] or 0.0),
                        "avg_speed_mps": float(sr["average_speed"]) if sr["average_speed"] else None,
                        "avg_hr": float(sr["average_heartrate"]) if sr["average_heartrate"] else None,
                    }
                )

        def _summarize_splits(splits: list[dict[str, Any]]) -> dict[str, Any] | None:
            # Keep full-ish km splits (>= 700m) for reliable first-half vs second-half comparison
            full_splits = [s for s in splits if s["distance"] >= 700.0 and (s["avg_speed_mps"] or 0) > 0.1]
            if len(full_splits) < 4:
                return None
            mid = len(full_splits) // 2
            first_half = full_splits[:mid]
            second_half = full_splits[mid:]

            def _avg(vals: list[float]) -> float | None:
                return round(sum(vals) / len(vals), 3) if vals else None

            spd1 = _avg([s["avg_speed_mps"] for s in first_half if s["avg_speed_mps"]])
            spd2 = _avg([s["avg_speed_mps"] for s in second_half if s["avg_speed_mps"]])
            hr1_vals = [s["avg_hr"] for s in first_half if s["avg_hr"] and s["avg_hr"] > 0]
            hr2_vals = [s["avg_hr"] for s in second_half if s["avg_hr"] and s["avg_hr"] > 0]
            hr1 = round(sum(hr1_vals) / len(hr1_vals), 1) if hr1_vals else None
            hr2 = round(sum(hr2_vals) / len(hr2_vals), 1) if hr2_vals else None

            speed_delta_pct = (
                round(((spd2 - spd1) / spd1) * 100.0, 1) if (spd1 and spd2 and spd1 > 0) else None
            )
            hr_drift_bpm = round(hr2 - hr1, 1) if (hr1 is not None and hr2 is not None) else None
            all_speeds = [s["avg_speed_mps"] for s in full_splits if s["avg_speed_mps"]]
            return {
                "splits_count": len(full_splits),
                "first_half_speed_mps": spd1,
                "second_half_speed_mps": spd2,
                "speed_delta_pct": speed_delta_pct,
                "first_half_hr": hr1,
                "second_half_hr": hr2,
                "hr_drift_bpm": hr_drift_bpm,
                "fastest_km_speed_mps": round(max(all_speeds), 3) if all_speeds else None,
                "slowest_km_speed_mps": round(min(all_speeds), 3) if all_speeds else None,
            }

        for r in recent_rows:
            aid = int(r["id"])
            desc = (r["description"] or "").strip()
            if len(desc) > 240:
                desc = desc[:237] + "..."
            act_laps = laps_by_act.get(aid) or []
            # Only attach laps when there are multiple laps (structured workout / intervals / auto-laps)
            laps_summary = act_laps[:20] if len(act_laps) > 1 else None
            splits_summary = _summarize_splits(splits_by_act.get(aid) or [])
            sessions_7d.append(
                {
                    "id": aid,
                    "date": str(r["start_date_local"] or "")[:10],
                    "name": r["name"] or "Untitled",
                    "sport": r["sport"],
                    "distance_km": round(float(r["distance"] or 0.0) / 1000.0, 2),
                    "moving_time_sec": int(r["moving_time"] or 0),
                    "elevation_m": round(float(r["total_elevation_gain"] or 0.0)),
                    "avg_speed_mps": round(float(r["average_speed"]), 3) if r["average_speed"] else None,
                    "avg_hr": round(float(r["average_heartrate"]), 1) if r["average_heartrate"] else None,
                    "max_hr": round(float(r["max_heartrate"])) if r["max_heartrate"] else None,
                    "avg_cadence": round(float(r["average_cadence"]), 1) if r["average_cadence"] else None,
                    "avg_watts": round(float(r["average_watts"]), 1) if r["average_watts"] else None,
                    "weighted_watts": round(float(r["weighted_average_watts"]), 1) if r["weighted_average_watts"] else None,
                    "suffer_score": round(float(r["suffer_score"]), 1) if r["suffer_score"] else None,
                    "is_race": r["workout_type"] in (1, 11),
                    "description": desc or None,
                    "laps": laps_summary,
                    "splits_summary": splits_summary,
                }
            )

        # Last 30 days weekly breakdown (grouped by ISO week)
        weekly_rows = self.conn.execute(
            f"""
            SELECT
                strftime('%Y-W%W', start_date_local) AS week_key,
                MIN(substr(start_date_local, 1, 10)) AS week_start,
                COUNT(*) AS sessions,
                COALESCE(SUM(distance), 0) / 1000.0 AS distance_km,
                COALESCE(SUM(moving_time), 0) AS moving_time_sec,
                COALESCE(SUM(total_elevation_gain), 0) AS elevation_m,
                AVG(CASE WHEN average_speed > 0.1 THEN average_speed END) AS avg_speed_mps,
                AVG(CASE WHEN average_heartrate > 0 THEN average_heartrate END) AS avg_hr
            FROM activities
            WHERE {where_sql} AND start_epoch >= ?
            GROUP BY week_key
            ORDER BY week_key ASC
            """,
            [*params, cutoff_30d],
        ).fetchall()
        weekly_30d = [
            {
                "week": r["week_key"],
                "week_start": r["week_start"],
                "sessions": int(r["sessions"] or 0),
                "distance_km": round(float(r["distance_km"] or 0.0), 1),
                "moving_hours": round(float(r["moving_time_sec"] or 0) / 3600.0, 1),
                "elevation_m": round(float(r["elevation_m"] or 0.0)),
                "avg_speed_mps": round(float(r["avg_speed_mps"]), 3) if r["avg_speed_mps"] else None,
                "avg_hr": round(float(r["avg_hr"]), 1) if r["avg_hr"] else None,
            }
            for r in weekly_rows
        ]

        # Key sessions in last 30d (races or longest)
        key_rows = self.conn.execute(
            f"""
            SELECT
                start_date_local, name, COALESCE(sport_type, type, 'Unknown') AS sport,
                distance, moving_time, total_elevation_gain, average_speed,
                average_heartrate, workout_type
            FROM activities
            WHERE {where_sql} AND start_epoch >= ?
            ORDER BY (CASE WHEN workout_type IN (1, 11) THEN 1 ELSE 0 END) DESC, distance DESC
            LIMIT 5
            """,
            [*params, cutoff_30d],
        ).fetchall()
        key_sessions_30d = [
            {
                "date": str(r["start_date_local"] or "")[:10],
                "name": r["name"] or "Untitled",
                "sport": r["sport"],
                "distance_km": round(float(r["distance"] or 0.0) / 1000.0, 2),
                "moving_time_sec": int(r["moving_time"] or 0),
                "elevation_m": round(float(r["total_elevation_gain"] or 0.0)),
                "avg_speed_mps": round(float(r["average_speed"]), 3) if r["average_speed"] else None,
                "avg_hr": round(float(r["average_heartrate"]), 1) if r["average_heartrate"] else None,
                "is_race": r["workout_type"] in (1, 11),
            }
            for r in key_rows
        ]

        # Last 365 days monthly breakdown
        monthly_rows = self.conn.execute(
            f"""
            SELECT
                substr(start_date_local, 1, 7) AS month,
                COUNT(*) AS sessions,
                COALESCE(SUM(distance), 0) / 1000.0 AS distance_km,
                COALESCE(SUM(moving_time), 0) AS moving_time_sec,
                COALESCE(SUM(total_elevation_gain), 0) AS elevation_m,
                AVG(CASE WHEN average_speed > 0.1 THEN average_speed END) AS avg_speed_mps,
                AVG(CASE WHEN average_heartrate > 0 THEN average_heartrate END) AS avg_hr
            FROM activities
            WHERE {where_sql} AND start_epoch >= ?
            GROUP BY month
            ORDER BY month ASC
            """,
            [*params, cutoff_365d],
        ).fetchall()
        monthly_365d = [
            {
                "month": r["month"],
                "sessions": int(r["sessions"] or 0),
                "distance_km": round(float(r["distance_km"] or 0.0), 1),
                "moving_hours": round(float(r["moving_time_sec"] or 0) / 3600.0, 1),
                "elevation_m": round(float(r["elevation_m"] or 0.0)),
                "avg_speed_mps": round(float(r["avg_speed_mps"]), 3) if r["avg_speed_mps"] else None,
                "avg_hr": round(float(r["avg_hr"]), 1) if r["avg_hr"] else None,
            }
            for r in monthly_rows
        ]

        # Sport breakdown over 365d when viewing All Sports
        sport_breakdown_365d: list[dict[str, Any]] = []
        if norm_sport == "All":
            sb_rows = self.conn.execute(
                """
                SELECT
                    COALESCE(sport_type, type, 'Unknown') AS sport,
                    COUNT(*) AS sessions,
                    COALESCE(SUM(distance), 0) / 1000.0 AS distance_km,
                    COALESCE(SUM(moving_time), 0) AS moving_time_sec
                FROM activities
                WHERE start_epoch IS NOT NULL AND start_epoch >= ?
                GROUP BY sport
                ORDER BY moving_time_sec DESC
                LIMIT 10
                """,
                (cutoff_365d,),
            ).fetchall()
            sport_breakdown_365d = [
                {
                    "sport": r["sport"],
                    "sessions": int(r["sessions"] or 0),
                    "distance_km": round(float(r["distance_km"] or 0.0), 1),
                    "moving_hours": round(float(r["moving_time_sec"] or 0) / 3600.0, 1),
                }
                for r in sb_rows
            ]

        return {
            "sport": norm_sport,
            "available_sports": available_sports,
            "generated_reference_date": datetime.fromtimestamp(ref_epoch, tz=timezone.utc).strftime("%Y-%m-%d"),
            "total_activities_all_time": total_all_time,
            "latest_activity_epoch": latest_epoch,
            "latest_activity_date": latest_date,
            "latest_activity_name": latest_name,
            "goal": self.get_coach_goal(norm_sport),
            "wellness": self.get_wellness_coach_summary(),
            "windows": {
                "last_7d": {
                    "kpis": kpis_7d,
                    "sessions": sessions_7d,
                },
                "last_30d": {
                    "kpis": kpis_30d,
                    "prev_30d_kpis": kpis_prev_30d,
                    "weekly_breakdown": weekly_30d,
                    "key_sessions": key_sessions_30d,
                },
                "last_365d": {
                    "kpis": kpis_365d,
                    "monthly_breakdown": monthly_365d,
                    "sport_breakdown": sport_breakdown_365d,
                },
            },
        }

    def save_coach_insight(
        self,
        *,
        sport: str,
        language: str,
        provider: str,
        model: str,
        goal: str | None,
        latest_activity_epoch: int | None,
        latest_activity_date: str | None,
        data_summary: dict[str, Any],
        report: dict[str, Any],
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> dict[str, Any]:
        norm_sport = self._normalize_insight_sport(sport)
        now = _utc_now_iso()
        cur = self.conn.execute(
            """
            INSERT INTO coach_insights (
                sport, language, provider, model, goal, generated_at,
                latest_activity_epoch, latest_activity_date,
                data_summary_json, report_json, input_tokens, output_tokens
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                norm_sport,
                language,
                provider,
                model,
                (goal or "").strip() or None,
                now,
                latest_activity_epoch,
                latest_activity_date,
                json.dumps(data_summary, ensure_ascii=False),
                json.dumps(report, ensure_ascii=False),
                input_tokens,
                output_tokens,
            ),
        )
        self.conn.commit()
        insight_id = int(cur.lastrowid)
        saved = self.get_coach_insight(insight_id)
        assert saved is not None
        return saved

    @staticmethod
    def _row_to_insight(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "sport": row["sport"],
            "language": row["language"],
            "provider": row["provider"],
            "model": row["model"],
            "goal": row["goal"] or "",
            "generated_at": row["generated_at"],
            "latest_activity_epoch": row["latest_activity_epoch"],
            "latest_activity_date": row["latest_activity_date"],
            "data_summary": json.loads(row["data_summary_json"]),
            "report": json.loads(row["report_json"]),
            "input_tokens": row["input_tokens"],
            "output_tokens": row["output_tokens"],
        }

    def get_coach_insight(self, insight_id: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM coach_insights WHERE id = ?", (insight_id,)
        ).fetchone()
        return self._row_to_insight(row) if row else None

    def list_coach_insights(
        self, sport: str | None = None, limit: int = 20
    ) -> list[dict[str, Any]]:
        norm_sport = self._normalize_insight_sport(sport)
        rows = self.conn.execute(
            """
            SELECT * FROM coach_insights
            WHERE sport = ?
            ORDER BY generated_at DESC, id DESC
            LIMIT ?
            """,
            (norm_sport, limit),
        ).fetchall()
        return [self._row_to_insight(r) for r in rows]

    def delete_coach_insight(self, insight_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM coach_insights WHERE id = ?", (insight_id,)
        )
        self.conn.commit()
        return cur.rowcount > 0

    # ---------- Personal Bests & Records ----------

    def get_records_analytics(
        self,
        sport: str | None = None,
        year: int | None = None,
    ) -> dict[str, Any]:
        """Compute session records, volume/streak records, Strava best efforts (with Top 3), and races."""
        norm_sport = self._normalize_insight_sport(sport)

        available_sports = [
            r["sport"]
            for r in self.conn.execute(
                """
                SELECT COALESCE(sport_type, type, 'Unknown') AS sport, COUNT(*) AS cnt
                FROM activities
                GROUP BY sport
                ORDER BY cnt DESC, sport ASC
                """
            ).fetchall()
            if r["sport"]
        ]

        # Default to the most practiced sport rather than mixing unrelated sports
        if norm_sport == "All" and available_sports:
            norm_sport = available_sports[0]

        yr_where = ""
        yr_params: list[Any] = []
        if norm_sport != "All":
            yr_where = "AND COALESCE(sport_type, type, 'Unknown') = ?"
            yr_params = [norm_sport]
        available_years = [
            int(r["yr"])
            for r in self.conn.execute(
                f"""
                SELECT DISTINCT substr(start_date_local, 1, 4) AS yr
                FROM activities
                WHERE start_date_local IS NOT NULL AND length(start_date_local) >= 4 {yr_where}
                ORDER BY yr DESC
                """,
                yr_params,
            ).fetchall()
            if r["yr"] and str(r["yr"]).isdigit()
        ]

        def _build_where(filter_year: int | None) -> tuple[str, list[Any]]:
            clauses: list[str] = []
            p: list[Any] = []
            if norm_sport != "All":
                clauses.append("COALESCE(sport_type, type, 'Unknown') = ?")
                p.append(norm_sport)
            if filter_year is not None:
                clauses.append("substr(start_date_local, 1, 4) = ?")
                p.append(str(filter_year))
            return ("WHERE " + " AND ".join(clauses)) if clauses else "", p

        where_sql, params = _build_where(year)

        def _top_activity(order_expr: str, extra_cond: str) -> dict[str, Any] | None:
            w = f"{where_sql} AND {extra_cond}" if where_sql else f"WHERE {extra_cond}"
            row = self.conn.execute(
                f"""
                SELECT
                    id, name, COALESCE(sport_type, type, 'Unknown') AS sport,
                    start_date_local, distance, moving_time, total_elevation_gain,
                    average_speed, average_heartrate, suffer_score,
                    average_watts, weighted_average_watts
                FROM activities
                {w}
                ORDER BY {order_expr} DESC, start_epoch DESC
                LIMIT 1
                """,
                params,
            ).fetchone()
            if not row:
                return None
            return {
                "activity_id": int(row["id"]),
                "name": row["name"] or "Untitled",
                "sport": row["sport"],
                "date": str(row["start_date_local"] or "")[:10],
                "distance_km": round(float(row["distance"] or 0.0) / 1000.0, 2),
                "moving_time": int(row["moving_time"] or 0),
                "elevation_m": round(float(row["total_elevation_gain"] or 0.0)),
                "average_speed": round(float(row["average_speed"]), 3) if row["average_speed"] else None,
                "average_heartrate": round(float(row["average_heartrate"]), 1) if row["average_heartrate"] else None,
                "suffer_score": round(float(row["suffer_score"]), 1) if row["suffer_score"] else None,
                "watts": round(float(row["weighted_average_watts"] or row["average_watts"]), 1)
                if (row["weighted_average_watts"] or row["average_watts"])
                else None,
            }

        # Minimum distance threshold for "fastest session" so tiny warmups/sprints don't skew it
        if norm_sport in ("Run", "TrailRun", "VirtualRun"):
            min_fast_dist = 3000.0
        elif norm_sport in ("Ride", "GravelRide", "MountainBikeRide", "VirtualRide"):
            min_fast_dist = 10000.0
        elif norm_sport == "Swim":
            min_fast_dist = 400.0
        else:
            min_fast_dist = 1500.0

        session_records = {
            "longest_distance": _top_activity("distance", "distance > 0"),
            "longest_duration": _top_activity("moving_time", "moving_time > 0"),
            "biggest_climb": _top_activity("total_elevation_gain", "total_elevation_gain > 0"),
            "fastest_session": _top_activity(
                "average_speed", f"average_speed > 0.2 AND distance >= {min_fast_dist}"
            ),
            "highest_effort": _top_activity("suffer_score", "suffer_score > 0"),
            "highest_power": _top_activity(
                "COALESCE(weighted_average_watts, average_watts)",
                "COALESCE(weighted_average_watts, average_watts) > 0 AND moving_time >= 600",
            ),
        }

        # Volume & Streak Records
        bm_row = self.conn.execute(
            f"""
            SELECT
                substr(start_date_local, 1, 7) AS ym,
                COUNT(*) AS sessions,
                COALESCE(SUM(distance), 0.0) / 1000.0 AS distance_km,
                COALESCE(SUM(moving_time), 0) / 3600.0 AS moving_hours,
                COALESCE(SUM(total_elevation_gain), 0.0) AS elevation_m
            FROM activities
            {where_sql}
            GROUP BY ym
            HAVING ym IS NOT NULL AND length(ym) = 7
            ORDER BY distance_km DESC, moving_hours DESC
            LIMIT 1
            """,
            params,
        ).fetchone()
        best_month = (
            {
                "month": bm_row["ym"],
                "sessions": int(bm_row["sessions"] or 0),
                "distance_km": round(float(bm_row["distance_km"] or 0.0), 1),
                "moving_hours": round(float(bm_row["moving_hours"] or 0.0), 1),
                "elevation_m": round(float(bm_row["elevation_m"] or 0.0)),
            }
            if bm_row
            else None
        )

        bw_row = self.conn.execute(
            f"""
            SELECT
                strftime('%Y-W%W', start_date_local) AS wk,
                MIN(substr(start_date_local, 1, 10)) AS week_start,
                COUNT(*) AS sessions,
                COALESCE(SUM(distance), 0.0) / 1000.0 AS distance_km,
                COALESCE(SUM(moving_time), 0) / 3600.0 AS moving_hours
            FROM activities
            {where_sql}
            GROUP BY wk
            HAVING wk IS NOT NULL
            ORDER BY distance_km DESC, moving_hours DESC
            LIMIT 1
            """,
            params,
        ).fetchone()
        best_week = (
            {
                "week": bw_row["wk"],
                "week_start": bw_row["week_start"],
                "sessions": int(bw_row["sessions"] or 0),
                "distance_km": round(float(bw_row["distance_km"] or 0.0), 1),
                "moving_hours": round(float(bw_row["moving_hours"] or 0.0), 1),
            }
            if bw_row
            else None
        )

        # Longest consecutive active days streak
        day_rows = self.conn.execute(
            f"""
            SELECT DISTINCT substr(start_date_local, 1, 10) AS d
            FROM activities
            {where_sql}
            ORDER BY d ASC
            """,
            params,
        ).fetchall()
        best_streak_len = 0
        best_streak_start: str | None = None
        best_streak_end: str | None = None
        cur_len = 0
        cur_start: str | None = None
        prev_ord: int | None = None
        for dr in day_rows:
            d_str = dr["d"]
            if not d_str or len(d_str) < 10:
                continue
            try:
                d_ord = datetime.strptime(d_str, "%Y-%m-%d").toordinal()
            except ValueError:
                continue
            if prev_ord is not None and d_ord == prev_ord + 1:
                cur_len += 1
            else:
                cur_len = 1
                cur_start = d_str
            if cur_len > best_streak_len:
                best_streak_len = cur_len
                best_streak_start = cur_start
                best_streak_end = d_str
            prev_ord = d_ord

        volume_records = {
            "best_month": best_month,
            "best_week": best_week,
            "longest_streak": (
                {
                    "days": best_streak_len,
                    "start_date": best_streak_start,
                    "end_date": best_streak_end,
                }
                if best_streak_len > 0
                else None
            ),
        }

        # Standard Distance Best Efforts from raw_detail_json (All-Time + selected Year comparison + Top 3)
        all_where, all_params = _build_where(None)
        be_where = f"{all_where} AND raw_detail_json IS NOT NULL" if all_where else "WHERE raw_detail_json IS NOT NULL"
        detail_rows = self.conn.execute(
            f"""
            SELECT id, name, COALESCE(sport_type, type, 'Unknown') AS sport,
                   start_date_local, updated_at, raw_detail_json
            FROM activities
            {be_where}
            """,
            all_params,
        ).fetchall()

        all_efforts_by_dist: dict[str, list[dict[str, Any]]] = {}
        year_efforts_by_dist: dict[str, list[dict[str, Any]]] = {}
        target_year_str = str(year) if year is not None else None

        for dr in detail_rows:
            aid = int(dr["id"])
            upd = str(dr["updated_at"] or "")
            cache_key = (aid, upd)
            parsed_efforts = _BEST_EFFORTS_CACHE.get(cache_key)
            if parsed_efforts is None:
                parsed_efforts = []
                try:
                    raw = json.loads(dr["raw_detail_json"])
                    for ef in raw.get("best_efforts") or []:
                        if not isinstance(ef, dict):
                            continue
                        raw_name = str(ef.get("name") or "").strip()
                        canon = _CANONICAL_EFFORT_MAP.get(raw_name.lower().replace("-", " ").strip())
                        if not canon:
                            continue
                        canon_name, canon_dist = canon
                        elapsed = int(ef.get("elapsed_time") or 0)
                        moving = int(ef.get("moving_time") or elapsed)
                        dist_m = float(ef.get("distance") or canon_dist)
                        if elapsed <= 0 or dist_m <= 0:
                            continue
                        parsed_efforts.append(
                            {
                                "distance_name": canon_name,
                                "distance_m": canon_dist,
                                "elapsed_time": elapsed,
                                "moving_time": moving,
                                "speed_mps": round(dist_m / elapsed, 3),
                            }
                        )
                except Exception:
                    parsed_efforts = []
                _BEST_EFFORTS_CACHE[cache_key] = parsed_efforts

            if not parsed_efforts:
                continue

            date_str = str(dr["start_date_local"] or "")[:10]
            act_name = dr["name"] or "Untitled"
            act_sport = dr["sport"]
            in_year = target_year_str is None or date_str.startswith(target_year_str)

            for ef in parsed_efforts:
                entry = {
                    "activity_id": aid,
                    "activity_name": act_name,
                    "sport": act_sport,
                    "date": date_str,
                    "elapsed_time": ef["elapsed_time"],
                    "moving_time": ef["moving_time"],
                    "speed_mps": ef["speed_mps"],
                }
                all_efforts_by_dist.setdefault(ef["distance_name"], []).append(entry)
                if in_year:
                    year_efforts_by_dist.setdefault(ef["distance_name"], []).append(entry)

        def _dedupe_top3(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
            sorted_entries = sorted(entries, key=lambda x: (x["elapsed_time"], x["date"]))
            top: list[dict[str, Any]] = []
            seen_acts: set[int] = set()
            for item in sorted_entries:
                if item["activity_id"] in seen_acts:
                    continue
                seen_acts.add(item["activity_id"])
                top.append(item)
                if len(top) >= 3:
                    break
            return top

        best_efforts: list[dict[str, Any]] = []
        for canon_name, canon_dist in _CANONICAL_EFFORT_ORDER:
            all_list = all_efforts_by_dist.get(canon_name)
            if not all_list:
                continue
            all_top3 = _dedupe_top3(all_list)
            all_best = all_top3[0]
            if year is not None:
                yr_list = year_efforts_by_dist.get(canon_name) or []
                yr_top3 = _dedupe_top3(yr_list)
                period_best = yr_top3[0] if yr_top3 else None
                delta_sec = (
                    period_best["elapsed_time"] - all_best["elapsed_time"]
                    if period_best is not None
                    else None
                )
                is_pr = bool(
                    period_best is not None and period_best["activity_id"] == all_best["activity_id"]
                )
            else:
                yr_top3 = all_top3
                period_best = all_best
                delta_sec = 0
                is_pr = True

            best_efforts.append(
                {
                    "distance_name": canon_name,
                    "distance_m": canon_dist,
                    "all_time_best": all_best,
                    "period_best": period_best,
                    "delta_sec": delta_sec,
                    "is_all_time_pr": is_pr,
                    "top3": yr_top3,
                    "all_time_top3": all_top3,
                    "attempts_count": len(year_efforts_by_dist.get(canon_name) or []) if year is not None else len(all_list),
                }
            )

        return {
            "filters": {
                "sport": norm_sport,
                "year": year,
                "available_sports": available_sports,
                "available_years": available_years,
            },
            "session_records": session_records,
            "volume_records": volume_records,
            "best_efforts": best_efforts,
        }

    # ------------------------------------------------------------------
    # Daily Health / Recovery (Garmin Connect Personal API)
    # ------------------------------------------------------------------

    def upsert_wellness_day(self, record: dict[str, Any], *, commit: bool = True) -> bool:
        """Insert or update a daily health/wellness record. Returns True if newly inserted."""
        day = str(record["date"]).strip()
        existed = (
            self.conn.execute(
                "SELECT 1 FROM wellness_daily WHERE date = ?", (day,)
            ).fetchone()
            is not None
        )
        now = _utc_now_iso()
        self.conn.execute(
            """
            INSERT INTO wellness_daily (
                date, source, resting_hr, hrv, hrv_sdnn,
                sleep_secs, sleep_deep_secs, sleep_rem_secs, sleep_light_secs, sleep_awake_secs,
                sleep_score, sleep_quality, readiness,
                stress, fatigue, soreness, mood,
                weight, steps, step_goal,
                moderate_intensity_mins, vigorous_intensity_mins,
                ctl, atl, ramp_rate, sp_o2, respiration,
                vo2_max, vo2_max_cycling,
                raw_json, updated_at
            ) VALUES (
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?,
                ?, ?
            )
            ON CONFLICT(date) DO UPDATE SET
                source = excluded.source,
                resting_hr = COALESCE(excluded.resting_hr, wellness_daily.resting_hr),
                hrv = COALESCE(excluded.hrv, wellness_daily.hrv),
                hrv_sdnn = COALESCE(excluded.hrv_sdnn, wellness_daily.hrv_sdnn),
                sleep_secs = COALESCE(excluded.sleep_secs, wellness_daily.sleep_secs),
                sleep_deep_secs = COALESCE(excluded.sleep_deep_secs, wellness_daily.sleep_deep_secs),
                sleep_rem_secs = COALESCE(excluded.sleep_rem_secs, wellness_daily.sleep_rem_secs),
                sleep_light_secs = COALESCE(excluded.sleep_light_secs, wellness_daily.sleep_light_secs),
                sleep_awake_secs = COALESCE(excluded.sleep_awake_secs, wellness_daily.sleep_awake_secs),
                sleep_score = COALESCE(excluded.sleep_score, wellness_daily.sleep_score),
                sleep_quality = COALESCE(excluded.sleep_quality, wellness_daily.sleep_quality),
                readiness = COALESCE(excluded.readiness, wellness_daily.readiness),
                stress = COALESCE(excluded.stress, wellness_daily.stress),
                fatigue = COALESCE(excluded.fatigue, wellness_daily.fatigue),
                soreness = COALESCE(excluded.soreness, wellness_daily.soreness),
                mood = COALESCE(excluded.mood, wellness_daily.mood),
                weight = COALESCE(excluded.weight, wellness_daily.weight),
                steps = COALESCE(excluded.steps, wellness_daily.steps),
                step_goal = COALESCE(excluded.step_goal, wellness_daily.step_goal),
                moderate_intensity_mins = COALESCE(excluded.moderate_intensity_mins, wellness_daily.moderate_intensity_mins),
                vigorous_intensity_mins = COALESCE(excluded.vigorous_intensity_mins, wellness_daily.vigorous_intensity_mins),
                ctl = COALESCE(excluded.ctl, wellness_daily.ctl),
                atl = COALESCE(excluded.atl, wellness_daily.atl),
                ramp_rate = COALESCE(excluded.ramp_rate, wellness_daily.ramp_rate),
                sp_o2 = COALESCE(excluded.sp_o2, wellness_daily.sp_o2),
                respiration = COALESCE(excluded.respiration, wellness_daily.respiration),
                vo2_max = COALESCE(excluded.vo2_max, wellness_daily.vo2_max),
                vo2_max_cycling = COALESCE(excluded.vo2_max_cycling, wellness_daily.vo2_max_cycling),
                raw_json = COALESCE(excluded.raw_json, wellness_daily.raw_json),
                updated_at = excluded.updated_at
            """,
            (
                day,
                str(record.get("source") or "garmin"),
                record.get("resting_hr"),
                record.get("hrv"),
                record.get("hrv_sdnn"),
                record.get("sleep_secs"),
                record.get("sleep_deep_secs"),
                record.get("sleep_rem_secs"),
                record.get("sleep_light_secs"),
                record.get("sleep_awake_secs"),
                record.get("sleep_score"),
                record.get("sleep_quality"),
                record.get("readiness"),
                record.get("stress"),
                record.get("fatigue"),
                record.get("soreness"),
                record.get("mood"),
                record.get("weight"),
                record.get("steps"),
                record.get("step_goal"),
                record.get("moderate_intensity_mins"),
                record.get("vigorous_intensity_mins"),
                record.get("ctl"),
                record.get("atl"),
                record.get("ramp_rate"),
                record.get("sp_o2"),
                record.get("respiration"),
                record.get("vo2_max"),
                record.get("vo2_max_cycling"),
                record.get("raw_json"),
                now,
            ),
        )
        if commit:
            self.conn.commit()
        return not existed

    def get_latest_wellness_date(self) -> str | None:
        row = self.conn.execute("SELECT MAX(date) AS latest FROM wellness_daily").fetchone()
        return str(row["latest"]) if row and row["latest"] else None

    @staticmethod
    def _rolling_avg(values: list[float | None], window: int = 7) -> list[float | None]:
        out: list[float | None] = []
        for idx in range(len(values)):
            start = max(0, idx - window + 1)
            chunk = [v for v in values[start : idx + 1] if v is not None]
            if chunk:
                out.append(round(sum(chunk) / len(chunk), 1))
            else:
                out.append(None)
        return out

    def get_wellness_analytics(self, days: int | None = 90) -> dict[str, Any]:
        """Return KPIs (latest, 7d vs 30d avg & delta) and daily time-series for the Health tab."""
        cov = self.conn.execute(
            "SELECT COUNT(*) AS total_days, MIN(date) AS oldest_date, MAX(date) AS newest_date FROM wellness_daily"
        ).fetchone()
        total_days = int(cov["total_days"] or 0) if cov else 0
        oldest_date = cov["oldest_date"] if cov else None
        newest_date = cov["newest_date"] if cov else None

        if total_days == 0:
            return {
                "coverage": {
                    "total_days": 0,
                    "oldest_date": None,
                    "newest_date": None,
                    "available_metrics": [],
                },
                "kpis": {},
                "series": {
                    "dates": [],
                    "hrv": [],
                    "hrv_7d": [],
                    "resting_hr": [],
                    "rhr_7d": [],
                    "sleep_hours": [],
                    "sleep_deep_hours": [],
                    "sleep_rem_hours": [],
                    "sleep_light_hours": [],
                    "sleep_score": [],
                    "readiness": [],
                    "stress": [],
                    "weight": [],
                    "steps": [],
                    "step_goal": [],
                    "moderate_intensity_mins": [],
                    "vigorous_intensity_mins": [],
                    "ctl": [],
                    "atl": [],
                    "tsb": [],
                    "vo2_max": [],
                    "vo2_max_cycling": [],
                },
            }

        # Fetch all rows for KPIs (last 30 days relative to newest_date) and requested window for charts
        all_rows = self.conn.execute(
            """
            SELECT
                date, resting_hr, hrv, hrv_sdnn, sleep_secs,
                sleep_deep_secs, sleep_rem_secs, sleep_light_secs, sleep_awake_secs,
                sleep_score, sleep_quality,
                readiness, stress, fatigue, soreness, mood, weight, steps, step_goal,
                moderate_intensity_mins, vigorous_intensity_mins,
                ctl, atl, ramp_rate, sp_o2, respiration, vo2_max, vo2_max_cycling
            FROM wellness_daily
            ORDER BY date ASC
            """
        ).fetchall()

        from datetime import date as _date, timedelta as _timedelta

        ref_day = _date.fromisoformat(str(newest_date))
        cutoff_7d = (ref_day - _timedelta(days=6)).isoformat()
        cutoff_30d = (ref_day - _timedelta(days=29)).isoformat()

        if days is not None and days > 0:
            window_start = (ref_day - _timedelta(days=days - 1)).isoformat()
            window_rows = [r for r in all_rows if str(r["date"]) >= window_start]
        else:
            window_rows = all_rows

        def _metric_kpi(
            getter: Any,
            *,
            digits: int = 1,
        ) -> dict[str, Any]:
            latest_val: float | None = None
            latest_date: str | None = None
            vals_7d: list[float] = []
            vals_30d: list[float] = []
            for r in all_rows:
                val = getter(r)
                if val is None:
                    continue
                d = str(r["date"])
                latest_val = val
                latest_date = d
                if d >= cutoff_7d:
                    vals_7d.append(val)
                if d >= cutoff_30d:
                    vals_30d.append(val)
            avg_7d = round(sum(vals_7d) / len(vals_7d), digits) if vals_7d else None
            avg_30d = round(sum(vals_30d) / len(vals_30d), digits) if vals_30d else None
            delta = (
                round(avg_7d - avg_30d, digits)
                if (avg_7d is not None and avg_30d is not None)
                else None
            )
            return {
                "latest": round(latest_val, digits) if latest_val is not None else None,
                "latest_date": latest_date,
                "avg_7d": avg_7d,
                "avg_30d": avg_30d,
                "delta_7d_vs_30d": delta,
            }

        def _sleep_hours(r: sqlite3.Row) -> float | None:
            return round(float(r["sleep_secs"]) / 3600.0, 2) if r["sleep_secs"] is not None else None

        def _tsb(r: sqlite3.Row) -> float | None:
            if r["ctl"] is not None and r["atl"] is not None:
                return float(r["ctl"]) - float(r["atl"])
            return None

        kpis = {
            "hrv": _metric_kpi(lambda r: float(r["hrv"]) if r["hrv"] is not None else None, digits=1),
            "resting_hr": _metric_kpi(
                lambda r: float(r["resting_hr"]) if r["resting_hr"] is not None else None, digits=1
            ),
            "sleep_hours": _metric_kpi(_sleep_hours, digits=2),
            "sleep_score": _metric_kpi(
                lambda r: float(r["sleep_score"]) if r["sleep_score"] is not None else None, digits=0
            ),
            "readiness": _metric_kpi(
                lambda r: float(r["readiness"]) if r["readiness"] is not None else None, digits=0
            ),
            "stress": _metric_kpi(
                lambda r: float(r["stress"]) if r["stress"] is not None else None, digits=0
            ),
            "weight": _metric_kpi(
                lambda r: float(r["weight"]) if r["weight"] is not None else None, digits=1
            ),
            "steps": _metric_kpi(
                lambda r: float(r["steps"]) if r["steps"] is not None else None, digits=0
            ),
            "ctl": _metric_kpi(
                lambda r: float(r["ctl"]) if r["ctl"] is not None else None, digits=1
            ),
            "atl": _metric_kpi(
                lambda r: float(r["atl"]) if r["atl"] is not None else None, digits=1
            ),
            "tsb": _metric_kpi(_tsb, digits=1),
            "vo2_max": _metric_kpi(
                lambda r: float(r["vo2_max"]) if r["vo2_max"] is not None else None, digits=1
            ),
            "vo2_max_cycling": _metric_kpi(
                lambda r: float(r["vo2_max_cycling"]) if r["vo2_max_cycling"] is not None else None, digits=1
            ),
        }

        dates: list[str] = []
        hrv_s: list[float | None] = []
        rhr_s: list[float | None] = []
        sleep_h_s: list[float | None] = []
        sleep_deep_s: list[float | None] = []
        sleep_rem_s: list[float | None] = []
        sleep_light_s: list[float | None] = []
        sleep_sc_s: list[float | None] = []
        readiness_s: list[float | None] = []
        stress_s: list[int | None] = []
        weight_s: list[float | None] = []
        steps_s: list[int | None] = []
        step_goal_s: list[int | None] = []
        mod_mins_s: list[int | None] = []
        vig_mins_s: list[int | None] = []
        ctl_s: list[float | None] = []
        atl_s: list[float | None] = []
        tsb_s: list[float | None] = []
        vo2_s: list[float | None] = []
        vo2_cyc_s: list[float | None] = []

        for r in window_rows:
            dates.append(str(r["date"]))
            hrv_s.append(round(float(r["hrv"]), 1) if r["hrv"] is not None else None)
            rhr_s.append(round(float(r["resting_hr"]), 1) if r["resting_hr"] is not None else None)
            sleep_h_s.append(
                round(float(r["sleep_secs"]) / 3600.0, 2) if r["sleep_secs"] is not None else None
            )
            sleep_deep_s.append(
                round(float(r["sleep_deep_secs"]) / 3600.0, 2) if r["sleep_deep_secs"] is not None else None
            )
            sleep_rem_s.append(
                round(float(r["sleep_rem_secs"]) / 3600.0, 2) if r["sleep_rem_secs"] is not None else None
            )
            sleep_light_s.append(
                round(float(r["sleep_light_secs"]) / 3600.0, 2) if r["sleep_light_secs"] is not None else None
            )
            sleep_sc_s.append(
                round(float(r["sleep_score"]), 0) if r["sleep_score"] is not None else None
            )
            readiness_s.append(
                round(float(r["readiness"]), 0) if r["readiness"] is not None else None
            )
            stress_s.append(int(r["stress"]) if r["stress"] is not None else None)
            weight_s.append(round(float(r["weight"]), 1) if r["weight"] is not None else None)
            steps_s.append(int(r["steps"]) if r["steps"] is not None else None)
            step_goal_s.append(int(r["step_goal"]) if r["step_goal"] is not None else None)
            mod_mins_s.append(int(r["moderate_intensity_mins"]) if r["moderate_intensity_mins"] is not None else None)
            vig_mins_s.append(int(r["vigorous_intensity_mins"]) if r["vigorous_intensity_mins"] is not None else None)
            ctl_v = round(float(r["ctl"]), 1) if r["ctl"] is not None else None
            atl_v = round(float(r["atl"]), 1) if r["atl"] is not None else None
            ctl_s.append(ctl_v)
            atl_s.append(atl_v)
            tsb_s.append(round(ctl_v - atl_v, 1) if (ctl_v is not None and atl_v is not None) else None)
            vo2_s.append(round(float(r["vo2_max"]), 1) if r["vo2_max"] is not None else None)
            vo2_cyc_s.append(round(float(r["vo2_max_cycling"]), 1) if r["vo2_max_cycling"] is not None else None)

        available_metrics = [
            name
            for name, arr in (
                ("hrv", hrv_s),
                ("resting_hr", rhr_s),
                ("sleep_hours", sleep_h_s),
                ("sleep_score", sleep_sc_s),
                ("readiness", readiness_s),
                ("stress", stress_s),
                ("weight", weight_s),
                ("steps", steps_s),
                ("ctl", ctl_s),
                ("vo2_max", vo2_s),
                ("vo2_max_cycling", vo2_cyc_s),
            )
            if any(v is not None for v in arr)
        ]

        return {
            "coverage": {
                "total_days": total_days,
                "oldest_date": oldest_date,
                "newest_date": newest_date,
                "available_metrics": available_metrics,
            },
            "kpis": kpis,
            "series": {
                "dates": dates,
                "hrv": hrv_s,
                "hrv_7d": self._rolling_avg(hrv_s, 7),
                "resting_hr": rhr_s,
                "rhr_7d": self._rolling_avg(rhr_s, 7),
                "sleep_hours": sleep_h_s,
                "sleep_deep_hours": sleep_deep_s,
                "sleep_rem_hours": sleep_rem_s,
                "sleep_light_hours": sleep_light_s,
                "sleep_score": sleep_sc_s,
                "readiness": readiness_s,
                "stress": stress_s,
                "weight": weight_s,
                "steps": steps_s,
                "step_goal": step_goal_s,
                "moderate_intensity_mins": mod_mins_s,
                "vigorous_intensity_mins": vig_mins_s,
                "ctl": ctl_s,
                "atl": atl_s,
                "tsb": tsb_s,
                "vo2_max": vo2_s,
                "vo2_max_cycling": vo2_cyc_s,
            },
        }

    def get_wellness_coach_summary(self) -> dict[str, Any] | None:
        """Compact 7d vs 30d health/recovery summary for AI Coach Insights, or None if empty."""
        data = self.get_wellness_analytics(days=14)
        cov = data["coverage"]
        if cov["total_days"] == 0 or not cov["available_metrics"]:
            return None

        kpis = data["kpis"]
        summary_metrics: dict[str, Any] = {}
        for key in ("hrv", "resting_hr", "sleep_hours", "sleep_score", "readiness", "stress", "weight", "steps", "vo2_max", "vo2_max_cycling"):
            entry = kpis.get(key) or {}
            if entry.get("latest") is not None or entry.get("avg_7d") is not None:
                summary_metrics[key] = {
                    "latest": entry.get("latest"),
                    "avg_7d": entry.get("avg_7d"),
                    "avg_30d": entry.get("avg_30d"),
                    "delta_7d_vs_30d": entry.get("delta_7d_vs_30d"),
                }

        series = data["series"]
        recent_days: list[dict[str, Any]] = []
        n = len(series["dates"])
        for idx in range(max(0, n - 7), n):
            day_item: dict[str, Any] = {"date": series["dates"][idx]}
            if series["hrv"][idx] is not None:
                day_item["hrv_ms"] = series["hrv"][idx]
            if series["resting_hr"][idx] is not None:
                day_item["resting_hr_bpm"] = series["resting_hr"][idx]
            if series["sleep_hours"][idx] is not None:
                day_item["sleep_hours"] = series["sleep_hours"][idx]
            if series["sleep_score"][idx] is not None:
                day_item["sleep_score"] = series["sleep_score"][idx]
            if series["readiness"][idx] is not None:
                day_item["readiness"] = series["readiness"][idx]
            if series["tsb"][idx] is not None:
                day_item["form_tsb"] = series["tsb"][idx]
            if len(day_item) > 1:
                recent_days.append(day_item)

        return {
            "latest_date": cov["newest_date"],
            "total_days_archived": cov["total_days"],
            "metrics_7d_vs_30d": summary_metrics,
            "recent_7_days": recent_days,
        }

    # ---------- Coach Chat Persistence & 365-Day Context Builders ----------

    def list_coach_chat_messages(
        self, context_key: str, *, limit: int = 40
    ) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT id, context_key, role, content, provider, model, created_at
            FROM coach_chat_messages
            WHERE context_key = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (context_key, max(1, min(100, int(limit)))),
        ).fetchall()
        rows.reverse()
        return [
            {
                "id": int(r["id"]),
                "context_key": str(r["context_key"]),
                "role": str(r["role"]),
                "content": str(r["content"]),
                "provider": r["provider"],
                "model": r["model"],
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]

    def append_coach_chat_message(
        self,
        context_key: str,
        role: str,
        content: str,
        *,
        provider: str | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        now_iso = _utc_now_iso()
        cur = self.conn.execute(
            """
            INSERT INTO coach_chat_messages (context_key, role, content, provider, model, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (context_key, role, content, provider, model, now_iso),
        )
        self.conn.commit()
        return {
            "id": int(cur.lastrowid),
            "context_key": context_key,
            "role": role,
            "content": content,
            "provider": provider,
            "model": model,
            "created_at": now_iso,
        }

    def clear_coach_chat_messages(self, context_key: str) -> int:
        cur = self.conn.execute(
            "DELETE FROM coach_chat_messages WHERE context_key = ?",
            (context_key,),
        )
        self.conn.commit()
        return int(cur.rowcount or 0)

    def clear_all_coach_chat_messages(self) -> int:
        cur = self.conn.execute("DELETE FROM coach_chat_messages")
        self.conn.commit()
        return int(cur.rowcount or 0)

    def _get_wellness_range_summary(
        self,
        *,
        days: int = 30,
        end_date_iso: str | None = None,
    ) -> dict[str, Any] | None:
        """Compact wellness summary strictly capped to max 365 days ending at end_date_iso (or latest)."""
        capped_days = max(1, min(365, int(days)))
        if end_date_iso:
            ref_str = end_date_iso[:10]
        else:
            ref_str = self.get_latest_wellness_date()
        if not ref_str:
            return None

        from datetime import date as _date, timedelta as _timedelta

        try:
            ref_day = _date.fromisoformat(ref_str)
        except ValueError:
            return None

        start_str = (ref_day - _timedelta(days=capped_days - 1)).isoformat()
        rows = self.conn.execute(
            """
            SELECT
                date, resting_hr, hrv, sleep_secs, sleep_score,
                readiness, stress, weight, steps, vo2_max, vo2_max_cycling,
                ctl, atl
            FROM wellness_daily
            WHERE date >= ? AND date <= ?
            ORDER BY date ASC
            """,
            (start_str, ref_str),
        ).fetchall()
        if not rows:
            return None

        cutoff_7d = (ref_day - _timedelta(days=6)).isoformat()
        cutoff_30d = (ref_day - _timedelta(days=29)).isoformat()

        def _agg(col: str, *, scale: float = 1.0, digits: int = 1) -> dict[str, Any] | None:
            vals_all: list[float] = []
            vals_7: list[float] = []
            vals_30: list[float] = []
            latest_val: float | None = None
            for r in rows:
                raw = r[col]
                if raw is None:
                    continue
                v = float(raw) * scale
                d = str(r["date"])
                latest_val = v
                vals_all.append(v)
                if d >= cutoff_7d:
                    vals_7.append(v)
                if d >= cutoff_30d:
                    vals_30.append(v)
            if not vals_all:
                return None
            out: dict[str, Any] = {
                "latest": round(latest_val, digits) if latest_val is not None else None,
                "avg_window": round(sum(vals_all) / len(vals_all), digits),
            }
            if vals_7:
                out["avg_7d"] = round(sum(vals_7) / len(vals_7), digits)
            if vals_30 and capped_days > 7:
                out["avg_30d"] = round(sum(vals_30) / len(vals_30), digits)
            return out

        metrics: dict[str, Any] = {}
        for key, col, scale, digits in (
            ("hrv_ms", "hrv", 1.0, 1),
            ("resting_hr_bpm", "resting_hr", 1.0, 1),
            ("sleep_hours", "sleep_secs", 1.0 / 3600.0, 2),
            ("sleep_score", "sleep_score", 1.0, 1),
            ("readiness", "readiness", 1.0, 1),
            ("stress", "stress", 1.0, 1),
            ("steps", "steps", 1.0, 0),
            ("weight_kg", "weight", 1.0, 1),
            ("vo2_max", "vo2_max", 1.0, 1),
            ("vo2_max_cycling", "vo2_max_cycling", 1.0, 1),
        ):
            agg = _agg(col, scale=scale, digits=digits)
            if agg:
                metrics[key] = agg

        recent_days: list[dict[str, Any]] = []
        for r in rows[-10:]:
            item: dict[str, Any] = {"date": str(r["date"])}
            if r["hrv"] is not None:
                item["hrv_ms"] = round(float(r["hrv"]), 1)
            if r["resting_hr"] is not None:
                item["rhr_bpm"] = round(float(r["resting_hr"]), 1)
            if r["sleep_secs"] is not None:
                item["sleep_h"] = round(float(r["sleep_secs"]) / 3600.0, 2)
            if r["sleep_score"] is not None:
                item["sleep_score"] = round(float(r["sleep_score"]), 1)
            if r["readiness"] is not None:
                item["readiness"] = round(float(r["readiness"]), 1)
            if r["stress"] is not None:
                item["stress"] = int(r["stress"])
            if r["steps"] is not None:
                item["steps"] = int(r["steps"])
            if len(item) > 1:
                recent_days.append(item)

        monthly_trends: list[dict[str, Any]] = []
        if capped_days > 30:
            by_month: dict[str, list[sqlite3.Row]] = {}
            for r in rows:
                ym = str(r["date"])[:7]
                by_month.setdefault(ym, []).append(r)
            for ym in sorted(by_month.keys())[-12:]:
                mrows = by_month[ym]
                mrow: dict[str, Any] = {"month": ym, "days": len(mrows)}
                for mk, col, scale, digits in (
                    ("hrv_ms", "hrv", 1.0, 1),
                    ("rhr_bpm", "resting_hr", 1.0, 1),
                    ("sleep_h", "sleep_secs", 1.0 / 3600.0, 2),
                    ("stress", "stress", 1.0, 1),
                    ("readiness", "readiness", 1.0, 1),
                ):
                    vals = [float(x[col]) * scale for x in mrows if x[col] is not None]
                    if vals:
                        mrow[mk] = round(sum(vals) / len(vals), digits)
                monthly_trends.append(mrow)

        res: dict[str, Any] = {
            "window_days": capped_days,
            "start_date": start_str,
            "end_date": ref_str,
            "days_with_data": len(rows),
            "metrics": metrics,
            "recent_days": recent_days,
        }
        if monthly_trends:
            res["monthly_trends"] = monthly_trends
        return res

    def _get_training_window_overview(
        self,
        *,
        days: int = 30,
        sport: str = "All",
        end_epoch: int | None = None,
    ) -> dict[str, Any]:
        """Compact training overview strictly capped to max 365 days."""
        capped_days = max(1, min(365, int(days)))
        ref_ep = int(end_epoch if end_epoch is not None else time.time())
        start_ep = ref_ep - capped_days * 86400
        where = ["start_epoch IS NOT NULL", "start_epoch >= ?", "start_epoch <= ?"]
        params: list[Any] = [start_ep, ref_ep]
        if sport and sport != "All":
            where.append("COALESCE(sport_type, type, 'Unknown') = ?")
            params.append(sport)
        wsql = " AND ".join(where)

        r = self.conn.execute(
            f"""
            SELECT
                COUNT(*) AS sessions,
                COALESCE(SUM(distance), 0) / 1000.0 AS distance_km,
                COALESCE(SUM(moving_time), 0) AS moving_time_sec,
                COALESCE(SUM(total_elevation_gain), 0) AS elevation_m,
                AVG(CASE WHEN average_heartrate > 0 THEN average_heartrate END) AS avg_hr,
                COALESCE(SUM(CASE WHEN suffer_score > 0 THEN suffer_score ELSE 0 END), 0) AS suffer_score
            FROM activities
            WHERE {wsql}
            """,
            params,
        ).fetchone()

        sports_rows = self.conn.execute(
            f"""
            SELECT
                COALESCE(sport_type, type, 'Unknown') AS sport,
                COUNT(*) AS sessions,
                ROUND(COALESCE(SUM(distance), 0) / 1000.0, 1) AS distance_km,
                ROUND(COALESCE(SUM(moving_time), 0) / 3600.0, 1) AS moving_hours
            FROM activities
            WHERE {wsql}
            GROUP BY sport
            ORDER BY sessions DESC
            LIMIT 8
            """,
            params,
        ).fetchall()

        recent_rows = self.conn.execute(
            f"""
            SELECT
                start_date_local, name, COALESCE(sport_type, type, 'Unknown') AS sport,
                distance, moving_time, total_elevation_gain, average_heartrate, suffer_score
            FROM activities
            WHERE {wsql}
            ORDER BY start_epoch DESC
            LIMIT 6
            """,
            params,
        ).fetchall()

        return {
            "window_days": capped_days,
            "sessions": int(r["sessions"] or 0) if r else 0,
            "distance_km": round(float(r["distance_km"] or 0.0), 1) if r else 0.0,
            "moving_hours": round(float(r["moving_time_sec"] or 0) / 3600.0, 1) if r else 0.0,
            "elevation_m": round(float(r["elevation_m"] or 0.0)) if r else 0,
            "avg_hr_bpm": round(float(r["avg_hr"]), 1) if r and r["avg_hr"] else None,
            "suffer_score": round(float(r["suffer_score"] or 0.0), 1) if r else 0.0,
            "sport_breakdown": [
                {
                    "sport": str(sr["sport"]),
                    "sessions": int(sr["sessions"]),
                    "distance_km": float(sr["distance_km"]),
                    "moving_hours": float(sr["moving_hours"]),
                }
                for sr in sports_rows
            ],
            "recent_sessions": [
                {
                    "date": str(rr["start_date_local"] or "")[:10],
                    "name": str(rr["name"] or ""),
                    "sport": str(rr["sport"]),
                    "distance_km": round(float(rr["distance"] or 0.0) / 1000.0, 2),
                    "moving_min": round(float(rr["moving_time"] or 0) / 60.0, 1),
                    "elevation_m": round(float(rr["total_elevation_gain"] or 0.0)),
                    "avg_hr": round(float(rr["average_heartrate"]), 1) if rr["average_heartrate"] else None,
                    "suffer_score": round(float(rr["suffer_score"]), 1) if rr["suffer_score"] else None,
                }
                for rr in recent_rows
            ],
        }

    def get_coach_chat_context(
        self,
        *,
        scope: str,
        sport: str | None = None,
        days: int | None = None,
        month: str | None = None,
        activity_id: int | None = None,
        now_epoch: int | None = None,
    ) -> dict[str, Any]:
        """Build a compact, max-365-day coaching context for Training, Health, or single Activity."""
        ref_ep = int(now_epoch if now_epoch is not None else time.time())

        if scope == "training":
            norm_sport = self._normalize_insight_sport(sport)
            insight_ctx = self.get_insight_context(sport=norm_sport, now_epoch=ref_ep)
            health_overview = self._get_wellness_range_summary(days=365)
            context_key = f"training:{norm_sport}"
            badge = f"Training · {norm_sport} · ≤365d"
            if month and len(month) == 7:
                badge = f"Training · {norm_sport} · {month}"
            return {
                "scope": "training",
                "context_key": context_key,
                "context_badge": badge,
                "sport": norm_sport,
                "viewed_month": month,
                "max_days_cap": 365,
                "training": insight_ctx,
                "health_overview": health_overview,
                "goal": insight_ctx.get("goal") or "",
            }

        if scope == "health":
            # Strictly cap to max 365 days even if UI selected "All Time" (days=0 or None)
            effective_days = 365 if (days is None or days <= 0) else min(365, max(7, int(days)))
            health_summary = self._get_wellness_range_summary(days=effective_days)
            training_overview = self._get_training_window_overview(
                days=effective_days, sport="All", end_epoch=ref_ep
            )
            goal = self.get_coach_goal("All")
            label_days = f"Last {effective_days}d" if effective_days < 365 else "Last 365d (max)"
            return {
                "scope": "health",
                "context_key": "health",
                "context_badge": f"Health · {label_days}",
                "window_days": effective_days,
                "max_days_cap": 365,
                "health": health_summary,
                "training_overview": training_overview,
                "goal": goal,
            }

        if scope == "activity":
            if activity_id is None:
                raise ValueError("activity_id is required when scope='activity'")
            detail = self.get_activity_detail_record(int(activity_id))
            if not detail:
                raise LookupError(f"Activity {activity_id} not found")
            act_date = str(detail.get("start_date_local") or "")[:10]
            epoch_row = self.conn.execute(
                "SELECT start_epoch, workout_type FROM activities WHERE id = ?",
                (int(activity_id),),
            ).fetchone()
            act_epoch = (
                int(epoch_row["start_epoch"])
                if epoch_row and epoch_row["start_epoch"] is not None
                else ref_ep
            )
            if epoch_row and epoch_row["workout_type"] is not None:
                detail["workout_type"] = epoch_row["workout_type"]
            act_sport = str(detail.get("sport") or "Workout")
            # Health overview around this specific activity (day of + 7d prior)
            health_around = (
                self._get_wellness_range_summary(days=8, end_date_iso=act_date)
                if act_date
                else None
            )
            # Recent training context leading up to this activity (7d & 30d)
            prior_7d = self._get_training_window_overview(
                days=7, sport=act_sport, end_epoch=int(act_epoch)
            )
            prior_30d = self._get_training_window_overview(
                days=30, sport=act_sport, end_epoch=int(act_epoch)
            )
            goal = self.get_coach_goal(act_sport) or self.get_coach_goal("All")
            short_name = str(detail.get("name") or f"Activity #{activity_id}")
            if len(short_name) > 32:
                short_name = short_name[:29].rstrip() + "..."
            return {
                "scope": "activity",
                "context_key": f"activity:{int(activity_id)}",
                "context_badge": f"Activity · {short_name}" + (f" ({act_date})" if act_date else ""),
                "activity_id": int(activity_id),
                "max_days_cap": 365,
                "activity": detail,
                "health_overview": health_around,
                "prior_training_7d": prior_7d,
                "prior_training_30d": prior_30d,
                "goal": goal,
            }

        raise ValueError(f"Unsupported chat scope: {scope}")
