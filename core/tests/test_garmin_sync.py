import hashlib
import io
import json
import secrets
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest
from sample import activity_records, segment

from whooshmygarmin import cli, garmin, sync
from whooshmygarmin.mywhoosh import ProviderError, Ride
from whooshmygarmin.profiles import database, import_profile


def test_piped_mfa_and_restore(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GARMINTOKENS", raising=False)
    vault = {}

    def store(action, value="", *, provider):
        if action == "erase":
            vault.pop(provider, None)
        elif action == "store":
            vault[provider] = value
        return vault.get(provider, "")

    monkeypatch.setattr(garmin, "credential", store)
    monkeypatch.setattr(cli, "credential", store)
    api = MagicMock()
    secret = secrets.token_urlsafe()
    api.login.return_value = ("needs_mfa", {"cookie": secret})
    api.client.dumps.return_value = json.dumps({"refresh": secret})
    monkeypatch.setattr(garmin, "client", lambda *a, **kw: api)

    def command(name, **fields):
        monkeypatch.setattr(
            cli.sys, "stdin", io.StringIO(json.dumps({"schema_version": 1, **fields}))
        )
        args = ["auth", name, "garmin", "--json"]
        status = cli.main(args + (["--stdin-json"] if fields else []))
        out = capsys.readouterr()
        assert secret not in out.out + out.err
        return status, json.loads(out.out)

    status, result = command("login", email="example@example.invalid", password=secret)
    assert status == 1 and result["error"]["code"] == "GARMIN_MFA_REQUIRED"
    assert command("verify", code="123456")[0] == 0
    api.resume_login.assert_called_once_with({"cookie": secret}, "123456")
    assert command("status")[1]["data"]["connected"]
    assert "garmin-mfa" not in vault
    assert command("logout")[0] == 0 and not vault


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ({"successes": [{"internalId": 17}]}, "synced"),
        ({"failures": [{"messages": [{"code": 202}]}]}, "duplicate"),
        ({"failures": [{"messages": [{"code": 1}]}]}, "rejected"),
        ({"uploadId": 42}, "unconfirmed"),
    ],
)
def test_upload_receipts(reply, expected, tmp_path):
    api = MagicMock()
    api.upload_activity.return_value = {"detailedImportResult": reply}
    assert garmin.upload(api, tmp_path / "ride.fit")[0] == expected


def test_concurrent_interrupted_upload(tmp_path, monkeypatch):
    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path))
    accepted = threading.Event()
    stop = threading.Event()
    raw = segment(activity_records())
    path = tmp_path / "ride.fit"
    path.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    api = MagicMock()

    def interrupted(*args):
        accepted.set()
        assert stop.wait(5)
        raise KeyboardInterrupt()

    api.upload_activity.side_effect = interrupted
    with ThreadPoolExecutor() as executor:
        task = executor.submit(sync.send, api, path, "mywhoosh-17", digest, "watch")
        assert accepted.wait(5)
        try:
            assert sync.send(api, path, "mywhoosh-17", digest, "watch")["skipped"]
        finally:
            stop.set()
        with pytest.raises(KeyboardInterrupt):
            task.result()
    assert (
        sync.send(api, path, "mywhoosh-17", digest, "watch")["status"] == "unconfirmed"
    )
    api.upload_activity.assert_called_once()
    monkeypatch.setattr(garmin, "restore", lambda: api)
    api.download_activity.return_value = b"different"
    with pytest.raises(ProviderError):
        sync.reconcile("mywhoosh-17", "17")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("original.fit", raw)
    api.download_activity.return_value = archive.getvalue()
    assert sync.reconcile("mywhoosh-17", "17")["status"] == "synced"
    assert sync.history()[0]["destination_id"] == "17"


