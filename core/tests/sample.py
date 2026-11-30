"""Create an entirely synthetic FIT activity for tests and local CLI smoke tests."""

import struct
from pathlib import Path


def checksum(data: bytes) -> bytes:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            low = crc & 1
            crc >>= 1
            if low:
                crc ^= 0xA001
    return struct.pack("<H", crc)


def segment(records: bytes, header_size: int = 14) -> bytes:
    header = struct.pack("<BBHI4s", header_size, 0x20, 2100, len(records), b".FIT")
    if header_size == 14:
        header += checksum(header)
    return header + records + checksum(header + records)


def definition(
    local: int, number: int, fields: bytes, *, big: bool = False, developer: bytes = b""
) -> bytes:
    header = 0x40 | local | (0x20 if developer else 0)
    data = struct.pack(">BBBH" if big else "<BBBH", header, 0, big, number)
    data += bytes([len(fields) // 3]) + fields
    if developer:
        data += bytes([len(developer) // 3]) + developer
    return data


def activity_records(*, product: int = 4321) -> bytes:
    # Two devices share a local definition. The external sensor is reported first.
    file_id = definition(0, 0, bytes.fromhex("00 01 00 01 02 84 02 02 84 03 04 8c"))
    file_id += struct.pack("<BBHHI", 0, 4, 1, 4321, 76543210)
    devices = definition(
        1, 23, bytes.fromhex("00 01 02 02 02 84 04 02 84 05 02 84 06 01 02"), big=True
    )
    devices += struct.pack(">BBHHHB", 1, 1, 99, 456, 9999, 9)
    devices += struct.pack(">BBHHHB", 1, 0, 1, product, 1234, 2)
    record = definition(2, 20, bytes.fromhex("fd 04 86 03 01 02 07 02 84 ef 01 02"))
    record += struct.pack("<BIBHB", 2, 1_000_000_000, 150, 240, 18)
    # Redefine local 2 and use a compressed timestamp with no timestamp field.
    record += definition(2, 20, bytes.fromhex("03 01 02")) + bytes([0xC9, 151])
    developer = definition(4, 207, bytes.fromhex("01 10 0d 03 01 02"))
    developer += bytes([4]) + bytes(range(16)) + bytes([0])
    description = definition(
        5, 206, bytes.fromhex("00 01 02 01 01 02 02 01 02 03 06 07")
    )
    description += bytes([5, 0, 0, 0x84]) + b"score\0"
    unknown = definition(
        3, 60000, bytes.fromhex("02 01 02"), developer=bytes([0, 2, 0])
    )
    unknown += bytes([3, 42, 17, 18])
    session = definition(1, 18, bytes.fromhex("02 04 86 05 01 00 06 01 00"))
    session += struct.pack("<BIBB", 1, 1_000_000_000, 2, 6)
    return file_id + devices + record + developer + description + unknown + session


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Write a synthetic FIT inspection sample."
    )
    parser.add_argument("output", type=Path)
    with parser.parse_args().output.open("xb") as output:
        output.write(segment(activity_records()))
