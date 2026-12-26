from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import httpx
import pyarrow.parquet as pq
from rich.console import Console

from peakpulse.client import RateLimitExceeded, RateLimitInfo
from peakpulse.storage import Storage
from peakpulse.sync import run_sync


def _sample_summary(activity_id: int, start_date: str, name: str = "Morning Run") -> dict[str, Any]:
    return {
        "id": activity_id,
        "name": name,
        "sport_type": "Run",
        "type": "Run",
        "start_date": start_date,
        "start_date_local": start_date,
        "timezone": "(GMT+01:00) Europe/Rome",
        "distance": 10000.0,
        "moving_time": 3000,
        "elapsed_time": 3050,
        "total_elevation_gain": 120.5,
        "average_speed": 3.33,
        "max_speed": 4.2,
        "average_heartrate": 152.4,
        "max_heartrate": 175.0,
        "start_latlng": [45.4642, 9.19],
        "end_latlng": [45.465, 9.191],
        "map": {"summary_polyline": "abcd1234"},
    }


def _sample_detail(activity_id: int, start_date: str) -> dict[str, Any]:
    detail = _sample_summary(activity_id, start_date)
    detail.update(
        {
            "calories": 650.0,
            "device_name": "Garmin Forerunner 965",
            "description": "Steady pace",
            "map": {"summary_polyline": "abcd1234", "polyline": "full_polyline_xyz"},
            "gear_id": "g123",
            "gear": {"id": "g123", "name": "Nike Pegasus 41", "primary": True, "distance": 420000.0},
            "laps": [
                {
                    "id": 9001,
                    "lap_index": 1,
                    "name": "Lap 1",
                    "start_date": start_date,
                    "elapsed_time": 300,
                    "moving_time": 300,
                    "distance": 1000.0,
                    "average_speed": 3.33,
                    "average_heartrate": 148.0,
                },
                {
                    "id": 9002,
                    "lap_index": 1,  # Duplicate lap_index as occasionally returned by Strava
                    "name": "Lap 2",
                    "start_date": start_date,
                    "elapsed_time": 305,
                    "moving_time": 305,
                    "distance": 1000.0,
                    "average_speed": 3.28,
                    "average_heartrate": 154.0,
                },
            ],
            "splits_metric": [
                {
                    "split": 1,
                    "distance": 1000.0,
                    "elapsed_time": 300,
                    "moving_time": 300,
                    "elevation_difference": 10.0,
                    "average_speed": 3.33,
                    "average_heartrate": 148.0,
                    "pace_zone": 2,
                },
                {
                    "split": 1,  # Duplicate split number edge case
                    "distance": 1000.0,
                    "elapsed_time": 305,
                    "moving_time": 305,
                    "elevation_difference": 5.0,
                    "average_speed": 3.28,
                    "average_heartrate": 154.0,
                    "pace_zone": 2,
                },
            ],
        }
    )
    return detail


def _sample_streams() -> dict[str, dict[str, Any]]:
    return {
        "time": {"data": [0, 1, 2]},
        "distance": {"data": [0.0, 3.2, 6.5]},
        "latlng": {"data": [[45.4642, 9.1900], [45.4643, 9.1901], [45.4644, 9.1902]]},
        "heartrate": {"data": [130, 132, 135]},
        "altitude": {"data": [120.0, 120.5, 121.0]},
        "moving": {"data": [True, True, True]},
    }


