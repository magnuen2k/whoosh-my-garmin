import SwiftUI

private enum Tab: String, CaseIterable { case overview = "Overview", activities = "Activities", settings = "Settings" }

struct Panel: View {
    @Environment(\.openWindow) private var openWindow
    @ObservedObject var model: Dashboard
    @State private var tab = Tab.overview
    @State private var platform = Platform.mywhoosh
    private let symbol = "arrow.triangle.2.circlepath"

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 9) {
                Image(systemName: symbol).font(.system(size: 17, weight: .semibold))
                    .foregroundStyle(.white).frame(width: 38, height: 38)
                    .background(Color(white: 0.15), in: RoundedRectangle(cornerRadius: 11))
                VStack(alignment: .leading, spacing: 1) {
                    Text("WhooshMyGarmin").font(.system(size: 23, weight: .semibold))
                    if let date = model.lastCheck {
                        HStack(spacing: 3) { Text("Last checked"); Text(date, style: .relative); Text("ago") }
                            .foregroundStyle(.secondary)
                    } else { Text("No sync run yet").foregroundStyle(.secondary) }
                }
                Spacer()
                Button { tab = .settings } label: { Image(systemName: "gearshape").font(.title3) }
                    .buttonStyle(.plain).help("Settings").accessibilityLabel("Settings")
            }
            HStack(spacing: 4) {
                ForEach(Tab.allCases, id: \.self) { item in
                    Button { tab = item } label: {
                        Text(item.rawValue).fontWeight(.medium).padding(.horizontal, 13).padding(.vertical, 7)
                            .background(tab == item ? Color.primary.opacity(0.055) : .clear, in: Capsule())
                    }.buttonStyle(.plain).foregroundStyle(tab == item ? .primary : .secondary)
                }
            }
            switch tab {
            case .overview: overview
            case .settings:
                AccountsView(platform: $platform, model: model)
                Button("Device profiles…") { openProfiles() }
            case .activities: ActivityBrowser()
            }
            if !model.notice.isEmpty {
                HStack(alignment: .top) {
                    Text(model.notice).font(.callout).fixedSize(horizontal: false, vertical: true)
                    Spacer()
                    Button { model.notice = "" } label: { Image(systemName: "xmark") }.buttonStyle(.plain).accessibilityLabel("Dismiss")
                }
            }
            Divider()
            HStack {
                Text("WhooshMyGarmin v" + (Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "dev"))
                Spacer()
                Button("Quit") { NSApp.terminate(nil) }.buttonStyle(.plain).disabled(model.running)
            }.font(.caption).foregroundStyle(.secondary)
        }.padding(14).frame(width: 350)
        .background(Color(nsColor: .windowBackgroundColor))
        .task { await model.refresh() }
    }

    private func openProfiles() {
        openWindow(id: "profiles")
        NSApp.activate(ignoringOtherApps: true)
    }

    @ViewBuilder private var overview: some View {
        VStack(spacing: 0) {
            ForEach(Platform.allCases) { item in
                if item == .garmin { Divider().padding(.horizontal, 12) }
                Button { platform = item; tab = .settings } label: {
                    HStack {
                        Image(systemName: item == .mywhoosh ? "figure.outdoor.cycle" : "triangle.fill")
                            .foregroundStyle(item == .mywhoosh ? Color.orange : .primary).frame(width: 23)
                        Text(item.title).fontWeight(.semibold)
                        Spacer()
                        let state = model.statuses[item]
                        Image(systemName: state == "Connected" ? "checkmark.circle" : state == "Session saved" ? "key.fill" : "circle.dashed")
                            .foregroundStyle(state == "Connected" ? Color.green : .secondary)
                            .accessibilityLabel(state ?? "Checking").help(state ?? "Checking")
                    }.padding(12).frame(height: 54).contentShape(Rectangle())
                }.buttonStyle(.plain)
            }
        }.background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
        VStack(alignment: .leading, spacing: 12) {
            Text("DEVICE PROFILE").font(.caption).foregroundStyle(.secondary)
            Button { openProfiles() } label: {
                HStack(alignment: .top, spacing: 10) {
                    Image(systemName: "applewatch").font(.title2)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(model.profile ?? "Device profiles…").fontWeight(.semibold)
                        Text(model.profile == nil ? "View or import a Garmin profile" : "View saved profiles").foregroundStyle(.secondary)
                    }
                }
            }.buttonStyle(.plain)
        }
        Divider()
        Toggle(isOn: $model.automatic) {
            VStack(alignment: .leading, spacing: 4) {
                Text("Automatic sync").fontWeight(.semibold)
                Text("Every 5 minutes").foregroundStyle(.secondary)
            }
        }.toggleStyle(.switch).tint(.green)
        Button { Task { await model.sync() } } label: {
            Label(model.running ? "Syncing…" : "Sync now", systemImage: symbol)
                .fontWeight(.semibold).frame(maxWidth: .infinity).padding(.vertical, 10)
                .background(Color.primary.opacity(0.07), in: RoundedRectangle(cornerRadius: 8))
        }.buttonStyle(.plain).disabled(model.running)
    }
}

private struct ActivityBrowser: View {
    @Environment(\.openWindow) private var openWindow
    @State private var platform = Platform.mywhoosh
    @State private var items: [Activity] = []
    @State private var status = ""
    @State private var reload = UUID()
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Picker("Account", selection: $platform) {
                ForEach(Platform.allCases) { Text($0.title).tag($0) }
            }.pickerStyle(.segmented)
            if !status.isEmpty { Text(status).foregroundStyle(.secondary) }
            if !items.isEmpty {
                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        ForEach(items) { activity in
                            VStack(alignment: .leading) {
                                Text(activity.name).fontWeight(.medium)
                                if let date = activity.start_time { Text(date).font(.caption).foregroundStyle(.secondary) }
                            }
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }.frame(maxHeight: 240)
            }
            HStack {
                Button("Refresh") { reload = UUID() }
                Spacer()
                Button("Sync history…") {
                    openWindow(id: "sync-history")
                    NSApp.activate(ignoringOtherApps: true)
                }
            }
        }.task(id: platform.rawValue + reload.uuidString) {
            items = []; status = "Loading activities…"
            do {
                let reply = try await Core.run(["activities", "list", "--provider", platform.rawValue, "--limit", "10"])
                guard !Task.isCancelled else { return }
                items = reply.activities ?? []
                status = items.isEmpty ? "No activities found." : ""
            } catch { if !Task.isCancelled { status = error.localizedDescription } }
        }
    }
}
