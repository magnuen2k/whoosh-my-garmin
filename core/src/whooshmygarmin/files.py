"""Publish a complete local file without replacing existing paths."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def publish(output: Path, data: bytes | bytearray) -> None:
    temporary = NamedTemporaryFile(dir=output.parent, delete=False)
    stage = Path(temporary.name)
    try:
        with temporary:
            temporary.write(data)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.link(stage, output)
    finally:
        stage.unlink(missing_ok=True)
