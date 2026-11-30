"""Store the MyWhoosh token through an explicit OS-backed Git credential helper."""

import hashlib
import subprocess
import sys
from typing import Literal

from .mywhoosh import ProviderError
from .profiles import data_dir


def credential(
    action: Literal["store", "get", "erase"],
    token: str = "",
    *,
    provider: Literal["mywhoosh", "garmin", "garmin-mfa"] = "mywhoosh",
) -> str:
    helper = {"darwin": "osxkeychain", "win32": "wincred", "linux": "libsecret"}.get(
        sys.platform
    )
    if not helper:
        raise ProviderError(
            "CREDENTIAL_STORE_UNAVAILABLE",
            "No secure credential helper for this platform.",
        )
    scope = hashlib.sha256(str(data_dir().resolve()).encode()).hexdigest()
    namespace = (
        "fitpilot"
        if (data_dir() / "fitpilot.db").exists()
        or data_dir().name.lower() == "fitpilot"
        else "whooshmygarmin"
    )
    fields = f"protocol=https\nhost={namespace}-{provider}.invalid\nusername={scope}\n"
    if action == "store":
        if not token or not token.isascii() or not token.isprintable():
            raise ProviderError("INVALID_SESSION", "Invalid credential format.")
        fields += f"password={token}\n"
    try:
        result = subprocess.run(
            ["git", f"credential-{helper}", action],
            input=fields + "\n",
            text=True,
            capture_output=True,
            check=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        raise ProviderError(
            "CREDENTIAL_STORE_UNAVAILABLE",
            f"Unlock the OS credential store and check that git credential-{helper} is installed.",
        ) from None
    return next(
        (
            line.removeprefix("password=")
            for line in result.stdout.splitlines()
            if line.startswith("password=")
        ),
        "",
    )
