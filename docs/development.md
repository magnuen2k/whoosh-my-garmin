# Development

Run these commands from the project root. The core requires Python 3.12+, matching the minimum declared by the Garmin Connect client. uv 0.13.10 was used for the first build. The runtime lockfile is in core. The development checks use the tool versions in the dev group in core/pyproject.toml.

```sh
cd core
uv sync
uv run ruff format --check .
uv run ruff check .
uv run basedpyright
uv run python -m pytest -q
uv build
```

CI runs the checks on Ubuntu, Windows and macOS and installs the wheel into a clean environment for a CLI smoke test. The core workflow only builds and tests.

## Manual verification

Create a synthetic sample with `uv run python tests/sample.py sample.fit`. Run `uv run whooshmygarmin fit inspect sample.fit --json`. The expected creator has manufacturer 1, synthetic product ID 4321 and software version 12.34. The report includes two devices and two records. These values come from the test generator.

For a private test, export an original activity from Garmin Connect and obtain an original MyWhoosh FIT file. Keep both outside the repository. Run the same inspect command separately for each. Compare the creator and firmware against the recording device and check the session start against the activity’s start in UTC. Redact private data before sharing reports. A successful inspection does not predict training metrics.

The development requirements include Garmin FIT SDK 21.222.0 as an independent test dependency. The SDK tests inspect an SDK-generated activity and check a decode/encode round trip with an unregistered native field. Pytest skips that module when the SDK is unavailable. A missing SDK therefore changes test coverage and should be reported.
