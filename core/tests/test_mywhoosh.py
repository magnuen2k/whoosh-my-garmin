import http.client
import json
import secrets
from unittest.mock import MagicMock

import pytest
from sample import activity_records, segment

from whooshmygarmin import cli, credentials, mywhoosh


def test_cli_account_to_fit(tmp_path, monkeypatch, capsys):
    token = secrets.token_urlsafe()
    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path))
    stored = {}

    def vault(action, value=""):
        if action == "store":
            stored["token"] = value
        if action == "erase":
            stored.clear()
        return stored.get("token", "")

    monkeypatch.setattr(cli, "credential", vault)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda: "user@example.invalid")
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: secrets.token_urlsafe())
    monkeypatch.setattr(mywhoosh.time, "sleep", lambda _: None)
    requests = []
    raw = segment(activity_records())

    def transport(url, payload=None, authorization=""):
        requests.append(url)
        if url == mywhoosh.LOGIN:
            assert not authorization and payload["Username"] == "user@example.invalid"
            return json.dumps({"Success": True, "AccessToken": token}).encode()
        if url.startswith(mywhoosh.PROFILE):
            assert authorization == token
            if url.endswith("/activities"):
                n = payload["page"]
                return json.dumps(
                    {
                        "data": {
                            "totalPages": 2,
                            "results": [
                                {
                                    "id": str(n),
                                    "activityFileId": f"file-{n}",
                                    "title": "Trainer ride",
                                    "startDatetime": "2026-01-02T12:30:00Z",
                                }
                            ],
                        }
                    }
                ).encode()
            assert payload == {"fileId": "file-2"}
            return json.dumps(
                {"data": "https://storage.example.invalid/signed"}
            ).encode()
        assert not authorization and not payload
        if requests.count(url) == 1:
            raise mywhoosh.ProviderError("DOWNLOAD_URL_EXPIRED", "Expired", True)
        if requests.count(url) == 2:
            return raw[:-8]
        return raw

    monkeypatch.setattr(mywhoosh, "request", transport)

    def run(*args, success=True):
        assert cli.main([*args, "--json"]) == (0 if success else 1)
        capture = capsys.readouterr()
        assert token not in capture.out + capture.err
        return json.loads(capture.out)

    run("auth", "login", "mywhoosh")
    assert run("auth", "status")["data"]["connected"]
    assert len(run("activities", "list", "--limit", "1")["data"]["activities"]) == 1
    assert run("activities", "show", "2")["data"]["file_id"] == "file-2"
    output = tmp_path / "activity.fit"
    run("activities", "download", "2", "--output", str(output))
    assert output.read_bytes() == raw
    assert requests.count(mywhoosh.PROFILE + "download-activity-file") == 3
    run("activities", "download", "2", "--output", str(output), success=False)
    run("auth", "logout")
    assert (
        run("activities", "list", success=False)["error"]["code"]
        == "MYWHOOSH_AUTH_REQUIRED"
    )


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "MYWHOOSH_AUTH_REQUIRED"),
        (429, "RATE_LIMITED"),
        (302, "MYWHOOSH_REQUEST_FAILED"),
    ],
)
def test_http_error_is_redacted(monkeypatch, status, code):
    connection = MagicMock()
    connection.getresponse.return_value.status = status
    monkeypatch.setattr(http.client, "HTTPSConnection", lambda *a, **kw: connection)
    with pytest.raises(mywhoosh.ProviderError) as err:
        mywhoosh.request(mywhoosh.PROFILE + "activities", {}, secrets.token_urlsafe())
    assert err.value.code == code
    connection.getresponse.return_value.read.assert_not_called()
    connection.close.assert_called_once()


def test_retries_exhausted_leave_no_file(monkeypatch, tmp_path):
    response = MagicMock()
    response.status = 200
    response.read.side_effect = http.client.IncompleteRead(b"partial")
    conn = MagicMock()
    conn.getresponse.return_value = response
    monkeypatch.setattr(http.client, "HTTPSConnection", lambda *a, **kw: conn)
    monkeypatch.setattr(
        mywhoosh, "post", lambda *a: {"data": "https://example.invalid/file"}
    )
    monkeypatch.setattr(mywhoosh.time, "sleep", lambda _: None)
    with pytest.raises(mywhoosh.ProviderError, match="interrupted"):
        mywhoosh.download(
            "session", mywhoosh.Ride("1", "Ride", None, "f"), tmp_path / "ride.fit"
        )
    assert response.read.call_count == 3
    assert not list(tmp_path.iterdir())


def test_native_helper_uses_stdin(monkeypatch):
    token = secrets.token_urlsafe()
    call = MagicMock()
    call.return_value.stdout = ""
    monkeypatch.setattr(credentials.subprocess, "run", call)
    credentials.credential("store", token)
    assert token not in str(call.call_args.args)
    assert "password=" + token in call.call_args.kwargs["input"]
    call.return_value.stdout = "password=" + token + "\n"
    assert credentials.credential("get") == token