def test_storage_upsert_and_parquet(tmp_path: Path) -> None:
    db_path = tmp_path / "peakpulse.db"
    streams_dir = tmp_path / "streams"

    with Storage(db_path, streams_dir) as storage:
        inserted = storage.upsert_activity_summary(_sample_summary(101, "2026-05-01T07:00:00Z"))
        assert inserted is True

        # Re-upserting same activity updates without duplicating
        inserted_again = storage.upsert_activity_summary(
            _sample_summary(101, "2026-05-01T07:00:00Z", name="Updated Run")
        )
        assert inserted_again is False
        assert storage.get_stats()["total_activities"] == 1

        # Detail + laps + splits + gear
        storage.upsert_activity_detail(_sample_detail(101, "2026-05-01T07:00:00Z"))
        stats = storage.get_stats()
        assert stats["details_synced"] == 1
        assert stats["laps_count"] == 2
        assert stats["gear_count"] == 1

        # Streams saved to Parquet
        out_path, n_points = storage.save_activity_streams(
            101, "2026-05-01T07:00:00Z", _sample_streams()
        )
        assert out_path is not None
        assert out_path.exists()
        assert out_path.parent.name == "2026"
        assert n_points == 3

        table = pq.read_table(out_path)
        assert table.num_rows == 3
        assert table.column("heartrate").to_pylist() == [130, 132, 135]
        assert table.column("watts").to_pylist() == [None, None, None]

        # Manual activity with no streams
        storage.upsert_activity_summary(_sample_summary(102, "2026-05-02T07:00:00Z"))
        none_path, zero_pts = storage.save_activity_streams(102, "2026-05-02T07:00:00Z", None)
        assert none_path is None
        assert zero_pts == 0
        assert storage.get_activities_missing_streams() == []


class _FakeStravaClient:
    def __init__(self, fail_streams_after: int | None = None) -> None:
        self.rate_limit = RateLimitInfo(short_usage=1, short_limit=200, daily_usage=1, daily_limit=2000)
        self.last_after: int | None = None
        self.fail_streams_after = fail_streams_after
        self._stream_calls = 0

    def reset_short_term_usage(self) -> None:
        self.rate_limit = RateLimitInfo(
            short_usage=0,
            short_limit=self.rate_limit.short_limit,
            daily_usage=self.rate_limit.daily_usage,
            daily_limit=self.rate_limit.daily_limit,
        )

    def iter_activities(
        self, after: int | None = None, before: int | None = None, per_page: int = 200
    ) -> Iterator[list[dict[str, Any]]]:
        self.last_after = after
        yield [
            _sample_summary(202, "2026-06-10T08:00:00Z", "Run 2"),
            _sample_summary(201, "2026-06-01T08:00:00Z", "Run 1"),
        ]

    def get_activity_detail(self, activity_id: int) -> dict[str, Any]:
        date = "2026-06-10T08:00:00Z" if activity_id == 202 else "2026-06-01T08:00:00Z"
        return _sample_detail(activity_id, date)

    def get_activity_streams(self, activity_id: int) -> dict[str, dict[str, Any]] | None:
        if self.fail_streams_after is not None and self._stream_calls >= self.fail_streams_after:
            raise RateLimitExceeded("daily", wait_seconds=0, info=self.rate_limit)
        self._stream_calls += 1
        return _sample_streams()


def test_sync_delta_and_resume_on_daily_limit(tmp_path: Path) -> None:
    console = Console(quiet=True)
    with Storage(tmp_path / "peakpulse.db", tmp_path / "streams") as storage:
        # First run stops on daily rate limit after 1 stream
        client1 = _FakeStravaClient(fail_streams_after=1)
        report1 = run_sync(client1, storage, console, wait_on_short_limit=False)
        assert client1.last_after is None
        assert report1.summaries_inserted == 2
        assert report1.details_synced == 2
        assert report1.streams_synced == 1
        assert report1.stopped_by_rate_limit == "daily"

        # Second run uses delta `after` and resumes only the remaining 1 stream
        client2 = _FakeStravaClient(fail_streams_after=None)
        report2 = run_sync(client2, storage, console, lookback_days=7, wait_on_short_limit=False)
        assert client2.last_after is not None
        assert report2.summaries_inserted == 0
        assert report2.summaries_updated == 2
        assert report2.details_synced == 0
        assert report2.streams_synced == 1
        assert report2.stopped_by_rate_limit is None

        stats = storage.get_stats()
        assert stats["total_activities"] == 2
        assert stats["details_synced"] == 2
        assert stats["streams_synced"] == 2


