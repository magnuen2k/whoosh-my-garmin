import SwiftUI

private enum Tab: String, CaseIterable { case overview = "Overview", activities = "Activities", settings = "Settings" }

struct Panel: View {
    static let symbol = "arrow.triangle.2.circlepath"
    private static let statusRefresh: TimeInterval = 30

    @Environment(\.openWindow) private var openWindow
    @ObservedObject var model: Dashboard
    @State private var tab = Tab.overview
    @State private var platform = Platform.mywhoosh

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.l) {
            header
            tabBar
            switch tab {
            case .overview: overview
            case .activities: ActivityBrowser { open("sync-history") }
            case .settings:
                AccountsView(platform: $platform, model: model)
                Button { open("profiles") } label: { Label("Device profiles…", systemImage: "applewatch") }
            }
            if let notice = model.notice {
                NoticeBanner(notice: notice) { model.notice = nil }
            }
            footer
        }
        .padding(Theme.Space.l)
        .frame(width: Theme.panelWidth)
        .background(Color(nsColor: .windowBackgroundColor))
        .tint(Theme.accent)
        .animation(.easeOut(duration: 0.2), value: model.notice)
        .task { await model.refresh() }
    }

    private var header: some View {
        HStack(spacing: 10) {
            Image(systemName: Self.symbol)
                .font(.system(size: 14, weight: .bold))
                .foregroundStyle(.white)
                .frame(width: 30, height: 30)
                .background(Theme.accent, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 1) {
                Text("WhooshMyGarmin").font(.headline)
                syncStatus.font(.subheadline).foregroundStyle(.secondary)
            }
        }
    }

    @ViewBuilder private var syncStatus: some View {
        if model.running {
            Text("Syncing…")
        } else if model.syncFailed {
            Text("Last sync failed").foregroundStyle(.red)
        } else {
            TimelineView(.periodic(from: .now, by: Self.statusRefresh)) { context in
                Text(SyncSummary.text(lastUpload: model.lastUpload, lastCheck: model.lastCheck, now: context.date))
            }
        }
    }

    private var tabBar: some View {
        HStack(spacing: 2) {
            ForEach(Tab.allCases, id: \.self) { item in
                let selected = tab == item
                Button { tab = item } label: {
                    Text(item.rawValue)
                        .font(.callout.weight(.medium))
                        .padding(.horizontal, 12)
                        .padding(.vertical, 5)
                        .background(selected ? Color.primary.opacity(0.08) : .clear, in: Capsule())
                        .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .foregroundStyle(selected ? .primary : .secondary)
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
    }

    @ViewBuilder private var overview: some View {
        VStack(spacing: 0) {
            accountStep(.mywhoosh, position: .first)
            PipelineStep(
                symbol: "applewatch",
                title: model.profile ?? "Choose a device",
                status: StatusLabel(text: model.profile == nil ? "No device profile" : "Device profile",
                                    color: model.profile == nil ? Theme.muted : Theme.accent),
                position: .middle,
                flowing: model.running
            ) { open("profiles") }
            accountStep(.garmin, position: .last)
        }
        .surface()
        .animation(.easeOut(duration: 0.3), value: model.running)
        automaticSync
        syncButton
    }

    private func accountStep(_ item: Platform, position: PipelineStep.Position) -> PipelineStep {
        let state = model.statuses[item] ?? .unknown
        return PipelineStep(
            symbol: item.symbol,
            symbolColor: item.symbolColor,
            title: item.title,
            status: StatusLabel(text: state.label, color: state.color),
            position: position,
            flowing: model.running
        ) {
            platform = item
            tab = .settings
        }
    }

    private var automaticSync: some View {
        HStack {
            VStack(alignment: .leading, spacing: 1) {
                Text("Automatic sync").fontWeight(.semibold)
                Text(model.automatic ? "Every \(Int(Dashboard.syncInterval / 60)) minutes while open" : "Off")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
            Spacer()
            Toggle("Automatic sync", isOn: $model.automatic)
                .toggleStyle(.switch)
                .labelsHidden()
        }
        .padding(.horizontal, Theme.Space.xs)
    }

    private var syncButton: some View {
        Button { Task { await model.sync() } } label: {
            HStack(spacing: 6) {
                if model.running {
                    ProgressView().controlSize(.small).colorScheme(.dark)
                } else {
                    Image(systemName: Self.symbol)
                }
                Text(model.running ? "Syncing…" : "Sync now")
            }
        }
        .buttonStyle(PrimaryButtonStyle())
        .disabled(model.running)
    }

    private var footer: some View {
        VStack(spacing: Theme.Space.s) {
            Divider()
            HStack {
                Text("Version \(Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "dev")")
                Spacer()
                Button("Quit") { NSApp.terminate(nil) }
                    .buttonStyle(.plain)
                    .keyboardShortcut("q")
                    .disabled(model.running)
                    .help(model.running ? "Wait for the sync to finish" : "Quit WhooshMyGarmin")
            }
            .font(.caption)
            .foregroundStyle(.secondary)
        }
    }

    private func open(_ id: String) {
        openWindow(id: id)
        NSApp.activate(ignoringOtherApps: true)
    }
}

/// One stop on the MyWhoosh → device profile → Garmin Connect rail.
private struct PipelineStep: View {
    enum Position { case first, middle, last }

    private static let rowHeight: CGFloat = 54
    private static let nodeSize: CGFloat = 30

    let symbol: String
    var symbolColor: Color = .primary
    let title: String
    let status: StatusLabel
    let position: Position
    let flowing: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: Theme.Space.m) {
                node
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).fontWeight(.semibold).lineLimit(1)
                    status
                }
                Spacer(minLength: 0)
                Image(systemName: "chevron.right")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.tertiary)
                    .accessibilityHidden(true)
            }
            .padding(.horizontal, Theme.Space.m)
            .frame(height: Self.rowHeight)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private var node: some View {
        ZStack {
            VStack(spacing: 0) {
                segment(hidden: position == .first)
                Color.clear.frame(height: Self.nodeSize)
                segment(hidden: position == .last)
            }
            Image(systemName: symbol)
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(symbolColor)
                .frame(width: Self.nodeSize, height: Self.nodeSize)
                .background(Color.primary.opacity(0.06), in: Circle())
                .overlay(Circle().strokeBorder(flowing ? Theme.accent : Theme.hairline))
                .accessibilityHidden(true)
        }
        .frame(width: Self.nodeSize, height: Self.rowHeight)
    }

    private func segment(hidden: Bool) -> some View {
        Rectangle()
            .fill(hidden ? Color.clear : (flowing ? Theme.accent : Theme.rail))
            .frame(width: 1.5)
    }
}

/// The header's one-line summary, such as "Uploaded 2 hr. ago · checked 3 min. ago".
enum SyncSummary {
    private static let formatter: RelativeDateTimeFormatter = {
        let formatter = RelativeDateTimeFormatter()
        formatter.unitsStyle = .abbreviated
        return formatter
    }()

    static func text(lastUpload: Date?, lastCheck: Date?, now: Date) -> String {
        guard let lastCheck else { return "Not synced yet" }
        let checked = "checked " + relative(lastCheck, now: now)
        guard let lastUpload else { return checked.prefix(1).uppercased() + checked.dropFirst() }
        return "Uploaded \(relative(lastUpload, now: now)) · \(checked)"
    }

    private static func relative(_ date: Date, now: Date) -> String {
        now.timeIntervalSince(date) < 60 ? "just now" : formatter.localizedString(for: date, relativeTo: now)
    }
}