def test_device_trust_retry_uses_same_installation(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("WHOOSHMYGARMIN_DATA_DIR", str(tmp_path))
    attempts = []
    token = secrets.token_urlsafe()

    def post(url, payload):
        attempts.append(payload)
        if len(attempts) == 1:
            return {"LoginType": 6, "Message": "Device trust verification required."}
        return {"Success": True, "AccessToken": token}

    monkeypatch.setattr(mywhoosh, "post", post)
    with pytest.raises(mywhoosh.ProviderError) as err:
        mywhoosh.login("user@example.invalid", secrets.token_urlsafe())
    assert err.value.code == "MYWHOOSH_DEVICE_VERIFICATION_REQUIRED"
    assert mywhoosh.login("user@example.invalid", secrets.token_urlsafe()) == token
    assert attempts[0]["DeviceId"] == attempts[1]["DeviceId"]
    assert attempts[0]["CorrelationId"] != attempts[1]["CorrelationId"]
    assert token not in capsys.readouterr().out


@pytest.mark.parametrize("valid", [True, False])
def test_app_login_pipe(monkeypatch, capsys, valid):
    from io import StringIO

    secret = secrets.token_urlsafe()
    token = secrets.token_urlsafe()
    request = {
        "schema_version": 1 if valid else 2,
        "email": "rider@example.invalid",
        "password": secret,
    }
    monkeypatch.setattr(cli.sys, "stdin", StringIO(json.dumps(request)))
    login = MagicMock(return_value=token)
    store = MagicMock()
    monkeypatch.setattr(mywhoosh, "login", login)
    monkeypatch.setattr(cli, "credential", store)
    status = cli.main(["auth", "login", "mywhoosh", "--stdin-json", "--json"])
    out = capsys.readouterr()
    assert not out.err and secret not in out.out and token not in out.out
    response = json.loads(out.out)
    if valid:
        assert status == 0 and response["data"]["connected"]
        store.assert_called_once_with("store", token)
    else:
        assert status == 1 and response["error"]["code"] == "INVALID_AUTH_INPUT"
        login.assert_not_called()
        store.assert_not_called()


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"  ",
        b"null",
        b"[]",
        b"{}",
        b'{"data":null}',
        b'{"data":[]}',
        b'{"data":{"results":[]}}',
        b'{"data":{"totalPages":0}}',
        b'{"data":{"results":null,"totalPages":1}}',
        b'{"data":{"results":[],"totalPages":"0"}}',
    ],
)
def test_empty_catalogue_is_connected(monkeypatch, capsys, raw):
    monkeypatch.setattr(cli, "credential", lambda *_: "session")
    monkeypatch.setattr(mywhoosh, "request", lambda *_: raw)
    assert cli.main(["auth", "status", "mywhoosh", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["connected"] is True
    assert cli.main(["activities", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["activities"] == []


@pytest.mark.parametrize(
    "raw",
    [
        b"truncated",
        b'{"success":false,"data":null}',
        b'{"message":"unauthorized"}',
        b'{"data":{"results":"invalid"}}',
    ],
)
def test_invalid_catalogue_is_not_connected(monkeypatch, raw):
    monkeypatch.setattr(mywhoosh, "request", lambda *_: raw)
    with pytest.raises(mywhoosh.ProviderError):
        mywhoosh.page("session", 1)


def test_wrapped_activity_bytes(monkeypatch):
    import gzip
    import io
    import zipfile

    raw = segment(activity_records())
    assert mywhoosh.activity_bytes(raw) == raw
    compressed = gzip.compress(raw)
    assert mywhoosh.activity_bytes(compressed) == raw
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("export/ride.FIT", raw)
    assert mywhoosh.activity_bytes(output.getvalue()) == raw
    monkeypatch.setattr(mywhoosh, "MAX_ACTIVITY_BYTES", len(raw) - 1)
    for payload in [compressed, output.getvalue()]:
        with pytest.raises(mywhoosh.InvalidFit, match="exceeds"):
            mywhoosh.activity_bytes(payload)


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        (b"", "empty"),
        (b"<Error>private</Error>", "HTML or XML"),
        (b'{"private":true}', "JSON-like"),
        (b"PK\x03\x04broken", "unpacked"),
    ],
)
def test_download_diagnostic_redacts_body(payload, reason):
    with pytest.raises(mywhoosh.InvalidFit, match=reason) as error:
        mywhoosh.activity_bytes(payload)
    assert "private" not in str(error.value)


def test_gpx_with_byte_order_mark_is_identified_without_retry(monkeypatch, tmp_path):
    payload = b'\xef\xbb\xbf<?xml version="1.0"?>\n<gpx version="1.1"></gpx>'
    monkeypatch.setattr(
        mywhoosh, "post", lambda *_: {"data": "https://example.invalid"}
    )
    request = MagicMock(return_value=payload)
    monkeypatch.setattr(mywhoosh, "request", request)
    result = mywhoosh.download(
        "token", mywhoosh.Ride("1", "ride", None, "f"), tmp_path / "ride.fit"
    )
    assert result == tmp_path / "ride.gpx"
    assert result.read_bytes() == payload
    request.assert_called_once()
    assert not (tmp_path / "ride.fit").exists()
