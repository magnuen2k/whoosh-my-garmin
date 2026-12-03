import SwiftUI
import UniformTypeIdentifiers

struct ProfileImportView: View {
    @ObservedObject var model: Dashboard
    @State private var picking = false
    @Environment(\.openWindow) private var openWindow
    @Environment(\.dismiss) private var dismiss
    @State private var replace = false
    @State private var includeSerial = false
    @State private var importing = false
    @State private var message: Notice?

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.l) {
            VStack(alignment: .leading, spacing: 6) {
                Text("Import from your Garmin").font(.title3.weight(.semibold))
                Text("Choose an original activity recorded on your Garmin device. If Garmin exported a ZIP, unzip it first.")
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            VStack(alignment: .leading, spacing: Theme.Space.s) {
                Toggle("Include recording device serial number", isOn: $includeSerial)
                Toggle("Replace existing profile for this device", isOn: $replace)
            }
            if let message { NoticeBanner(notice: message) }
            HStack(spacing: Theme.Space.s) {
                if importing {
                    ProgressView().controlSize(.small)
                    Text("Importing profile…").foregroundStyle(.secondary)
                }
                Spacer()
                Button("Choose FIT file and import…") { picking = true }
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut(.defaultAction)
            }
        }
        .disabled(importing)
        .padding(Theme.Space.xl)
        .frame(width: 420)
        .tint(Theme.accent)
        .fileImporter(isPresented: $picking, allowedContentTypes: [.item]) { handle($0) }
    }

    private func handle(_ result: Result<URL, Error>) {
        do {
            let selected = try result.get()
            guard selected.pathExtension.lowercased() == "fit" else {
                message = Notice(text: "Choose a .fit file. Extract ZIP archives first.", tone: .error)
                return
            }
            importing = true
            message = nil
            Task {
                defer { importing = false }
                do {
                    _ = try await model.importProfile(from: selected, replace: replace, includeSerial: includeSerial)
                    openWindow(id: "profiles")
                    dismiss()
                } catch { message = .error(error) }
            }
        } catch let error as CocoaError where error.code == .userCancelled {
            return
        } catch { message = .error(error) }
    }
}

struct DeviceProfilesView: View {
    @ObservedObject var model: Dashboard
    @Environment(\.openWindow) private var openWindow
    @State private var loading = true
    @State private var errorMessage: Notice?

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.m) {
            HStack(spacing: Theme.Space.s) {
                Text("Saved profiles").font(.title3.weight(.semibold)).fixedSize()
                if loading { ProgressView().controlSize(.small) }
                Spacer()
                Menu("Use preset") {
                    ForEach(model.presets) { preset in
                        Button(preset.product_name) {
                            perform { _ = try await Core.run(["device", "use-preset", preset.id]); try await model.refreshProfile() }
                        }
                    }
                }
                .fixedSize()
                .disabled(loading || model.presets.isEmpty)
                Button("Import profile…") { openWindow(id: "profile-import") }
            }
            if model.profiles.isEmpty && !loading && errorMessage == nil {
                Text("Choose a preset or import a Garmin FIT file to use your own device details.")
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !model.profiles.isEmpty {
                ScrollView {
                    VStack(spacing: Theme.Space.s) {
                        ForEach(model.profiles) { item in
                            ProfileCard(item: item, busy: loading) {
                                perform { _ = try await model.activateProfile(item.id) }
                            }
                        }
                    }
                }
                .frame(height: 300)
            }
            if let errorMessage { NoticeBanner(notice: errorMessage) }
        }
        .padding(Theme.Space.xl)
        .frame(width: 440)
        .tint(Theme.accent)
        .task {
            do { try await model.refreshProfile(); errorMessage = nil }
            catch { errorMessage = .error(error) }
            loading = false
        }
    }

    private func perform(_ action: @escaping @MainActor () async throws -> Void) {
        loading = true
        Task { @MainActor in
            defer { loading = false }
            do { try await action(); errorMessage = nil }
            catch { errorMessage = .error(error) }
        }
    }
}

private struct ProfileCard: View {
    let item: Reply.Profile
    let busy: Bool
    let activate: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(item.displayName).font(.headline)
                    if item.displayName != item.id {
                        Text(item.id).font(.caption.monospaced()).foregroundStyle(.secondary)
                    }
                }
                Spacer()
                if item.active {
                    Label("Active", systemImage: "checkmark.circle.fill")
                        .font(.callout.weight(.medium))
                        .foregroundStyle(Theme.accent)
                } else {
                    Button("Make active", action: activate).controlSize(.small).disabled(busy)
                }
            }
            Grid(alignment: .leading, horizontalSpacing: Theme.Space.l, verticalSpacing: Theme.Space.xs) {
                GridRow { label("Garmin product ID"); value(String(item.product_id)) }
                if let software = item.software_version {
                    GridRow { label("Firmware"); value(String(format: "%.2f", software)) }
                }
                if let hardware = item.hardware_version {
                    GridRow { label("Hardware version"); value(String(hardware)) }
                }
                GridRow { label("Serial number"); value(item.serial_number == nil ? "Omitted" : "Stored (hidden)") }
            }
            .font(.callout)
        }
        .padding(Theme.Space.m)
        .frame(maxWidth: .infinity, alignment: .leading)
        .surface(highlighted: item.active)
    }

    private func label(_ text: String) -> some View { Text(text).foregroundStyle(.secondary) }
    private func value(_ text: String) -> some View { Text(text).monospacedDigit().textSelection(.enabled) }
}
