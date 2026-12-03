# WhooshMyGarmin

WhooshMyGarmin syncs indoor rides from MyWhoosh to Garmin Connect using a Garmin device profile you choose. You can use it in two ways:

- **macOS menu bar app** — sign in, choose a device profile, and sync rides from the graphical interface. Follow the [macOS installation instructions](#one-command-install-on-macos).
- **Standalone core CLI** — run the same sync engine from a terminal on macOS, Windows, or Linux. You can also inspect and transform local activity files. Follow the [CLI setup](#use-the-core-cli).

## Use the core CLI

With uv installed, run these commands from the repository root. This installs only the Python core. The menu bar app is optional.

```sh
cd core
uv sync --locked --no-dev
uv run --no-sync whooshmygarmin --help
```

See [Synchronize to Garmin Connect](#synchronize-to-garmin-connect) for sign-in, device selection, and your first sync.

## One-command install on macOS

Run this in Terminal:

```sh
curl -fsSL https://raw.githubusercontent.com/magnuen2k/whoosh-my-garmin/HEAD/install.sh | /bin/bash
open "$HOME/Applications/WhooshMyGarmin.app"
```

The bootstrap clones the default branch, installs uv if needed, and builds WhooshMyGarmin for your Mac. If macOS prompts for Command Line Tools, finish Apple’s installation and rerun the command. To update, quit WhooshMyGarmin and rerun the same bootstrap. It fast-forwards its own checkout in `~/Library/Application Support/WhooshMyGarmin Installer/source`. [uv installer documentation](https://docs.astral.sh/uv/reference/installer/)

## Install from an existing checkout

Use macOS 13 or later with Apple's Command Line Tools (including a Swift toolchain that supports macOS 13) and uv. If needed, run `xcode-select --install` and finish the installation dialog. With Homebrew, install uv using `brew install uv`. The installer uses Python 3.12 through uv and may download it and the locked dependencies on first use.

Clone the project or unpack its source ZIP. In Terminal, change to the WhooshMyGarmin folder containing this README and run:

```sh
./scripts/whooshmygarmin install
./scripts/whooshmygarmin start
```

The installer builds for your Mac, installs a private copy of the core, and creates **~/Applications/WhooshMyGarmin.app**. You can also open it in Finder. Quit any previously running development build before starting the installed app. No administrator privileges are required.

### Update

After an active sync finishes, quit WhooshMyGarmin. From a clean Git checkout with a tracked upstream branch, run:

```sh
./scripts/whooshmygarmin update
./scripts/whooshmygarmin start
```

Update fast-forwards your current branch and installs a fresh build. For source ZIPs or local edits, run `./scripts/whooshmygarmin install` from the updated source instead. A failed build leaves the installed app available. Profiles, history and Keychain sessions use the same locations across versions.

The app link points into `~/Applications/.whooshmygarmin-builds/`. Keep the linked build and its Python runtime installed. Older build directories are retained and can be removed after quitting WhooshMyGarmin and verifying the update. Run `readlink "$HOME/Applications/WhooshMyGarmin.app"` to identify the current build.

### Using the menu bar app

Click the circular arrows in the menu bar. **Overview** shows accounts and the active Garmin device profile. Select an account to sign in or check its connection under **Settings**. Garmin MFA and MyWhoosh email approval work before you have recorded a ride. **Activities** lists recent rides or activities from either account.

Click the watch row or **Settings → Device profiles…** to browse saved profiles, inspect their metadata, or switch the active device. Choose **Use preset** to activate a watch or Edge bike computer immediately. Presets supply the Garmin manufacturer and product identity. Choose **Import profile…** for firmware and optional serial metadata from your own device. Click **Choose FIT file and import…** and select an original Garmin FIT file. The app activates the imported profile and opens the saved profiles list. Extract zipped Garmin exports first. Updating an existing profile or including the serial number requires selecting the corresponding checkbox. **Sync now** runs the core synchronization command for eligible MyWhoosh rides. **Automatic sync** starts off and runs every five minutes while WhooshMyGarmin is open once enabled. A failed run pauses automatic sync and shows the core error. The header tracks the last successful check initiated by the app.

For development, `uv sync --project core --locked` followed by `apps/macos/build.sh` builds an app in `apps/macos/build/` using the checkout’s editable Python environment.

## Try the inspector

From the project root, use Python 3.12 or newer and uv.

```sh
cd core
uv sync
uv run whooshmygarmin --version
uv run python tests/sample.py sample.fit
uv run whooshmygarmin fit inspect sample.fit
uv run whooshmygarmin fit inspect sample.fit --details
uv run whooshmygarmin fit inspect sample.fit --json
```

The default report describes the activity and recording device in words. It includes timer duration and distance when the session supplies them. Use `--details` for message counts or `--json` for labels alongside the original FIT IDs. WhooshMyGarmin prefers a model name recorded in the file, then tries a small set of verified Garmin product labels. An unidentified model is shown with its product ID. [Garmin FIT profile](https://github.com/garmin/fit-python-sdk/blob/7698bb8eb66cc4613966fea5c7ca329220fab2be/garmin_fit_sdk/profile.py)

The sample contains a synthetic recorder, an external sensor, and two cycling records. The generator creates a new file and refuses to overwrite an existing one. To inspect a real activity, pass the path to a private FIT file stored outside the checkout.

The command reads the file locally and checks its size, checksums and record boundaries. Serial numbers and individual measurements are excluded from the report. Session start times can be personal information. Inspection requires no credentials and stores no activity history. The core targets macOS, Windows and Linux.

## Download a MyWhoosh ride

From `core/`, sign in at the terminal and select a ride by its ID.

```sh
uv run whooshmygarmin auth login mywhoosh
uv run whooshmygarmin activities list --limit 10
uv run whooshmygarmin activities list --provider garmin --limit 10
uv run whooshmygarmin activities show RIDE_ID
uv run whooshmygarmin activities download RIDE_ID --output ride.fit
uv run whooshmygarmin fit inspect ride.fit
```

`auth status` verifies the saved session with MyWhoosh. `auth logout mywhoosh` removes it locally. The CLI saves only the access token through Git’s native credential helper: osxkeychain on macOS, wincred on Windows or libsecret on Linux. Install Git and the corresponding helper and unlock the OS credential store. A headless Linux session needs access to an unlocked Secret Service. Each WhooshMyGarmin data directory has a separate credential entry.

Login, listing, and download follow the unofficial MyWhoosh interface. Re-run login when the session expires. Downloads renew rejected signed links, validate the FIT activity and publish the original bytes to a new file. No ride is uploaded. Account behavior has been tested with mocked responses only. [Integration research](docs/integrations.md)

## Apply your Garmin profile locally

Run these commands from `core/` with paths to the original files.

```sh
uv run whooshmygarmin device import watch.fit --id my-watch
uv run whooshmygarmin device show
uv run whooshmygarmin fit transform ride.fit --output ride-garmin.fit
uv run whooshmygarmin fit validate ride-garmin.fit
uv run whooshmygarmin fit compare ride.fit ride-garmin.fit
```

The first imported profile becomes active. Use `device list`, `device select ID`, `device import FILE --id ID --replace`, or `device remove ID` to manage profiles across runs. Set `WHOOSHMYGARMIN_DATA_DIR` to override the local application data directory. To include the watch serial in transformed files, import with `--include-serial`. For an existing profile add `--replace`. This stores the serial in the local profile database and patches existing recording-device serial fields. Profile output masks it. Reimport with `--replace` and omit `--include-serial` to disable it. Each command supports `--json`.

The output is a new file. The transformer patches existing fixed-width creator fields in place in a memory copy, recalculates the file checksum and checks the resulting records. Its report includes the profile ID, changed fields and both file hashes. Layouts that require adding manufacturer or product fields are currently unsupported. Output publication requires a filesystem that supports hard links. The compare command checks corresponding data records in order and reports an indeterminate preservation result for incompatible layouts.

## MyWhoosh GPX rides

Sync detects GPX from the downloaded bytes and stores the original GPX alongside the prepared FIT. For a local conversion with your active device profile, run `uv run --project core whooshmygarmin fit transform ride.gpx --output ride.fit`. The original website export can be used directly. The FIT SDK is a runtime dependency for this conversion.

The converter supports MyWhoosh GPX 1.1 virtual cycling activities with one track segment. Each point becomes one FIT record in source order, including points sharing a timestamp. Time is converted to UTC, positions to FIT semicircles and elevation to the nearest 0.2 m. Power, heart rate, cadence and temperature are included when recorded and representable. Missing measurements remain absent. Unsupported point fields, fractional sample seconds or additional segments stop conversion before upload.

The MyWhoosh summaries use km for DistanceCovered, km/h for AverageSpeed, seconds for RideTime and kcal for Calories. FIT stores the converted values to its field precision, including whole kcal. One session and one lap describe the supplied segment. Elapsed time spans the samples and includes the final second if the source riding time counts it. Source metadata such as the route ID, event flag, activity name and aggregate Elevation stays in the original GPX. Every generated message is decoded and checked against its expected values before publication. Garmin training metrics depend on Garmin's own processing.

If you manually delete a previously synced ride from Garmin Connect, open **Activities → Sync history…**, locate the old Garmin activity ID, and select **Re-sync… → Re-upload**. For an entry marked **Needs checking**, check Garmin Connect first. If the ride is absent, use the same **Re-sync…** action and confirm the re-upload. For MyWhoosh rides, re-sync rebuilds from the saved original GPX or FIT using the currently active device profile. The confirmation names that profile. For manual file uploads, re-sync sends the saved FIT. Normal sync continues to skip completed rides.

## Synchronize to Garmin Connect

From `core/`, install WhooshMyGarmin and sign in. Use an active Garmin device profile and a saved MyWhoosh session.

```sh
uv sync
uv run whooshmygarmin auth login garmin
# If Garmin requests a verification code:
uv run whooshmygarmin auth verify garmin
uv run whooshmygarmin sync --dry-run
uv run whooshmygarmin sync
uv run whooshmygarmin history
```

Successful Garmin sign-in initializes the discovery start time. You can establish it earlier with `whooshmygarmin setup`. For one historical ride, use `whooshmygarmin sync --activity RIDE_ID`. To upload a local FIT activity exactly as supplied, use `whooshmygarmin upload FILE.fit`. Both upload paths change the configured Garmin account. The general `status` command reports saved sessions. Use `auth status garmin` to check the session online.

A confirmed receipt records the Garmin activity ID. An explicit duplicate is recorded and skipped. A timeout, interrupted process, or unclear receipt leaves an **unconfirmed** entry. WhooshMyGarmin holds that upload across restarts. If you locate the ride in Garmin Connect, run `whooshmygarmin reconcile SOURCE --garmin-id ID` using the source key from history. WhooshMyGarmin downloads the Garmin original and accepts an exact FIT checksum match. If Garmin changes the bytes or the activity cannot be found, the entry requires manual review. Use `whooshmygarmin retry SOURCE` for a definitive rejection. A preparation failure can be retried with `sync --activity RIDE_ID`.

WhooshMyGarmin retains original and prepared files in its local activities directory. Automatic cleanup and continuous scheduling are future work. Use a separate WhooshMyGarmin data directory for each account pair. End-to-end Garmin account behavior still needs live verification.

## Scope

The inspector supports single-segment FIT files. Unknown messages are counted by number. Missing or conflicting creator information appears as a warning. Inspection establishes structural integrity for the supported layout. Garmin import eligibility and physiological calculations require separate real-world verification.

MyWhoosh can continue sending rides to Strava independently. Users who also forward Garmin activities to Strava may see duplicate rides there.

WhooshMyGarmin is independent of MyWhoosh, Garmin, Zwift and other fitness platforms. Unofficial service interfaces may change without notice.

- [Build plan](docs/implementation-plan.md)
- [Architecture and CLI protocol](docs/architecture.md)
- [Integration research and licensing](docs/integrations.md)
- [Development and local verification](docs/development.md)

## Credits

Thanks to **cyberjunky** and the contributors to **python-garminconnect**. WhooshMyGarmin uses their library to authenticate with Garmin Connect and upload activities. [python-garminconnect on GitHub](https://github.com/cyberjunky/python-garminconnect)
