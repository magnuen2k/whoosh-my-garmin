from pathlib import Path

import pytest
from garmin_fit_sdk import Decoder, Stream

from whooshmygarmin.fit import InvalidFit, UnsupportedFit
from whooshmygarmin.gpx import convert
from whooshmygarmin.profiles import Profile

PROFILE = Profile("watch", 1, 4536, "Fenix 8", 20.24, None)
GPX = b"""<gpx xmlns="http://www.topografix.com/GPX/1/1" xmlns:t="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">
<DistanceCovered>0.12345</DistanceCovered><RideTime>2</RideTime><UUID>local</UUID>
<trk><type>VirtualRide</type><trkseg>
<trkpt lat="-45" lon="90"><ele>1.36</ele><time>2026-01-01T01:00:00+01:00</time>
<extensions><power>0</power><t:TrackPointExtension><t:hr>121</t:hr><t:cad>84</t:cad><t:atemp>-3</t:atemp></t:TrackPointExtension></extensions></trkpt>
<trkpt lat="0" lon="0"><time>2026-01-01T00:00:00Z</time></trkpt>
<trkpt lat="-44" lon="89"><time>2026-01-01T00:00:02Z</time><extensions><power>225</power></extensions></trkpt>
</trkseg></trk></gpx>"""


def test_gpx_conversion_preserves_points_and_absences(tmp_path: Path):
    source = tmp_path / "original.gpx"
    source.write_bytes(GPX)
    dest = tmp_path / "ride.fit"
    report = convert(source, dest, PROFILE)
    decoded, errors = Decoder(Stream.from_file(str(dest))).read()
    assert not errors and source.read_bytes() == GPX
    assert report["verified_track_points"] == 3
    a, b, c = decoded["record_mesgs"]
    assert a["timestamp"] == b["timestamp"]
    assert (c["timestamp"] - b["timestamp"]).total_seconds() == 2
    assert a["position_lat"] == -(2**29) and a["position_long"] == 2**30
    assert a["enhanced_altitude"] == pytest.approx(1.4)
    assert [a[key] for key in ("power", "heart_rate", "cadence", "temperature")] == [
        0,
        121,
        84,
        -3,
    ]
    assert "power" not in b and "heart_rate" not in b and c["power"] == 225
    assert decoded["session_mesgs"][0]["total_distance"] == 123.45
    assert decoded["device_info_mesgs"][0]["software_version"] == 20.24
    assert "serial_number" not in decoded["file_id_mesgs"][0]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"<power>0", b"<power>65535"),
        (b"<ele>1.36", b"<ele>NaN"),
        (b"<extensions>", b"<extensions><unknown>5</unknown>"),
        (b"00:00:02Z", b"00:00:02.123Z"),
        (b"</trkseg>", b"</trkseg><trkseg/>"),
    ],
)
def test_unrepresentable_gpx_is_not_published(tmp_path, old, new):
    source = tmp_path / "original.gpx"
    source.write_bytes(GPX.replace(old, new))
    dest = tmp_path / "ride.fit"
    with pytest.raises((InvalidFit, UnsupportedFit)):
        convert(source, dest, PROFILE)
    assert not dest.exists()


def test_sync_downloads_original_gpx_and_uploads_only_verified_fit(
    tmp_path, monkeypatch
):
    from unittest.mock import MagicMock

    from sample import activity_records, segment

    from whooshmygarmin import garmin, mywhoosh, sync
    from whooshmygarmin.profiles import database, import_profile

    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path))
    template = tmp_path / "watch.fit"
    template.write_bytes(segment(activity_records()))
    with database() as db:
        import_profile(db, template, "test-watch", False)
    monkeypatch.setattr(sync, "credential", lambda _: "mock")
    monkeypatch.setattr(
        mywhoosh, "rides", lambda _: iter([mywhoosh.Ride("test", "ride", None, "file")])
    )
    monkeypatch.setattr(
        mywhoosh, "post", lambda *_: {"data": "https://example.invalid"}
    )
    monkeypatch.setattr(mywhoosh, "request", lambda *_: GPX)
    api = MagicMock()
    api.upload_activity.return_value = {
        "detailedImportResult": {"successes": [{"internalId": 17}]}
    }
    monkeypatch.setattr(garmin, "restore", lambda: api)
    assert sync.synchronize("test", False)["activities"][0]["status"] == "synced"
    result = Path(api.upload_activity.call_args.args[0])
    assert result.with_name("original.gpx").read_bytes() == GPX
    decoded, errors = Decoder(Stream.from_file(str(result))).read()
    assert not errors and len(decoded["record_mesgs"]) == 3
    assert sync.synchronize("test", False)["activities"][0]["skipped"]
    api.upload_activity.assert_called_once()
