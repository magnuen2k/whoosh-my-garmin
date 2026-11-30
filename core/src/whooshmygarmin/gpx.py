"""Convert single-segment MyWhoosh GPX rides, checking the complete FIT round trip."""

import math
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from xml.etree import ElementTree as ET

from .files import publish
from .fit import InvalidFit, UnsupportedFit
from .profiles import Profile

GPX = "{http://www.topografix.com/GPX/1/1}"
TPX = "{http://www.garmin.com/xmlschemas/TrackPointExtension/v1}"
EPOCH = datetime(1989, 12, 31, tzinfo=UTC)
Fields = dict[str, int | float]
FIT_MAX_TIME = 0xFFFFFFFE


def is_gpx(raw: bytes) -> bool:
    prefix = raw[:4096].removeprefix(b"\xef\xbb\xbf").lstrip()
    return bool(re.match(rb"(?:<\?xml\b[^?]*\?>\s*)?<gpx(?:\s|>)", prefix))


def number(value: str | None, label: str) -> float:
    try:
        result = float(value or "")
    except ValueError:
        raise InvalidFit(f"Invalid GPX {label}.") from None
    if not math.isfinite(result):
        raise InvalidFit(f"Non-finite GPX {label}.")
    return result


def coordinate(value: str | None, maximum: int) -> int:
    degrees = number(value, "coordinate")
    if abs(degrees) > maximum:
        raise InvalidFit("GPX coordinate outside its valid range.")
    semicircles = round(degrees * (2**31 / 180))
    return -(2**31) if semicircles == 2**31 else semicircles


def check_children(
    element: ET.Element, allowed: set[str], repeatable: set[str] | None = None
) -> None:
    seen: set[str] = set()
    for child in element:
        if child.tag not in allowed:
            raise UnsupportedFit(
                "Unmapped GPX element. Conversion stopped to preserve the source data."
            )
        if child.tag in seen and child.tag not in (repeatable or set()):
            raise InvalidFit("Duplicate GPX element.")
        seen.add(child.tag)


def record(point: ET.Element) -> Fields:
    if set(point.attrib) != {"lat", "lon"}:
        raise UnsupportedFit(
            "Expected GPX track-point latitude and longitude attributes only."
        )
    fields: Fields = {
        "position_lat": coordinate(point.get("lat"), 90),
        "position_long": coordinate(point.get("lon"), 180),
    }
    for element in point.iter():
        if element is point or element.tag in (
            GPX + "extensions",
            TPX + "TrackPointExtension",
        ):
            continue
        if element.tag == GPX + "time":
            try:
                time = datetime.fromisoformat((element.text or "").strip())
            except ValueError:
                raise InvalidFit("Invalid GPX sample time.") from None
            if time.tzinfo is None or time.microsecond:
                raise UnsupportedFit(
                    "GPX sample times must have a timezone and whole-second precision."
                )
            key = "timestamp"
            value = int((time - EPOCH).total_seconds())
            if not 0 <= value <= FIT_MAX_TIME:
                raise InvalidFit("GPX time outside the FIT timestamp range.")
        elif element.tag == GPX + "ele":
            key = "enhanced_altitude"
            value = round(number(element.text, "elevation") * 5) / 5
        else:
            mapping = {
                GPX + "power": ("power", 0, 65534),
                TPX + "hr": ("heart_rate", 0, 254),
                TPX + "cad": ("cadence", 0, 254),
                TPX + "atemp": ("temperature", -128, 126),
            }
            if element.tag not in mapping:
                raise UnsupportedFit(
                    "Unmapped GPX track-point field. Conversion stopped to preserve the source data."
                )
            key, low, high = mapping[element.tag]
            sample = number(element.text, key)
            if not sample.is_integer() or not low <= sample <= high:
                raise UnsupportedFit(f"GPX {key} cannot be represented exactly in FIT.")
            value = int(sample)
        if key in fields:
            raise InvalidFit(f"Duplicate GPX {key} in one sample.")
        fields[key] = value
    if "timestamp" not in fields:
        raise InvalidFit("GPX track point has no timestamp.")
    return fields


