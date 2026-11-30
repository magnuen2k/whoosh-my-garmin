# Desktop integration

The macOS development app in `macos/` uses the core executable from the checkout. See the [launch instructions](../README.md#test-the-macos-app).

Launch the WhooshMyGarmin executable with Foundation Process and argument arrays. Use the same application data directory on every launch. The resolved path scopes the credential entry, local MyWhoosh device identity and profile database.

For MyWhoosh login, collect the email and password in the app (use a secure password field). Start `auth login mywhoosh --stdin-json --json` and write one UTF-8 JSON object containing integer `schema_version` (1), string `email`, and string `password` into its stdin pipe. Close the write end to signal EOF. Keep credentials out of arguments, logs and app preferences.

Read the JSON result from stdout and capture stderr separately. Success reports `connected: true` after the core stores the access token. On `MYWHOOSH_DEVICE_VERIFICATION_REQUIRED`, show the email approval instructions and let the rider retry. Use `auth status mywhoosh --json` to verify a restored session and `auth logout mywhoosh --json` to disconnect locally. The app can discard the password when each login attempt finishes.

The current macOS backend requires Git’s osxkeychain helper. Before distribution, test Keychain access and session continuity with the signed app and its packaged core, and bundle or replace the helper so installing Git is unnecessary. [CLI protocol](../docs/architecture.md)

For Garmin, invoke `auth login garmin --stdin-json --json` with the same credential schema. On `GARMIN_MFA_REQUIRED`, collect the code and start `auth verify garmin --stdin-json --json` with `{"schema_version":1,"code":"<user input>"}`. The core holds the challenge in the OS credential store between processes. Use `sync --json` for one run and `history --json` for durable results. An error envelope can include partial run results in `data`. Show unconfirmed uploads as requiring review.
