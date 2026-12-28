from __future__ import annotations

import csv
import gzip
import hashlib
import io
import math
import re
import threading
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import fitdecode
from rich.console import Console

from peakpulse.storage import Storage, _haversine_km

ProgressCallback = Callable[[dict[str, Any]], None]
LogCallback = Callable[[str, str], None]

MAX_CSV_BYTES = 100 * 1024 * 1024  # 100 MB
MAX_TRACK_BYTES = 50 * 1024 * 1024  # 50 MB uncompressed per track file
MAX_PHOTO_BYTES = 25 * 1024 * 1024  # 25 MB per photo

_SEMICIRCLE_TO_DEG = 180.0 / (2**31)

_ALLOWED_PHOTO_EXTS: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}

# English + Italian Strava export CSV column aliases (all keys lowercased/stripped)
_COL_ALIASES: dict[str, tuple[str, ...]] = {
    "activity_id": ("activity id", "id attività", "id attivita"),
    "activity_date": ("activity date", "data attività", "data attivita"),
    "activity_name": ("activity name", "nome attività", "nome attivita"),
    "activity_type": ("activity type", "tipo attività", "tipo attivita"),
    "activity_description": (
        "activity description",
        "descrizione attività",
        "descrizione attivita",
    ),
    "elapsed_time": ("elapsed time", "tempo trascorso"),
    "moving_time": ("moving time", "tempo in movimento"),
    "distance": ("distance", "distanza"),
    "max_heart_rate": ("max heart rate", "frequenza cardiaca massima"),
    "average_heart_rate": ("average heart rate", "frequenza cardiaca media"),
    "relative_effort": ("relative effort", "sforzo relativo"),
    "commute": ("commute", "spostamento"),
    "activity_gear": ("activity gear", "attrezzatura attività", "attrezzatura attivita"),
    "filename": ("filename", "nome file"),
    "max_speed": ("max speed", "velocità massima", "velocita massima"),
    "average_speed": ("average speed", "velocità media", "velocita media"),
    "elevation_gain": ("elevation gain", "dislivello positivo"),
    "elevation_low": ("elevation low", "altitudine minima"),
    "elevation_high": ("elevation high", "altitudine massima"),
    "average_cadence": ("average cadence", "cadenza media"),
    "average_watts": ("average watts", "watt medi"),
    "max_watts": ("max watts", "watt massimi"),
    "weighted_average_power": (
        "weighted average power",
        "potenza media ponderata",
    ),
    "total_work": ("total work", "lavoro totale"),
    "calories": ("calories", "calorie"),
    "average_temperature": ("average temperature", "temperatura media"),
    "media": ("media",),
}

# Sport type normalization: Strava CSV display names (EN + IT) -> Strava API sport_type
_SPORT_TYPE_MAP: dict[str, str] = {
    "run": "Run",
    "corsa": "Run",
    "trail run": "TrailRun",
    "trailrun": "TrailRun",
    "corsa su sterrato": "TrailRun",
    "virtual run": "VirtualRun",
    "virtualrun": "VirtualRun",
    "corsa virtuale": "VirtualRun",
    "ride": "Ride",
    "giro in bici": "Ride",
    "ciclismo": "Ride",
    "mountain bike ride": "MountainBikeRide",
    "mountainbikeride": "MountainBikeRide",
    "giro in mountain bike": "MountainBikeRide",
    "gravel ride": "GravelRide",
    "gravelride": "GravelRide",
    "giro su sterrato": "GravelRide",
    "virtual ride": "VirtualRide",
    "virtualride": "VirtualRide",
    "giro virtuale": "VirtualRide",
    "e-bike ride": "EBikeRide",
    "ebikeride": "EBikeRide",
    "e-mountain bike ride": "EMountainBikeRide",
    "walk": "Walk",
    "camminata": "Walk",
    "hike": "Hike",
    "escursione": "Hike",
    "swim": "Swim",
    "nuoto": "Swim",
    "weight training": "WeightTraining",
    "weighttraining": "WeightTraining",
    "allenamento con i pesi": "WeightTraining",
    "workout": "Workout",
    "allenamento": "Workout",
    "yoga": "Yoga",
    "pilates": "Pilates",
    "hiit": "HighIntensityIntervalTraining",
    "high intensity interval training": "HighIntensityIntervalTraining",
    "alpine ski": "AlpineSki",
    "alpineski": "AlpineSki",
    "sci alpino": "AlpineSki",
    "backcountry ski": "BackcountrySki",
    "backcountryski": "BackcountrySki",
    "sci alpinismo": "BackcountrySki",
    "nordic ski": "NordicSki",
    "nordicski": "NordicSki",
    "sci di fondo": "NordicSki",
    "snowboard": "Snowboard",
    "snowshoe": "Snowshoe",
    "racchette da neve": "Snowshoe",
    "rowing": "Rowing",
    "canottaggio": "Rowing",
    "kayaking": "Kayaking",
    "kayak": "Kayaking",
    "canoeing": "Canoeing",
    "stand up paddling": "StandUpPaddling",
    "sup": "StandUpPaddling",
    "elliptical": "Elliptical",
    "ellittica": "Elliptical",
    "stair stepper": "StairStepper",
    "rock climbing": "RockClimbing",
    "arrampicata": "RockClimbing",
    "crossfit": "Crossfit",
    "soccer": "Soccer",
    "calcio": "Soccer",
    "tennis": "Tennis",
    "golf": "Golf",
    "inline skate": "InlineSkate",
    "ice skate": "IceSkate",
    "roller ski": "RollerSki",
    "surfing": "Surfing",
    "windsurf": "Windsurf",
    "kitesurf": "Kitesurf",
    "sail": "Sail",
    "vela": "Sail",
    "badminton": "Badminton",
    "pickleball": "Pickleball",
    "squash": "Squash",
    "table tennis": "TableTennis",
    "racquetball": "Racquetball",
    "wheelchair": "Wheelchair",
    "handcycle": "Handcycle",
    "velomobile": "Velomobile",
}

_IT_MONTHS: dict[str, int] = {
    "gen": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "mag": 5,
    "giu": 6,
    "lug": 7,
    "ago": 8,
    "set": 9,
    "ott": 10,
    "nov": 11,
    "dic": 12,
}

_EN_MONTHS: dict[str, int] = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

_IT_DATE_RE = re.compile(
    r"^(\d{1,2})\s+([A-Za-zÀ-ÿ]{3,})\.?\s+(\d{4})[,\s]+(\d{1,2}):(\d{2})(?::(\d{2}))?$"
)
_EN_DATE_RE = re.compile(
    r"^([A-Za-z]{3,})\.?\s+(\d{1,2}),\s*(\d{4})[,\s]+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)?$",
    re.IGNORECASE,
)


