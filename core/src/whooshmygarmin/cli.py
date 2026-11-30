"""Command line interface for local FIT inspection."""

import argparse
import getpass
import json
import sqlite3
import sys
import warnings
from collections.abc import Sequence
from dataclasses import asdict
from datetime import timedelta
from importlib.metadata import version
from itertools import islice
from pathlib import Path
from typing import cast

from . import garmin, mywhoosh, sync
from .credentials import credential
from .fit import InvalidFit, UnsupportedFit
from .inspection import Inspection, inspect_file
from .profiles import (
    PRESETS,
    ProfileError,
    database,
    import_profile,
    read_profile,
    use_preset,
)
from .transform import compare, transform


def _print_summary(report: Inspection, details: bool) -> None:
    print(f"FIT {report.file_type or 'file'} report")
    for index, session in enumerate(report.sessions, start=1):
        sport = session.sport_name or (
            f"Sport ID {session.sport_id}"
            if session.sport_id is not None
            else "Unspecified sport"
        )
        label = session.sub_sport_name
        if label is None and session.sub_sport_id not in (None, 0):
            label = f"sub-sport ID {session.sub_sport_id}"
        activity = f"{sport} ({label})" if label and label != sport else sport
        if sport == "Cycling" and label == "Indoor cycling":
            activity = label
        prefix = f"Session {index}" if len(report.sessions) > 1 else "Activity"
        print(f"{prefix}: {activity}")
        if session.start_time:
            print(
                f"Started: {session.start_time.replace('T', ' ').replace('+00:00', ' UTC')}"
            )
        if session.timer_seconds is not None:
            print(f"Timer duration: {timedelta(seconds=round(session.timer_seconds))}")
        if session.distance_meters is not None:
            print(f"Distance: {session.distance_meters / 1000:.2f} km")
    creator = report.creator
    if creator:
        maker = creator.manufacturer_name or (
            f"Manufacturer ID {creator.manufacturer}"
            if creator.manufacturer is not None
            else "Unknown manufacturer"
        )
        model = creator.product_name or (
            f"unidentified model (product ID {creator.product_id})"
            if creator.product_id is not None
            else "model unspecified"
        )
        print(f"Recording device: {maker} — {model}")
        if creator.software_version is not None:
            print(f"Software version: {creator.software_version:.2f}")
        if creator.hardware_version is not None:
            print(f"Hardware version: {creator.hardware_version}")
    else:
        print("Recording device: unknown")
    if details:
        print("\nFIT message counts")
        for name, count in report.message_counts.items():
            print(f"  {name}: {count}")
    for warning in report.warnings:
        print(f"Warning: {warning}")


