from __future__ import annotations

import calendar
import json
import math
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
_POLYLINE_CACHE: dict[int, list[list[float]]] = {}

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
    def __init__(self, db_path: Path, streams_dir: Path) -> None:
        self.db_path = db_path
        self.streams_dir = streams_dir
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

        # Invalidate older coarse (zoom=10 / 15km) place_cache entries once
        if self.get_sync_state("place_cache_version") != "2":
            self.conn.execute("DELETE FROM place_cache")
            self.set_sync_state("place_cache_version", "2")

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
                map_summary_polyline, raw_summary_json, updated_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?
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
            "top_sports": [(r["sport"], r["cnt"]) for r in sports],
            "db_bytes": db_bytes,
            "parquet_bytes": parquet_bytes,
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
                detail_synced_at IS NOT NULL AS has_details,
                streams_point_count > 0 AS has_streams
            FROM activities
            WHERE substr(start_date_local, 1, 7) = ? {sport_clause}
            ORDER BY start_epoch DESC, id DESC
            """,
            [selected_month, *sport_params],
        ).fetchall()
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
            "sport_breakdown": sport_breakdown,
            "sessions": sessions,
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
                if date_str and (not matched["first_date"] or date_str < matched["first_date"]):
                    matched["first_date"] = date_str
                if date_str and date_str > matched["last_date"]:
                    matched["last_date"] = date_str
                matched["min_lat"] = min(matched["min_lat"], s_lat)
                matched["max_lat"] = max(matched["max_lat"], s_lat)
                matched["min_lng"] = min(matched["min_lng"], s_lng)
                matched["max_lng"] = max(matched["max_lng"], s_lng)

        clusters.sort(key=lambda c: c["count"], reverse=True)
        home = clusters[0] if clusters else None

        # Load all cached reverse-geocoded place labels in one query
        cached_labels = {
            str(r["cell_key"]): str(r["label"])
            for r in self.conn.execute("SELECT cell_key, label FROM place_cache").fetchall()
        }

        places = []
        max_from_home = 0.0
        for idx, cl in enumerate(clusters, start=1):
            dist_from_home = (
                round(_haversine_km(home["lat"], home["lng"], cl["lat"], cl["lng"]), 1)
                if home
                else 0.0
            )
            max_from_home = max(max_from_home, dist_from_home)
            top_sport = max(cl["sports"].items(), key=lambda kv: kv[1])[0]
            last_yr_str = (cl["last_date"] or "")[:4]
            r_lat = round(cl["lat"], 5)
            r_lng = round(cl["lng"], 5)
            cell_key = self.place_cell_key(r_lat, r_lng)
            cached = cached_labels.get(cell_key)
            places.append(
                {
                    "rank": idx,
                    "lat": r_lat,
                    "lng": r_lng,
                    "cell_key": cell_key,
                    "place_name": cached,
                    "count": cl["count"],
                    "distance_km": cl["distance_km"],
                    "elevation_m": cl["elevation_m"],
                    "top_sport": top_sport,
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