@dataclass
class ImportReport:
    source_name: str = ""
    total_rows: int = 0
    activities_inserted: int = 0
    activities_updated: int = 0
    activities_skipped: int = 0
    streams_imported: int = 0
    stream_points_saved: int = 0
    laps_imported: int = 0
    photos_imported: int = 0
    errors: int = 0
    cancelled: bool = False


def normalize_sport_type(raw: str | None) -> str:
    cleaned = (raw or "").strip()
    if not cleaned:
        return "Workout"
    low = cleaned.lower()
    if low in _SPORT_TYPE_MAP:
        return _SPORT_TYPE_MAP[low]
    # Remove spaces/hyphens for CamelCase fallback (e.g. "Trail Run" -> "TrailRun")
    compact = re.sub(r"[\s\-]+", "", cleaned)
    return compact or "Workout"


def parse_strava_export_date(raw: str | None) -> datetime | None:
    """Parse Strava export Activity Date (English, Italian, or ISO) into UTC datetime."""
    text = (raw or "").strip()
    if not text:
        return None

    # ISO-like formats
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass

    # English: "Oct 12, 2023, 6:45:12 AM"
    m_en = _EN_DATE_RE.match(text)
    if m_en:
        mon_key = m_en.group(1)[:3].lower()
        month = _EN_MONTHS.get(mon_key)
        if month:
            day = int(m_en.group(2))
            year = int(m_en.group(3))
            hour = int(m_en.group(4))
            minute = int(m_en.group(5))
            second = int(m_en.group(6) or 0)
            ampm = (m_en.group(7) or "").upper()
            if ampm == "PM" and hour < 12:
                hour += 12
            elif ampm == "AM" and hour == 12:
                hour = 0
            try:
                return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
            except ValueError:
                pass

    # Italian: "12 ott 2023, 06:45:12"
    m_it = _IT_DATE_RE.match(text)
    if m_it:
        mon_key = m_it.group(2)[:3].lower()
        month = _IT_MONTHS.get(mon_key) or _EN_MONTHS.get(mon_key)
        if month:
            day = int(m_it.group(1))
            year = int(m_it.group(3))
            hour = int(m_it.group(4))
            minute = int(m_it.group(5))
            second = int(m_it.group(6) or 0)
            try:
                return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
            except ValueError:
                pass

    for fmt in (
        "%b %d, %Y, %I:%M:%S %p",
        "%b %d, %Y, %H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%d/%m/%Y %H:%M:%S",
        "%m/%d/%Y %H:%M:%S",
    ):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue

    return None


def _parse_float(raw: str | None) -> float | None:
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    # Handle European decimal comma when no dot is present (e.g. "10,45")
    if "," in s and "." not in s:
        s = s.replace(",", ".")
    elif "," in s and "." in s:
        s = s.replace(",", "")
    try:
        v = float(s)
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def _parse_int(raw: str | None) -> int | None:
    v = _parse_float(raw)
    if v is None:
        return None
    return int(round(v))


def _parse_bool(raw: str | None) -> bool:
    if raw is None:
        return False
    return raw.strip().lower() in ("true", "1", "yes", "si", "sì")


def encode_polyline(coords: list[tuple[float, float]], max_points: int | None = None) -> str | None:
    """Encode a list of (lat, lng) pairs using Google's Encoded Polyline Algorithm."""
    if len(coords) < 2:
        return None
    pts = coords
    if max_points is not None and len(pts) > max_points:
        step = (len(pts) - 1) / float(max_points - 1)
        pts = [pts[int(round(i * step))] for i in range(max_points)]

    def _encode_val(val: int) -> str:
        val = ~(val << 1) if val < 0 else (val << 1)
        chunks: list[str] = []
        while val >= 0x20:
            chunks.append(chr((0x20 | (val & 0x1F)) + 63))
            val >>= 5
        chunks.append(chr(val + 63))
        return "".join(chunks)

    out: list[str] = []
    prev_lat = 0
    prev_lng = 0
    for lat, lng in pts:
        ilat = int(round(lat * 1e5))
        ilng = int(round(lng * 1e5))
        out.append(_encode_val(ilat - prev_lat))
        out.append(_encode_val(ilng - prev_lng))
        prev_lat = ilat
        prev_lng = ilng
    return "".join(out)


def _normalize_zip_member(name: str) -> str | None:
    """Normalize a ZIP internal path and reject traversal attempts."""
    if not name or "\x00" in name:
        return None
    norm = name.replace("\\", "/").lstrip("/")
    parts = [p for p in norm.split("/") if p and p != "."]
    if any(p == ".." for p in parts):
        return None
    return "/".join(parts)


def _read_zip_member_limited(
    zf: zipfile.ZipFile, info: zipfile.ZipInfo, max_bytes: int
) -> bytes:
    """Read a ZIP member safely with a hard uncompressed size cap (anti zip-bomb)."""
    if info.file_size > max_bytes:
        raise ValueError(f"ZIP entry {info.filename} exceeds maximum allowed size ({max_bytes} bytes).")
    buf = bytearray()
    with zf.open(info, "r") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise ValueError(
                    f"ZIP entry {info.filename} exceeds maximum allowed uncompressed size."
                )
    return bytes(buf)


def _decompress_gz_limited(raw: bytes, max_bytes: int) -> bytes:
    """Decompress a gzip payload with a hard size cap."""
    buf = bytearray()
    with gzip.GzipFile(fileobj=io.BytesIO(raw), mode="rb") as gz:
        while True:
            chunk = gz.read(65536)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise ValueError("Gzipped track file exceeds maximum allowed uncompressed size.")
    return bytes(buf)


def _build_header_map(headers: list[str]) -> dict[str, list[int]]:
    """Map canonical field names to all matching column indices (preserving order)."""
    raw_indices: dict[str, list[int]] = {}
    for idx, h in enumerate(headers):
        key = h.lstrip("\ufeff").strip().lower()
        raw_indices.setdefault(key, []).append(idx)

    mapped: dict[str, list[int]] = {}
    for canonical, aliases in _COL_ALIASES.items():
        idxs: list[int] = []
        for alias in aliases:
            if alias in raw_indices:
                idxs.extend(raw_indices[alias])
        if idxs:
            mapped[canonical] = sorted(set(idxs))
    return mapped


