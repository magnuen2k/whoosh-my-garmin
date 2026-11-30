import Foundation

struct Activity: Decodable, Identifiable {
    let id: String
    let name: String
    let start_time: String?
}

struct Reply: Decodable {
    struct Profile: Decodable, Identifiable {
        let id: String
        let active: Bool
        let product_name: String?
        let product_id: Int
        let software_version: Double?
        let hardware_version: Int?
        let serial_number: String?
        var displayName: String { product_name ?? id }
    }
    struct Preset: Decodable, Identifiable {
        let id: String
        let product_name: String
    }
    let presets: [Preset]?
    let profiles: [Profile]?
    let product_name: String?
    let id: String?
    let connected: Bool?
    let activities: [Activity]?
    let mywhoosh_session_saved: Bool?
    let garmin_session_saved: Bool?
}

struct CoreError: LocalizedError, Decodable {
    let code: String
    let message: String
    var errorDescription: String? { message }
}

private struct Envelope<Payload: Decodable>: Decodable {
    let schema_version: Int
    let status: String
    let data: Payload?
    let error: CoreError?
}

enum Core {
    static func run(_ arguments: [String], fields: [String: String] = [:]) async throws -> Reply {
        try await request(arguments, fields: fields, as: Reply.self)
    }

    static func request<T: Decodable>(_ arguments: [String], fields: [String: String] = [:], as: T.Type) async throws -> T {
        try await Task.detached {
            guard let resource = Bundle.main.url(forResource: "core-path", withExtension: nil),
                  let path = try? String(contentsOf: resource, encoding: .utf8),
                  FileManager.default.isExecutableFile(atPath: path) else {
                throw CoreError(code: "CORE_MISSING", message: "Run uv sync --project core and rebuild the macOS app.")
            }
            let process = Process()
            let output = Pipe()
            let input = Pipe()
            process.executableURL = URL(fileURLWithPath: path)
            process.arguments = arguments + ["--json"] + (fields.isEmpty ? [] : ["--stdin-json"])
            process.standardInput = input
            process.standardOutput = output
            process.standardError = FileHandle.nullDevice
            var body: [String: Any] = fields
            body["schema_version"] = 1
            let bytes = try JSONSerialization.data(withJSONObject: body)
            try process.run()
            defer { if process.isRunning { process.terminate() } }
            do {
                if !fields.isEmpty { try input.fileHandleForWriting.write(contentsOf: bytes) }
                try input.fileHandleForWriting.close()
            } catch {
                try? input.fileHandleForWriting.close()
                throw error
            }
            let data = output.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            guard let reply = try? JSONDecoder().decode(Envelope<T>.self, from: data),
                  reply.schema_version == 1 else {
                throw CoreError(code: "INVALID_REPLY", message: "WhooshMyGarmin core returned an unreadable response. Check the core installation.")
            }
            if let error = reply.error { throw error }
            guard process.terminationStatus == 0, reply.status == "success", let result = reply.data else {
                throw CoreError(code: "CORE_FAILED", message: "The core could not complete this request.")
            }
            return result
        }.value
    }
}
