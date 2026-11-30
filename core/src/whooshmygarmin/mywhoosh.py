"""MyWhoosh account, activity catalogue and original FIT download."""

import gzip
import http.client
import io
import json
import random
import time
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from . import gpx
from .files import publish
from .fit import InvalidFit, messages
from .profiles import data_dir

LOGIN = "https://services.mywhoosh.com/http-service/api/login"
PROFILE = "https://service14.mywhoosh.com/v2/rider/profile/"


MAX_ACTIVITY_BYTES = 128 * 1024 * 1024


class ProviderError(ValueError):
    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


def auth_required() -> ProviderError:
    return ProviderError(
        "MYWHOOSH_AUTH_REQUIRED", "Sign in with whooshmygarmin auth login mywhoosh."
    )


def malformed() -> ProviderError:
    return ProviderError(
        "MYWHOOSH_RESPONSE_ERROR", "MyWhoosh returned an unexpected response."
    )


def request(
    url: str, payload: dict[str, object] | None = None, token: str = ""
) -> bytes:
    """Explicit HTTPS requests. Signed storage links never receive account headers."""
    try:
        target = urlsplit(url)
        if (
            target.scheme != "https"
            or not target.hostname
            or target.username is not None
            or target.password is not None
        ):
            raise malformed()
        conn = http.client.HTTPSConnection(target.hostname, target.port, timeout=30)
    except ValueError as exc:
        raise malformed() from exc
    headers: dict[str, str] = {}
    body = None
    if payload is not None:
        body = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        conn.request(
            "GET" if body is None else "POST",
            target.path + ("?" + target.query if target.query else ""),
            body,
            headers,
        )
        response = conn.getresponse()
        if response.status in (401, 403):
            if payload is None:
                raise ProviderError(
                    "DOWNLOAD_URL_EXPIRED", "MyWhoosh download link was rejected.", True
                )
            raise auth_required()
        if response.status == 429:
            raise ProviderError(
                "RATE_LIMITED", "MyWhoosh asked to slow down. Try again later.", True
            )
        if response.status in (408, 500, 502, 503, 504):
            raise ProviderError(
                "NETWORK_ERROR", "MyWhoosh is temporarily unavailable.", True
            )
        if not 200 <= response.status < 300:
            raise ProviderError(
                "MYWHOOSH_REQUEST_FAILED",
                f"MyWhoosh request failed (HTTP {response.status}).",
            )
        if payload is None:
            data = response.read(MAX_ACTIVITY_BYTES + 1)
            if len(data) > MAX_ACTIVITY_BYTES:
                raise InvalidFit("The activity download exceeds the 128 MiB limit.")
            return data
        return response.read()
    except (OSError, http.client.HTTPException):
        raise ProviderError(
            "NETWORK_ERROR", "Connection interrupted while contacting MyWhoosh.", True
        ) from None
    except (UnicodeError, ValueError) as exc:
        if isinstance(exc, (ProviderError, InvalidFit)):
            raise
        raise malformed() from None
    finally:
        conn.close()


