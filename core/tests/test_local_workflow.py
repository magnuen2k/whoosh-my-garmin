import json
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from sample import activity_records, segment


def test_persistent_local_workflow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path / "data"))

    def run(*args, error=None):
        result = subprocess.run(
            [sys.executable, "-m", "whooshmygarmin", *map(str, args), "--json"],
            capture_output=True,
            text=True,
        )
        payload = json.loads(result.stdout)
        if error:
            assert result.returncode == 1 and payload["error"]["code"] == error
            return
        assert result.returncode == 0, payload
        return payload["data"]

    template, ride, output = (
        tmp_path / name for name in ("watch.fit", "ride.fit", "out.fit")
    )
    template.write_bytes(segment(activity_records()))
    records = activity_records().replace(
        struct.pack("<BBHHI", 0, 4, 1, 4321, 76543210),
        struct.pack("<BBHHI", 0, 4, 331, 100, 12345678),
    )
    records = records.replace(
        struct.pack(">BBHHHB", 1, 0, 1, 4321, 1234, 2),
        struct.pack(">BBHHHB", 1, 0, 331, 100, 100, 1),
    )
    original = segment(records)
    ride.write_bytes(original)
    run("device", "import", ride, error="PROFILE_ERROR")
    profile = run("device", "import", template, "--id", "watch")
    assert profile["product_id"] == 4321 and "serial" not in str(profile)
    assert run("device", "show") == profile
    run("device", "import", template, "--id", "watch", error="PROFILE_ERROR")
    run("device", "import", template, "--id", "watch", "--replace")
    run("device", "import", template, "--id", "other")
    run("device", "select", "other")
    assert run("device", "show")["id"] == "other"
    assert len(run("device", "list")["profiles"]) == 2
    result = run("fit", "transform", ride, "--device", "watch", "--output", output)
    assert result["original_sha256"] != result["output_sha256"]
    assert result["changed_fields"]["creator_device_info.software_version"] == 1
    assert run("fit", "validate", output)["structurally_valid"]
    assert run("fit", "inspect", output)["creator"]["product_id"] == 4321
    comparison = run("fit", "compare", ride, output)
    assert comparison["non_creator_records_preserved"] is True
    assert struct.pack("<I", 12345678) in output.read_bytes()
    assert ride.read_bytes() == original
    run("fit", "transform", ride, "--output", ride, error="OUTPUT_EXISTS")
    run("fit", "transform", ride, "--output", output, error="OUTPUT_EXISTS")
    run("device", "remove", "other")
    run("device", "show", error="PROFILE_ERROR")
    run("device", "select", "watch")
    bad = tmp_path / "bad.fit"
    bad.write_bytes(original[:-1])
    run(
        "fit",
        "transform",
        bad,
        "--output",
        tmp_path / "unused.fit",
        error="INVALID_FIT",
    )
    assert not (tmp_path / "unused.fit").exists()


def test_opt_in_serial_and_firmware(tmp_path, monkeypatch):
    from sample import definition

    from whooshmygarmin.fit import messages
    from whooshmygarmin.profiles import database, import_profile, read_profile
    from whooshmygarmin.transform import transform

    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path))
    template, ride, output = (
        tmp_path / name for name in ("watch.fit", "ride.fit", "out.fit")
    )
    template.write_bytes(segment(activity_records()))
    file_id = definition(
        0, 0, bytes.fromhex("00 01 00 01 02 84 02 02 84 03 04 8c")
    ) + struct.pack("<BBHHI", 0, 4, 331, 100, 222)
    devices = definition(
        1, 23, bytes.fromhex("00 01 02 02 02 84 04 02 84 03 04 8c 05 02 84"), big=True
    )
    devices += struct.pack(">BBHHIH", 1, 1, 7, 8, 333, 999)
    devices += struct.pack(">BBHHIH", 1, 0, 331, 100, 222, 100)
    ride.write_bytes(segment(file_id + devices))
    with database() as db:
        import_profile(db, template, "watch", False, True)
    with database() as db:
        profile = read_profile(db, None)
        assert profile.serial_number == 76543210
        assert str(profile.serial_number) not in str(profile.summary())
    report = transform(ride, output, profile)
    assert "76543210" not in str(report)
    creator, sensor, recorder = messages(output.read_bytes())
    assert [m.integer(3, 0x8C) for m in (creator, sensor, recorder)] == [
        76543210,
        333,
        76543210,
    ]
    assert [m.integer(5, 0x84) for m in (sensor, recorder)] == [999, 1234]
    with database() as db:
        import_profile(db, template, "watch", True)
        assert read_profile(db, None).serial_number is None


def test_presets_match_sdk_and_preserve_imports(tmp_path, monkeypatch):
    from garmin_fit_sdk import Profile as SDK
    from sample import activity_records, segment

    from whooshmygarmin.profiles import (
        PRESETS,
        database,
        import_profile,
        read_profile,
        use_preset,
    )

    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path))
    source = tmp_path / "original.fit"
    source.write_bytes(segment(activity_records()))
    symbols = {"fenix7", "fenix8", "fr955", "edge_530", "edge_840", "edge_1030_plus"}
    assert {
        SDK["types"]["garmin_product"][p.product_id] for p in PRESETS.values()
    } == symbols
    with database() as db:
        custom = import_profile(db, source, "watch", False)
        for ident in PRESETS:
            preset = use_preset(db, ident)
            assert read_profile(db, None) == preset
            assert preset.serial_number is None and preset.software_version is None
        assert use_preset(db, ident) == preset
        assert read_profile(db, "watch") == custom
        assert (
            db.execute("SELECT count(*) FROM profiles WHERE active=1").fetchone()[0]
            == 1
        )
