# WhooshMyGarmin implementation plan

The first user-visible milestone is inspecting a local FIT file with `whooshmygarmin fit inspect activity.fit --json`. A developer should be able to install the core, inspect a synthetic activity, identify its recording device, and get a useful error for a corrupt file. This workflow needs no accounts or network access after installation.

## Phase 1 — Foundation

1. **Package the core.** Create `core/pyproject.toml`, `src/whooshmygarmin` under `core/`, and a CLI entry point. Verify the supported Python range against the selected packages, commit the uv lockfile, and read the CLI version from installed package metadata. Test the installed wheel with `whooshmygarmin --help` and `whooshmygarmin --version`.
2. **Establish checks.** Configure pytest, Ruff, a type checker, and a package build. Run them locally and configure CI for Ubuntu, macOS, and Windows. Keep private activity files outside version control.
3. **Evaluate FIT preservation.** Use synthetic files containing interleaved record and device messages, an external sensor, developer data, and an unknown field. Include a truncated file and a bad CRC. Evaluate the SDK on inspection, integrity checks, and message ordering. Compare a no-edit decode/encode round trip against the original field values and order. Record library versions, results, and license terms in the architecture notes.
4. **Research the integrations.** Inspect the implementation and license at an identified revision of each reference project in specification section 7. Record how each discovers activities, obtains FIT files, persists authentication, and recognizes duplicates. Identify which behaviors are documented, observed in source, or still require testing with a real account. Review Garmin's official upload options before selecting a client.

Garmin's Python SDK exports a decoder and encoder. Its encoder example explicitly shows an unrecognized field being discarded. That makes a successful CRC check insufficient evidence of data preservation. Use the decoder as the first inspection candidate and test a targeted metadata patch if round-trip encoding loses fields. [SDK exports](https://github.com/garmin/fit-python-sdk/blob/main/garmin_fit_sdk/__init__.py) · [Encoder example](https://github.com/garmin/fit-python-sdk#encoder)

## Phase 2 — First local workflow

1. **Inspect and validate.** Read an activity and report its file type, creator metadata, message counts, and validation warnings. Test that JSON output parses on its own, serial numbers are masked, and invalid input produces a stable error and nonzero exit code.
2. **Import a device profile.** Cross-check file creator metadata against device information. Test with an external sensor listed before the creator and with conflicting metadata. Persist a reusable profile only when the creator can be identified reliably.
3. **Transform and compare.** Apply the profile to a separate output file. Validate its integrity and compare it with the input. Demonstrate that only the intended creator fields and required CRCs changed, including for inputs with unknown fields. Reject unsupported layouts safely. Verify the input checksum after both success and failure.

The Phase 2 acceptance test runs the whole workflow offline using a synthetic Garmin template and a synthetic cycling activity. A documented manual test can then repeat it on private FIT files stored outside the repository.

## After local FIT processing

Build MyWhoosh discovery and download first, followed by Garmin authentication and an explicitly requested upload. Add automated synchronization once local state can distinguish a confirmed upload from an ambiguous outcome. Test concurrent runs and interruption after remote acceptance before enabling automatic retries.

## First implementation checkpoint

The installable Python core, local inspection command, synthetic regression suite, CLI protocol, build configuration and CI workflow are in place. See the integration research for source-level findings and unresolved questions. The next local milestone is profile import and persistence, including a policy for incomplete or contradictory identities. Before writing transformed files, compare against independent SDK output and private representative exports.

The local profile and transformation milestone now includes persistent profile management, fixed-width creator metadata edits, validation and ordered record comparison. The synthetic workflow test covers these operations across CLI restarts. Representative private exports and Garmin import behavior still need verification. The next implementation phase is MyWhoosh discovery and download.
