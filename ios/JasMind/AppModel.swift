import Foundation
import Observation
import SwiftData

enum SyncMerge {
    static func fetch(_ id: UUID, in context: ModelContext) -> Note? {
        let target = id
        var descriptor = FetchDescriptor<Note>(predicate: #Predicate { $0.id == target })
        descriptor.fetchLimit = 1
        return try? context.fetch(descriptor).first
    }

    static func apply(accepted: [String], changes: [NoteDTO], sent: [UUID: Date], in context: ModelContext) {
        for raw in accepted {
            guard let id = UUID(uuidString: raw), let note = fetch(id, in: context) else { continue }
            if note.updatedAt == sent[id] {
                note.needsSync = false
            }
        }
        for dto in changes {
            if let note = fetch(dto.id, in: context) {
                if note.needsSync && note.updatedAt > dto.updatedAt { continue }
                note.text = dto.text
                note.createdAt = dto.createdAt
                note.updatedAt = dto.updatedAt
                note.deletedAt = dto.deletedAt
                note.source = dto.source
                note.needsSync = false
            } else {
                context.insert(Note(dto: dto))
            }
        }
    }
}

struct KnowledgeIndex {
    var analysis: [UUID: Knowledge.Analysis] = [:]
    var themesByNote: [UUID: [Knowledge.Theme]] = [:]
    var related: [UUID: [UUID]] = [:]
    var themes: [String: Knowledge.Theme] = [:]

    init(_ knowledge: Knowledge? = nil) {
        guard let knowledge else { return }
        for a in knowledge.analyses { analysis[a.noteId] = a }
        for t in knowledge.themes {
            themes[t.id] = t
            for id in t.noteIds { themesByNote[id, default: []].append(t) }
        }
        for r in knowledge.related { related[r.noteId] = r.relatedIds }
    }
}

@Observable
@MainActor
final class AppModel {
    private(set) var config: PairingConfig?
    private(set) var knowledge: Knowledge?
    private(set) var index = KnowledgeIndex()
    var isSyncing = false
    var lastError: String?
    var serverInfo: ServerInfo?
    private(set) var lastSync: Date?
    var run: RunStatus?

    @ObservationIgnored private var pendingSync: Task<Void, Never>?
    @ObservationIgnored private var polling: Task<Void, Never>?
    @ObservationIgnored private let defaults = UserDefaults.standard

    init() {
        config = PairingConfig.load()
        let t = defaults.double(forKey: "lastSync")
        lastSync = t > 0 ? Date(timeIntervalSince1970: t) : nil
        setKnowledge(KnowledgeCache.load())
    }

    var isPaired: Bool { config != nil }

    private var cursor: Int {
        get { defaults.integer(forKey: "syncCursor") }
        set { defaults.set(newValue, forKey: "syncCursor") }
    }

    private var api: APIClient? { config.map { APIClient(config: $0) } }

    func pair(_ newConfig: PairingConfig, context: ModelContext) async {
        newConfig.save()
        config = newConfig
        cursor = 0
        setLastSync(nil)
        setKnowledge(nil)
        KnowledgeCache.clear()
        if let notes = try? context.fetch(FetchDescriptor<Note>()) {
            for note in notes { note.needsSync = true }
            try? context.save()
        }
        await refreshAll(context: context)
    }

    func unpair() {
        PairingConfig.clear()
        config = nil
        serverInfo = nil
        cursor = 0
        setLastSync(nil)
        run = nil
        setKnowledge(nil)
        KnowledgeCache.clear()
    }

    func scheduleSync(_ context: ModelContext) {
        guard isPaired else { return }
        pendingSync?.cancel()
        pendingSync = Task {
            try? await Task.sleep(for: .seconds(3))
            guard !Task.isCancelled else { return }
            await sync(context)
        }
    }

    func refreshAll(context: ModelContext) async {
        await sync(context)
        guard lastError == nil else { return }
        await refreshKnowledge()
        serverInfo = try? await api?.me()
    }

