from __future__ import annotations

import gzip
import io
import time
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from peakpulse.config import Settings
from peakpulse.storage import Storage, _decode_polyline
from peakpulse.strava_import import (
    encode_polyline,
    import_strava_export_zip,
    normalize_sport_type,
    parse_strava_export_date,
)
from peakpulse.web.app import create_app


def _sample_gpx_bytes() -> bytes:
    return b"""<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Garmin Forerunner 965"
     xmlns="http://www.topografix.com/GPX/1/1"
     xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">
  <trk>
    <name>Morning Run</name>
    <trkseg>
      <trkpt lat="45.464200" lon="9.190000">
        <ele>120.0</ele>
        <time>2026-04-10T06:00:00Z</time>
        <extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>135</gpxtpx:hr><gpxtpx:cad>84</gpxtpx:cad><gpxtpx:atemp>14</gpxtpx:atemp></gpxtpx:TrackPointExtension></extensions>
      </trkpt>
      <trkpt lat="45.468700" lon="9.190000">
        <ele>126.0</ele>
        <time>2026-04-10T06:02:30Z</time>
        <extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>148</gpxtpx:hr><gpxtpx:cad>86</gpxtpx:cad><gpxtpx:atemp>14</gpxtpx:atemp></gpxtpx:TrackPointExtension></extensions>
      </trkpt>
      <trkpt lat="45.473200" lon="9.190000">
        <ele>134.0</ele>
        <time>2026-04-10T06:05:00Z</time>
        <extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>154</gpxtpx:hr><gpxtpx:cad>87</gpxtpx:cad><gpxtpx:atemp>15</gpxtpx:atemp></gpxtpx:TrackPointExtension></extensions>
      </trkpt>
      <trkpt lat="45.477700" lon="9.190000">
        <ele>130.0</ele>
        <time>2026-04-10T06:07:30Z</time>
        <extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>158</gpxtpx:hr><gpxtpx:cad>88</gpxtpx:cad><gpxtpx:atemp>15</gpxtpx:atemp></gpxtpx:TrackPointExtension></extensions>
      </trkpt>
    </trkseg>
  </trk>
</gpx>
"""


def _sample_tcx_bytes() -> bytes:
    return b"""<?xml version="1.0" encoding="UTF-8"?>
<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"
                        xmlns:ns3="http://www.garmin.com/xmlschemas/ActivityExtension/v2">
  <Activities>
    <Activity Sport="Biking">
      <Id>2026-04-12T08:00:00Z</Id>
      <Lap StartTime="2026-04-12T08:00:00Z">
        <TotalTimeSeconds>300</TotalTimeSeconds>
        <DistanceMeters>2500</DistanceMeters>
        <MaximumSpeed>10.5</MaximumSpeed>
        <AverageHeartRateBpm><Value>142</Value></AverageHeartRateBpm>
        <MaximumHeartRateBpm><Value>160</Value></MaximumHeartRateBpm>
        <Track>
          <Trackpoint>
            <Time>2026-04-12T08:00:00Z</Time>
            <Position><LatitudeDegrees>45.5000</LatitudeDegrees><LongitudeDegrees>9.2000</LongitudeDegrees></Position>
            <AltitudeMeters>150.0</AltitudeMeters>
            <DistanceMeters>0</DistanceMeters>
            <HeartRateBpm><Value>135</Value></HeartRateBpm>
            <Extensions><ns3:TPX><ns3:Speed>8.0</ns3:Speed><ns3:Watts>210</ns3:Watts></ns3:TPX></Extensions>
          </Trackpoint>
          <Trackpoint>
            <Time>2026-04-12T08:02:30Z</Time>
            <Position><LatitudeDegrees>45.5100</LatitudeDegrees><LongitudeDegrees>9.2000</LongitudeDegrees></Position>
            <AltitudeMeters>165.0</AltitudeMeters>
            <DistanceMeters>1250</DistanceMeters>
            <HeartRateBpm><Value>145</Value></HeartRateBpm>
            <Extensions><ns3:TPX><ns3:Speed>8.3</ns3:Speed><ns3:Watts>230</ns3:Watts></ns3:TPX></Extensions>
          </Trackpoint>
          <Trackpoint>
            <Time>2026-04-12T08:05:00Z</Time>
            <Position><LatitudeDegrees>45.5200</LatitudeDegrees><LongitudeDegrees>9.2000</LongitudeDegrees></Position>
            <AltitudeMeters>170.0</AltitudeMeters>
            <DistanceMeters>2500</DistanceMeters>
            <HeartRateBpm><Value>152</Value></HeartRateBpm>
            <Extensions><ns3:TPX><ns3:Speed>8.5</ns3:Speed><ns3:Watts>245</ns3:Watts></ns3:TPX></Extensions>
          </Trackpoint>
        </Track>
      </Lap>
      <Creator><Name>Edge 840</Name></Creator>
    </Activity>
  </Activities>
</TrainingCenterDatabase>
"""


