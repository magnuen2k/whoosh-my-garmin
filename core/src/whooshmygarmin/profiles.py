"""Local Garmin profiles. SQLite transactions also protect active selection."""

import os
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, astuple, dataclass, field
from pathlib import Path

from .inspection import inspect_with_creator_serial


class ProfileError(ValueError):
    pass


@dataclass(frozen=True)
class Profile:
    id: str
    manufacturer: int
    product_id: int
    product_name: str | None
    software_version: float | None
    hardware_version: int | None
    serial_number: int | None = field(default=None, repr=False)

    def summary(self) -> dict[str, object]:
        data = asdict(self)
        del data["serial_number"]
        if self.serial_number is not None:
            data["serial_number"] = "masked"
        return data


# Garmin FIT SDK 21.222.0 garmin_product values (standard, non-APAC variants).
PRESETS = {
    f"preset-{product}": Profile(f"preset-{product}", 1, product, name, None, None)
    for product, name in (
        (3906, "Fenix 7"),
        (4536, "Fenix 8"),
        (4024, "Forerunner 955"),
        (3121, "Edge 530"),
        (4062, "Edge 840"),
        (3570, "Edge 1030 Plus"),
    )
}


def use_preset(db: sqlite3.Connection, ident: str) -> Profile:
    profile = PRESETS.get(ident)
    if profile is None:
        raise ProfileError("Unknown Garmin preset.")
    db.execute(
        "INSERT OR IGNORE INTO profiles (id,manufacturer,product_id,product_name) VALUES (?,?,?,?)",
        (ident, profile.manufacturer, profile.product_id, profile.product_name),
    )
    if read_profile(db, ident) != profile:
        raise ProfileError("A different saved profile already uses this preset ID.")
    db.execute("UPDATE profiles SET active=(id=?)", (ident,))
    return profile


def _preferred_data_dir() -> Path:
    if folder := os.environ.get("WHOOSHMYGARMIN_DATA_DIR") or os.environ.get(
        "FITPILOT_DATA_DIR"
    ):
        return Path(folder)
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/WhooshMyGarmin"
    if sys.platform == "win32":
        return (
            Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
            / "WhooshMyGarmin"
        )
    return (
        Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
        / "whooshmygarmin"
    )


def data_dir() -> Path:
    folder = _preferred_data_dir()
    if not os.environ.get("WHOOSHMYGARMIN_DATA_DIR") and not os.environ.get(
        "FITPILOT_DATA_DIR"
    ):
        legacy = folder.with_name(
            "fitpilot" if sys.platform not in ("darwin", "win32") else "FitPilot"
        )
        if not folder.exists() and legacy.is_dir():
            return legacy
    return folder


@contextmanager
def database() -> Iterator[sqlite3.Connection]:
    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / "whooshmygarmin.db"
    if not path.exists() and (folder / "fitpilot.db").is_file():
        path = folder / "fitpilot.db"
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    db = sqlite3.connect(path)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS profiles (
                id TEXT PRIMARY KEY, manufacturer INTEGER NOT NULL, product_id INTEGER NOT NULL,
                product_name TEXT, software_version REAL, hardware_version INTEGER,
                active INTEGER NOT NULL DEFAULT 0)""")
            if "serial_number" not in {
                row[1] for row in db.execute("PRAGMA table_info(profiles)")
            }:
                db.execute("ALTER TABLE profiles ADD COLUMN serial_number INTEGER")
            yield db
    finally:
        db.close()


def read_profile(db: sqlite3.Connection, name: str | None) -> Profile:
    query = "SELECT id, manufacturer, product_id, product_name, software_version, hardware_version, serial_number FROM profiles WHERE "
    row = db.execute(
        query + ("active=1" if name is None else "id=?"),
        () if name is None else (name,),
    ).fetchone()
    if row is None:
        raise ProfileError(
            "No matching profile. Import or select a Garmin profile first."
        )
    return Profile(*row)


def import_profile(
    db: sqlite3.Connection,
    path: Path,
    name: str | None,
    replace: bool,
    include_serial: bool = False,
) -> Profile:
    report, serial = inspect_with_creator_serial(path)
    c = report.creator
    if (
        report.file_type != "activity"
        or c is None
        or c.manufacturer != 1
        or c.product_id is None
        or report.warnings
    ):
        raise ProfileError(
            "Import an original Garmin activity with consistent creator identifiers."
        )
    if include_serial and serial is None:
        raise ProfileError(
            "The template contains no verified recording device serial number."
        )
    profile = Profile(
        name or f"garmin-{c.product_id}",
        1,
        c.product_id,
        c.product_name,
        c.software_version,
        c.hardware_version,
        serial if include_serial else None,
    )
    if not profile.id.strip() or not profile.id.isprintable():
        raise ProfileError("Choose a printable, nonempty profile ID.")
    existing = db.execute(
        "SELECT active FROM profiles WHERE id=?", (profile.id,)
    ).fetchone()
    if existing and not replace:
        raise ProfileError("Profile already exists. Use --replace to update it.")
    active = (
        existing[0]
        if existing
        else not db.execute("SELECT 1 FROM profiles WHERE active=1").fetchone()
    )
    db.execute(
        "INSERT OR REPLACE INTO profiles (id,manufacturer,product_id,product_name,software_version,hardware_version,serial_number,active) VALUES (?,?,?,?,?,?,?,?)",
        (*astuple(profile), active),
    )
    return profile