def test_discover_transform_upload_and_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(sync, "credential", lambda _: "mock")
    raw = segment(activity_records())
    path = tmp_path / "watch.fit"
    path.write_bytes(raw)
    with database() as db:
        import_profile(db, path, "watch", False)
    api = MagicMock()
    api.upload_activity.return_value = {
        "detailedImportResult": {"successes": [{"internalId": 19}]}
    }
    monkeypatch.setattr(garmin, "restore", lambda: api)
    monkeypatch.setattr(
        sync.mywhoosh,
        "rides",
        lambda _: iter(
            [
                Ride("new", "Indoor ride", "2099-01-01T00:00:00+00:00", "fit-new"),
                Ride("old", "Older ride", "2001-01-01T00:00:00+00:00", "fit-old"),
            ]
        ),
    )

    def download(token, ride, path):
        path.write_bytes(raw)
        return path

    monkeypatch.setattr(sync.mywhoosh, "download", download)
    assert sync.synchronize(None, True)["activities"] == [
        {"activity": "mywhoosh-new", "status": "would_upload"}
    ]
    assert not sync.history() and not (tmp_path / "activities").exists()
    result = sync.synchronize(None, False)
    assert result["activities"][0]["status"] == "synced"
    assert sync.synchronize(None, False)["activities"][0]["skipped"]
    assert len(sync.history()) == 1
    api.upload_activity.assert_called_once()


def test_remote_acceptance_then_database_failure(tmp_path, monkeypatch):
    import sqlite3

    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path))
    sync.setup()
    with database() as db:
        db.execute("""CREATE TRIGGER simulate_disk_failure BEFORE UPDATE ON transfers
                    BEGIN SELECT RAISE(ABORT, 'injected persistence failure'); END""")
    api = MagicMock()
    api.upload_activity.return_value = {
        "detailedImportResult": {"successes": [{"internalId": 123}]}
    }
    path = tmp_path / "sample.fit"
    path.write_bytes(segment(activity_records()))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(sqlite3.Error):
        sync.send(api, path, "mywhoosh-sample", digest, None)
    assert (
        sync.send(api, path, "mywhoosh-sample", digest, None)["status"] == "unconfirmed"
    )
    api.upload_activity.assert_called_once()


def test_retry_only_rejected_upload(tmp_path, monkeypatch):
    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path))
    api = MagicMock()
    monkeypatch.setattr(garmin, "restore", lambda: api)
    path = tmp_path / "ride.fit"
    path.write_bytes(segment(activity_records()))
    api.upload_activity.return_value = {
        "detailedImportResult": {"failures": [{"messages": [{"code": "1"}]}]}
    }
    assert sync.manual(path)["status"] == "rejected"
    source = str(sync.history()[0]["source"])
    api.upload_activity.side_effect = TimeoutError()
    assert sync.retry(source)["status"] == "unconfirmed"
    with pytest.raises(ProviderError, match="rejected"):
        sync.retry(source)
    assert api.upload_activity.call_count == 2


def test_installed_garmin_adapter_contract():
    pytest.importorskip("garminconnect")
    api = garmin.client(return_on_mfa=True)
    assert callable(api.login) and callable(api.resume_login)
    assert callable(api.upload_activity) and callable(api.download_activity)
    assert isinstance(json.loads(api.client.dumps()), dict)


