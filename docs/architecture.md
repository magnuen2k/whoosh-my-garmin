# Core architecture

The installed command and `python -m whooshmygarmin` call the same CLI. Python callers can import `inspect_file` from `whooshmygarmin.inspection` and pass a `pathlib.Path`. The library returns an inspection dataclass and never prints. The CLI handles formatting, error mapping and process exit status. The FIT parser and command formatting use the standard library. Installing the core also installs garminconnect for Garmin authentication and uploads.

## Reading a file

The reader takes a snapshot of one input file in memory, checks its declared length, header checksum when present, and full-file CRC. It processes local definitions in file order and advances across native and developer fields using their declared lengths. The inspection layer reads selected numeric scalars in their declared byte order. It counts unknown global messages and skips opaque payloads. Compressed timestamp headers are recognized for framing. Record timestamp reconstruction and individual measurements fall outside the summary.

The file_id message supplies the creator identity. The reader considers firmware only from device_info entries at index zero whose model and manufacturer or serial match the file identity. Conflicting identifiers suppress firmware. External sensors are counted in device_info totals. The public report excludes device serials. Garmin documents index zero as the recording device and uses other device entries to describe accessories. [FIT activity format](https://developer.garmin.com/fit/file-types/activity)

The local transformation engine patches typed creator fields at their original byte offsets in a memory copy. It preserves field definitions, record ordering, sensor payloads and, by default, source serials. It recalculates the trailing CRC, parses the result and publishes it using a temporary file and an exclusive hard link. The report ties source and output hashes to the selected profile. Profile selection and updates use SQLite transactions in the local application data directory. SQLite also stores the synchronization cutoff, preparation failures and upload journal. The core commits an unconfirmed row before calling Garmin. Concurrent processes see that claim and skip sending. A confirmed receipt completes it. MFA challenges and Garmin token JSON are separate OS credential entries scoped to the data directory.

## CLI protocol

`whooshmygarmin fit inspect FILE --json` writes one JSON object followed by a newline to stdout. On success it returns exit code 0 and includes `schema_version: 1`, `status: "success"` and `data`. Data includes the numeric file type, optional friendly label, creator, message counts, session summaries and warnings. Missing scalar values are null. Session start times use ISO 8601 in UTC when an absolute FIT timestamp is available.

A file operation failure returns exit code 1, status `error`, and an `error` object with `code`, `message` and `retryable`. Current codes are `FILE_READ_ERROR`, `INVALID_FIT` and `UNSUPPORTED_FIT`. Each requires a change of input, file access or reader support before retry. Human-readable errors and CLI usage errors go to stderr. Invalid command syntax returns 2.

The core version comes from package metadata generated from `core/pyproject.toml`. Protocol version 1 is independent of the package version. Future app bundles can report both their app version and their bundled core version. Component-specific tags such as `core-v0.1.0` can identify releases.