def test_rate_limit_header_parsing() -> None:
    headers = httpx.Headers(
        {
            "X-ReadRateLimit-Usage": "42,350",
            "X-ReadRateLimit-Limit": "200,2000",
        }
    )
    info = RateLimitInfo.from_headers(headers)
    assert info.short_usage == 42
    assert info.short_limit == 200
    assert info.daily_usage == 350
    assert info.daily_limit == 2000


def test_short_term_rate_limit_resets_after_wait(tmp_path: Path, monkeypatch: Any) -> None:
    console = Console(quiet=True)
    waited: list[int] = []
    monkeypatch.setattr(
        "peakpulse.sync._wait_for_rate_limit",
        lambda _c, s, **_kw: waited.append(s) or True,
    )

    class _ShortLimitClient(_FakeStravaClient):
        def __init__(self) -> None:
            super().__init__()
            self.rate_limit = RateLimitInfo(short_usage=97, short_limit=100, daily_usage=97, daily_limit=1000)

        def get_activity_detail(self, activity_id: int) -> dict[str, Any]:
            if self.rate_limit.short_usage >= 97:
                raise RateLimitExceeded("short_term", wait_seconds=12, info=self.rate_limit)
            return super().get_activity_detail(activity_id)

    client = _ShortLimitClient()
    with Storage(tmp_path / "peakpulse.db", tmp_path / "streams") as storage:
        report = run_sync(client, storage, console, include_streams=False, wait_on_short_limit=True)
        assert waited == [12]
        assert report.details_synced == 2
        assert report.stopped_by_rate_limit is None