def _make_jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), color=(252, 76, 2)).save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _build_export_zip(zip_path: Path, *, nested_folder: str = "", italian: bool = False) -> Path:
    prefix = f"{nested_folder}/" if nested_folder else ""
    if italian:
        csv_content = (
            "ID attività,Data attività,Nome attività,Tipo attività,Descrizione attività,"
            "Tempo trascorso,Distanza,Frequenza cardiaca massima,Sforzo relativo,Spostamento,"
            "Attrezzatura attività,Nome file,Tempo in movimento,Distanza,Dislivello positivo,"
            "Frequenza cardiaca media,Calorie,Media\n"
            '9001,"10 apr 2026, 06:00:00",Corsa mattutina,Corsa,Ottime sensazioni,'
            "450,\"1,50\",158,28,false,Pegasus 41,activities/9001.gpx.gz,440,1500.0,14,149,120,media/p9001.jpg\n"
        )
    else:
        # Realistic Strava CSV with duplicate Elapsed Time & Distance columns (km then meters)
        csv_content = (
            "Activity ID,Activity Date,Activity Name,Activity Type,Activity Description,"
            "Elapsed Time,Distance,Max Heart Rate,Relative Effort,Commute,"
            "Activity Gear,Filename,Elapsed Time,Moving Time,Distance,Elevation Gain,"
            "Average Heart Rate,Average Watts,Calories,Media\n"
            '1001,"Apr 10, 2026, 6:00:00 AM",Morning Run,Run,Felt great,'
            "450,1.50,158,28,false,Nike Vaporfly,activities/1001.gpx.gz,450,440,1500.0,14,149,,125,media/photo1.jpg\n"
            '1002,"Apr 12, 2026, 8:00:00 AM",Sunday Ride,Ride,Windy loop,'
            "300,2.50,160,35,false,Canyon Aeroad,activities/1002.tcx,300,295,2500.0,20,142,228,180,\n"
            '1003,"Apr 13, 2026, 7:00:00 PM",Core Strength,Weight Training,Indoor session,'
            "1800,0,120,12,false,, ,1800,1800,0,0,105,,190,\n"
        )

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{prefix}activities.csv", csv_content.encode("utf-8"))
        if italian:
            zf.writestr(f"{prefix}activities/9001.gpx.gz", gzip.compress(_sample_gpx_bytes()))
            zf.writestr(f"{prefix}media/p9001.jpg", _make_jpeg_bytes())
        else:
            zf.writestr(f"{prefix}activities/1001.gpx.gz", gzip.compress(_sample_gpx_bytes()))
            zf.writestr(f"{prefix}activities/1002.tcx", _sample_tcx_bytes())
            zf.writestr(f"{prefix}media/photo1.jpg", _make_jpeg_bytes())
    return zip_path


def test_date_sport_and_polyline_helpers() -> None:
    dt_en = parse_strava_export_date("Oct 12, 2023, 6:45:12 PM")
    assert dt_en is not None
    assert dt_en.strftime("%Y-%m-%dT%H:%M:%SZ") == "2023-10-12T18:45:12Z"

    dt_it = parse_strava_export_date("12 ott 2023, 06:45:12")
    assert dt_it is not None
    assert dt_it.strftime("%Y-%m-%dT%H:%M:%SZ") == "2023-10-12T06:45:12Z"

    assert normalize_sport_type("Trail Run") == "TrailRun"
    assert normalize_sport_type("Corsa su sterrato") == "TrailRun"
    assert normalize_sport_type("Giro in bici") == "Ride"
    assert normalize_sport_type("Weight Training") == "WeightTraining"

    poly = encode_polyline([(45.4642, 9.19), (45.47, 9.195), (45.48, 9.20)])
    assert poly is not None
    decoded = _decode_polyline(poly)
    assert len(decoded) == 3
    assert abs(decoded[0][0] - 45.4642) < 1e-4


