import SwiftData
import XCTest
@testable import JasMind

@MainActor
final class SyncTests: XCTestCase {
    private func makeContext() throws -> ModelContext {
        let container = try ModelContainer(for: Note.self, configurations: ModelConfiguration(isStoredInMemoryOnly: true))
        return ModelContext(container)
    }

    private func dto(_ id: UUID, _ text: String, updated: TimeInterval, deleted: TimeInterval? = nil) -> NoteDTO {
        NoteDTO(id: id, text: text, createdAt: Date(timeIntervalSince1970: 100),
                updatedAt: Date(timeIntervalSince1970: updated),
                deletedAt: deleted.map { Date(timeIntervalSince1970: $0) }, source: "app")
    }

    func testAcceptedClearsNeedsSyncOnlyIfUnchanged() throws {
        let context = try makeContext()
        let a = NoteActions.create("A", in: context, now: Date(timeIntervalSince1970: 100))!
        let b = NoteActions.create("B", in: context, now: Date(timeIntervalSince1970: 100))!
        let sent = [a.id: a.updatedAt, b.id: b.updatedAt]
        NoteActions.update(b, text: "B2", in: context, now: Date(timeIntervalSince1970: 200))
        SyncMerge.apply(accepted: [a.id.uuidString.lowercased(), b.id.uuidString.lowercased()], changes: [], sent: sent, in: context)
        XCTAssertFalse(a.needsSync)
        XCTAssertTrue(b.needsSync)
    }

    func testIncomingInsertsAndOverwrites() throws {
        let context = try makeContext()
        let local = NoteActions.create("舊", in: context, now: Date(timeIntervalSince1970: 100))!
        local.needsSync = false
        let newId = UUID()
        SyncMerge.apply(accepted: [], changes: [dto(local.id, "新", updated: 300), dto(newId, "別台", updated: 150)], sent: [:], in: context)
        XCTAssertEqual(local.text, "新")
        let inserted = SyncMerge.fetch(newId, in: context)
        XCTAssertEqual(inserted?.text, "別台")
        XCTAssertEqual(inserted?.needsSync, false)
    }

    func testLocalNewerPendingWins() throws {
        let context = try makeContext()
        let local = NoteActions.create("本機最新", in: context, now: Date(timeIntervalSince1970: 500))!
        SyncMerge.apply(accepted: [], changes: [dto(local.id, "伺服器舊版", updated: 300)], sent: [:], in: context)
        XCTAssertEqual(local.text, "本機最新")
        XCTAssertTrue(local.needsSync)
    }

    func testIncomingDelete() throws {
        let context = try makeContext()
        let local = NoteActions.create("要刪", in: context, now: Date(timeIntervalSince1970: 100))!
        local.needsSync = false
        SyncMerge.apply(accepted: [], changes: [dto(local.id, "要刪", updated: 200, deleted: 200)], sent: [:], in: context)
        XCTAssertNotNil(local.deletedAt)
    }

    func testPairingParse() {
        let json = #"{"v":1,"url":"https://jasmind.example.net","cfId":"a","cfSecret":"b","token":"t"}"#
        XCTAssertEqual(PairingConfig.parse(json)?.token, "t")
        XCTAssertNil(PairingConfig.parse(#"{"v":1,"url":"http://x","cfId":"","cfSecret":"","token":"t"}"#))
        XCTAssertNil(PairingConfig.parse("hello"))
    }

    func testKnowledgeDecodesServerPayload() throws {
        let json = """
        {"generatedAt": 1700000000.5,
         "themes": [{"id": "t1", "title": "咖啡", "summary": "你在想咖啡。", "model": "sonnet", "updatedAt": 1700000000,
                     "titleLocked": false, "noteIds": ["3f2504e0-4f89-11d3-9a0c-0305e82c3301"]}],
         "links": [], "insights": [{"id": "i1", "themeId": null, "kind": "extension", "text": "x", "noteIds": [],
                     "model": "sonnet", "createdAt": 1700000000}],
         "analyses": [{"noteId": "3f2504e0-4f89-11d3-9a0c-0305e82c3301", "kind": "idea", "gist": "g",
                       "mood": {"label": "開心", "valence": 1}, "model": "qwen"}],
         "related": [], "lastRun": {"id": "r", "status": "done", "finishedAt": null}}
        """
        let k = try APIClient.decoder.decode(Knowledge.self, from: Data(json.utf8))
        let index = KnowledgeIndex(k)
        let id = UUID(uuidString: "3F2504E0-4F89-11D3-9A0C-0305E82C3301")!
        XCTAssertEqual(index.themesByNote[id]?.first?.title, "咖啡")
        XCTAssertEqual(index.analysis[id]?.mood?.label, "開心")
    }
}