def test_list_garmin_activities(monkeypatch, capsys):
    api = MagicMock()
    api.get_activities.return_value = [
        {
            "activityId": 42,
            "activityName": "Morning ride",
            "startTimeLocal": "2026-11-01 08:00:00",
        }
    ]
    monkeypatch.setattr(garmin, "restore", lambda: api)
    args = ["activities", "list", "--provider", "garmin", "--limit", "5"]
    assert cli.main(args) == 0
    assert "Morning ride  [42]" in capsys.readouterr().out
    api.get_activities.assert_called_once_with(0, 5)
    api.get_activities.return_value = []
    assert cli.main(args + ["--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["activities"] == []


def test_download_validation_detail_reaches_app_and_history(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(sync, "credential", lambda _: "mock")
    api = MagicMock()
    monkeypatch.setattr(garmin, "restore", lambda: api)
    path = tmp_path / "watch.fit"
    path.write_bytes(segment(activity_records()))
    with database() as db:
        import_profile(db, path, "watch", False)
        db.execute(
            "CREATE TABLE preparation_errors (source TEXT PRIMARY KEY, code TEXT, updated TEXT)"
        )
    monkeypatch.setattr(
        sync.mywhoosh, "rides", lambda _: iter([Ride("new", "Ride", None, "file")])
    )
    reason = "The FIT file checksum is incorrect."
    monkeypatch.setattr(
        sync.mywhoosh, "download", MagicMock(side_effect=sync.InvalidFit(reason))
    )
    assert cli.main(["sync", "--activity", "new", "--json"]) == 1
    message = json.loads(capsys.readouterr().out)["error"]["message"]
    assert message == f"MyWhoosh download failed. {reason}"
    assert sync.history()[0]["message"] == message
    api.upload_activity.assert_not_called()


def test_resync_requires_current_receipt_and_reuses_saved_fit(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path))
    path = tmp_path / "ride.fit"
    path.write_bytes(segment(activity_records()))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    api = MagicMock()
    monkeypatch.setattr(garmin, "restore", lambda: api)

    def receipt(ident):
        return {"detailedImportResult": {"successes": [{"internalId": ident}]}}

    api.upload_activity.return_value = receipt(17)
    source = "file-" + digest
    sync.send(api, path, source, digest, "watch")
    sync.send(api, path, "other-source", digest, "watch")
    args = ["resync", source, "--deleted-garmin-id", "17", "--json"]
    api.upload_activity.return_value = receipt(42)
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)["data"]["destination_id"] == "42"
    assert {row["destination_id"] for row in sync.history()} == {"42"}
    assert sync.send(api, path, source, digest, "watch")["skipped"]
    assert cli.main(args) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "RESYNC_UNAVAILABLE"
    assert api.upload_activity.call_count == 2
    api.upload_activity.side_effect = TimeoutError()
    assert sync.resync(source, "42")["status"] == "unconfirmed"
    with pytest.raises(ProviderError, match="Refresh"):
        sync.resync(source, "42")
    assert all(row["destination_id"] is None for row in sync.history())


def test_unconfirmed_reupload_requires_reviewed_attempt_and_idle_uploader(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path))
    path = tmp_path / "ride.fit"
    path.write_bytes(segment(activity_records()))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    api = MagicMock()
    monkeypatch.setattr(garmin, "restore", lambda: api)
    started = threading.Event()
    release = threading.Event()

    def ambiguous(*_):
        started.set()
        assert release.wait(5)
        raise TimeoutError()

    api.upload_activity.side_effect = ambiguous
    source = "file-" + digest
    with ThreadPoolExecutor() as executor:
        pending = executor.submit(sync.send, api, path, source, digest, "watch")
        assert started.wait(5)
        try:
            first = sync.history()[0]["updated"]
            with pytest.raises(ProviderError) as error:
                sync.resync(source, None, first)
            assert error.value.code == "UPLOAD_IN_PROGRESS"
        finally:
            release.set()
        assert pending.result()["status"] == "unconfirmed"
    with pytest.raises(ProviderError) as error:
        sync.resync(source, None, first)
    assert error.value.code == "RESYNC_UNAVAILABLE"
    reviewed = sync.history()[0]["updated"]
    api.upload_activity.side_effect = None
    api.upload_activity.return_value = {
        "detailedImportResult": {"successes": [{"internalId": 23}]}
    }
    assert sync.resync(source, None, reviewed)["destination_id"] == "23"
    with pytest.raises(ProviderError):
        sync.resync(source, None, reviewed)
    assert api.upload_activity.call_count == 2


@pytest.mark.parametrize("kind", ["gpx", "fit"])
def test_resync_rebuilds_original_with_reviewed_active_profile(
    kind, tmp_path, monkeypatch
):
    from pathlib import Path

    from test_gpx import GPX

    from whooshmygarmin.inspection import inspect_file

    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path / "data"))
    raw = segment(activity_records())
    original = tmp_path / f"original.{kind}"
    original.write_bytes(GPX if kind == "gpx" else raw)
    path = tmp_path / "transformed.fit"
    path.write_bytes(raw)
    with database() as db:
        import_profile(db, path, "first", False)
        import_profile(db, path, "second", False)
        db.execute("UPDATE profiles SET active=(id='second')")
        db.execute("UPDATE profiles SET product_id=4536 WHERE id='second'")
    api = MagicMock()
    api.upload_activity.return_value = {
        "detailedImportResult": {"successes": [{"internalId": 17}]}
    }
    monkeypatch.setattr(garmin, "restore", lambda: api)
    source = "mywhoosh-test"
    sync.send(api, path, source, hashlib.sha256(raw).hexdigest(), "first")
    with pytest.raises(ProviderError, match="profile changed"):
        sync.resync(source, "17", expected_profile="first")
    assert api.upload_activity.call_count == 1
    api.upload_activity.return_value = {
        "detailedImportResult": {"successes": [{"internalId": 42}]}
    }
    assert (
        sync.resync(source, "17", expected_profile="second")["destination_id"] == "42"
    )
    sent = Path(api.upload_activity.call_args.args[0])
    assert inspect_file(sent).creator.product_id == 4536
    entry = sync.history()[0]
    assert (
        entry["profile"] == "second"
        and entry["digest"] == hashlib.sha256(sent.read_bytes()).hexdigest()
    )
    assert original.read_bytes() == (GPX if kind == "gpx" else raw)
    assert path.read_bytes() == raw