def json_object(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise malformed()
    return cast(dict[str, Any], value)


def post(url: str, payload: dict[str, object], token: str = "") -> dict[str, Any]:
    for attempt in range(3):
        try:
            raw = request(url, payload, token)
            if url == PROFILE + "activities":
                value = json.loads(raw) if raw.strip() else None
                if value is None or value == []:
                    return {"data": []}
                if not isinstance(value, dict):
                    raise ProviderError(
                        "MYWHOOSH_RESPONSE_ERROR",
                        f"MyWhoosh activity list returned JSON of type {type(value).__name__}.",
                    )
                return cast(dict[str, Any], value)
            return json_object(json.loads(raw))
        except ProviderError as exc:
            if exc.code != "NETWORK_ERROR" or url == LOGIN or attempt == 2:
                raise
            time.sleep(2**attempt + random.random())
        except (UnicodeError, json.JSONDecodeError):
            if url == PROFILE + "activities":
                raise ProviderError(
                    "MYWHOOSH_RESPONSE_ERROR",
                    "MyWhoosh activity list returned an unreadable JSON document.",
                ) from None
            raise malformed() from None
    raise AssertionError("unreachable")


def _device_id() -> str:
    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / "mywhoosh-device-id"
    if not path.exists():
        try:
            publish(path, str(uuid4()).encode("ascii"))
        except FileExistsError:
            pass  # A concurrent first login published the installation ID.
    try:
        return str(UUID(path.read_text(encoding="ascii")))
    except ValueError:
        raise ProviderError(
            "INVALID_DEVICE_ID", "The saved MyWhoosh device ID is invalid."
        ) from None


def login(email: str, password: str) -> str:
    result = post(
        LOGIN,
        {
            "Username": email,
            "Password": password,
            "Platform": "Android",
            "Action": 1001,
            "CorrelationId": str(uuid4()),
            "DeviceId": _device_id(),
            "Authorization": "",
        },
    )
    if (
        result.get("LoginType") in (6, "6")
        and "device trust" in str(result.get("Message", "")).lower()
    ):
        raise ProviderError(
            "MYWHOOSH_DEVICE_VERIFICATION_REQUIRED",
            "Check your MyWhoosh account email and follow the device verification instructions for this sign-in. Then run whooshmygarmin auth login mywhoosh again.",
        )
    if result.get("Success") is False:
        raise auth_required()
    token = result.get("AccessToken")
    if (
        result.get("Success") is not True
        or not isinstance(token, str)
        or not token
        or not token.isascii()
        or not token.isprintable()
    ):
        raise malformed()
    return token


@dataclass(frozen=True)
class Ride:
    id: str
    name: str
    start_time: str | None
    file_id: str | None


def page(token: str, number: int) -> tuple[list[Ride], int]:
    response = post(PROFILE + "activities", {"sortDate": "DESC", "page": number}, token)
    if (
        response.get("success") is False
        or response.get("Success") is False
        or response.get("error")
    ):
        raise ProviderError(
            "MYWHOOSH_RESPONSE_ERROR", "MyWhoosh reported an error listing activities."
        )
    if not response or "data" in response and response["data"] in (None, [], {}):
        return [], 0
    if not isinstance(response.get("data"), dict):
        shape = type(response["data"]).__name__ if "data" in response else "missing"
        raise ProviderError(
            "MYWHOOSH_RESPONSE_ERROR",
            f"MyWhoosh activity list has unexpected data ({shape}).",
        )
    data = json_object(response["data"])
    rows, total = data.get("results"), data.get("totalPages")
    if (
        isinstance(total, str)
        and total.isascii()
        and total.isdecimal()
        and len(total) <= 9
    ):
        total = int(total)
    if rows in (None, []) and (
        (type(total) is int and total == 0)
        or ("results" in data and (total is None or type(total) is int and total == 1))
    ):
        return [], 0
    if not isinstance(rows, list) or type(total) is not int or total < 0:
        shape = ", ".join(
            f"{key}={type(data[key]).__name__ if key in data else 'missing'}"
            for key in ("results", "totalPages")
        )
        raise ProviderError(
            "MYWHOOSH_RESPONSE_ERROR",
            f"MyWhoosh activity list has unexpected pagination ({shape}).",
        )
    rides: list[Ride] = []
    for item in cast(list[object], rows):
        row = json_object(item)
        if not isinstance(row.get("id"), (str, int)) or not str(row["id"]):
            raise malformed()
        try:
            value = row.get("startDatetime")
            started = datetime.fromisoformat(value) if value else None
            if started is None and row.get("date") is not None:
                started = datetime.fromtimestamp(float(row["date"]), UTC)
            if started is not None and started.tzinfo is None:
                raise malformed()
        except (ValueError, TypeError, OSError, OverflowError):
            raise malformed() from None
        rides.append(
            Ride(
                str(row["id"]),
                str(row.get("title") or "Untitled ride"),
                started.astimezone(UTC).isoformat() if started else None,
                str(row["activityFileId"]) if row.get("activityFileId") else None,
            )
        )
    return rides, total


def rides(token: str) -> Iterator[Ride]:
    seen: set[str] = set()
    number = 1
    while True:
        items, total = page(token, number)
        previous = len(seen)
        for ride in items:
            if ride.id not in seen:
                seen.add(ride.id)
                yield ride
        if number >= total:
            return
        if len(seen) == previous:
            raise malformed()
        number += 1


def activity_bytes(body: bytes) -> bytes:
    """Unwrap a download in memory; the caller validates the complete FIT before saving."""
    raw = body
    kind = "download"
    if raw[8:12] != b".FIT":
        try:
            if raw.startswith(b"\x1f\x8b"):
                kind = "gzip download"
                with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
                    raw = stream.read(MAX_ACTIVITY_BYTES + 1)
            elif raw.startswith((b"PK\x03\x04", b"PK\x05\x06")):
                kind = "ZIP download"
                with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                    members = [
                        item
                        for item in archive.infolist()
                        if not item.is_dir()
                        and item.filename.lower().endswith((".fit", ".gpx"))
                        and "__MACOSX" not in item.filename.split("/")
                        and not item.filename.split("/")[-1].startswith("._")
                    ]
                    if len(members) != 1:
                        raise InvalidFit(
                            "Expected exactly one FIT or GPX activity inside the MyWhoosh ZIP."
                        )
                    if members[0].file_size > MAX_ACTIVITY_BYTES:
                        raise InvalidFit(
                            "The unpacked activity exceeds the 128 MiB limit."
                        )
                    with archive.open(members[0]) as stream:
                        raw = stream.read(MAX_ACTIVITY_BYTES + 1)
        except (
            gzip.BadGzipFile,
            zipfile.BadZipFile,
            zlib.error,
            EOFError,
            RuntimeError,
        ) as exc:
            raise InvalidFit(f"The MyWhoosh {kind} could not be unpacked.") from exc
    if len(raw) > MAX_ACTIVITY_BYTES:
        raise InvalidFit("The unpacked activity exceeds the 128 MiB limit.")
    if raw[8:12] != b".FIT":
        prefix = raw[:4096].removeprefix(b"\xef\xbb\xbf").lstrip()
        if gpx.is_gpx(raw):
            return raw
        if not raw:
            description = "an empty response"
        elif prefix.startswith(b"<"):
            description = "HTML or XML"
        elif prefix.startswith((b"{", b"[")):
            description = "JSON-like text"
        else:
            description = "unrecognized data"
        raise InvalidFit(
            f"MyWhoosh {kind} contained {description} ({len(raw)} bytes); expected a FIT activity."
        )
    return raw


def download(token: str, ride: Ride, output: Path) -> Path:
    if not ride.file_id:
        raise ProviderError(
            "FIT_UNAVAILABLE", "This ride has no downloadable FIT file."
        )
    for attempt in range(3):
        url = post(
            PROFILE + "download-activity-file", {"fileId": ride.file_id}, token
        ).get("data")
        if not isinstance(url, str):
            raise malformed()
        try:
            raw = activity_bytes(request(url))
            if gpx.is_gpx(raw):
                target = output.with_suffix(".gpx")
                publish(target, raw)
                return target
            types = [m.integer(0, 0) for m in messages(raw) if m.definition.number == 0]
            if types != [4]:
                raise InvalidFit("Downloaded file is not a FIT activity.")
        except (ProviderError, InvalidFit) as exc:
            if (
                attempt == 2
                or isinstance(exc, ProviderError)
                and exc.code not in ("NETWORK_ERROR", "DOWNLOAD_URL_EXPIRED")
            ):
                raise
            time.sleep(2**attempt + random.random())
            continue
        publish(output, raw)
        return output
    raise AssertionError("unreachable")