def _login_input(piped: bool, provider: str = "mywhoosh") -> tuple[str, str]:
    if piped:
        error = mywhoosh.ProviderError(
            "INVALID_AUTH_INPUT", "Expected protocol v1 email and password on stdin."
        )
        if sys.stdin.isatty():
            raise mywhoosh.ProviderError(
                "INTERACTION_REQUIRED",
                "Use a pipe for structured credentials or omit --stdin-json.",
            )
        try:
            payload = mywhoosh.json_object(json.load(sys.stdin))
        except (ValueError, RecursionError):
            raise error from None
        email, password = payload.get("email"), payload.get("password")
        version = payload.get("schema_version")
        if (
            type(version) is not int
            or version != 1
            or not isinstance(email, str)
            or not email.strip()
            or not isinstance(password, str)
            or not password
        ):
            raise error
        return email.strip(), password
    if not sys.stdin.isatty():
        raise mywhoosh.ProviderError(
            "INTERACTION_REQUIRED", "Open a terminal to sign in."
        )
    print(f"{provider} email: ", end="", file=sys.stderr, flush=True)
    email = input().strip()
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            password = getpass.getpass(f"{provider} password: ")
        except getpass.GetPassWarning:
            raise mywhoosh.ProviderError(
                "INTERACTION_REQUIRED",
                "Use a terminal that supports hidden password input.",
            ) from None
    return email, password


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="whooshmygarmin",
        description="Inspect and transform local FIT activities with Garmin device profiles.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"WhooshMyGarmin {version('whooshmygarmin')}",
    )
    groups = parser.add_subparsers(dest="group", required=True)
    for name in (
        "setup",
        "sync",
        "upload",
        "history",
        "status",
        "retry",
        "reconcile",
        "resync",
    ):
        cmd = groups.add_parser(name)
        cmd.set_defaults(command=name)
        cmd.add_argument("--json", action="store_true")
        if name == "sync":
            cmd.add_argument("--activity")
            cmd.add_argument("--dry-run", action="store_true")
        elif name == "upload":
            cmd.add_argument("path", type=Path)
        elif name == "resync":
            cmd.add_argument("source")
            cmd.add_argument("--expected-profile")
            receipt = cmd.add_mutually_exclusive_group(required=True)
            receipt.add_argument("--deleted-garmin-id")
            receipt.add_argument("--confirmed-absent-at", metavar="HISTORY_UPDATED")
        elif name == "retry":
            cmd.add_argument("source")
        elif name == "reconcile":
            cmd.add_argument("source")
            cmd.add_argument("--garmin-id", required=True)
    auth = groups.add_parser("auth", help="Manage MyWhoosh authentication")
    actions = auth.add_subparsers(dest="command", required=True)
    for name in ("login", "status", "logout", "verify"):
        cmd = actions.add_parser(name)
        cmd.add_argument(
            "provider",
            choices=["garmin"] if name == "verify" else ["mywhoosh", "garmin"],
            nargs="?",
            default="garmin" if name == "verify" else "mywhoosh",
        )
        cmd.add_argument("--json", action="store_true")
        if name in ("login", "verify"):
            cmd.add_argument(
                "--stdin-json",
                action="store_true",
                help="Read a versioned credential request from a private stdin pipe",
            )
    activities = groups.add_parser(
        "activities",
        help="List Garmin activities or browse and download MyWhoosh rides",
    )
    actions = activities.add_subparsers(dest="command", required=True)
    for name in ("list", "show", "download"):
        cmd = actions.add_parser(name)
        cmd.add_argument("--json", action="store_true")
        if name == "list":
            cmd.add_argument(
                "--provider", choices=["mywhoosh", "garmin"], default="mywhoosh"
            )
            cmd.add_argument("--limit", type=int, default=20)
        else:
            cmd.add_argument("id")
        if name == "download":
            cmd.add_argument("--output", type=Path, required=True)
    device = groups.add_parser("device", help="Manage Garmin device profiles")
    commands = device.add_subparsers(dest="command", required=True)
    for name in ("import", "list", "show", "select", "remove", "use-preset"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--json", action="store_true")
        if name == "import":
            cmd.add_argument("path", type=Path)
            cmd.add_argument("--id")
            cmd.add_argument(
                "--include-serial",
                action="store_true",
                help="Store and apply the recording device serial number",
            )
            cmd.add_argument("--replace", action="store_true")
        elif name == "show":
            cmd.add_argument("id", nargs="?")
        elif name in ("select", "remove", "use-preset"):
            cmd.add_argument("id")
    fit = groups.add_parser("fit", help="Local FIT tools")
    commands = fit.add_subparsers(dest="command", required=True)
    for name in ("validate", "compare", "transform"):
        cmd = commands.add_parser(name)
        cmd.add_argument("path", type=Path)
        cmd.add_argument("--json", action="store_true")
        if name == "compare":
            cmd.add_argument("second", type=Path)
        if name == "transform":
            cmd.add_argument("--device")
            cmd.add_argument("--output", type=Path, required=True)
    inspect = commands.add_parser("inspect", help="Inspect recording metadata")
    inspect.add_argument("path", type=Path, metavar="FILE")
    inspect.add_argument(
        "--json", action="store_true", help="Write a protocol v1 JSON result"
    )
    inspect.add_argument(
        "--details",
        action="store_true",
        help="Include FIT message counts in the text report",
    )
    args = parser.parse_args(argv)
    try:
        data: dict[str, object]
        if args.group == "setup":
            data = {"since": sync.setup()}
        elif args.group == "status":
            data = {
                "mywhoosh_session_saved": bool(credential("get")),
                "garmin_session_saved": bool(credential("get", provider="garmin")),
                "transfers": len(sync.history()),
            }
        elif args.group == "sync":
            data = sync.synchronize(args.activity, args.dry_run)
        elif args.group == "history":
            data = {"transfers": sync.history()}
        elif args.group == "resync":
            data = sync.resync(
                args.source,
                args.deleted_garmin_id,
                args.confirmed_absent_at,
                args.expected_profile,
            )
        elif args.group == "retry":
            data = sync.retry(args.source)
        elif args.group == "reconcile":
            data = sync.reconcile(args.source, args.garmin_id)
        elif args.group == "upload":
            data = sync.manual(args.path)
        elif args.group == "auth" and args.provider == "garmin":
            if args.command == "logout":
                credential("erase", provider="garmin-mfa")
                credential("erase", provider="garmin")
                data = {"connected": False}
            elif args.command == "status":
                saved = bool(credential("get", provider="garmin"))
                if saved:
                    garmin.restore()
                data = {"connected": saved}
            else:
                if args.command == "verify":
                    if args.stdin_json and not sys.stdin.isatty():
                        try:
                            payload = mywhoosh.json_object(json.load(sys.stdin))
                            code = payload.get("code")
                            if (
                                type(payload.get("schema_version")) is not int
                                or payload["schema_version"] != 1
                                or not isinstance(code, str)
                                or not code.strip()
                            ):
                                raise ValueError()
                        except (ValueError, RecursionError):
                            raise mywhoosh.ProviderError(
                                "INVALID_AUTH_INPUT",
                                "Expected protocol v1 MFA code on stdin.",
                            ) from None
                    elif not args.stdin_json and sys.stdin.isatty():
                        with warnings.catch_warnings():
                            warnings.simplefilter("error", getpass.GetPassWarning)
                            try:
                                code = getpass.getpass("Garmin verification code: ")
                            except getpass.GetPassWarning:
                                raise mywhoosh.ProviderError(
                                    "INTERACTION_REQUIRED",
                                    "Use a terminal with hidden input.",
                                ) from None
                    else:
                        raise mywhoosh.ProviderError(
                            "INTERACTION_REQUIRED",
                            "Use a terminal or --stdin-json for Garmin verification.",
                        )
                    garmin.verify(code.strip())
                else:
                    email, password = _login_input(args.stdin_json, "Garmin")
                    garmin.login(email, password)
                data = {"connected": True, "sync_since": sync.setup()}
        elif args.group == "auth":
            if args.command == "logout":
                credential("erase")
                data = {"connected": False}
            elif args.command == "login":
                email, password = _login_input(args.stdin_json)
                token = mywhoosh.login(email, password)
                credential("store", token)
                data = {"connected": True}
            else:
                token = credential("get")
                if token:
                    mywhoosh.page(token, 1)
                data = {"connected": bool(token)}
        elif (
            args.group == "activities"
            and args.command == "list"
            and args.provider == "garmin"
        ):
            recent = garmin.recent_activities(args.limit)
            if not args.json:
                for row in recent:
                    start = row["start_time"] or "Date unknown"
                    name = row["name"] or "Unnamed activity"
                    print(f"{repr(start)[1:-1]}  {repr(name)[1:-1]}  [{row['id']}]")
                if not recent:
                    print("No Garmin activities found.")
                return 0
            data = {"activities": recent}
        elif args.group == "activities":
            token = credential("get")
            if not token:
                raise mywhoosh.auth_required()
            catalogue = mywhoosh.rides(token)
            if args.command == "list":
                if args.limit < 1:
                    raise mywhoosh.ProviderError(
                        "INVALID_LIMIT", "Choose a positive ride limit."
                    )
                items = list(islice(catalogue, args.limit))
                if not args.json:
                    for item in items:
                        print(
                            f"{item.start_time or 'Date unknown'}  {repr(item.name)[1:-1]}  [{repr(item.id)[1:-1]}]"
                        )
                    if not items:
                        print("No completed rides found.")
                    return 0
                data = {"activities": [asdict(item) for item in items]}
            else:
                ride = next((item for item in catalogue if item.id == args.id), None)
                if ride is None:
                    raise mywhoosh.ProviderError(
                        "ACTIVITY_NOT_FOUND", "Ride ID was not found in this account."
                    )
                if args.command == "download":
                    output = mywhoosh.download(token, ride, args.output)
                    data = {"activity_id": ride.id, "output": str(output)}
                else:
                    data = asdict(ride)
        elif args.group == "device":
            with database() as db:
                if args.command == "import":
                    data = import_profile(
                        db, args.path, args.id, args.replace, args.include_serial
                    ).summary()
                elif args.command == "use-preset":
                    data = use_preset(db, args.id).summary()
                elif args.command == "list":
                    data = {
                        "presets": [p.summary() for p in PRESETS.values()],
                        "profiles": [
                            {
                                **read_profile(db, row[0]).summary(),
                                "active": bool(row[1]),
                            }
                            for row in db.execute(
                                "SELECT id,active FROM profiles ORDER BY id"
                            )
                        ],
                    }
                else:
                    profile = read_profile(db, args.id)
                    data = profile.summary()
                    if args.command == "select":
                        db.execute("UPDATE profiles SET active=(id=?)", (profile.id,))
                    elif args.command == "remove":
                        db.execute("DELETE FROM profiles WHERE id=?", (profile.id,))
                        data = {"removed": profile.id}
        elif args.command == "compare":
            data = compare(args.path, args.second)
        elif args.command == "transform":
            with database() as db:
                profile = read_profile(db, args.device)
            data = transform(args.path, args.output, profile)
        else:
            report = inspect_file(args.path)
            if args.command == "inspect" and not args.json:
                _print_summary(report, args.details)
                return 0
            data = (
                asdict(report)
                if args.command == "inspect"
                else {"structurally_valid": True, "warnings": report.warnings}
            )
    except (
        InvalidFit,
        UnsupportedFit,
        OSError,
        ProfileError,
        sqlite3.Error,
        mywhoosh.ProviderError,
        EOFError,
    ) as exc:
        if isinstance(exc, mywhoosh.ProviderError):
            code, message = exc.code, str(exc)
        elif isinstance(exc, EOFError):
            code, message = "INTERACTION_REQUIRED", "Sign-in input ended."
        elif isinstance(exc, FileExistsError):
            code, message = (
                "OUTPUT_EXISTS",
                "Choose a new output path. This file already exists.",
            )
        elif isinstance(exc, ProfileError):
            code, message = "PROFILE_ERROR", str(exc)
        elif isinstance(exc, sqlite3.Error):
            code, message = "STORAGE_ERROR", "Could not access the profile database."
        elif isinstance(exc, OSError) and (
            args.command in ("transform", "download") or args.group == "device"
        ):
            code, message = (
                "FILE_ACCESS_ERROR",
                "Could not access the input, storage directory or output path.",
            )
        elif isinstance(exc, OSError):
            code, message = "FILE_READ_ERROR", "Could not read the input file."
        else:
            code = "INVALID_FIT" if isinstance(exc, InvalidFit) else "UNSUPPORTED_FIT"
            message = str(exc)
        if args.json:
            print(
                json.dumps(
                    {
                        "schema_version": 1,
                        "status": "error",
                        "error": {
                            "code": code,
                            "message": message,
                            "retryable": isinstance(exc, mywhoosh.ProviderError)
                            and exc.retryable,
                        },
                    }
                )
            )
        else:
            print(message, file=sys.stderr)
        return 1
    outcomes = [data]
    if args.group == "sync":
        outcomes = [
            mywhoosh.json_object(row) for row in cast(list[object], data["activities"])
        ]
    problem = next(
        (
            row
            for row in outcomes
            if row.get("status") in ("unconfirmed", "rejected", "failed_preparation")
        ),
        None,
    )
    if problem:
        state = problem["status"]
        message = {
            "unconfirmed": "Upload outcome is uncertain. Check Garmin Connect before reconciling.",
            "rejected": "Garmin rejected the file. Review the activity before retrying.",
            "failed_preparation": str(
                problem.get("message") or "The ride could not be prepared for upload."
            ),
        }[str(state)]
        if args.json:
            print(
                json.dumps(
                    {
                        "schema_version": 1,
                        "status": "error",
                        "data": data,
                        "error": {
                            "code": str(state).upper(),
                            "message": message,
                            "retryable": False,
                        },
                    }
                )
            )
        else:
            print(f"{problem.get('activity')}: {message}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"schema_version": 1, "status": "success", "data": data}))
    else:
        for label, value in data.items():
            print(
                f"{label.replace('_', ' ').capitalize()}: {json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value}"
            )
    return 0