def test_job_receipt_verified_against_remote_original(tmp_path):
    from whooshmygarmin.inspection import inspect_file

    path = tmp_path / "ride.fit"
    path.write_bytes(segment(activity_records()))
    api = MagicMock()
    api.upload_activity.return_value = {"uploadId": 111}
    api.get_activities_by_date.return_value = [
        {"activityId": 222, "startTimeGMT": inspect_file(path).sessions[0].start_time}
    ]
    api.download_activity.return_value = path.read_bytes()
    assert garmin.upload(api, path) == ("synced", "222")
    api.upload_activity.assert_called_once()
    api.download_activity.return_value = b"different"
    assert garmin.upload(api, path) == ("unconfirmed", None)


def _job_receipt_api(path):
    """A Garmin double whose upload returns only a job receipt, as Garmin often does."""
    from whooshmygarmin.inspection import inspect_file

    api = MagicMock()
    api.upload_activity.return_value = {"detailedImportResult": {"uploadId": 111}}
    api.get_activities_by_date.return_value = []
    api.download_activity.return_value = path.read_bytes()
    listed = {
        "activityId": 222,
        "startTimeGMT": inspect_file(path).sessions[0].start_time,
    }
    return api, listed


def test_job_receipt_confirmed_once_garmin_finishes_processing(tmp_path, pauses):
    path = tmp_path / "ride.fit"
    path.write_bytes(segment(activity_records()))
    api, listed = _job_receipt_api(path)
    api.get_activities_by_date.side_effect = [[], [listed]]

    assert garmin.upload(api, path) == ("synced", "222")
    assert pauses == [garmin.LOOKUP_DELAYS[0]]
    api.upload_activity.assert_called_once()


def test_unclear_receipt_gives_up_after_bounded_lookups(tmp_path, pauses):
    path = tmp_path / "ride.fit"
    path.write_bytes(segment(activity_records()))
    api, _ = _job_receipt_api(path)

    assert garmin.upload(api, path) == ("unconfirmed", None)
    assert pauses == list(garmin.LOOKUP_DELAYS)
    assert api.get_activities_by_date.call_count == 1 + len(garmin.LOOKUP_DELAYS)
    api.upload_activity.assert_called_once()


def test_unclear_receipt_without_start_time_does_not_wait(tmp_path, pauses):
    path = tmp_path / "ride.fit"
    path.write_bytes(b"not a fit file")
    api = MagicMock()
    api.upload_activity.return_value = {"detailedImportResult": {"uploadId": 111}}

    assert garmin.upload(api, path) == ("unconfirmed", None)
    assert pauses == []
    api.get_activities_by_date.assert_not_called()


def test_sync_confirms_pending_upload_without_reuploading(tmp_path, monkeypatch):
    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(sync, "credential", lambda _: "mock")
    monkeypatch.setattr(sync.mywhoosh, "rides", lambda _: iter([]))
    path = tmp_path / "ride.fit"
    path.write_bytes(segment(activity_records()))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    api, listed = _job_receipt_api(path)
    monkeypatch.setattr(garmin, "restore", lambda: api)
    sync.setup()
    assert sync.send(api, path, "mywhoosh-7", digest, None)["status"] == "unconfirmed"

    api.get_activities_by_date.return_value = [listed]
    sync.synchronize(None, True)
    assert sync.history()[0]["status"] == "unconfirmed"

    sync.synchronize(None, False)
    confirmed = sync.history()[0]
    assert (confirmed["status"], confirmed["destination_id"]) == ("synced", "222")
    api.upload_activity.assert_called_once()