def test_sync_photos_phase_and_resync_on_new_photos(tmp_path: Path) -> None:
    console = Console(quiet=True)

    class _PhotoStravaClient(_FakeStravaClient):
        def __init__(self, photo_count: int = 2) -> None:
            super().__init__()
            self.photo_count = photo_count
            self.photo_calls: list[int] = []
            self.download_calls: list[str] = []

        def iter_activities(
            self,
            after: int | None = None,
            before: int | None = None,
            per_page: int = 200,
        ):
            self.last_after = after
            yield [
                {
                    "id": 101,
                    "name": "Morning Run with Photos",
                    "sport_type": "Run",
                    "type": "Run",
                    "start_date": "2026-05-01T07:00:00Z",
                    "start_date_local": "2026-05-01T09:00:00Z",
                    "distance": 10000.0,
                    "moving_time": 3000,
                    "total_photo_count": self.photo_count,
                },
                {
                    "id": 102,
                    "name": "No Photo Ride",
                    "sport_type": "Ride",
                    "type": "Ride",
                    "start_date": "2026-05-02T07:00:00Z",
                    "start_date_local": "2026-05-02T09:00:00Z",
                    "distance": 20000.0,
                    "moving_time": 3600,
                    "total_photo_count": 0,
                },
            ]

        def get_activity_photos(self, activity_id: int, size: int = 2048) -> list[dict[str, Any]]:
            self.photo_calls.append(activity_id)
            photos = [
                {
                    "unique_id": "photo-a",
                    "activity_id": activity_id,
                    "caption": "Sunrise",
                    "created_at_local": "2026-05-01T09:15:00Z",
                    "default_photo": True,
                    "urls": {"600": "https://cdn.example/a-600.jpg", "2048": "https://cdn.example/a-2048.jpg"},
                },
                {
                    "unique_id": "photo-b",
                    "activity_id": activity_id,
                    "caption": "",
                    "created_at_local": "2026-05-01T09:30:00Z",
                    "default_photo": False,
                    "urls": {"2048": "https://cdn.example/b-2048.jpg"},
                },
            ]
            if self.photo_count >= 3:
                photos.append(
                    {
                        "unique_id": "photo-c",
                        "activity_id": activity_id,
                        "caption": "Finish",
                        "created_at_local": "2026-05-01T09:50:00Z",
                        "default_photo": False,
                        "urls": {"2048": "https://cdn.example/c-2048.jpg"},
                    }
                )
            return photos

        def download_photo_bytes(self, url: str) -> tuple[bytes, str | None]:
            self.download_calls.append(url)
            return b"\xff\xd8\xff\xe0fake-jpeg-bytes", "image/jpeg"

    with Storage(tmp_path / "peakpulse.db", tmp_path / "streams") as storage:
        # 1. Default include_photos=False does not touch photos endpoint
        c_off = _PhotoStravaClient(photo_count=2)
        rep_off = run_sync(c_off, storage, console, include_details=False, include_streams=False, include_photos=False)
        assert c_off.photo_calls == []
        assert rep_off.photos_downloaded == 0

        # 2. Enabling include_photos=True fetches ONLY activity 101 (skips 102 with 0 photos)
        c_on = _PhotoStravaClient(photo_count=2)
        rep_on = run_sync(c_on, storage, console, include_details=False, include_streams=False, include_photos=True)
        assert c_on.photo_calls == [101]
        assert c_on.download_calls == ["https://cdn.example/a-2048.jpg", "https://cdn.example/b-2048.jpg"]
        assert rep_on.photos_synced == 1
        assert rep_on.photos_downloaded == 2

        stats = storage.get_stats()
        assert stats["photos_count"] == 2
        assert stats["photos_bytes"] > 0

        # 3. Subsequent sync with same count does not re-call photos endpoint
        c_again = _PhotoStravaClient(photo_count=2)
        rep_again = run_sync(c_again, storage, console, include_details=False, include_streams=False, include_photos=True)
        assert c_again.photo_calls == []
        assert rep_again.photos_downloaded == 0

        # 4. If user adds a 3rd photo on Strava, only the new photo is downloaded
        c_new = _PhotoStravaClient(photo_count=3)
        rep_new = run_sync(c_new, storage, console, include_details=False, include_streams=False, include_photos=True)
        assert c_new.photo_calls == [101]
        assert c_new.download_calls == ["https://cdn.example/c-2048.jpg"]
        assert rep_new.photos_downloaded == 1
        assert storage.get_stats()["photos_count"] == 3


def test_legacy_db_migration_adds_photo_columns_and_index(tmp_path: Path) -> None:
    import sqlite3

    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE activities (
            id INTEGER PRIMARY KEY,
            name TEXT,
            sport_type TEXT,
            type TEXT,
            start_date TEXT,
            start_date_local TEXT,
            start_epoch INTEGER,
            distance REAL,
            workout_type INTEGER,
            detail_synced_at TEXT,
            streams_synced_at TEXT,
            raw_summary_json TEXT,
            raw_detail_json TEXT,
            updated_at TEXT NOT NULL
        );
        INSERT INTO activities (id, name, start_epoch, raw_summary_json, updated_at)
        VALUES (901, 'Old Run', 1700000000, '{"id":901,"total_photo_count":2}', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    with Storage(db_path, tmp_path / "streams") as storage:
        missing = storage.get_activities_missing_photos()
        assert len(missing) == 1
        assert missing[0]["id"] == 901
        assert missing[0]["total_photo_count"] == 2


def test_photo_url_ssrf_validation() -> None:
    import pytest
    from peakpulse.client import _validate_external_https_url

    _validate_external_https_url("https://dgalywyr863hv.cloudfront.net/pictures/1/2048.jpg")

    for bad_url in (
        "http://dgalywyr863hv.cloudfront.net/pictures/1.jpg",
        "https://localhost:8765/api/status",
        "https://127.0.0.1/secret",
        "https://169.254.169.254/latest/meta-data",
        "https://192.168.1.10/photo.jpg",
        "file:///etc/passwd",
    ):
        with pytest.raises(ValueError):
            _validate_external_https_url(bad_url)