    func sync(_ context: ModelContext) async {
        guard let api, !isSyncing else { return }
        isSyncing = true
        defer { isSyncing = false }
        do {
            let dirty = (try? context.fetch(FetchDescriptor<Note>(predicate: #Predicate { $0.needsSync }))) ?? []
            var batches = stride(from: 0, to: dirty.count, by: 500).map { Array(dirty[$0..<min($0 + 500, dirty.count)]) }
            if batches.isEmpty { batches = [[]] }
            var newCursor = cursor
            for batch in batches {
                let sent = Dictionary(batch.map { ($0.id, $0.updatedAt) }, uniquingKeysWith: { a, _ in a })
                let response = try await api.sync(SyncRequest(since: cursor, changes: batch.map(NoteDTO.init)))
                SyncMerge.apply(accepted: response.accepted, changes: response.changes, sent: sent, in: context)
                try context.save()
                newCursor = max(newCursor, response.cursor)
            }
            cursor = newCursor
            setLastSync(.now)
            lastError = nil
        } catch {
            lastError = error.localizedDescription
        }
    }

    func refreshKnowledge() async {
        guard let api else { return }
        do {
            let k = try await api.knowledge()
            setKnowledge(k)
            KnowledgeCache.save(k)
        } catch {
            lastError = error.localizedDescription
        }
    }

    func organize(context: ModelContext) async {
        guard let api else { return }
        await sync(context)
        do {
            run = try await api.organize()
            startPolling()
        } catch {
            lastError = error.localizedDescription
        }
    }

    func resumePollingIfNeeded() {
        if run?.isActive == true { startPolling() }
    }

    private func startPolling() {
        polling?.cancel()
        polling = Task {
            while let current = run, current.isActive, !Task.isCancelled {
                try? await Task.sleep(for: .seconds(3))
                guard let api, let updated = try? await api.run(current.id) else { continue }
                run = updated
            }
            if !Task.isCancelled { await refreshKnowledge() }
        }
    }

    func removeNote(_ noteId: UUID, from theme: Knowledge.Theme) async {
        do {
            try await api?.removeNote(noteId, from: theme.id)
            await refreshKnowledge()
        } catch {
            lastError = error.localizedDescription
        }
    }

    func rename(_ theme: Knowledge.Theme, to title: String) async {
        let trimmed = title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        do {
            try await api?.rename(theme.id, title: String(trimmed.prefix(30)))
            await refreshKnowledge()
        } catch {
            lastError = error.localizedDescription
        }
    }

    func dismiss(_ insight: Knowledge.Insight) async {
        do {
            try await api?.dismiss(insight.id)
            if var k = knowledge {
                k.insights.removeAll { $0.id == insight.id }
                setKnowledge(k)
                KnowledgeCache.save(k)
            }
        } catch {
            lastError = error.localizedDescription
        }
    }

    private func setLastSync(_ date: Date?) {
        lastSync = date
        defaults.set(date?.timeIntervalSince1970 ?? 0, forKey: "lastSync")
    }

    private func setKnowledge(_ k: Knowledge?) {
        knowledge = k
        index = KnowledgeIndex(k)
    }
}

enum KnowledgeCache {
    private static var url: URL {
        URL.applicationSupportDirectory.appending(path: "knowledge.json")
    }

    static func load() -> Knowledge? {
        guard let data = try? Data(contentsOf: url) else { return nil }
        return try? APIClient.decoder.decode(Knowledge.self, from: data)
    }

    static func save(_ k: Knowledge) {
        guard let data = try? APIClient.encoder.encode(k) else { return }
        try? FileManager.default.createDirectory(at: URL.applicationSupportDirectory, withIntermediateDirectories: true)
        try? data.write(to: url, options: .atomic)
    }

    static func clear() {
        try? FileManager.default.removeItem(at: url)
    }
}
