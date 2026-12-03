"""Garmin Connect boundary. Only confirmed activity identifiers complete an upload."""

import hashlib
import io
import json
import os
import time
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from importlib import import_module
from pathlib import Path
from typing import Any, cast

from .credentials import credential
from .inspection import inspect_file
from .mywhoosh import ProviderError, json_object

# Garmin often accepts an upload before it has processed it and then returns only a
# job receipt. After such a reply, look for the finished activity again after these
# waits (seconds), about half a minute in total, before recording it as unconfirmed.
LOOKUP_DELAYS = (5.0, 10.0, 15.0)


def pause(seconds: float) -> None:
    time.sleep(seconds)


def client(*args: str, **kwargs: object) -> Any:
    try:
        factory = import_module("garminconnect").Garmin
    except ImportError:
        raise ProviderError(
            "GARMIN_CLIENT_MISSING",
            "Run uv sync from core/ to install WhooshMyGarmin and its Garmin client.",
        ) from None
    return factory(*args, **kwargs)


@contextmanager
def auth_errors() -> Iterator[None]:
    try:
        yield
    except ProviderError:
        raise
    except Exception as exc:
        kind = type(exc).__name__
        if kind == "GarminConnectTooManyRequestsError":
            raise ProviderError(
                "RATE_LIMITED", "Garmin requested a pause. Try again later.", True
            ) from None
        if kind == "GarminConnectAuthenticationError":
            raise ProviderError(
                "GARMIN_AUTH_REQUIRED", "Sign in with whooshmygarmin auth login garmin."
            ) from None
        raise ProviderError(
            "GARMIN_CONNECTION_ERROR", "Could not complete the Garmin request.", True
        ) from None


def save(api: Any) -> None:
    payload = json_object(json.loads(api.client.dumps()))
    credential("store", json.dumps(payload, separators=(",", ":")), provider="garmin")


def login(email: str, password: str) -> None:
    if os.environ.get("GARMINTOKENS"):
        raise ProviderError(
            "GARMIN_CONFIGURATION",
            "Unset GARMINTOKENS so WhooshMyGarmin can manage its own secure session.",
        )
    with auth_errors():
        api = client(email, password, return_on_mfa=True)
        state, challenge = api.login()
        if state == "needs_mfa":
            credential("store", json.dumps(challenge), provider="garmin-mfa")
            raise ProviderError(
                "GARMIN_MFA_REQUIRED",
                "Enter your verification code with whooshmygarmin auth verify garmin.",
            )
        save(api)
        credential("erase", provider="garmin-mfa")


def verify(code: str) -> None:
    challenge = credential("get", provider="garmin-mfa")
    if not challenge:
        raise ProviderError("GARMIN_AUTH_REQUIRED", "Start a Garmin login first.")
    with auth_errors():
        api = client(return_on_mfa=True)
        api.resume_login(json.loads(challenge), code)
        save(api)
        credential("erase", provider="garmin-mfa")


def restore() -> Any:
    token = credential("get", provider="garmin")
    if not token:
        raise ProviderError(
            "GARMIN_AUTH_REQUIRED", "Sign in with whooshmygarmin auth login garmin."
        )
    with auth_errors():
        api = client()
        api.login(json.dumps(json_object(json.loads(token))))
        save(api)
        return api


def recent_activities(limit: int) -> list[dict[str, str | None]]:
    if not 1 <= limit <= 1000:
        raise ProviderError(
            "INVALID_LIMIT", "Choose a Garmin activity limit from 1 to 1000."
        )
    api = restore()
    with auth_errors():
        rows = api.get_activities(0, limit)
    result: list[dict[str, str | None]] = []
    if not isinstance(rows, list):
        raise ProviderError(
            "GARMIN_INVALID_RESPONSE", "Expected a Garmin activity list."
        )
    for item in cast(list[object], rows):
        row = cast(dict[str, object], item) if isinstance(item, dict) else {}
        if not str(row.get("activityId", "")).isdecimal():
            raise ProviderError(
                "GARMIN_INVALID_RESPONSE", "Missing or invalid Garmin activity ID."
            )
        start = row.get("startTimeLocal")
        result.append(
            {
                "id": str(row["activityId"]),
                "name": str(row.get("activityName") or "Unnamed activity"),
                "start_time": str(start) if start else None,
            }
        )
    return result


def upload(api: Any, path: Path) -> tuple[str, str | None]:
    try:
        response = json_object(api.upload_activity(str(path)))
        result = json_object(response.get("detailedImportResult", response))
        successes = result.get("successes", [])
        failures = result.get("failures", [])
        if len(successes) == 1 and not failures:
            ident = successes[0].get("activityId") or successes[0].get("internalId")
            if str(ident).isascii() and str(ident).isdecimal() and int(ident) > 0:
                return "synced", str(ident)
        if len(failures) == 1 and not successes:
            messages = failures[0].get("messages", [])
            if any(str(m.get("code")) == "202" for m in messages):
                return "duplicate", None
            if messages:
                return "rejected", None
    except Exception:
        # Includes HTTP conflicts with no independently confirmed duplicate receipt.
        pass
    # A completed upload may return only an import job receipt. Look for the
    # exact original without ever repeating the upload.
    if _session_start(path) is None:
        return "unconfirmed", None
    try:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return "unconfirmed", None
    for delay in (0.0, *LOOKUP_DELAYS):
        if delay:
            pause(delay)
        ident = find_uploaded(api, path, digest)
        if ident:
            return "synced", ident
    return "unconfirmed", None


def _session_start(path: Path) -> datetime | None:
    try:
        sessions = inspect_file(path).sessions
    except Exception:
        return None
    if not sessions or not sessions[0].start_time:
        return None
    return datetime.fromisoformat(sessions[0].start_time)


def find_uploaded(api: Any, path: Path, digest: str) -> str | None:
    """Return the Garmin activity whose original file has this digest, if listed yet.

    Uses the saved FIT at path for the start time, then compares Garmin's original
    file with the digest recorded for the transfer. Read-only: it never
    uploads. Any failure counts as "not found", so the transfer stays unconfirmed.
    """
    start = _session_start(path)
    if start is None:
        return None
    try:
        day = start.date()
        rows = api.get_activities_by_date(
            (day - timedelta(days=1)).isoformat(), (day + timedelta(days=1)).isoformat()
        )
        for row in rows:
            timestamp = row.get("startTimeGMT")
            if not isinstance(timestamp, str):
                continue
            recorded = datetime.fromisoformat(timestamp)
            if recorded.tzinfo is None:
                recorded = recorded.replace(tzinfo=UTC)
            ident = str(row.get("activityId"))
            if (
                recorded == start
                and ident.isascii()
                and ident.isdecimal()
                and matches_original(api, ident, digest)
            ):
                return ident
    except Exception:
        return None
    return None


def matches_original(api: Any, activity_id: str, digest: str) -> bool:
    with auth_errors():
        raw: bytes = api.download_activity(
            activity_id, dl_fmt=api.ActivityDownloadFormat.ORIGINAL
        )
        if hashlib.sha256(raw).hexdigest() == digest:
            return True
        if zipfile.is_zipfile(io.BytesIO(raw)):
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                for name in z.namelist():
                    if name.lower().endswith(".fit"):
                        with z.open(name) as stream:
                            fingerprint = hashlib.sha256()
                            while chunk := stream.read(65536):
                                fingerprint.update(chunk)
                            if fingerprint.hexdigest() == digest:
                                return True
    return False