def _pick_cell(
    row: list[str], header_map: dict[str, list[int]], field: str, *, prefer: str = "last"
) -> str | None:
    idxs = header_map.get(field)
    if not idxs:
        return None
    ordered = reversed(idxs) if prefer == "last" else idxs
    for i in ordered:
        if i < len(row):
            val = row[i].strip()
            if val:
                return val
    return None


def _compute_derived_streams(
    times: list[int],
    distances: list[float | None],
    latlngs: list[list[float] | None],
    altitudes: list[float | None],
    velocities: list[float | None],
) -> tuple[list[float | None], list[float | None], list[bool], list[float | None]]:
    """Fill missing distance, velocity_smooth, moving, and grade_smooth from track points."""
    n = len(times)
    if n == 0:
        return distances, velocities, [], []

    # 1. Fill cumulative distance from GPS if missing
    has_dist = any(d is not None for d in distances)
    if not has_dist:
        cum = 0.0
        prev_pt: list[float] | None = None
        new_dist: list[float | None] = []
        for pt in latlngs:
            if pt is not None:
                if prev_pt is not None:
                    cum += _haversine_km(prev_pt[0], prev_pt[1], pt[0], pt[1]) * 1000.0
                prev_pt = pt
            new_dist.append(round(cum, 2))
        distances = new_dist
    else:
        # Forward-fill small gaps
        last_d = 0.0
        filled_dist: list[float | None] = []
        for d in distances:
            if d is not None:
                last_d = d
                filled_dist.append(d)
            else:
                filled_dist.append(last_d)
        distances = filled_dist

    # 2. Fill velocity_smooth if missing
    has_vel = any(v is not None for v in velocities)
    if not has_vel:
        new_vel: list[float | None] = [0.0] * n
        for i in range(1, n):
            dt = times[i] - times[i - 1]
            d0 = distances[i - 1]
            d1 = distances[i]
            if dt > 0 and d0 is not None and d1 is not None:
                v = max(0.0, (d1 - d0) / float(dt))
                # Clamp unrealistic GPS spikes (> 35 m/s = 126 km/h)
                new_vel[i] = round(min(v, 35.0), 3)
            else:
                new_vel[i] = new_vel[i - 1]
        if n > 1:
            new_vel[0] = new_vel[1]
        velocities = new_vel

    # 3. Compute moving flag
    moving: list[bool] = []
    for v in velocities:
        moving.append(bool(v is not None and v >= 0.35))

    # 4. Compute grade_smooth (%) over ~30m lookback window when altitude & distance exist
    grades: list[float | None] = [None] * n
    has_alt = any(a is not None for a in altitudes)
    if has_alt:
        j = 0
        for i in range(n):
            di = distances[i]
            ai = altitudes[i]
            if di is None or ai is None:
                continue
            while j < i and distances[j] is not None and (di - distances[j]) > 35.0:
                j += 1
            dj = distances[j]
            aj = altitudes[j]
            if dj is not None and aj is not None and (di - dj) >= 8.0:
                g = ((ai - aj) / (di - dj)) * 100.0
                grades[i] = round(max(-45.0, min(45.0, g)), 1)
            elif i > 0:
                grades[i] = grades[i - 1]

    return distances, velocities, moving, grades


def _compute_metric_splits(
    times: list[int],
    distances: list[float | None],
    altitudes: list[float | None],
    heartrates: list[int | None],
) -> list[dict[str, Any]]:
    """Compute 1,000 m metric splits from per-second streams."""
    n = len(times)
    if n < 2:
        return []
    max_dist = max((d for d in distances if d is not None), default=0.0)
    if max_dist < 200.0:
        return []

    splits: list[dict[str, Any]] = []
    split_idx = 1
    seg_start_i = 0
    seg_start_dist = distances[0] or 0.0
    target_dist = 1000.0

    def _emit_split(start_i: int, end_i: int, idx: int) -> None:
        d0 = distances[start_i] or 0.0
        d1 = distances[end_i] or d0
        seg_dist = max(0.0, d1 - d0)
        if seg_dist < 50.0:
            return
        dt = max(1, times[end_i] - times[start_i])
        avg_spd = seg_dist / float(dt)
        a0 = altitudes[start_i]
        a1 = altitudes[end_i]
        elev_diff = round(a1 - a0, 1) if (a0 is not None and a1 is not None) else None
        hrs = [hr for hr in heartrates[start_i : end_i + 1] if hr is not None and hr > 0]
        avg_hr = round(sum(hrs) / len(hrs), 1) if hrs else None
        splits.append(
            {
                "split": idx,
                "distance": round(seg_dist, 1),
                "elapsed_time": int(dt),
                "moving_time": int(dt),
                "elevation_difference": elev_diff,
                "average_speed": round(avg_spd, 3),
                "average_heartrate": avg_hr,
                "pace_zone": None,
            }
        )

    for i in range(1, n):
        d = distances[i]
        if d is None:
            continue
        while d - seg_start_dist >= target_dist - 1e-6:
            _emit_split(seg_start_i, i, split_idx)
            split_idx += 1
            seg_start_i = i
            seg_start_dist = d
            target_dist = 1000.0

    # Trailing partial split if >= 100m
    if seg_start_i < n - 1:
        end_d = distances[n - 1] or seg_start_dist
        if end_d - seg_start_dist >= 100.0:
            _emit_split(seg_start_i, n - 1, split_idx)

    return splits


@dataclass
class ParsedTrack:
    streams: dict[str, dict[str, Any]] | None
    laps: list[dict[str, Any]]
    splits_metric: list[dict[str, Any]]
    start_latlng: list[float] | None
    end_latlng: list[float] | None
    summary_polyline: str | None
    full_polyline: str | None
    device_name: str | None = None
    start_date_utc: datetime | None = None
    fallback_metrics: dict[str, Any] | None = None


