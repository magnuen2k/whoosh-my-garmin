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
    @State private var message = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Label("Garmin device profile", systemImage: "applewatch").font(.title2.bold())
            Text("Choose an original activity recorded on your Garmin device. If Garmin exported a ZIP, unzip it first.")
                .foregroundStyle(.secondary)
            Toggle("Include recording device serial number", isOn: $includeSerial)
            Toggle("Replace existing profile for this device", isOn: $replace)
            Button("Choose FIT file and import…") { picking = true }
                .buttonStyle(.borderedProminent)
            if importing { ProgressView("Importing profile…").controlSize(.small) }
            if !message.isEmpty { Text(message).textSelection(.enabled) }
        }
        .disabled(importing)
        .padding(22).frame(width: 410)
        .fileImporter(isPresented: $picking, allowedContentTypes: [.item]) { result in
            do {
                let selected = try result.get()
                guard selected.pathExtension.lowercased() == "fit" else {
                    message = "Choose a .fit file. Extract ZIP archives first."
                    return
                }
                importing = true
                message = ""
                Task {
                    defer { importing = false }
                    do {
                        _ = try await model.importProfile(from: selected, replace: replace, includeSerial: includeSerial)
                        openWindow(id: "profiles")
                        dismiss()
                    } catch { message = error.localizedDescription }
                }
            } catch let error as CocoaError where error.code == .userCancelled {
                return
            } catch { message = error.localizedDescription }
        }
    }
}

struct DeviceProfilesView: View {
    @ObservedObject var model: Dashboard
    @Environment(\.openWindow) private var openWindow
    @State private var loading = true
    @State private var errorMessage = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label("Saved profiles", systemImage: "applewatch").font(.title2.bold())
                Spacer()
                Menu("Use preset") {
                    ForEach(model.presets) { preset in
                        Button(preset.product_name) {
                            loading = true
                            Task {
                                defer { loading = false }
                                do {
                                    _ = try await Core.run(["device", "use-preset", preset.id])
                                    try await model.refreshProfile()
                                    errorMessage = ""
                                } catch { errorMessage = error.localizedDescription }
                            }
                        }
                    }
                }.disabled(loading || model.presets.isEmpty)
                Button("Import profile…") { openWindow(id: "profile-import") }
            }
            if loading {
                ProgressView().controlSize(.small)
            } else if model.profiles.isEmpty && errorMessage.isEmpty {
                Text("Choose a preset or import a Garmin FIT file to use your own device details.")
                    .foregroundStyle(.secondary)
            }
            if !model.profiles.isEmpty {
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        ForEach(model.profiles) { item in
                            VStack(alignment: .leading, spacing: 6) {
                                HStack {
                                    Text(item.displayName).font(.headline)
                                    Spacer()
                                    if item.active {
                                        Label("Active", systemImage: "checkmark.circle.fill").foregroundStyle(.green)
                                    } else {
                                        Button("Make active") {
                                            loading = true
                                            Task {
                                                defer { loading = false }
                                                do {
                                                    _ = try await model.activateProfile(item.id)
                                                    errorMessage = ""
                                                } catch { errorMessage = error.localizedDescription }
                                            }
                                        }.disabled(loading)
                                    }
                                }
                                if item.displayName != item.id { Text(item.id).foregroundStyle(.secondary) }
                                LabeledContent("Garmin product ID", value: String(item.product_id))
                                if let software = item.software_version {
                                    LabeledContent("Firmware", value: String(format: "%.2f", software))
                                }
                                if let hardware = item.hardware_version {
                                    LabeledContent("Hardware version", value: String(hardware))
                                }
                                LabeledContent("Serial number", value: item.serial_number == nil ? "Omitted" : "Stored (hidden)")
                            }.padding(12).background(.background, in: RoundedRectangle(cornerRadius: 8))
                        }
                    }
                }.frame(height: 280)
            }
            if !errorMessage.isEmpty { Text(errorMessage).textSelection(.enabled) }
        }.padding(20).frame(width: 420)
        .task {
            do { try await model.refreshProfile(); errorMessage = "" }
            catch { errorMessage = error.localizedDescription }
            loading = false
        }
    }
}
