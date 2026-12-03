"""Durable one-shot MyWhoosh to Garmin synchronization for a single account pair."""

import hashlib
import sqlite3
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from tempfile import mkdtemp
from typing import Any
from uuid import uuid4

from . import garmin, mywhoosh
from .credentials import credential
from .fit import InvalidFit, UnsupportedFit
from .inspection import inspect_file
from .profiles import data_dir, database, read_profile
from .transform import transform


def schema(db: sqlite3.Connection) -> None:
    db.execute(
        "CREATE TABLE IF NOT EXISTS sync_config (id INTEGER PRIMARY KEY CHECK(id=1), since TEXT NOT NULL)"
    )
    db.execute("""CREATE TABLE IF NOT EXISTS transfers (
        source TEXT PRIMARY KEY, digest TEXT NOT NULL, status TEXT NOT NULL,
        destination_id TEXT, path TEXT NOT NULL, updated TEXT NOT NULL, profile TEXT)""")
    db.execute(
        """CREATE TABLE IF NOT EXISTS preparation_errors (source TEXT PRIMARY KEY, code TEXT NOT NULL, updated TEXT NOT NULL)"""
    )
    if "message" not in {
        row[1] for row in db.execute("PRAGMA table_info(preparation_errors)")
    }:
        db.execute("ALTER TABLE preparation_errors ADD COLUMN message TEXT")
    db.execute("CREATE INDEX IF NOT EXISTS transfers_digest ON transfers(digest)")


def now() -> str:
    return datetime.now(UTC).isoformat()


def setup() -> str:
    with database() as db:
        schema(db)
        db.execute("INSERT OR IGNORE INTO sync_config VALUES (1,?)", (now(),))
        return str(db.execute("SELECT since FROM sync_config").fetchone()[0])


def history() -> list[dict[str, object]]:
    with database() as db:
        schema(db)
        db.row_factory = sqlite3.Row
        rows = [dict(row) for row in db.execute("SELECT * FROM transfers")]
        rows.extend(
            dict(row)
            for row in db.execute(
                "SELECT source, code, message, updated, 'failed_preparation' AS status FROM preparation_errors WHERE source NOT IN (SELECT source FROM transfers)"
            )
        )
        return sorted(rows, key=lambda row: str(row["updated"]), reverse=True)


def _guard_upload(stack: ExitStack, digest: str) -> None:
    # A separate SQLite lock survives menu refreshes and is released on process exit.
    folder = data_dir() / "upload-locks"
    folder.mkdir(mode=0o700, exist_ok=True)
    lock = sqlite3.connect(folder / f"{digest}.db", timeout=0)
    stack.callback(lock.close)
    try:
        lock.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as exc:
        if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
            raise
        raise mywhoosh.ProviderError(
            "UPLOAD_IN_PROGRESS",
            "This activity is currently uploading. Refresh history when it finishes.",
        ) from None


def send(
    api: Any, path: Path, source: str, digest: str, profile: str | None
) -> dict[str, object]:
    with ExitStack() as stack:
        with database() as db:
            schema(db)
            db.execute("DELETE FROM preparation_errors WHERE source=?", (source,))
            row = db.execute(
                "SELECT source,status,destination_id FROM transfers WHERE source=? OR digest=? ORDER BY source=? DESC LIMIT 1",
                (source, digest, source),
            ).fetchone()
            if row:
                if row[0] != source:
                    db.execute(
                        "INSERT INTO transfers VALUES (?,?,?,?,?,?,?)",
                        (source, digest, row[1], row[2], str(path), now(), profile),
                    )
                return {
                    "activity": source,
                    "status": row[1],
                    "destination_id": row[2],
                    "skipped": True,
                }
            _guard_upload(stack, digest)
            # Commit uncertainty before sending any bytes. A crash can never authorize a replay.
            db.execute(
                "INSERT INTO transfers VALUES (?,?, 'unconfirmed',NULL,?,?,?)",
                (source, digest, str(path), now(), profile),
            )
        state, destination = garmin.upload(api, path)
        with database() as db:
            db.execute(
                "UPDATE transfers SET status=?,destination_id=?,updated=? WHERE digest=? AND status='unconfirmed'",
                (state, destination, now(), digest),
            )
        return {
            "activity": source,
            "status": state,
            "destination_id": destination,
            "skipped": False,
        }


def workdir() -> Path:
    folder = data_dir() / "activities"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return Path(mkdtemp(dir=folder))


