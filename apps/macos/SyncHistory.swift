import SwiftUI

private struct Transfer: Decodable, Identifiable {
    let source: String
    let status: String
    let updated: String
    let destination_id: String?
    let message: String?
    var id: String { source }

    var canResync: Bool { status == "unconfirmed" || (status == "synced" && destination_id != nil) }
}

private struct History: Decodable { let transfers: [Transfer] }
private struct Receipt: Decodable { let status: String }

/// How each transfer state the core records looks in the list.
struct TransferStyle {
    let label: String
    let symbol: String
    let color: Color

    init(_ status: String) {
        switch status {
        case "synced": (label, symbol, color) = ("Uploaded", "checkmark.circle.fill", .green)
        case "duplicate": (label, symbol, color) = ("Already on Garmin", "equal.circle.fill", .secondary)
        case "unconfirmed": (label, symbol, color) = ("Needs checking", "questionmark.circle.fill", .orange)
        case "rejected": (label, symbol, color) = ("Rejected by Garmin", "xmark.octagon.fill", .red)
        case "failed_preparation": (label, symbol, color) = ("Couldn’t prepare", "exclamationmark.triangle.fill", .red)
        default: (label, symbol, color) = (status.replacingOccurrences(of: "_", with: " ").capitalized, "circle", .secondary)
        }
    }
}

private struct TransferRow: View {
    let item: Transfer
    let onResync: () -> Void

    var body: some View {
        let style = TransferStyle(item.status)
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: style.symbol)
                .foregroundStyle(style.color)
                .frame(width: 18)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(style.label).fontWeight(.semibold)
                    Text(Timestamp.display(item.updated) ?? "").foregroundStyle(.secondary)
                }
                Text(item.source + (item.destination_id.map { "  →  Garmin \($0)" } ?? ""))
                    .font(.caption.monospacedDigit())
                    .foregroundStyle(.secondary)
                    .textSelection(.enabled)
                if let message = item.message {
                    Text(message).font(.callout).fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 0)
            if item.canResync {
                Button("Re-sync…", action: onResync).controlSize(.small)
            }
        }
        .padding(.vertical, 6)
        .accessibilityElement(children: .combine)
    }
}

struct SyncHistoryView: View {
    @State private var transfers: [Transfer] = []
    @State private var loaded = false
    @State private var selection: Transfer?
    @State private var profileID: String?
    @State private var profileName = ""
    @State private var confirming = false
    @State private var busy = false
    @State private var message: Notice?

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.m) {
            HStack {
                Text("Uploads to Garmin Connect").font(.title3.weight(.semibold))
                Spacer()
                if busy { ProgressView().controlSize(.small) }
                Button { Task { await refresh() } } label: { Image(systemName: "arrow.clockwise") }
                    .buttonStyle(.borderless)
                    .help("Refresh")
                    .accessibilityLabel("Refresh")
            }
            List(transfers) { item in
                TransferRow(item: item) { Task { await review(item) } }
            }
            .listStyle(.inset)
            .clipShape(RoundedRectangle(cornerRadius: Theme.radius, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: Theme.radius, style: .continuous).strokeBorder(Theme.hairline))
            .overlay { if loaded && transfers.isEmpty { emptyState } }
            .frame(height: 320)
            if let message { NoticeBanner(notice: message) { self.message = nil } }
        }
        .padding(Theme.Space.xl)
        .frame(width: 500)
        .tint(Theme.accent)
        .disabled(busy)
        .task { await refresh() }
        .alert("Re-upload this activity?", isPresented: $confirming, presenting: selection) { item in
            Button("Cancel", role: .cancel) {}
            Button("Re-upload") { Task { await resync(item) } }
        } message: { item in
            Text((item.status == "unconfirmed" ? "Confirm this ride is absent from Garmin Connect." : "Confirm you deleted Garmin activity \(item.destination_id ?? "").")
                 + (profileID == nil ? " WhooshMyGarmin will re-upload the saved FIT." : " WhooshMyGarmin will rebuild the original ride using \(profileName) (\(profileID ?? ""))."))
        }
    }

    private var emptyState: some View {
        VStack(spacing: 6) {
            Image(systemName: "clock.arrow.circlepath").font(.title).foregroundStyle(.tertiary)
            Text("No uploads yet").fontWeight(.semibold)
            Text("Rides appear here after the first sync.").foregroundStyle(.secondary)
        }
    }

    private func review(_ item: Transfer) async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        profileID = nil
        if item.source.hasPrefix("mywhoosh-") {
            do {
                let profile = try await Core.run(["device", "show"])
                guard let id = profile.id else {
                    message = Notice(text: "Select a device profile first.", tone: .info)
                    return
                }
                profileID = id
                profileName = profile.product_name ?? "active profile"
            } catch { message = .error(error); return }
        }
        selection = item
        confirming = true
    }

    private func refresh() async {
        guard !busy else { return }
        busy = true
        defer { busy = false; loaded = true }
        do {
            transfers = try await Core.request(["history"], as: History.self).transfers
            message = nil
        } catch { message = .error(error) }
    }

    private func resync(_ item: Transfer) async {
        guard !busy else { return }
        let confirmation: [String]
        if item.status == "unconfirmed" { confirmation = ["--confirmed-absent-at", item.updated] }
        else if let id = item.destination_id { confirmation = ["--deleted-garmin-id", id] }
        else { return }
        busy = true
        defer { busy = false }
        do {
            let expected = profileID.map { ["--expected-profile", $0] } ?? []
            let receipt = try await Core.request(["resync", item.source] + confirmation + expected, as: Receipt.self)
            message = receipt.status == "synced"
                ? Notice(text: "Uploaded to Garmin Connect.", tone: .success)
                : Notice(text: "Garmin reported a duplicate.", tone: .info)
        } catch { message = .error(error) }
        do { transfers = try await Core.request(["history"], as: History.self).transfers }
        catch {
            let previous = message.map { $0.text + " " } ?? ""
            message = Notice(text: previous + "Could not refresh sync history.", tone: .error)
        }
    }
}
