"""Summarize a FIT file without exposing measurements or device serial numbers."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .fit import Message, messages

_NAMES = {
    0: "file_id",
    18: "session",
    19: "lap",
    20: "record",
    21: "event",
    23: "device_info",
    34: "activity",
    206: "field_description",
    207: "developer_data_id",
}


# Display labels for common activity values in the Garmin FIT profile (21.222).
# Numeric IDs remain authoritative. Product IDs are scoped to the manufacturer.
_MANUFACTURERS = {
    1: "Garmin",
    13: "Dynastream OEM",
    15: "Dynastream",
    89: "Tacx",
    331: "MyWhoosh",
}
_GARMIN_PRODUCTS = {
    4532: "Fenix 8 Solar",
    4533: "Fenix 8 Solar (large)",
    4534: "Fenix 8 (small)",
    4536: "Fenix 8",
    4631: "Fenix 8 Pro",
}
_SPORTS = {
    0: "General",
    1: "Running",
    2: "Cycling",
    4: "Fitness equipment",
    5: "Swimming",
    11: "Walking",
    17: "Hiking",
}
_SUB_SPORTS = {
    1: "Treadmill",
    2: "Street",
    3: "Trail",
    4: "Track",
    6: "Indoor cycling",
    7: "Road",
    8: "Mountain biking",
    13: "Track cycling",
    17: "Lap swimming",
    58: "Virtual activity",
}


@dataclass
class Creator:
    manufacturer: int | None
    product_id: int | None
    software_version: float | None = None
    hardware_version: int | None = None
    manufacturer_name: str | None = None
    product_name: str | None = None


@dataclass
class Session:
    start_time: str | None
    sport_id: int | None
    sub_sport_id: int | None
    sport_name: str | None = None
    sub_sport_name: str | None = None
    timer_seconds: float | None = None
    distance_meters: float | None = None


@dataclass
class Inspection:
    file_type_id: int | None = None
    file_type: str | None = None
    creator: Creator | None = None
    message_counts: dict[str, int] = field(default_factory=dict)
    sessions: list[Session] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Identity:
    manufacturer: int | None
    product: int | None
    serial: int | None = field(repr=False)

    def conflicts(self, other: "_Identity") -> bool:
        return any(
            a is not None and b is not None and a != b
            for a, b in (
                (self.manufacturer, other.manufacturer),
                (self.product, other.product),
                (self.serial, other.serial),
            )
        )


def inspect_file(path: Path) -> Inspection:
    """Inspect one local file. I/O and FIT errors are reported to the caller."""
    return inspect_with_creator_serial(path)[0]


def inspect_with_creator_serial(path: Path) -> tuple[Inspection, int | None]:
    """Keep private identity separate from the serializable inspection report."""
    report = Inspection()
    counts: Counter[str] = Counter()
    file_identity: _Identity | None = None
    file_name: str | None = None
    candidates: list[Message] = []
    for message in messages(path.read_bytes()):
        number = message.definition.number
        counts[_NAMES.get(number, f"message_{number}")] += 1
        if number == 0:
            file_name = message.string(8)
            report.file_type_id = message.integer(0, 0)
            file_identity = _Identity(
                message.integer(1, 0x84),
                message.integer(2, 0x84),
                message.integer(3, 0x8C),
            )
        elif number == 23 and message.integer(0, 2) == 0:
            candidates.append(message)
        elif number == 18:
            start = message.integer(2, 0x86)
            timestamp = (
                datetime(1989, 12, 31, tzinfo=UTC) + timedelta(seconds=start)
                if start is not None and start >= 0x10000000
                else None
            )
            sport = message.integer(5, 0)
            sub_sport = message.integer(6, 0)
            timer = message.integer(8, 0x86)
            distance = message.integer(9, 0x86)
            report.sessions.append(
                Session(
                    timestamp.isoformat() if timestamp else None,
                    sport,
                    sub_sport,
                    _SPORTS.get(sport) if sport is not None else None,
                    _SUB_SPORTS.get(sub_sport) if sub_sport is not None else None,
                    timer / 1000 if timer is not None else None,
                    distance / 100 if distance is not None else None,
                )
            )
    report.message_counts = dict(sorted(counts.items()))
    if counts["file_id"] != 1 or file_identity is None:
        report.warnings.append(
            "Expected exactly one file_id message. Creator is unknown."
        )
        report.file_type_id = None
        return report, None
    report.file_type = {
        1: "device",
        2: "settings",
        3: "sport",
        4: "activity",
        5: "workout",
        6: "course",
    }.get(report.file_type_id or 0)
    creator = Creator(file_identity.manufacturer, file_identity.product)
    if creator.manufacturer is not None:
        creator.manufacturer_name = _MANUFACTURERS.get(creator.manufacturer)
    creator.product_name = file_name
    report.creator = creator
    if creator.manufacturer is None or creator.product_id is None:
        report.warnings.append(
            "The file_id message has incomplete creator identifiers."
        )
    serial = file_identity.serial
    for candidate in candidates:
        identity = _Identity(
            candidate.integer(2, 0x84),
            candidate.integer(4, 0x84),
            candidate.integer(3, 0x8C),
        )
        if file_identity.conflicts(identity):
            report.warnings.append(
                "Creator device_info conflicts with file_id. Firmware omitted."
            )
            creator.software_version = creator.hardware_version = None
            creator.product_name = file_name
            break
        same_model = (
            file_identity.product is not None
            and identity.product == file_identity.product
            and file_identity.manufacturer is not None
            and identity.manufacturer == file_identity.manufacturer
        )
        same_serial = (
            identity.serial is not None and identity.serial == file_identity.serial
        )
        if not (same_model or same_serial):
            continue
        if identity.serial is not None:
            if serial is not None and serial != identity.serial:
                report.warnings.append("Conflicting recording device serials.")
                return report, None
            serial = identity.serial
        creator.product_name = creator.product_name or candidate.string(27)
        software = candidate.integer(5, 0x84)
        hardware = candidate.integer(6, 2)
        if software is not None:
            creator.software_version = software / 100
        if hardware is not None:
            creator.hardware_version = hardware
    if (
        creator.product_name is None
        and creator.manufacturer == 1
        and creator.product_id is not None
    ):
        creator.product_name = _GARMIN_PRODUCTS.get(creator.product_id)
    return report, serial
