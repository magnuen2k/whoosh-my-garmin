"""Interoperability checks against the pinned development-only Garmin SDK."""

import struct
from pathlib import Path

import pytest
from sample import definition, segment

from whooshmygarmin.fit import messages
from whooshmygarmin.inspection import inspect_file

sdk = pytest.importorskip("garmin_fit_sdk")


def test_inspect_sdk_output(tmp_path: Path):
    encoder = sdk.Encoder()
    encoder.on_mesg(0, {"type": "activity", "manufacturer": "garmin", "product": 4321})
    encoder.on_mesg(20, {"heart_rate": 150, "power": 240})
    path = tmp_path / "sdk.fit"
    path.write_bytes(bytes(encoder.close()))
    report = inspect_file(path)
    assert report.file_type == "activity"
    assert report.creator and report.creator.product_id == 4321
    assert report.message_counts == {"file_id": 1, "record": 1}


def test_sdk_round_trip_unknown_native_field():
    # The known heart rate and unregistered native field share one record.
    records = definition(0, 20, bytes.fromhex("03 01 02 ef 01 02"))
    original = segment(records + struct.pack("BBB", 0, 150, 18))
    decoder = sdk.Decoder(sdk.Stream.from_byte_array(bytearray(original)))
    encoder = sdk.Encoder()
    _, errors = decoder.read(mesg_listener=encoder.on_mesg)
    assert not errors
    (result,) = messages(bytes(encoder.close()))
    assert result.integer(3, 2) == 150
    # This limitation matters when evaluating a future writer or SDK upgrade.
    assert result.integer(239, 2) is None