def parse(raw: bytes) -> tuple[ET.Element, list[Fields]]:
    if not is_gpx(raw) or b"<!DOCTYPE" in raw.upper() or b"\x00" in raw:
        raise InvalidFit("Expected UTF-8 GPX without XML document type declarations.")
    try:
        root = ET.fromstring(raw.decode("utf-8-sig"))
    except (ValueError, ET.ParseError) as exc:
        raise InvalidFit("Could not read the GPX XML.") from exc
    tracks = root.findall(GPX + "trk")
    if (
        root.tag != GPX + "gpx"
        or len(tracks) != 1
        or tracks[0].findtext(GPX + "type") != "VirtualRide"
    ):
        raise UnsupportedFit("Expected one MyWhoosh GPX 1.1 VirtualRide track.")
    segments = tracks[0].findall(GPX + "trkseg")
    if len(segments) != 1:
        raise UnsupportedFit(
            "Multiple GPX segments require explicit pause or lap handling."
        )
    check_children(
        root,
        {
            GPX + key
            for key in (
                "name",
                "UUID",
                "RouteID",
                "IsEvent",
                "DistanceCovered",
                "Calories",
                "Elevation",
                "AverageSpeed",
                "RideTime",
                "trk",
            )
        },
    )
    check_children(tracks[0], {GPX + key for key in ("type", "name", "trkseg")})
    check_children(segments[0], {GPX + "trkpt"}, {GPX + "trkpt"})
    records = [record(point) for point in segments[0].findall(GPX + "trkpt")]
    if not records or any(
        a["timestamp"] > b["timestamp"]
        for a, b in zip(records, records[1:], strict=False)
    ):
        raise InvalidFit("Expected GPX samples in chronological order.")
    return root, records


def activity_messages(
    root: ET.Element, records: list[Fields], profile: Profile
) -> Iterator[tuple[int, Fields]]:
    start = int(records[0]["timestamp"])
    last = int(records[-1]["timestamp"])
    identity: Fields = {
        "manufacturer": profile.manufacturer,
        "product": profile.product_id,
    }
    if profile.serial_number is not None:
        identity["serial_number"] = profile.serial_number
    yield 0, {**identity, "type": 4, "time_created": start}
    device: Fields = {**identity, "timestamp": start, "device_index": 0}
    if profile.software_version is not None:
        device["software_version"] = profile.software_version
    if profile.hardware_version is not None:
        device["hardware_version"] = profile.hardware_version
    yield 23, device
    for sample in records:
        yield 20, sample
    summary: Fields = {
        "sport": 2,
        "sub_sport": 58,
        "start_time": start,
        "timestamp": last,
        "total_elapsed_time": last - start,
    }
    for tag, field, multiplier, precision in (
        ("DistanceCovered", "total_distance", 1000, 2),
        ("AverageSpeed", "enhanced_avg_speed", 1 / 3.6, 3),
        ("Calories", "total_calories", 1, 0),
        ("RideTime", "total_timer_time", 1, 3),
    ):
        text = root.findtext(GPX + tag)
        if text is not None:
            value = number(text, tag) * multiplier
            if value < 0:
                raise InvalidFit(f"Negative GPX {tag}.")
            summary[field] = round(value, precision) if precision else round(value)
    # MyWhoosh can count the final sample second in its reported riding time.
    if (timer := summary.get("total_timer_time")) is not None and timer > last - start:
        if timer > last - start + 1:
            raise UnsupportedFit(
                "Reported GPX riding time exceeds the sample interval by more than one second."
            )
        summary["timestamp"] = start + math.ceil(timer)
        summary["total_elapsed_time"] = math.ceil(timer)
    yield 19, {**summary, "message_index": 0}
    yield 18, {**summary, "message_index": 0, "first_lap_index": 0, "num_laps": 1}
    activity: Fields = {"timestamp": summary["timestamp"], "num_sessions": 1, "type": 0}
    if timer is not None:
        activity["total_timer_time"] = timer
    yield 34, activity


def convert(source: Path, output: Path, profile: Profile) -> dict[str, object]:
    root, records = parse(source.read_bytes())
    sdk = import_module("garmin_fit_sdk")
    encoder = sdk.Encoder()
    expected = list(activity_messages(root, records, profile))
    try:
        for message, fields in expected:
            encoder.on_mesg(message, fields)
        encoded = bytes(encoder.close())
    except Exception as exc:
        raise UnsupportedFit(
            "The GPX measurements or summaries exceed a FIT field's range."
        ) from exc
    position = 0

    def verify(message: int, actual: Fields) -> None:
        nonlocal position
        kind, fields = expected[position]
        position += 1
        if message != kind or any(
            key not in actual
            or not math.isclose(actual[key], value, abs_tol=0.0000001, rel_tol=0)
            for key, value in fields.items()
        ):
            raise InvalidFit("Converted FIT values differ from the GPX mapping.")

    decoder = sdk.Decoder(sdk.Stream.from_byte_array(bytearray(encoded)))
    _, errors = decoder.read(
        convert_types_to_strings=False,
        convert_datetimes_to_dates=False,
        expand_components=False,
        expand_sub_fields=False,
        merge_heart_rates=False,
        mesg_listener=verify,
    )
    if errors or position != len(expected):
        raise InvalidFit(
            "Converted FIT failed readback validation. Original GPX retained."
        )
    publish(output, encoded)
    return {
        "profile": profile.id,
        "output": str(output),
        "source_format": "gpx",
        "verified_track_points": len(records),
        "source_only_metadata": [
            tag
            for tag in ("name", "UUID", "RouteID", "IsEvent", "Elevation")
            if root.find(GPX + tag) is not None
        ],
    }
