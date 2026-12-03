import SwiftUI

/// The sync status of each MyWhoosh ride, keyed by the core's transfer source ("mywhoosh-<ride id>").
private struct SyncStatuses: Decodable {
    struct Entry: Decodable {
        let source: String
        let status: String
    }
    let transfers: [Entry]

    func status(forRide id: String) -> String? {
        transfers.first { $0.source == "mywhoosh-" + id }?.status
    }
}

/// Recent rides or activities from one connected account, shown inside the menu bar panel.
/// MyWhoosh rides also show whether WhooshMyGarmin has uploaded them.
struct ActivityBrowser: View {
    private enum Phase {
        case loading
        case loaded([Activity])
        case failed(String)
    }

    private static let limit = 10
    private static let rowHeight: CGFloat = 46
    private static let maxListHeight: CGFloat = 240

    let openHistory: () -> Void
    @State private var platform = Platform.mywhoosh
    @State private var phase = Phase.loading
    @State private var statuses: SyncStatuses?
    @State private var statusError: String?
    @State private var reload = UUID()

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.m) {
            Picker("Account", selection: $platform) {
                ForEach(Platform.allCases) { Text($0.title).tag($0) }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            content
            if let statusError {
                NoticeBanner(notice: Notice(text: "Sync status unavailable. \(statusError)", tone: .error))
            }
            HStack {
                Button { reload = UUID() } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                Spacer()
                Button("Sync history…", action: openHistory)
            }
            .buttonStyle(.borderless)
        }
        .task(id: platform.rawValue + reload.uuidString) { await load() }
    }

    @ViewBuilder private var content: some View {
        switch phase {
        case .loading:
            HStack(spacing: Theme.Space.s) {
                ProgressView().controlSize(.small)
                Text("Loading \(platform.title)…")
            }
            .foregroundStyle(.secondary)
            .frame(height: Self.rowHeight)
        case .failed(let message):
            NoticeBanner(notice: Notice(text: message, tone: .error))
        case .loaded(let items) where items.isEmpty:
            Text(platform == .mywhoosh
                 ? "No rides yet. Finished MyWhoosh rides appear here."
                 : "No activities on Garmin Connect yet.")
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        case .loaded(let items):
            list(items)
        }
    }

    private func list(_ items: [Activity]) -> some View {
        ScrollView {
            VStack(spacing: 0) {
                ForEach(Array(items.enumerated()), id: \.element.id) { index, activity in
                    if index > 0 { Divider().padding(.leading, Theme.Space.m) }
                    row(activity)
                }
            }
        }
        .frame(height: min(CGFloat(items.count) * Self.rowHeight, Self.maxListHeight))
        .surface()
    }

    private func row(_ activity: Activity) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(activity.name).fontWeight(.medium).lineLimit(1)
            HStack(spacing: Theme.Space.s) {
                Text(Timestamp.display(activity.start_time) ?? "Date unknown")
                    .foregroundStyle(.secondary)
                Spacer(minLength: 0)
                if platform == .mywhoosh, let statuses {
                    syncBadge(statuses.status(forRide: activity.id))
                }
            }
            .font(.subheadline)
        }
        .frame(maxWidth: .infinity, minHeight: Self.rowHeight, alignment: .leading)
        .padding(.horizontal, Theme.Space.m)
    }

    @ViewBuilder private func syncBadge(_ status: String?) -> some View {
        if let status {
            let style = TransferStyle(status)
            badge(style.label, symbol: style.symbol, color: style.color)
        } else {
            badge("Not synced", symbol: "circle.dashed", color: .secondary)
                .help("Not uploaded yet. Rides from before your first sync are skipped.")
        }
    }

    private func badge(_ text: String, symbol: String, color: Color) -> some View {
        HStack(spacing: 4) {
            Image(systemName: symbol).foregroundStyle(color).accessibilityHidden(true)
            Text(text).foregroundStyle(.secondary).lineLimit(1)
        }
    }

    private func load() async {
        phase = .loading
        statusError = nil
        let provider = platform
        async let history = provider == .mywhoosh ? loadStatuses() : nil
        do {
            let reply = try await Core.run(["activities", "list", "--provider", provider.rawValue, "--limit", String(Self.limit)])
            guard !Task.isCancelled else { return }
            phase = .loaded(reply.activities ?? [])
        } catch {
            if !Task.isCancelled { phase = .failed(error.localizedDescription) }
        }
        let result = await history
        guard !Task.isCancelled else { return }
        statuses = result?.statuses
        statusError = result?.error
    }

    private func loadStatuses() async -> (statuses: SyncStatuses?, error: String?) {
        do { return (try await Core.request(["history"], as: SyncStatuses.self), nil) }
        catch { return (nil, error.localizedDescription) }
    }
}