def _finalize_track(
    times: list[int],
    distances: list[float | None],
    latlngs: list[list[float] | None],
    altitudes: list[float | None],
    velocities: list[float | None],
    heartrates: list[int | None],
    cadences: list[int | None],
    watts: list[int | None],
    temps: list[int | None],
    laps: list[dict[str, Any]],
    device_name: str | None = None,
    start_date_utc: datetime | None = None,
    fallback_metrics: dict[str, Any] | None = None,
) -> ParsedTrack:
    if not times:
        return ParsedTrack(
            streams=None,
            laps=laps,
            splits_metric=[],
            start_latlng=None,
            end_latlng=None,
            summary_polyline=None,
            full_polyline=None,
            device_name=device_name,
            start_date_utc=start_date_utc,
            fallback_metrics=fallback_metrics,
        )

    distances, velocities, moving, grades = _compute_derived_streams(
        times, distances, latlngs, altitudes, velocities
    )

    valid_coords: list[tuple[float, float]] = [
        (pt[0], pt[1]) for pt in latlngs if pt is not None
    ]
    start_ll = [valid_coords[0][0], valid_coords[0][1]] if valid_coords else None
    end_ll = [valid_coords[-1][0], valid_coords[-1][1]] if valid_coords else None
    summary_poly = encode_polyline(valid_coords, max_points=180)
    full_poly = encode_polyline(valid_coords, max_points=1200)

    splits = _compute_metric_splits(times, distances, altitudes, heartrates)

    streams: dict[str, dict[str, Any]] = {
        "time": {"data": times},
        "distance": {"data": distances},
        "latlng": {"data": latlngs},
        "altitude": {"data": altitudes},
        "velocity_smooth": {"data": velocities},
        "heartrate": {"data": heartrates},
        "cadence": {"data": cadences},
        "watts": {"data": watts},
        "temp": {"data": temps},
        "moving": {"data": moving},
        "grade_smooth": {"data": grades},
    }

    # Compute fallback summary metrics from streams if needed
    fb = dict(fallback_metrics or {})
    if "distance" not in fb or fb["distance"] is None:
        max_d = max((d for d in distances if d is not None), default=None)
        if max_d is not None and max_d > 0:
            fb["distance"] = max_d
    if "elapsed_time" not in fb or fb["elapsed_time"] is None:
        if times[-1] > 0:
            fb["elapsed_time"] = int(times[-1])
    if "moving_time" not in fb or fb["moving_time"] is None:
        mt = sum(1 for m in moving if m)
        if mt > 0:
            fb["moving_time"] = mt

    return ParsedTrack(
        streams=streams,
        laps=laps,
        splits_metric=splits,
        start_latlng=start_ll,
        end_latlng=end_ll,
        summary_polyline=summary_poly,
        full_polyline=full_poly,
        device_name=device_name,
        start_date_utc=start_date_utc,
        fallback_metrics=fb,
    )


def parse_fit_bytes(raw_bytes: bytes) -> ParsedTrack:
    """Parse a binary Garmin FIT file into streams, laps, polylines, and summary fallbacks."""
    times: list[int] = []
    distances: list[float | None] = []
    latlngs: list[list[float] | None] = []
    altitudes: list[float | None] = []
    velocities: list[float | None] = []
    heartrates: list[int | None] = []
    cadences: list[int | None] = []
    watts: list[int | None] = []
    temps: list[int | None] = []
    laps: list[dict[str, Any]] = []

    first_ts: datetime | None = None
    device_name: str | None = None
    fallback: dict[str, Any] = {}

    with fitdecode.FitReader(
        io.BytesIO(raw_bytes),
        check_crc=fitdecode.CrcCheck.DISABLED,
        error_handling=fitdecode.ErrorHandling.IGNORE,
    ) as fit:
        for frame in fit:
            if not isinstance(frame, fitdecode.FitDataMessage):
                continue

            if frame.name == "record":
                ts = frame.get_value("timestamp", fallback=None)
                if not isinstance(ts, datetime):
                    continue
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                else:
                    ts = ts.astimezone(timezone.utc)
                if first_ts is None:
                    first_ts = ts
                rel_t = max(0, int(round((ts - first_ts).total_seconds())))

                lat_raw = frame.get_value("position_lat", fallback=None)
                lng_raw = frame.get_value("position_long", fallback=None)
                ll: list[float] | None = None
                if isinstance(lat_raw, (int, float)) and isinstance(lng_raw, (int, float)):
                    lat_d = float(lat_raw) * _SEMICIRCLE_TO_DEG
                    lng_d = float(lng_raw) * _SEMICIRCLE_TO_DEG
                    if (
                        -90.0 <= lat_d <= 90.0
                        and -180.0 <= lng_d <= 180.0
                        and not (abs(lat_d) < 1e-6 and abs(lng_d) < 1e-6)
                    ):
                        ll = [round(lat_d, 6), round(lng_d, 6)]

                dist = frame.get_value("distance", fallback=None)
                alt = frame.get_value("enhanced_altitude", fallback=None)
                if alt is None:
                    alt = frame.get_value("altitude", fallback=None)
                spd = frame.get_value("enhanced_speed", fallback=None)
                if spd is None:
                    spd = frame.get_value("speed", fallback=None)
                hr = frame.get_value("heart_rate", fallback=None)
                cad = frame.get_value("cadence", fallback=None)
                pwr = frame.get_value("power", fallback=None)
                tmp = frame.get_value("temperature", fallback=None)

                times.append(rel_t)
                distances.append(float(dist) if isinstance(dist, (int, float)) else None)
                latlngs.append(ll)
                altitudes.append(float(alt) if isinstance(alt, (int, float)) else None)
                velocities.append(float(spd) if isinstance(spd, (int, float)) else None)
                heartrates.append(int(round(hr)) if isinstance(hr, (int, float)) else None)
                cadences.append(int(round(cad)) if isinstance(cad, (int, float)) else None)
                watts.append(int(round(pwr)) if isinstance(pwr, (int, float)) else None)
                temps.append(int(round(tmp)) if isinstance(tmp, (int, float)) else None)

            elif frame.name == "lap":
                l_start = frame.get_value("start_time", fallback=None)
                l_start_iso = None
                if isinstance(l_start, datetime):
                    if l_start.tzinfo is None:
                        l_start = l_start.replace(tzinfo=timezone.utc)
                    l_start_iso = l_start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                elapsed = frame.get_value("total_elapsed_time", fallback=None)
                timer = frame.get_value("total_timer_time", fallback=None)
                dist = frame.get_value("total_distance", fallback=None)
                avg_spd = frame.get_value("enhanced_avg_speed", fallback=None)
                if avg_spd is None:
                    avg_spd = frame.get_value("avg_speed", fallback=None)
                max_spd = frame.get_value("enhanced_max_speed", fallback=None)
                if max_spd is None:
                    max_spd = frame.get_value("max_speed", fallback=None)
                laps.append(
                    {
                        "name": f"Lap {len(laps) + 1}",
                        "start_date": l_start_iso,
                        "elapsed_time": int(round(elapsed)) if isinstance(elapsed, (int, float)) else None,
                        "moving_time": int(round(timer)) if isinstance(timer, (int, float)) else None,
                        "distance": float(dist) if isinstance(dist, (int, float)) else None,
                        "average_speed": float(avg_spd) if isinstance(avg_spd, (int, float)) else None,
                        "max_speed": float(max_spd) if isinstance(max_spd, (int, float)) else None,
                        "average_heartrate": _num_or_none(frame.get_value("avg_heart_rate", fallback=None)),
                        "max_heartrate": _num_or_none(frame.get_value("max_heart_rate", fallback=None)),
                        "average_cadence": _num_or_none(frame.get_value("avg_cadence", fallback=None)),
                        "average_watts": _num_or_none(frame.get_value("avg_power", fallback=None)),
                        "total_elevation_gain": _num_or_none(frame.get_value("total_ascent", fallback=None)),
                    }
                )

            elif frame.name == "session":
                s_start = frame.get_value("start_time", fallback=None)
                if isinstance(s_start, datetime) and first_ts is None:
                    if s_start.tzinfo is None:
                        s_start = s_start.replace(tzinfo=timezone.utc)
                    first_ts = s_start.astimezone(timezone.utc)
                for fit_key, dst_key in (
                    ("total_distance", "distance"),
                    ("total_elapsed_time", "elapsed_time"),
                    ("total_timer_time", "moving_time"),
                    ("total_ascent", "total_elevation_gain"),
                    ("total_calories", "calories"),
                    ("avg_heart_rate", "average_heartrate"),
                    ("max_heart_rate", "max_heartrate"),
                    ("avg_cadence", "average_cadence"),
                    ("avg_power", "average_watts"),
                    ("max_power", "max_watts"),
                    ("normalized_power", "weighted_average_watts"),
                ):
                    val = _num_or_none(frame.get_value(fit_key, fallback=None))
                    if val is not None:
                        fallback[dst_key] = val
                avg_spd = _num_or_none(frame.get_value("enhanced_avg_speed", fallback=None)) or _num_or_none(
                    frame.get_value("avg_speed", fallback=None)
                )
                if avg_spd is not None:
                    fallback["average_speed"] = avg_spd
                max_spd = _num_or_none(frame.get_value("enhanced_max_speed", fallback=None)) or _num_or_none(
                    frame.get_value("max_speed", fallback=None)
                )
                if max_spd is not None:
                    fallback["max_speed"] = max_spd

            elif frame.name == "file_id" and not device_name:
                manuf = frame.get_value("manufacturer", fallback=None)
                prod = frame.get_value("garmin_product", fallback=None) or frame.get_value(
                    "product_name", fallback=None
                )
                parts = [str(x).replace("_", " ").title() for x in (manuf, prod) if x]
                if parts:
                    device_name = " ".join(dict.fromkeys(parts))

    return _finalize_track(
        times=times,
        distances=distances,
        latlngs=latlngs,
        altitudes=altitudes,
        velocities=velocities,
        heartrates=heartrates,
        cadences=cadences,
        watts=watts,
        temps=temps,
        laps=laps,
        device_name=device_name,
        start_date_utc=first_ts,
        fallback_metrics=fallback,
    )


