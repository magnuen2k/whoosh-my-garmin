import SwiftUI

private struct Transfer: Decodable, Identifiable {
    let source: String
    let status: String
    let updated: String
    let destination_id: String?
    var id: String { source }
}

private struct History: Decodable { let transfers: [Transfer] }
private struct Receipt: Decodable { let status: String }

struct SyncHistoryView: View {
    @State private var transfers: [Transfer] = []
    @State private var selection: Transfer?
    @State private var profileID: String?
    @State private var profileName = ""
    @State private var confirming = false
    @State private var busy = false
    @State private var message = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Sync history").font(.title2.bold())
                Spacer()
                Button("Refresh") { Task { await refresh() } }
            }
            if transfers.isEmpty && !busy && message.isEmpty {
                Text("No recorded uploads.").foregroundStyle(.secondary)
            }
            List(transfers) { item in
                VStack(alignment: .leading, spacing: 5) {
                    Text(item.source).font(.headline).textSelection(.enabled)
                    Text("\(item.status.capitalized) · \(item.updated)").font(.caption)
                    if item.status == "unconfirmed" || (item.status == "synced" && item.destination_id != nil) {
                        HStack {
                            if let id = item.destination_id { Text("Garmin activity \(id)").font(.caption) }
                            Spacer()
                            Button("Re-sync…") {
                                Task { await review(item) }
                            }
                        }
                    }
                }.padding(.vertical, 4)
            }.frame(height: 240)
            if busy { ProgressView().controlSize(.small) }
            if !message.isEmpty { Text(message).textSelection(.enabled) }
        }
        .padding(18).frame(width: 460).disabled(busy)
        .task { await refresh() }
        .alert("Re-upload this activity?", isPresented: $confirming, presenting: selection) { item in
            Button("Cancel", role: .cancel) {}
            Button("Re-upload") { Task { await resync(item) } }
        } message: { item in
            Text((item.status == "unconfirmed" ? "Confirm this ride is absent from Garmin Connect." : "Confirm you deleted Garmin activity \(item.destination_id ?? "").")
                 + (profileID == nil ? " WhooshMyGarmin will re-upload the saved FIT." : " WhooshMyGarmin will rebuild the original ride using \(profileName) (\(profileID ?? ""))."))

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
                guard let id = profile.id else { message = "Select a device profile first."; return }
                profileID = id
                profileName = profile.product_name ?? "active profile"
            } catch { message = error.localizedDescription; return }
        }
        selection = item
        confirming = true
    }

    private func refresh() async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        do {
            transfers = try await Core.request(["history"], as: History.self).transfers
            message = ""
        } catch { message = error.localizedDescription }
    }

    private func resync(_ item: Transfer) async {
        guard !busy else { return }
        let confirmation: [String]
        if item.status == "unconfirmed" { confirmation = ["--confirmed-absent-at", item.updated] }
        else if let id = item.destination_id { confirmation = ["--deleted-garmin-id", id] }
        else { return }
        busy = true
        do {
            let expected = profileID.map { ["--expected-profile", $0] } ?? []
            let receipt = try await Core.request(["resync", item.source] + confirmation + expected, as: Receipt.self)
            message = receipt.status == "synced" ? "Uploaded to Garmin Connect." : "Garmin reported a duplicate."
        } catch { message = error.localizedDescription }
        do { transfers = try await Core.request(["history"], as: History.self).transfers }
        catch { message += " Could not refresh sync history." }
        busy = false
    }
}
