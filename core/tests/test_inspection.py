import json
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

import pytest
from sample import activity_records, checksum, definition, segment

from whooshmygarmin.fit import InvalidFit, UnsupportedFit, crc16, messages
from whooshmygarmin.inspection import Creator, inspect_file


@pytest.mark.parametrize("header_size", [12, 14])
def test_inspection(tmp_path: Path, header_size: int):
    data = segment(activity_records(), header_size)
    path = tmp_path / "synthetic.fit"
    path.write_bytes(data)
    inspection = inspect_file(path)
    assert inspection.creator == Creator(1, 4321, 12.34, 2, "Garmin")
    assert inspection.file_type == "activity"
    assert inspection.message_counts == {
        "file_id": 1,
        "session": 1,
        "record": 2,
        "device_info": 2,
        "developer_data_id": 1,
        "field_description": 1,
        "message_60000": 1,
    }
    assert asdict(inspection.sessions[0]) == {
        "start_time": "2021-09-08T01:46:40+00:00",
        "sport_name": "Cycling",
        "sub_sport_name": "Indoor cycling",
        "timer_seconds": None,
        "distance_meters": None,
        "sport_id": 2,
        "sub_sport_id": 6,
    }
    assert not inspection.warnings
    assert path.read_bytes() == data


def test_record_order_and_opaque_bytes():
    records = list(messages(segment(activity_records())))
    assert [m.definition.number for m in records] == [
        0,
        23,
        23,
        20,
        20,
        207,
        206,
        60000,
        18,
    ]
    assert records[3].integer(7, 0x84) == 240
    assert records[3].integer(239, 2) == 18
    assert records[4].integer(3, 2) == 151
    assert bytes(records[7].data) == bytes([42, 17, 18])


def test_conflicting_candidate(tmp_path: Path):
    path = tmp_path / "mismatch.fit"
    path.write_bytes(segment(activity_records(product=999)))
    report = inspect_file(path)
    assert report.creator == Creator(1, 4321, manufacturer_name="Garmin")
    assert report.warnings


def test_missing_and_ambiguous_file_id(tmp_path: Path):
    path = tmp_path / "ambiguous.fit"
    for records in (
        definition(0, 20, bytes.fromhex("03 01 02")) + b"\0\x99",
        activity_records() * 2,
    ):
        path.write_bytes(segment(records))
        report = inspect_file(path)
        assert report.creator is None
        assert report.file_type_id is None
        assert report.warnings


def test_crc_reference_vector():
    assert crc16(memoryview(b"123456789")) == 0xBB3D


@pytest.mark.parametrize(
    "records",
    [
        b"\0",
        b"\x40",
        bytes.fromhex("40 00 03 00 00 00"),
        definition(0, 20, bytes.fromhex("03 01 02")) + b"\0",
        definition(0, 20, bytes.fromhex("03 01 02 03 01 02")),
        bytes.fromhex("60 00 00 14 00 00 01 02"),
    ],
)
def test_bad_records_even_with_valid_checksum(records: bytes):
    with pytest.raises(InvalidFit):
        list(messages(segment(records)))


def cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "whooshmygarmin", *args],
        text=True,
        capture_output=True,
        check=False,
    )


def test_cli_protocol_and_privacy(tmp_path: Path):
    path = tmp_path / "synthetic.fit"
    path.write_bytes(segment(activity_records()))
    for options in ([], ["--json"]):
        result = cli("fit", "inspect", str(path), *options)
        assert result.returncode == 0 and not result.stderr
        assert "76543210" not in result.stdout
        if options:
            envelope = json.loads(result.stdout)
            assert envelope["schema_version"] == 1 and envelope["status"] == "success"
            assert envelope["data"]["creator"]["product_id"] == 4321
        else:
            assert "Activity: Indoor cycling" in result.stdout
            assert (
                "Recording device: Garmin — unidentified model (product ID 4321)"
                in result.stdout
            )
            assert "device_info:" not in result.stdout
            assert "Software version: 12.34" in result.stdout


def test_cli_reports_read_and_integrity_errors(tmp_path: Path):
    path = tmp_path / "private-ride.fit"
    result = cli("fit", "inspect", str(path), "--json")
    assert result.returncode == 1
    assert json.loads(result.stdout)["error"]["code"] == "FILE_READ_ERROR"
    original = segment(activity_records())
    header_corrupt = bytearray(original[:-2])
    header_corrupt[12] ^= 1
    for broken in (
        b"",
        original[:-1],
        original + b"junk",
        original[:-2] + b"\0\0",
        bytes(header_corrupt) + checksum(header_corrupt),
    ):
        path.write_bytes(broken)
        result = cli("fit", "inspect", str(path), "--json")
        assert result.returncode == 1 and not result.stderr
        assert json.loads(result.stdout)["error"]["code"] == "INVALID_FIT"
    human = cli("fit", "inspect", str(path))
    assert human.returncode == 1 and human.stderr and not human.stdout


def test_chained_segments():
    data = segment(activity_records())
    with pytest.raises(UnsupportedFit):
        list(messages(data + data))


def test_creator_firmware_requires_corroboration(tmp_path: Path):
    path = tmp_path / "uncorroborated.fit"
    # The sensor is followed by an index-zero record with unknown manufacturer/product.
    data = activity_records().replace(
        bytes.fromhex("01 00 00 01 10 e1"), bytes.fromhex("01 00 ff ff ff ff")
    )
    path.write_bytes(segment(data))
    assert inspect_file(path).creator == Creator(1, 4321, manufacturer_name="Garmin")


def test_optional_zero_header_crc():
    original = segment(activity_records())
    body = original[:12] + bytes(2) + original[14:-2]
    assert len(list(messages(body + checksum(body)))) == 9


def test_reserved_header_error_is_machine_readable(tmp_path: Path):
    path = tmp_path / "reserved.fit"
    path.write_bytes(segment(bytes([0x10])))
    result = cli("fit", "inspect", str(path), "--json")
    assert result.returncode == 1
    assert json.loads(result.stdout)["error"]["code"] == "UNSUPPORTED_FIT"


def test_device_name_and_session_totals(tmp_path: Path):
    import struct

    path = tmp_path / "named.fit"
    file_id = definition(0, 0, bytes.fromhex("00 01 00 01 02 84 02 02 84 08 09 07"))
    file_id += struct.pack("<BBHH9s", 0, 4, 1, 4536, b"My watch")
    summary = definition(1, 18, bytes.fromhex("05 01 00 06 01 00 08 04 86 09 04 86"))
    summary += struct.pack("<BBBII", 1, 2, 6, 3600000, 2510000)
    path.write_bytes(segment(file_id + summary))
    result = cli("fit", "inspect", str(path), "--details")
    assert result.returncode == 0
    for expected in (
        "My watch",
        "1:00:00",
        "25.10 km",
        "FIT message counts",
        "session: 1",
    ):
        assert expected in result.stdout


@pytest.mark.parametrize(("maker", "product_name"), [(1, "Fenix 8"), (331, None)])
def test_model_lookup_is_scoped_to_manufacturer(
    tmp_path: Path, maker: int, product_name: str | None
):
    import struct

    path = tmp_path / "model.fit"
    file_id = definition(0, 0, bytes.fromhex("01 02 84 02 02 84"))
    path.write_bytes(segment(file_id + struct.pack("<BHH", 0, maker, 4536)))
    creator = inspect_file(path).creator
    assert creator and creator.product_name == product_name