def _num_or_none(val: Any) -> float | None:
    if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
        return float(val)
    return None


def _strip_ns(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def parse_gpx_bytes(raw_bytes: bytes) -> ParsedTrack:
    """Parse a GPX XML file into streams, polylines, and metric splits."""
    root = ET.fromstring(raw_bytes)
    times: list[int] = []
    distances: list[float | None] = []
    latlngs: list[list[float] | None] = []
    altitudes: list[float | None] = []
    velocities: list[float | None] = []
    heartrates: list[int | None] = []
    cadences: list[int | None] = []
    watts: list[int | None] = []
    temps: list[int | None] = []

    first_ts: datetime | None = None
    device_name = root.attrib.get("creator") or None

    for elem in root.iter():
        if _strip_ns(elem.tag) != "trkpt":
            continue
        lat = _parse_float(elem.attrib.get("lat"))
        lon = _parse_float(elem.attrib.get("lon"))
        ll = (
            [round(lat, 6), round(lon, 6)]
            if (lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180)
            else None
        )

        ele: float | None = None
        ts: datetime | None = None
        hr: int | None = None
        cad: int | None = None
        pwr: int | None = None
        tmp: int | None = None

        for child in elem.iter():
            tag = _strip_ns(child.tag).lower()
            text = (child.text or "").strip()
            if not text:
                continue
            if tag == "ele" and ele is None:
                ele = _parse_float(text)
            elif tag == "time" and ts is None:
                ts = parse_strava_export_date(text)
            elif tag in ("hr", "heartrate") and hr is None:
                hr = _parse_int(text)
            elif tag in ("cad", "cadence") and cad is None:
                cad = _parse_int(text)
            elif tag in ("power", "watts") and pwr is None:
                pwr = _parse_int(text)
            elif tag in ("atemp", "temp", "temperature") and tmp is None:
                tmp = _parse_int(text)

        if ts is not None:
            if first_ts is None:
                first_ts = ts
            rel_t = max(0, int(round((ts - first_ts).total_seconds())))
        else:
            rel_t = len(times)

        times.append(rel_t)
        distances.append(None)
        latlngs.append(ll)
        altitudes.append(ele)
        velocities.append(None)
        heartrates.append(hr)
        cadences.append(cad)
        watts.append(pwr)
        temps.append(tmp)

    return _finalize_track(
        times=times,
        distances=distances,
        latlngs=latlngs,
        altitudes=altitudes,
        velocities=velocities,
        heartrates=heartrates,
        cadences=cadences,
        watts=watts,
        temps=temps,
        laps=[],
        device_name=device_name,
        start_date_utc=first_ts,
    )


def parse_tcx_bytes(raw_bytes: bytes) -> ParsedTrack:
    """Parse a TCX XML file into streams, laps, polylines, and metric splits."""
    root = ET.fromstring(raw_bytes)
    times: list[int] = []
    distances: list[float | None] = []
    latlngs: list[list[float] | None] = []
    altitudes: list[float | None] = []
    velocities: list[float | None] = []
    heartrates: list[int | None] = []
    cadences: list[int | None] = []
    watts: list[int | None] = []
    temps: list[int | None] = []
    laps: list[dict[str, Any]] = []

    first_ts: datetime | None = None
    device_name: str | None = None

    for elem in root.iter():
        tag = _strip_ns(elem.tag)
        if tag == "Creator" and not device_name:
            for ch in elem:
                if _strip_ns(ch.tag) == "Name" and ch.text and ch.text.strip():
                    device_name = ch.text.strip()
                    break

        if tag == "Lap":
            lap_start = elem.attrib.get("StartTime")
            lap_elapsed: float | None = None
            lap_dist: float | None = None
            lap_max_spd: float | None = None
            lap_avg_hr: float | None = None
            lap_max_hr: float | None = None
            lap_cad: float | None = None

            for ch in elem:
                ctag = _strip_ns(ch.tag)
                if ctag == "TotalTimeSeconds":
                    lap_elapsed = _parse_float(ch.text)
                elif ctag == "DistanceMeters":
                    lap_dist = _parse_float(ch.text)
                elif ctag == "MaximumSpeed":
                    lap_max_spd = _parse_float(ch.text)
                elif ctag == "Cadence":
                    lap_cad = _parse_float(ch.text)
                elif ctag == "AverageHeartRateBpm":
                    for sub in ch:
                        if _strip_ns(sub.tag) == "Value":
                            lap_avg_hr = _parse_float(sub.text)
                elif ctag == "MaximumHeartRateBpm":
                    for sub in ch:
                        if _strip_ns(sub.tag) == "Value":
                            lap_max_hr = _parse_float(sub.text)

            avg_spd = (
                (lap_dist / lap_elapsed)
                if (lap_dist is not None and lap_elapsed and lap_elapsed > 0)
                else None
            )
            laps.append(
                {
                    "name": f"Lap {len(laps) + 1}",
                    "start_date": lap_start,
                    "elapsed_time": int(round(lap_elapsed)) if lap_elapsed is not None else None,
                    "moving_time": int(round(lap_elapsed)) if lap_elapsed is not None else None,
                    "distance": lap_dist,
                    "average_speed": round(avg_spd, 3) if avg_spd is not None else None,
                    "max_speed": lap_max_spd,
                    "average_heartrate": lap_avg_hr,
                    "max_heartrate": lap_max_hr,
                    "average_cadence": lap_cad,
                    "average_watts": None,
                    "total_elevation_gain": None,
                }
            )

        elif tag == "Trackpoint":
            ts: datetime | None = None
            lat: float | None = None
            lon: float | None = None
            alt: float | None = None
            dist: float | None = None
            hr: int | None = None
            cad: int | None = None
            spd: float | None = None
            pwr: int | None = None

            for ch in elem.iter():
                ctag = _strip_ns(ch.tag)
                text = (ch.text or "").strip()
                if not text:
                    continue
                if ctag == "Time" and ts is None:
                    ts = parse_strava_export_date(text)
                elif ctag == "LatitudeDegrees" and lat is None:
                    lat = _parse_float(text)
                elif ctag == "LongitudeDegrees" and lon is None:
                    lon = _parse_float(text)
                elif ctag == "AltitudeMeters" and alt is None:
                    alt = _parse_float(text)
                elif ctag == "DistanceMeters" and dist is None:
                    dist = _parse_float(text)
                elif ctag == "Cadence" and cad is None:
                    cad = _parse_int(text)
                elif ctag == "RunCadence" and cad is None:
                    cad = _parse_int(text)
                elif ctag == "Speed" and spd is None:
                    spd = _parse_float(text)
                elif ctag == "Watts" and pwr is None:
                    pwr = _parse_int(text)
            for ch in elem:
                if _strip_ns(ch.tag) == "HeartRateBpm":
                    for sub in ch:
                        if _strip_ns(sub.tag) == "Value":
                            hr = _parse_int(sub.text)

            if ts is not None:
                if first_ts is None:
                    first_ts = ts
                rel_t = max(0, int(round((ts - first_ts).total_seconds())))
            else:
                rel_t = len(times)

            ll = (
                [round(lat, 6), round(lon, 6)]
                if (lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180)
                else None
            )
            times.append(rel_t)
            distances.append(dist)
            latlngs.append(ll)
            altitudes.append(alt)
            velocities.append(spd)
            heartrates.append(hr)
            cadences.append(cad)
            watts.append(pwr)
            temps.append(None)

    return _finalize_track(
        times=times,
        distances=distances,
        latlngs=latlngs,
        altitudes=altitudes,
        velocities=velocities,
        heartrates=heartrates,
        cadences=cadences,
        watts=watts,
        temps=temps,
        laps=laps,
        device_name=device_name,
        start_date_utc=first_ts,
    )


def parse_track_file(filename: str, raw_bytes: bytes) -> ParsedTrack | None:
    """Dispatch a track file (.fit/.gpx/.tcx, optionally .gz) to the appropriate parser."""
    low = filename.lower()
    data = raw_bytes
    if low.endswith(".gz"):
        data = _decompress_gz_limited(raw_bytes, MAX_TRACK_BYTES)
        low = low[:-3]

    if low.endswith(".fit"):
        return parse_fit_bytes(data)
    if low.endswith(".gpx"):
        return parse_gpx_bytes(data)
    if low.endswith(".tcx"):
        return parse_tcx_bytes(data)
    return None


def _make_gear_id(gear_name: str) -> str:
    digest = hashlib.sha1(gear_name.strip().lower().encode("utf-8")).hexdigest()[:10]
    return f"export_{digest}"


def _resolve_distance_meters(
    row: list[str], header_map: dict[str, list[int]], track_distance: float | None
) -> float | None:
    """Resolve distance in meters from Strava export's duplicate Distance columns.

    In Strava's activities.csv, the first 'Distance' column is in km (formatted string)
    while the second 'Distance' column is in meters (raw float).
    """
    idxs = header_map.get("distance") or []
    vals: list[float] = []
    for i in idxs:
        if i < len(row):
            v = _parse_float(row[i])
            if v is not None and v >= 0:
                vals.append(v)

    if len(vals) >= 2:
        # Second column is meters; sanity-check ratio (~1000x first column)
        first, second = vals[0], vals[-1]
        if second > 0:
            return second
        if first > 0:
            return first * 1000.0
        return 0.0

    if len(vals) == 1:
        val = vals[0]
        if track_distance is not None and track_distance > 0:
            # Disambiguate km vs meters using the track's actual distance
            if abs(val * 1000.0 - track_distance) < abs(val - track_distance):
                return val * 1000.0
            return val
        # Heuristic: if small decimal (< 500) and has fractional part, Strava's summary col is km
        return val * 1000.0 if val < 500.0 else val

    return track_distance


def import_strava_export_zip(
    zip_path: Path,
    storage: Storage,
    console: Console | None = None,
    *,
    overwrite: bool = False,
    import_photos: bool = False,
    stop_event: threading.Event | None = None,
    on_progress: ProgressCallback | None = None,
    on_log: LogCallback | None = None,
) -> ImportReport:
    """Import activities, per-second streams, laps, splits, gear, and photos from a Strava Export ZIP."""
    report = ImportReport(source_name=zip_path.name)

    def _emit_progress(payload: dict[str, Any]) -> None:
        if on_progress:
            on_progress(payload)

    def _emit_log(level: str, text: str) -> None:
        if on_log:
            on_log(level, text)
        if console is not None:
            color = {
                "info": "cyan",
                "success": "green",
                "warning": "yellow",
                "error": "red",
            }.get(level, "white")
            console.print(f"[{color}]{text}[/{color}]")

    if not zip_path.exists() or not zipfile.is_zipfile(zip_path):
        raise ValueError("Selected file is not a valid ZIP archive.")

    _emit_progress({"phase": "import", "current": 0, "total": 0, "message": "Inspecting Strava ZIP archive..."})
    _emit_log("info", f"Opening Strava export archive: {zip_path.name}")

    with zipfile.ZipFile(zip_path, "r") as zf:
        # Build safe normalized lookup of ZIP entries
        member_map: dict[str, zipfile.ZipInfo] = {}
        csv_candidates: list[tuple[str, zipfile.ZipInfo]] = []
        for info in zf.infolist():
            if info.is_dir():
                continue
            norm = _normalize_zip_member(info.filename)
            if not norm:
                continue
            member_map[norm] = info
            if norm.lower() == "activities.csv" or norm.lower().endswith("/activities.csv"):
                csv_candidates.append((norm, info))

        if not csv_candidates:
            raise ValueError(
                "Could not find activities.csv inside the ZIP archive. "
                "Make sure you selected the Strava Bulk Export ZIP."
            )

        # Prefer shallowest activities.csv
        csv_candidates.sort(key=lambda x: x[0].count("/"))
        csv_norm_path, csv_info = csv_candidates[0]
        base_prefix = csv_norm_path.rsplit("/", 1)[0] + "/" if "/" in csv_norm_path else ""

        csv_bytes = _read_zip_member_limited(zf, csv_info, MAX_CSV_BYTES)
        csv_text = csv_bytes.decode("utf-8-sig", errors="replace")
        reader = csv.reader(io.StringIO(csv_text))
        try:
            headers = next(reader)
        except StopIteration:
            raise ValueError("activities.csv is empty.")

        header_map = _build_header_map(headers)
        if "activity_id" not in header_map:
            raise ValueError(
                "activities.csv does not contain an 'Activity ID' column. "
                "Is this a Strava Bulk Export archive?"
            )

        rows = [r for r in reader if any(cell.strip() for cell in r)]
        report.total_rows = len(rows)
        _emit_log("info", f"Found {len(rows):,} activities in {csv_norm_path}.")
        _emit_progress(
            {
                "phase": "import",
                "current": 0,
                "total": len(rows),
                "message": f"Importing 0/{len(rows)} activities...",
            }
        )

        # Pre-load existing activity IDs for fast skip when overwrite=False
        existing_ids: set[int] = {
            int(r["id"])
            for r in storage.conn.execute("SELECT id FROM activities").fetchall()
        }

        def _find_member(rel_path: str | None) -> zipfile.ZipInfo | None:
            if not rel_path:
                return None
            clean = _normalize_zip_member(rel_path.strip())
            if not clean:
                return None
            for candidate in (f"{base_prefix}{clean}", clean):
                if candidate in member_map:
                    return member_map[candidate]
            return None

        for idx, row in enumerate(rows, start=1):
            if stop_event and stop_event.is_set():
                report.cancelled = True
                _emit_log("warning", "Import cancelled by user. All imported activities were saved.")
                return report

            act_id = _parse_int(_pick_cell(row, header_map, "activity_id", prefer="first"))
            if act_id is None:
                report.errors += 1
                continue

            if not overwrite and act_id in existing_ids:
                report.activities_skipped += 1
                if idx % 25 == 0 or idx == len(rows):
                    _emit_progress(
                        {
                            "phase": "import",
                            "current": idx,
                            "total": len(rows),
                            "message": f"Importing ({idx}/{len(rows)}): skipped {report.activities_skipped} existing...",
                        }
                    )
                continue

            name = _pick_cell(row, header_map, "activity_name", prefer="first") or f"Activity {act_id}"
            sport_type = normalize_sport_type(_pick_cell(row, header_map, "activity_type", prefer="first"))
            description = _pick_cell(row, header_map, "activity_description", prefer="first")
            gear_name = _pick_cell(row, header_map, "activity_gear", prefer="first")
            filename_cell = _pick_cell(row, header_map, "filename", prefer="first")
            media_cell = _pick_cell(row, header_map, "media", prefer="last")

            # Parse track file (.fit / .gpx / .tcx, optionally .gz) if referenced
            track: ParsedTrack | None = None
            track_info = _find_member(filename_cell)
            if track_info is not None and filename_cell:
                try:
                    raw_track = _read_zip_member_limited(zf, track_info, MAX_TRACK_BYTES)
                    track = parse_track_file(filename_cell, raw_track)
                except Exception as exc:
                    _emit_log("warning", f"Could not parse track {filename_cell} for activity {act_id}: {exc}")

            fb = (track.fallback_metrics if track and track.fallback_metrics else {})

            # Dates
            csv_dt = parse_strava_export_date(_pick_cell(row, header_map, "activity_date", prefer="first"))
            dt_utc = csv_dt or (track.start_date_utc if track else None)
            if dt_utc is None:
                report.errors += 1
                _emit_log("warning", f"Skipping activity {act_id} ({name}): unparseable date.")
                continue
            start_iso = dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

            # Metrics (CSV primary, track fallback)
            distance_m = _resolve_distance_meters(row, header_map, fb.get("distance"))
            elapsed_time = _parse_int(_pick_cell(row, header_map, "elapsed_time", prefer="last")) or _parse_int(
                str(fb["elapsed_time"]) if fb.get("elapsed_time") is not None else None
            )
            moving_time = _parse_int(_pick_cell(row, header_map, "moving_time", prefer="last")) or _parse_int(
                str(fb["moving_time"]) if fb.get("moving_time") is not None else None
            )
            if moving_time is None:
                moving_time = elapsed_time
            if elapsed_time is None:
                elapsed_time = moving_time

            avg_speed = _parse_float(_pick_cell(row, header_map, "average_speed", prefer="last")) or fb.get(
                "average_speed"
            )
            if avg_speed is None and distance_m and moving_time and moving_time > 0:
                avg_speed = distance_m / float(moving_time)
            max_speed = _parse_float(_pick_cell(row, header_map, "max_speed", prefer="last")) or fb.get("max_speed")

            elev_gain = _parse_float(_pick_cell(row, header_map, "elevation_gain", prefer="last"))
            if elev_gain is None:
                elev_gain = fb.get("total_elevation_gain")
            elev_low = _parse_float(_pick_cell(row, header_map, "elevation_low", prefer="last"))
            elev_high = _parse_float(_pick_cell(row, header_map, "elevation_high", prefer="last"))

            avg_hr = _parse_float(_pick_cell(row, header_map, "average_heart_rate", prefer="last")) or fb.get(
                "average_heartrate"
            )
            max_hr = _parse_float(_pick_cell(row, header_map, "max_heart_rate", prefer="last")) or fb.get(
                "max_heartrate"
            )
            avg_cad = _parse_float(_pick_cell(row, header_map, "average_cadence", prefer="last")) or fb.get(
                "average_cadence"
            )
            avg_watts = _parse_float(_pick_cell(row, header_map, "average_watts", prefer="last")) or fb.get(
                "average_watts"
            )
            max_watts = _parse_float(_pick_cell(row, header_map, "max_watts", prefer="last")) or fb.get("max_watts")
            weighted_watts = _parse_float(
                _pick_cell(row, header_map, "weighted_average_power", prefer="last")
            ) or fb.get("weighted_average_watts")
            total_work = _parse_float(_pick_cell(row, header_map, "total_work", prefer="last"))
            kilojoules = round(total_work / 1000.0, 1) if total_work is not None else None
            calories = _parse_float(_pick_cell(row, header_map, "calories", prefer="last")) or fb.get("calories")
            suffer_score = _parse_float(_pick_cell(row, header_map, "relative_effort", prefer="last"))
            avg_temp = _parse_float(_pick_cell(row, header_map, "average_temperature", prefer="last"))
            commute = _parse_bool(_pick_cell(row, header_map, "commute", prefer="first")) or _parse_bool(
                _pick_cell(row, header_map, "commute", prefer="last")
            )

            gear_obj: dict[str, Any] | None = None
            gear_id: str | None = None
            if gear_name:
                gear_id = _make_gear_id(gear_name)
                gear_obj = {
                    "id": gear_id,
                    "name": gear_name,
                    "primary": False,
                    "distance": None,
                }

            # Collect media paths for this activity
            media_paths: list[str] = []
            if import_photos and media_cell:
                for token in re.split(r"[|;]", media_cell):
                    tok = token.strip()
                    if tok:
                        media_paths.append(tok)

            activity_payload: dict[str, Any] = {
                "id": act_id,
                "name": name,
                "sport_type": sport_type,
                "type": sport_type,
                "start_date": start_iso,
                "start_date_local": start_iso,
                "timezone": "(GMT+00:00) UTC",
                "distance": distance_m,
                "moving_time": moving_time,
                "elapsed_time": elapsed_time,
                "total_elevation_gain": elev_gain,
                "elev_high": elev_high,
                "elev_low": elev_low,
                "average_speed": avg_speed,
                "max_speed": max_speed,
                "average_heartrate": avg_hr,
                "max_heartrate": max_hr,
                "average_cadence": avg_cad,
                "average_watts": avg_watts,
                "weighted_average_watts": weighted_watts,
                "max_watts": max_watts,
                "kilojoules": kilojoules,
                "calories": calories,
                "suffer_score": suffer_score,
                "average_temp": avg_temp,
                "gear_id": gear_id,
                "gear": gear_obj,
                "device_name": track.device_name if track else None,
                "commute": commute,
                "trainer": track is None and not (track and track.start_latlng),
                "manual": track is None,
                "private": False,
                "workout_type": None,
                "description": description,
                "start_latlng": track.start_latlng if track else None,
                "end_latlng": track.end_latlng if track else None,
                "map": {
                    "summary_polyline": track.summary_polyline if track else None,
                    "polyline": track.full_polyline if track else None,
                },
                "laps": track.laps if track else [],
                "splits_metric": track.splits_metric if track else [],
                "total_photo_count": len(media_paths) if media_paths else 0,
                "import_source": "strava_export",
            }

            is_new = act_id not in existing_ids
            storage.upsert_activity_detail(activity_payload)
            existing_ids.add(act_id)
            if is_new:
                report.activities_inserted += 1
            else:
                report.activities_updated += 1
            if track and track.laps:
                report.laps_imported += len(track.laps)

            # Save Parquet streams (marks streams_synced_at even if manual/no-GPS)
            _, n_points = storage.save_activity_streams(
                activity_id=act_id,
                start_date=start_iso,
                streams=track.streams if track else None,
            )
            if n_points > 0:
                report.streams_imported += 1
                report.stream_points_saved += n_points

            # Import attached photos from media/ if present in ZIP
            if import_photos and media_paths:
                saved_here = 0
                for p_idx, mpath in enumerate(media_paths):
                    m_info = _find_member(mpath)
                    if m_info is None:
                        continue
                    ext = Path(m_info.filename).suffix.lower()
                    content_type = _ALLOWED_PHOTO_EXTS.get(ext)
                    if not content_type:
                        continue
                    try:
                        img_bytes = _read_zip_member_limited(zf, m_info, MAX_PHOTO_BYTES)
                        uid = f"export_{act_id}_{hashlib.sha1(m_info.filename.encode('utf-8')).hexdigest()[:12]}"
                        _, local_path, file_size = storage.save_photo_file(
                            activity_id=act_id,
                            start_date=start_iso,
                            unique_id=uid,
                            data=img_bytes,
                            content_type=content_type,
                        )
                        photo_meta = {
                            "unique_id": uid,
                            "caption": None,
                            "created_at": start_iso,
                            "created_at_local": start_iso,
                            "source": 1,
                            "default_photo": p_idx == 0,
                            "type": 1,
                            "location": track.start_latlng if track else None,
                        }
                        storage.upsert_activity_photo(
                            act_id,
                            photo_meta,
                            source_url=None,
                            local_path=local_path,
                            file_size=file_size,
                            commit=False,
                        )
                        saved_here += 1
                        report.photos_imported += 1
                    except Exception as exc:
                        _emit_log("warning", f"Failed importing photo {mpath} for activity {act_id}: {exc}")

                if saved_here > 0:
                    storage.mark_activity_photos_synced(act_id)

            if idx % 10 == 0 or idx == len(rows):
                _emit_progress(
                    {
                        "phase": "import",
                        "current": idx,
                        "total": len(rows),
                        "message": f"Importing ({idx}/{len(rows)}): {name}",
                    }
                )

        # Auto-enable Photos tab if photos were imported from the archive
        if report.photos_imported > 0 and storage.get_sync_state("photos_enabled") != "true":
            storage.set_sync_state("photos_enabled", "true")

        storage.set_sync_state("last_strava_import_at", datetime.now(timezone.utc).isoformat())

    _emit_progress({"phase": "idle", "message": "Import completed"})
    return report
