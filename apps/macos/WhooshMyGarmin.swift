import SwiftUI

enum Platform: String, CaseIterable, Identifiable {
    case mywhoosh, garmin
    var id: Self { self }
    var title: String { self == .garmin ? "Garmin Connect" : "MyWhoosh" }
    var symbol: String { self == .garmin ? "triangle.fill" : "figure.outdoor.cycle" }
    var symbolColor: Color { self == .garmin ? .primary : .orange }
}

@main
struct WhooshMyGarminApp: App {
    @StateObject private var dashboard = Dashboard()
    var body: some Scene {
        MenuBarExtra {
            Panel(model: dashboard)
        } label: {
            MenuBarIcon(model: dashboard)
        }
        .menuBarExtraStyle(.window)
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

/// The menu bar symbol. It gains an exclamation mark when the last sync failed,
/// so a paused automatic sync is visible without opening the panel.
private struct MenuBarIcon: View {
    @ObservedObject var model: Dashboard

    var body: some View {
        Image(systemName: model.syncFailed ? "exclamationmark.arrow.triangle.2.circlepath" : Panel.symbol)
            .accessibilityLabel(model.syncFailed ? "WhooshMyGarmin, last sync failed" : "WhooshMyGarmin")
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
    @State private var message: Notice?

    private var state: SessionState { model.statuses[platform] ?? .unknown }

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.m) {
            Picker("Account", selection: $platform) {
                ForEach(Platform.allCases) { Text($0.title).tag($0) }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            HStack {
                StatusLabel(text: state.label, color: state.color)
                Spacer()
                if busy { ProgressView().controlSize(.small) }
                Button("Check connection") { check() }.buttonStyle(.borderless)
            }
            credentials
            if let message { NoticeBanner(notice: message) }
            Divider()
            Button("Sign out on this Mac", role: .destructive) { signOut() }
                .buttonStyle(.borderless)
                .foregroundStyle(.red)
                .help("Removes the saved session from this Mac only.")
        }
        .textFieldStyle(.roundedBorder)
        .disabled(busy)
        .onChange(of: platform) { _ in
            email = ""; password = ""; code = ""; message = nil; showSignIn = false
        }
    }

    @ViewBuilder private var credentials: some View {
        if platform == .garmin && needsCode {
            SecureField("Garmin verification code", text: $code)
            HStack {
                Button("Back") { needsCode = false; code = ""; message = nil }
                Spacer()
                Button("Verify") { authenticate(verify: true) }
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut(.defaultAction)
                    .disabled(code.isEmpty)
            }
        } else if showSignIn || !state.isSignedIn {
            TextField("Email", text: $email).textContentType(.username)
            SecureField("Password", text: $password).textContentType(.password)
            HStack {
                if state.isSignedIn { Button("Cancel") { showSignIn = false } }
                Spacer()
                Button("Sign in") { authenticate(verify: false) }
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut(.defaultAction)
                    .disabled(email.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || password.isEmpty)
            }
        } else {
            Button("Sign in again…") { showSignIn = true }
        }
    }

    private func check() {
        perform {
            let reply = try await Core.run(["auth", "status", platform.rawValue])
            model.statuses[platform] = reply.connected == true ? .connected : .signedOut
        }
    }

    private func signOut() {
        perform {
            _ = try await Core.run(["auth", "logout", platform.rawValue])
            model.statuses[platform] = .signedOut
            if platform == .garmin { needsCode = false }
            password = ""; code = ""
        }
    }

    private func authenticate(verify: Bool) {
        let fields = verify ? ["code": code] : ["email": email.trimmingCharacters(in: .whitespacesAndNewlines), "password": password]
        code = ""; password = ""
        perform {
            _ = try await Core.run(["auth", verify ? "verify" : "login", platform.rawValue], fields: fields)
            if platform == .garmin { needsCode = false }
            model.statuses[platform] = .connected
            showSignIn = false
        }
    }

    private func perform(_ action: @escaping @MainActor () async throws -> Void) {
        guard !busy else { return }
        busy = true; message = nil
        Task { @MainActor in
            defer { busy = false }
            do { try await action() }
            catch let error as CoreError {
                switch error.code {
                case "GARMIN_MFA_REQUIRED":
                    needsCode = true
                    message = Notice(text: "Enter the verification code from Garmin.", tone: .info)
                case "MYWHOOSH_DEVICE_VERIFICATION_REQUIRED":
                    message = Notice(text: "Approve this sign-in using the email from MyWhoosh. Then enter your password and sign in again.", tone: .info)
                default: message = .error(error)
                }
            } catch { message = .error(error) }
        }
    }
}
