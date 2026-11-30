import SwiftUI

enum Platform: String, CaseIterable, Identifiable {
    case mywhoosh, garmin
    var id: Self { self }
    var title: String { self == .garmin ? "Garmin Connect" : "MyWhoosh" }
}

@main
struct WhooshMyGarminApp: App {
    private let dashboard = Dashboard()
    var body: some Scene {
        MenuBarExtra("WhooshMyGarmin", systemImage: "arrow.triangle.2.circlepath") {
            Panel(model: dashboard)
        }.menuBarExtraStyle(.window)
        Window("Sync history", id: "sync-history") {
            SyncHistoryView()
        }
        .windowResizability(.contentSize)
        Window("Device profiles", id: "profiles") {
            DeviceProfilesView(model: dashboard)
        }
        .windowResizability(.contentSize)
        Window("Import Garmin device profile", id: "profile-import") {
            ProfileImportView(model: dashboard)
        }
        .windowResizability(.contentSize)
    }
}

struct AccountsView: View {
    @Binding var platform: Platform
    @ObservedObject var model: Dashboard

    @State private var email = ""
    @State private var password = ""
    @State private var code = ""
    @State private var needsCode = false
    @State private var showSignIn = false
    @State private var busy = false
    @State private var message = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Picker("Account", selection: $platform) {
                ForEach(Platform.allCases) { Text($0.title).tag($0) }
            }.pickerStyle(.segmented)
            HStack {
                Image(systemName: model.statuses[platform] == "Connected" ? "checkmark.circle.fill" : "person.crop.circle")
                    .foregroundStyle(.secondary)
                Text(model.statuses[platform] ?? "Session status unknown").foregroundStyle(.secondary)
                Spacer()
                Button("Check connection") { check() }
            }
            Divider()
            if platform == .garmin && needsCode {
                SecureField("Garmin verification code", text: $code)
                HStack {
                    Button("Verify") { authenticate(verify: true) }.disabled(code.isEmpty)
                    Button("Back to sign in") { needsCode = false; code = ""; message = "" }
                }
            } else if showSignIn || !["Connected", "Session saved"].contains(model.statuses[platform] ?? "") {
                TextField("Email", text: $email).textContentType(.username)
                SecureField("Password", text: $password).textContentType(.password)
                Button("Sign in") { authenticate(verify: false) }
                    .buttonStyle(.borderedProminent)
                    .disabled(email.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || password.isEmpty)
            } else {
                Button("Sign in again") { showSignIn = true }
            }
            Divider()
            HStack {
                Button("Disconnect locally") {
                    perform {
                        _ = try await Core.run(["auth", "logout", platform.rawValue])
                        model.statuses[platform] = "Signed out"
                        if platform == .garmin { needsCode = false }
                        password = ""; code = ""
                    }
                }
            }
            if busy { ProgressView().controlSize(.small) }
            if !message.isEmpty { Text(message).textSelection(.enabled).fixedSize(horizontal: false, vertical: true) }
        }
        .textFieldStyle(.roundedBorder)
        .disabled(busy)
        .onChange(of: platform) { _ in
            email = ""; password = ""; code = ""; message = ""; showSignIn = false
        }
    }

    private func check() {
        perform {
            let reply = try await Core.run(["auth", "status", platform.rawValue])
            model.statuses[platform] = reply.connected == true ? "Connected" : "Signed out"
        }
    }

    private func authenticate(verify: Bool) {
        let fields = verify ? ["code": code] : ["email": email.trimmingCharacters(in: .whitespacesAndNewlines), "password": password]
        code = ""; password = ""
        perform {
            _ = try await Core.run(["auth", verify ? "verify" : "login", platform.rawValue], fields: fields)
            if platform == .garmin { needsCode = false }
            model.statuses[platform] = "Connected"
            showSignIn = false
        }
    }

    private func perform(_ action: @escaping @MainActor () async throws -> Void) {
        guard !busy else { return }
        busy = true; message = ""
        Task { @MainActor in
            defer { busy = false }
            do { try await action() }
            catch let error as CoreError {
                switch error.code {
                case "GARMIN_MFA_REQUIRED":
                    needsCode = true; message = "Enter the verification code from Garmin."
                case "MYWHOOSH_DEVICE_VERIFICATION_REQUIRED":
                    message = "Approve this sign-in using the email from MyWhoosh. Then enter your password and sign in again."
                default: message = error.message
                }
            } catch { message = error.localizedDescription }
        }
    }
}
