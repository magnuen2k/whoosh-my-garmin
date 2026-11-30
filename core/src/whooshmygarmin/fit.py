"""Read a single FIT segment using its interleaved definitions and data records."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal


class InvalidFit(ValueError):
    """The file failed integrity or record structure checks."""


class UnsupportedFit(ValueError):
    """The file uses a layout this reader cannot inspect."""


def _crc_entry(value: int) -> int:
    for _ in range(8):
        value = (value >> 1) ^ (0xA001 if value & 1 else 0)
    return value


_CRC_TABLE = tuple(_crc_entry(byte) for byte in range(256))


def crc16(data: memoryview) -> int:
    value = 0
    for byte in data:
        value = (value >> 8) ^ _CRC_TABLE[(value ^ byte) & 255]
    return value


class _Cursor:
    def __init__(self, data: memoryview):
        self.data = data
        self.position = 0

    def take(self, size: int) -> memoryview:
        start = self.position
        if start + size > len(self.data):
            raise InvalidFit("A FIT record extends beyond the declared data.")
        self.position += size
        return self.data[start : self.position]


@dataclass(frozen=True)
class _Field:
    offset: int
    size: int
    base_type: int


@dataclass(frozen=True)
class _Definition:
    number: int
    endian: Literal["big", "little"]
    fields: dict[int, _Field]
    size: int
    developer_fields: bytes


def _definition(cursor: _Cursor, developer: bool) -> _Definition:
    header = cursor.take(5)
    if header[1] not in (0, 1):
        raise InvalidFit("Invalid byte order in a FIT definition.")
    endian: Literal["big", "little"] = "big" if header[1] else "little"
    number = int.from_bytes(header[2:4], endian)
    fields: dict[int, _Field] = {}
    offset = 0
    for _ in range(header[4]):
        field, size, base_type = cursor.take(3)
        if field in fields or not size:
            raise InvalidFit("Duplicate or empty field in a FIT definition.")
        fields[field] = _Field(offset, size, base_type)
        offset += size
    developer_fields = bytes(cursor.take(3 * cursor.take(1)[0])) if developer else b""
    offset += sum(developer_fields[1::3])
    return _Definition(number, endian, fields, offset, developer_fields)


@dataclass(frozen=True)
class Message:
    definition: _Definition
    data: memoryview
    offset: int
    header: int

    def string(self, field: int) -> str | None:
        item = self.definition.fields.get(field)
        if item is None or item.base_type != 7:
            return None
        raw = bytes(self.data[item.offset : item.offset + item.size]).partition(b"\0")[
            0
        ]
        value = raw.decode("utf-8", errors="replace")
        return "".join(c for c in value if c.isprintable()).strip() or None

    def integer(self, field: int, base_type: int) -> int | None:
        """Read a standard unsigned scalar, omitting FIT invalid sentinels."""
        item = self.definition.fields.get(field)
        # Enum, uint8, uint16, uint32 and uint32z used in our inspection fields.
        size = {0: 1, 2: 1, 0x84: 2, 0x86: 4, 0x8C: 4}[base_type]
        if item is None or item.base_type != base_type or item.size != size:
            return None
        value = int.from_bytes(
            self.data[item.offset : item.offset + size], self.definition.endian
        )
        invalid = 0 if base_type == 0x8C else (1 << (8 * size)) - 1
        return None if value == invalid else value


def messages(raw: bytes) -> Iterator[Message]:
    data = memoryview(raw)
    if len(data) < 14 or raw[8:12] != b".FIT":
        raise InvalidFit("Missing FIT file header.")
    header_size = data[0]
    if header_size not in (12, 14) or data[1] >> 4 not in (1, 2):
        raise UnsupportedFit("Unsupported FIT header or protocol version.")
    end = header_size + int.from_bytes(data[4:8], "little")
    if len(data) > end + 2 and raw[end + 10 : end + 14] == b".FIT":
        raise UnsupportedFit("Chained FIT segments are not supported.")
    if len(data) != end + 2:
        raise InvalidFit("File length differs from the FIT header.")
    if header_size == 14 and raw[12:14] != b"\0\0" and crc16(data[:14]):
        raise InvalidFit("The FIT header checksum is incorrect.")
    if crc16(data):
        raise InvalidFit("The FIT file checksum is incorrect.")

    cursor = _Cursor(data[header_size:end])
    definitions: dict[int, _Definition] = {}
    while cursor.position < len(cursor.data):
        header = cursor.take(1)[0]
        compressed = bool(header & 0x80)
        if not compressed and (header & 0x10 or header & 0x60 == 0x20):
            raise UnsupportedFit("Reserved bits are set in a FIT record header.")
        local = (header >> 5) & 3 if compressed else header & 15
        if not compressed and header & 0x40:
            definitions[local] = _definition(cursor, bool(header & 0x20))
            continue
        definition = definitions.get(local)
        if definition is None:
            raise InvalidFit("A FIT data message has no local definition.")
        offset = header_size + cursor.position
        yield Message(definition, cursor.take(definition.size), offset, header)
