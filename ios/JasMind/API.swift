import Foundation

struct NoteDTO: Codable, Equatable {
    var id: UUID
    var text: String
    var createdAt: Date
    var updatedAt: Date
    var deletedAt: Date?
    var source: String
}

extension NoteDTO {
    init(_ note: Note) {
        self.init(id: note.id, text: note.text, createdAt: note.createdAt, updatedAt: note.updatedAt,
                  deletedAt: note.deletedAt, source: note.source)
    }
}

struct SyncRequest: Encodable {
    var since: Int
    var changes: [NoteDTO]
}

struct SyncResponse: Decodable {
    var cursor: Int
    var accepted: [String]
    var changes: [NoteDTO]
}

struct ServerInfo: Decodable {
    var user: String
    var serverVersion: String
    var engines: [String: String]
    var ollama: Bool
    var noteCount: Int
}

struct RunStatus: Decodable, Equatable {
    var id: String
    var kind: String
    var status: String
    var step: String?
    var startedAt: Date
    var finishedAt: Date?
    var notesProcessed: Int
    var themesChanged: Int
    var error: String?

    var isActive: Bool { status == "queued" || status == "running" }

    var stepTitle: String {
        switch step {
        case "embed": "計算語意向量"
        case "extract": "分析每則筆記"
        case "assign": "歸納主題"
        case "theme": "撰寫主題摘要"
        case "insight": "尋找關聯與洞察"
        default: status == "queued" ? "排隊中" : "整理中"
        }
    }
}

struct Knowledge: Codable {
    struct Theme: Codable, Identifiable, Hashable {
        var id: String
        var title: String
        var summary: String
        var model: String
        var updatedAt: Date
        var titleLocked: Bool
        var noteIds: [UUID]
    }

    struct Link: Codable, Hashable {
        var from: String
        var to: String
        var relation: String
        var noteIds: [UUID]
    }

    struct Insight: Codable, Identifiable, Hashable {
        var id: String
        var themeId: String?
        var kind: String
        var text: String
        var noteIds: [UUID]
        var model: String
        var createdAt: Date
    }

    struct Mood: Codable, Hashable {
        var label: String
        var valence: Int
    }

    struct Analysis: Codable, Hashable {
        var noteId: UUID
        var kind: String
        var gist: String
        var mood: Mood?
        var model: String
    }

    struct Related: Codable, Hashable {
        var noteId: UUID
        var relatedIds: [UUID]
    }

    struct LastRun: Codable, Hashable {
        var id: String
        var status: String
        var finishedAt: Date?
    }

    var generatedAt: Date
    var themes: [Theme]
    var links: [Link]
    var insights: [Insight]
    var analyses: [Analysis]
    var related: [Related]
    var lastRun: LastRun?
}

enum APIError: LocalizedError {
    case http(Int)
    case unreachable(String)

    var errorDescription: String? {
        switch self {
        case .http(401): "裝置未授權，請重新配對"
        case .http(403): "Cloudflare 拒絕連線，請重新配對"
        case .http(let code): "伺服器錯誤（\(code)）"
        case .unreachable(let message): "連不到家裡的電腦：\(message)"
        }
    }
}

struct APIClient {
    let config: PairingConfig
    var session: URLSession = .shared

    static let encoder: JSONEncoder = {
        let e = JSONEncoder()
        e.dateEncodingStrategy = .secondsSince1970
        return e
    }()

    static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.dateDecodingStrategy = .secondsSince1970
        return d
    }()

    func send<T: Decodable>(_ method: String, _ path: String, body: Data? = nil, timeout: TimeInterval = 30) async throws -> T {
        guard let url = URL(string: config.url + path) else { throw APIError.http(0) }
        var request = URLRequest(url: url, timeoutInterval: timeout)
        request.httpMethod = method
        request.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
        if !config.cfId.isEmpty {
            request.setValue(config.cfId, forHTTPHeaderField: "CF-Access-Client-Id")
            request.setValue(config.cfSecret, forHTTPHeaderField: "CF-Access-Client-Secret")
        }
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            throw APIError.unreachable(error.localizedDescription)
        }
        guard let http = response as? HTTPURLResponse else { throw APIError.http(0) }
        guard (200..<300).contains(http.statusCode) else { throw APIError.http(http.statusCode) }
        return try Self.decoder.decode(T.self, from: data)
    }

    func sync(_ body: SyncRequest) async throws -> SyncResponse {
        try await send("POST", "/v1/sync", body: Self.encoder.encode(body), timeout: 60)
    }

    func me() async throws -> ServerInfo {
        try await send("GET", "/v1/me")
    }

    func organize() async throws -> RunStatus {
        try await send("POST", "/v1/organize")
    }

    func run(_ id: String) async throws -> RunStatus {
        try await send("GET", "/v1/runs/\(id)")
    }

    func knowledge() async throws -> Knowledge {
        try await send("GET", "/v1/knowledge", timeout: 60)
    }

    func removeNote(_ noteId: UUID, from themeId: String) async throws {
        let body = try JSONSerialization.data(withJSONObject: ["action": "remove_note", "noteId": noteId.uuidString])
        let _: OK = try await send("POST", "/v1/themes/\(themeId)/feedback", body: body)
    }

    func rename(_ themeId: String, title: String) async throws {
        let body = try JSONSerialization.data(withJSONObject: ["action": "rename", "title": title])
        let _: OK = try await send("POST", "/v1/themes/\(themeId)/feedback", body: body)
    }

    func dismiss(_ insightId: String) async throws {
        let _: OK = try await send("POST", "/v1/insights/\(insightId)/dismiss")
    }

    private struct OK: Decodable {
        var ok: Bool
    }
}