def manual(path: Path) -> dict[str, object]:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    copy = workdir() / "upload.fit"
    copy.write_bytes(raw)
    if inspect_file(copy).file_type != "activity":
        raise mywhoosh.ProviderError("INVALID_ACTIVITY", "Select a FIT activity file.")
    return send(garmin.restore(), copy, "file-" + digest, digest, None)


def confirm_pending() -> Any:
    """Look again for uploads Garmin had not finished processing. Never re-uploads.

    Returns the Garmin session it opened, or None when nothing was pending.
    """
    with database() as db:
        schema(db)
        pending = db.execute(
            "SELECT digest, path FROM transfers WHERE status='unconfirmed'"
        ).fetchall()
    if not pending:
        return None
    api = garmin.restore()
    for digest, path in pending:
        ident = garmin.find_uploaded(api, Path(path), digest)
        if ident:
            with database() as db:
                db.execute(
                    "UPDATE transfers SET status='synced',destination_id=?,updated=? WHERE digest=? AND status='unconfirmed'",
                    (ident, now(), digest),
                )
    return api


def synchronize(activity: str | None, dry: bool) -> dict[str, object]:
    cutoff = setup()
    token = credential("get")
    if not token:
        raise mywhoosh.auth_required()
    results: list[dict[str, object]] = []
    api = None if dry else confirm_pending()
    for ride in mywhoosh.rides(token):
        if activity and ride.id != activity:
            continue
        if not activity and (
            not ride.start_time
            or datetime.fromisoformat(ride.start_time) < datetime.fromisoformat(cutoff)
        ):
            if ride.start_time:
                break
            continue
        source = "mywhoosh-" + ride.id
        with database() as db:
            row = db.execute(
                "SELECT status,destination_id FROM transfers WHERE source=?", (source,)
            ).fetchone()
        if row:
            results.append(
                {
                    "activity": source,
                    "status": row[0],
                    "destination_id": row[1],
                    "skipped": True,
                }
            )
        elif dry:
            results.append({"activity": source, "status": "would_upload"})
        else:
            if api is None:
                api = garmin.restore()
            with database() as db:
                profile = read_profile(db, None)
            folder = workdir()
            path = folder / "transformed.fit"
            stage = "MyWhoosh download"
            try:
                original = mywhoosh.download(token, ride, folder / "original.fit")
                stage = "FIT transformation"
                transform(original, path, profile)
            except (mywhoosh.ProviderError, InvalidFit, UnsupportedFit, OSError) as exc:
                code = (
                    exc.code
                    if isinstance(exc, mywhoosh.ProviderError)
                    else type(exc).__name__
                )
                detail = (
                    "Could not access local activity storage."
                    if isinstance(exc, OSError)
                    else str(exc)
                )
                message = f"{stage} failed. {detail}"
                with database() as db:
                    db.execute(
                        "INSERT OR REPLACE INTO preparation_errors (source,code,message,updated) VALUES (?,?,?,?)",
                        (source, code, message, now()),
                    )
                results.append(
                    {
                        "activity": source,
                        "status": "failed_preparation",
                        "code": code,
                        "message": message,
                    }
                )
                if activity or code in ("RATE_LIMITED", "MYWHOOSH_AUTH_REQUIRED"):
                    break
                continue
            results.append(
                send(
                    api,
                    path,
                    source,
                    hashlib.sha256(path.read_bytes()).hexdigest(),
                    profile.id,
                )
            )
        if activity:
            break
    if activity and not results:
        raise mywhoosh.ProviderError("ACTIVITY_NOT_FOUND", "Ride ID was not found.")
    return {"since": cutoff, "activities": results}


def retry(source: str) -> dict[str, object]:
    return _repeat_upload(source, deleted_id=None)


def resync(
    source: str,
    deleted_id: str | None,
    absent_revision: str | None = None,
    expected_profile: str | None = None,
) -> dict[str, object]:
    if bool(deleted_id) == bool(absent_revision):
        raise mywhoosh.ProviderError(
            "RESYNC_UNAVAILABLE", "Select one upload to confirm."
        )
    if deleted_id is not None and (
        not deleted_id.isascii() or not deleted_id.isdecimal()
    ):
        raise mywhoosh.ProviderError(
            "INVALID_ACTIVITY_ID", "Select the deleted Garmin activity."
        )
    return _repeat_upload(source, deleted_id, absent_revision, expected_profile)


