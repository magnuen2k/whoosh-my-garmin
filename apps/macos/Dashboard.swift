import SwiftUI
import UniformTypeIdentifiers

private struct SyncResult: Decodable {
    struct Item: Decodable {
        let status: String
        let skipped: Bool?
    }
    let activities: [Item]
}

/// What the app knows about a saved sign-in for one platform.
enum SessionState: Equatable {
    case unknown, signedOut, saved, connected

    var isSignedIn: Bool { self == .saved || self == .connected }

    var label: String {
        switch self {
        case .unknown: "Status unknown"
        case .signedOut: "Not signed in"
        case .saved: "Signed in"
        case .connected: "Connected"
        }
    }

    var color: Color {
        switch self {
        case .unknown, .signedOut: Theme.muted
        case .saved: .green.opacity(0.55)
        case .connected: .green
        }
    }
}

@MainActor
final class Dashboard: ObservableObject {
    static let syncInterval: TimeInterval = 5 * 60

    @Published var statuses: [Platform: SessionState] = [:]
    @Published private(set) var presets: [Reply.Preset] = []
    @Published private(set) var profiles: [Reply.Profile] = []
    var profile: String? { profiles.first(where: { $0.active })?.displayName }
    @Published var running = false
    @Published var notice: Notice?
    @Published var automatic: Bool {
        didSet {
            UserDefaults.standard.set(automatic, forKey: "automaticSync")
            schedule()
        }
    }
    /// When the app last completed a sync run without an error.
    @Published private(set) var lastCheck: Date?
    /// When a sync run last uploaded at least one ride.
    @Published private(set) var lastUpload: Date?
    /// The most recent sync run failed. Drives the menu bar warning icon.
    @Published private(set) var syncFailed: Bool
    private var timer: Timer?

    init() {
        let defaults = UserDefaults.standard
        automatic = defaults.bool(forKey: "automaticSync")
        lastCheck = defaults.object(forKey: "lastSyncCheck") as? Date
        lastUpload = defaults.object(forKey: "lastUpload") as? Date
        syncFailed = defaults.bool(forKey: "lastSyncFailed")
        schedule()
    }

    private func schedule() {
        timer?.invalidate()
        guard automatic else { return }
        timer = Timer.scheduledTimer(withTimeInterval: Self.syncInterval, repeats: true) { [weak self] _ in
            Task { @MainActor in await self?.sync(manual: false) }
        }
    }

    func refresh() async {
        do {
            let data = try await Core.run(["status"])
            for (platform, saved) in [(Platform.mywhoosh, data.mywhoosh_session_saved), (.garmin, data.garmin_session_saved)] {
                if saved != true { statuses[platform] = .signedOut }
                else if statuses[platform] != .connected { statuses[platform] = .saved }
            }
        } catch { notice = .error(error) }
        do { try await refreshProfile() } catch { notice = .error(error) }
    }

    func refreshProfile() async throws {
        let reply = try await Core.run(["device", "list"])
        profiles = reply.profiles ?? []
        presets = reply.presets ?? []
    }

    func activateProfile(_ id: String) async throws -> String {
        let selected = try await Core.run(["device", "select", id])
        try await refreshProfile()
        return selected.product_name ?? id
    }

    func importProfile(from url: URL, replace: Bool, includeSerial: Bool) async throws -> String {
        // The picker grants access to the app. Give the subprocess a private local copy.
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false,
                                               attributes: [.posixPermissions: 0o700])
        defer { try? FileManager.default.removeItem(at: directory) }
        let staged = directory.appendingPathComponent("profile.fit")
        try await Task.detached {
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            let bytes = try Data(contentsOf: url)
            try bytes.write(to: staged, options: .atomic)
        }.value
        var args = ["device", "import", staged.path]
        if replace { args.append("--replace") }
        if includeSerial { args.append("--include-serial") }
        let imported = try await Core.run(args)
        guard let id = imported.id else {
            throw CoreError(code: "INVALID_REPLY", message: "The core returned no imported profile ID.")
        }
        return try await activateProfile(id)
    }

    /// Runs one sync. Automatic runs that find nothing new keep the last message on
    /// screen, so an upload or a failure is still there when the panel is opened.
    func sync(manual: Bool = true) async {
        guard !running else { return }
        running = true
        defer { running = false }
        do {
            let result = try await Core.request(["sync"], as: SyncResult.self)
            let count = result.activities.filter { $0.status == "synced" && $0.skipped != true }.count
            let finished = Date()
            record(failed: false)
            lastCheck = finished
            UserDefaults.standard.set(finished, forKey: "lastSyncCheck")
            if count > 0 {
                lastUpload = finished
                UserDefaults.standard.set(finished, forKey: "lastUpload")
                notice = Notice(text: "Uploaded \(count) \(count == 1 ? "ride" : "rides") to Garmin Connect.", tone: .success)
            } else if manual {
                notice = Notice(text: "No new rides to upload.", tone: .info)
            } else if notice?.tone == .error {
                notice = nil // The earlier failure no longer applies.
            }
        } catch {
            record(failed: true)
            let paused = automatic
            automatic = false
            notice = Notice(text: error.localizedDescription + (paused ? " Automatic sync paused." : ""), tone: .error)
        }
    }

    private func record(failed: Bool) {
        syncFailed = failed
        UserDefaults.standard.set(failed, forKey: "lastSyncFailed")
    }
}
