"""Fixed-width metadata edits and read-only comparison of FIT records."""

import hashlib
from collections import Counter
from itertools import zip_longest
from pathlib import Path

from . import gpx
from .files import publish
from .fit import UnsupportedFit, crc16, messages
from .profiles import Profile


def transform(source: Path, output: Path, profile: Profile) -> dict[str, object]:
    if source.suffix.lower() == ".gpx":
        return gpx.convert(source, output, profile)
    original = source.read_bytes()
    result = bytearray(original)
    changes: Counter[str] = Counter()
    serial_applied = False
    file_ids = 0
    source_identity: tuple[int | None, ...] | None = None
    candidates: set[tuple[int | None, ...]] = set()
    for msg in messages(original):
        number = msg.definition.number
        if number == 0:
            file_ids += 1
            source_identity = (
                msg.integer(1, 0x84),
                msg.integer(2, 0x84),
                msg.integer(3, 0x8C),
            )
            if msg.integer(0, 0) != 4:
                raise UnsupportedFit("Transformation requires a FIT activity.")
            fields = [
                (1, profile.manufacturer, "manufacturer"),
                (2, profile.product_id, "product"),
            ]
            name_field = 8
        elif number == 23 and msg.integer(0, 2) == 0:
            candidates.add(
                (msg.integer(2, 0x84), msg.integer(4, 0x84), msg.integer(3, 0x8C))
            )
            fields = [
                (2, profile.manufacturer, "manufacturer"),
                (4, profile.product_id, "product"),
            ]
            name_field = 27
        else:
            continue
        prefix = "file_id" if number == 0 else "creator_device_info"
        serial_field = msg.definition.fields.get(3)
        if profile.serial_number is not None and serial_field is not None:
            if serial_field.size != 4 or serial_field.base_type != 0x8C:
                raise UnsupportedFit(f"Unexpected {prefix} serial number layout.")
            start = msg.offset + serial_field.offset
            encoded_serial = profile.serial_number.to_bytes(4, msg.definition.endian)
            if original[start : start + 4] != encoded_serial:
                result[start : start + 4] = encoded_serial
                changes[f"{prefix}.serial_number"] += 1
            serial_applied = True
        for key, value, label in fields:
            field = msg.definition.fields.get(key)
            if field is None or field.size != 2 or field.base_type != 0x84:
                raise UnsupportedFit(
                    f"Cannot safely patch {prefix}.{label} in this layout."
                )
            start = msg.offset + field.offset
            encoded = value.to_bytes(2, msg.definition.endian)
            if original[start : start + 2] != encoded:
                result[start : start + 2] = encoded
                changes[f"{prefix}.{label}"] += 1
        if number == 23:
            for key, version, size, base, label in (
                (
                    5,
                    round(profile.software_version * 100)
                    if profile.software_version is not None
                    else 65535,
                    2,
                    0x84,
                    "software_version",
                ),
                (
                    6,
                    profile.hardware_version
                    if profile.hardware_version is not None
                    else 255,
                    1,
                    2,
                    "hardware_version",
                ),
            ):
                field = msg.definition.fields.get(key)
                if field is None:
                    continue
                if field.size != size or field.base_type != base:
                    raise UnsupportedFit(f"Unexpected creator {label} layout.")
                start = msg.offset + field.offset
                encoded = version.to_bytes(size, msg.definition.endian)
                if original[start : start + size] != encoded:
                    result[start : start + size] = encoded
                    changes[f"{prefix}.{label}"] += 1
        name = msg.definition.fields.get(name_field)
        if name and msg.string(name_field) != profile.product_name:
            if name.base_type != 7:
                raise UnsupportedFit("Unexpected product name field type.")
            encoded_name = (profile.product_name or "").encode()
            # Omit a label that cannot fit. The numeric product ID identifies the model.
            encoded_name = (
                encoded_name if len(encoded_name) < name.size else b""
            ).ljust(name.size, b"\0")
            start = msg.offset + name.offset
            if original[start : start + name.size] != encoded_name:
                result[start : start + name.size] = encoded_name
                changes[f"{prefix}.product_name"] += 1
    if file_ids != 1:
        raise UnsupportedFit("Expected exactly one activity file_id.")
    if source_identity and any(
        a != b
        for candidate in candidates
        for a, b in zip(source_identity, candidate, strict=True)
        if a is not None and b is not None
    ):
        raise UnsupportedFit("Creator device identifiers disagree with file_id.")
    if profile.serial_number is not None and not serial_applied:
        raise UnsupportedFit(
            "No recording device serial field is available in this FIT layout."
        )
    result[-2:] = crc16(memoryview(result)[:-2]).to_bytes(2, "little")
    for _ in messages(bytes(result)):
        pass
    publish(output, result)
    return {
        "profile": profile.id,
        "output": str(output),
        "changed_fields": dict(changes),
        "original_sha256": hashlib.sha256(original).hexdigest(),
        "output_sha256": hashlib.sha256(result).hexdigest(),
    }


def compare(first: Path, second: Path) -> dict[str, object]:
    left, right = first.read_bytes(), second.read_bytes()
    changes: Counter[str] = Counter()
    labels = {0: "file_id", 20: "record", 23: "device_info", 18: "session", 19: "lap"}
    recorded_data_preserved: bool | None = True
    for a, b in zip_longest(messages(left), messages(right)):
        if a is None or b is None or a.definition != b.definition:
            if recorded_data_preserved is True:
                recorded_data_preserved = None
            changes["message layout or sequence"] += 1
            continue
        label = labels.get(a.definition.number, f"message_{a.definition.number}")
        if a.definition.number == 23:
            label = (
                "creator_device_info"
                if a.integer(0, 2) == b.integer(0, 2) == 0
                else "sensor_or_unidentified_device"
            )
        if label not in ("file_id", "creator_device_info") and (
            a.data != b.data or a.header != b.header
        ):
            recorded_data_preserved = False
        if a.header != b.header:
            changes[f"{label}.record_header"] += 1
        end = 0
        for key, field in a.definition.fields.items():
            end = field.offset + field.size
            if a.data[field.offset : end] != b.data[field.offset : end]:
                changes[f"{label}.field_{key}"] += 1
        if a.data[end:] != b.data[end:]:
            changes[f"{label}.developer_data"] += 1
    return {
        "non_creator_records_preserved": recorded_data_preserved,
        "identical_files": left == right,
        "changed_data_messages_by_field": dict(changes),
    }