def _repeat_upload(
    source: str,
    deleted_id: str | None,
    absent_revision: str | None = None,
    expected_profile: str | None = None,
) -> dict[str, object]:
    # Match the receipt the rider selected and claim it before contacting the upload endpoint.
    api = garmin.restore()
    with ExitStack() as stack:
        with database() as db:
            schema(db)
            row = db.execute(
                "SELECT digest,path,status,destination_id,updated,profile FROM transfers WHERE source=?",
                (source,),
            ).fetchone()
            if deleted_id is not None and (
                not row or row[2:4] != ("synced", deleted_id)
            ):
                raise mywhoosh.ProviderError(
                    "RESYNC_UNAVAILABLE",
                    "The saved upload has changed. Refresh sync history.",
                )
            if absent_revision is not None and (
                not row or row[2] != "unconfirmed" or row[4] != absent_revision
            ):
                raise mywhoosh.ProviderError(
                    "RESYNC_UNAVAILABLE",
                    "This upload has changed. Refresh sync history before retrying.",
                )
            if (
                absent_revision is None
                and deleted_id is None
                and (not row or row[2] != "rejected")
            ):
                raise mywhoosh.ProviderError(
                    "RETRY_UNAVAILABLE",
                    "Only a definitively rejected upload can be retried. Reconcile uncertain uploads.",
                )
            digest, stored, previous_status, previous_id, _, profile_id = row
            path = Path(stored)
            _guard_upload(stack, digest)
            old_digest = digest
            if source.startswith("mywhoosh-") and (deleted_id or absent_revision):
                active = read_profile(db, None)
                if expected_profile is not None and active.id != expected_profile:
                    raise mywhoosh.ProviderError(
                        "PROFILE_CHANGED",
                        "The active device profile changed. Review the re-sync again.",
                    )
                originals = [
                    p
                    for p in (
                        path.with_name("original.gpx"),
                        path.with_name("original.fit"),
                    )
                    if p.is_file()
                ]
                if len(originals) != 1:
                    raise mywhoosh.ProviderError(
                        "ORIGINAL_UNAVAILABLE",
                        "Could not identify the saved original MyWhoosh ride for re-sync.",
                    )
                path = path.with_name(f"resync-{uuid4().hex}.fit")
                transform(originals[0], path, active)
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                profile_id = active.id
                if digest != old_digest:
                    if db.execute(
                        "SELECT 1 FROM transfers WHERE digest=?", (digest,)
                    ).fetchone():
                        raise mywhoosh.ProviderError(
                            "UPLOAD_ALREADY_TRACKED",
                            "Another transfer already tracks the rebuilt FIT. Check sync history.",
                        )
                    _guard_upload(stack, digest)
            else:
                try:
                    actual_digest = hashlib.sha256(path.read_bytes()).hexdigest()
                except OSError:
                    raise mywhoosh.ProviderError(
                        "LOCAL_FILE_UNAVAILABLE",
                        "WhooshMyGarmin could not read the saved FIT for this upload.",
                    ) from None
                if actual_digest != digest:
                    raise mywhoosh.ProviderError(
                        "LOCAL_FILE_CHANGED",
                        "The stored upload differs from the recorded checksum.",
                    )
            # Keep other sources' saved artifacts intact if re-profiling changes the bytes.
            db.execute(
                "UPDATE transfers SET digest=?,path=?,profile=? WHERE source=?",
                (digest, str(path), profile_id, source),
            )
            db.execute(
                "UPDATE transfers SET status='unconfirmed',destination_id=NULL,updated=? WHERE digest=? AND status=? AND destination_id IS ?",
                (now(), digest, previous_status, previous_id),
            )
        state, destination = garmin.upload(api, path)
        with database() as db:
            db.execute(
                "UPDATE transfers SET status=?,destination_id=?,updated=? WHERE digest=? AND status='unconfirmed'",
                (state, destination, now(), digest),
            )
        return {"activity": source, "status": state, "destination_id": destination}


def reconcile(source: str, activity_id: str) -> dict[str, object]:
    if not activity_id.isascii() or not activity_id.isdecimal():
        raise mywhoosh.ProviderError(
            "INVALID_ACTIVITY_ID", "Use the numeric Garmin activity ID."
        )
    with database() as db:
        schema(db)
        row = db.execute(
            "SELECT digest FROM transfers WHERE source=? AND status='unconfirmed'",
            (source,),
        ).fetchone()
    if not row or not garmin.matches_original(garmin.restore(), activity_id, row[0]):
        raise mywhoosh.ProviderError(
            "RECONCILIATION_FAILED",
            "Could not confirm an exact match to the pending upload.",
        )
    with database() as db:
        db.execute(
            "UPDATE transfers SET status='synced',destination_id=?,updated=? WHERE digest=? AND status='unconfirmed'",
            (activity_id, now(), row[0]),
        )
    return {"activity": source, "status": "synced", "destination_id": activity_id}
