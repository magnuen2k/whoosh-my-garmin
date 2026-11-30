import SwiftUI
import UniformTypeIdentifiers

private struct SyncResult: Decodable {
    struct Item: Decodable {
        let status: String
        let skipped: Bool?
    }
    let activities: [Item]
}

@MainActor
final class Dashboard: ObservableObject {
    @Published var statuses: [Platform: String] = [:]
    @Published private(set) var presets: [Reply.Preset] = []
    @Published private(set) var profiles: [Reply.Profile] = []
    var profile: String? { profiles.first(where: { $0.active })?.displayName }
    @Published var running = false
    @Published var notice = ""
    @Published var automatic: Bool {
        didSet {
            UserDefaults.standard.set(automatic, forKey: "automaticSync")
            schedule()
        }
    }
    @Published var lastCheck: Date?
    private var timer: Timer?

    init() {
        automatic = UserDefaults.standard.bool(forKey: "automaticSync")
        lastCheck = UserDefaults.standard.object(forKey: "lastSyncCheck") as? Date
        schedule()
    }

    private func schedule() {
        timer?.invalidate()
        guard automatic else { return }
        timer = Timer.scheduledTimer(withTimeInterval: 300, repeats: true) { [weak self] _ in
            Task { @MainActor in await self?.sync() }
        }
    }

    func refresh() async {
        do {
            let data = try await Core.run(["status"])
            for (platform, saved) in [(Platform.mywhoosh, data.mywhoosh_session_saved), (.garmin, data.garmin_session_saved)] {
                if saved != true { statuses[platform] = "Signed out" }
                else if statuses[platform] != "Connected" { statuses[platform] = "Session saved" }
            }
        } catch { notice = error.localizedDescription }
        do { try await refreshProfile() } catch { notice = error.localizedDescription }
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

    func sync() async {
        guard !running else { return }
        running = true
        defer { running = false }
        do {
            let result = try await Core.request(["sync"], as: SyncResult.self)
            let count = result.activities.filter { $0.status == "synced" && $0.skipped != true }.count
            notice = count == 0 ? "No new activities to upload." : "Uploaded \(count) activities."
            lastCheck = Date()
            UserDefaults.standard.set(lastCheck, forKey: "lastSyncCheck")
        } catch {
            notice = error.localizedDescription
            if automatic {
                automatic = false
                notice += " Automatic sync paused."
            }
        }
    }
}