def test_import_strava_export_zip_end_to_end(tmp_path: Path) -> None:
    zip_path = _build_export_zip(tmp_path / "export_12345.zip", nested_folder="export_12345")

    with Storage(tmp_path / "peakpulse.db", tmp_path / "streams") as storage:
        report = import_strava_export_zip(zip_path, storage, overwrite=False, import_photos=True)
        assert report.total_rows == 3
        assert report.activities_inserted == 3
        assert report.activities_skipped == 0
        assert report.streams_imported == 2
        assert report.laps_imported == 1  # from TCX lap
        assert report.photos_imported == 1
        assert report.errors == 0

        # Auto-enables photos when photos are imported
        assert storage.get_sync_state("photos_enabled") == "true"

        # Check Run activity (GPX.gz + photo + metric splits + gear + polyline)
        run_rec = storage.get_activity_detail_record(1001)
        assert run_rec is not None
        assert run_rec["sport"] == "Run"
        assert run_rec["distance"] == 1500.0
        assert run_rec["moving_time"] == 440
        assert run_rec["gear_name"] == "Nike Vaporfly"
        assert run_rec["device_name"] == "Garmin Forerunner 965"
        assert run_rec["start_lat"] is not None
        assert run_rec["map_summary_polyline"] is not None
        assert len(run_rec["splits_metric"]) >= 1

        # Streams saved in Parquet
        stream_data = storage.get_activity_streams_data(1001)
        assert stream_data is not None
        assert stream_data["total_points"] == 4
        assert stream_data["heartrate"][0] == 135

        # Check Ride activity (TCX + laps + watts)
        ride_rec = storage.get_activity_detail_record(1002)
        assert ride_rec is not None
        assert ride_rec["sport"] == "Ride"
        assert ride_rec["average_watts"] == 228.0
        assert len(ride_rec["laps"]) == 1
        assert ride_rec["laps"][0]["distance"] == 2500.0

        # Re-importing without overwrite skips all 3
        report2 = import_strava_export_zip(zip_path, storage, overwrite=False, import_photos=True)
        assert report2.activities_inserted == 0
        assert report2.activities_skipped == 3

        # Re-importing with overwrite updates all 3 cleanly
        report3 = import_strava_export_zip(zip_path, storage, overwrite=True, import_photos=True)
        assert report3.activities_updated == 3

        # Imported activities are marked detail/streams synced so future API delta sync won't re-fetch them
        assert storage.get_activities_missing_details() == []
        assert storage.get_activities_missing_streams() == []


def test_import_italian_strava_csv(tmp_path: Path) -> None:
    zip_path = _build_export_zip(tmp_path / "export_it.zip", italian=True)
    with Storage(tmp_path / "peakpulse.db", tmp_path / "streams") as storage:
        # Default import_photos=False should skip media/ photos
        report = import_strava_export_zip(zip_path, storage)
        assert report.activities_inserted == 1
        assert report.streams_imported == 1
        assert report.photos_imported == 0
        rec = storage.get_activity_detail_record(9001)
        assert rec is not None
        assert rec["sport"] == "Run"
        assert rec["distance"] == 1500.0
        assert rec["gear_name"] == "Pegasus 41"


def test_api_import_strava_zip_endpoint(tmp_path: Path) -> None:
    zip_path = _build_export_zip(tmp_path / "upload_test.zip")
    zip_bytes = zip_path.read_bytes()

    settings = Settings(client_id=None, client_secret=None, data_dir=tmp_path / "data")
    app = create_app(settings=settings, enable_startup_sync=False)
    client = TestClient(app)

    # Reject non-ZIP payload
    bad_resp = client.post(
        "/api/import/strava-zip?filename=bad.zip",
        content=b"not a real zip file at all",
        headers={"Content-Type": "application/zip"},
    )
    assert bad_resp.status_code == 400

    # Upload valid Strava ZIP without any Strava API credentials configured
    resp = client.post(
        "/api/import/strava-zip?filename=export_test.zip&overwrite=false&import_photos=true",
        content=zip_bytes,
        headers={"Content-Type": "application/zip"},
    )
    assert resp.status_code == 200
    assert resp.json()["ok"] is True

    # Wait briefly for background worker thread to finish
    deadline = time.time() + 5.0
    final_status = None
    while time.time() < deadline:
        st = client.get("/api/status").json()
        if not st["sync"]["running"] and st["sync"]["phase"] in ("completed", "error"):
            final_status = st
            break
        time.sleep(0.05)

    assert final_status is not None
    assert final_status["sync"]["phase"] == "completed"
    assert final_status["archive"]["total_activities"] == 3
    assert final_status["archive"]["streams_with_data"] == 2
    assert final_status["archive"]["photos_count"] == 1
