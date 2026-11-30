import XCTest
import SwiftData
@testable import JasMind

@MainActor
final class NoteActionsTests: XCTestCase {
    private func makeContext() throws -> ModelContext {
        let container = try ModelContainer(for: Note.self, configurations: ModelConfiguration(isStoredInMemoryOnly: true))
        return ModelContext(container)
    }

    private var taipei: Calendar {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(identifier: "Asia/Taipei")!
        return c
    }

    private func date(_ s: String) -> Date {
        let f = ISO8601DateFormatter()
        return f.date(from: s)!
    }

    func testCreateTrimsAndRejectsEmpty() throws {
        let ctx = try makeContext()
        XCTAssertNil(NoteActions.create("   \n ", in: ctx))
        let note = try XCTUnwrap(NoteActions.create("  想法  ", in: ctx))
        XCTAssertEqual(note.text, "想法")
        XCTAssertTrue(note.needsSync)
        XCTAssertEqual(note.createdAt, note.updatedAt)
        XCTAssertEqual(try ctx.fetchCount(FetchDescriptor<Note>()), 1)
    }

    func testUpdateChangesTimestampOnlyWhenTextChanges() throws {
        let ctx = try makeContext()
        let t0 = date("2026-12-01T01:00:00Z")
        let note = try XCTUnwrap(NoteActions.create("a", in: ctx, now: t0))
        note.needsSync = false

        XCTAssertFalse(NoteActions.update(note, text: " a ", in: ctx, now: t0.addingTimeInterval(60)))
        XCTAssertEqual(note.updatedAt, t0)
        XCTAssertFalse(note.needsSync)

        XCTAssertFalse(NoteActions.update(note, text: "  ", in: ctx, now: t0.addingTimeInterval(60)))
        XCTAssertEqual(note.text, "a")

        XCTAssertTrue(NoteActions.update(note, text: "b", in: ctx, now: t0.addingTimeInterval(60)))
        XCTAssertEqual(note.text, "b")
        XCTAssertEqual(note.updatedAt, t0.addingTimeInterval(60))
        XCTAssertEqual(note.createdAt, t0)
        XCTAssertTrue(note.needsSync)
    }

    func testDeleteIsSoftAndBlocksUpdate() throws {
        let ctx = try makeContext()
        let note = try XCTUnwrap(NoteActions.create("a", in: ctx))
        NoteActions.delete(note, in: ctx)
        XCTAssertNotNil(note.deletedAt)
        XCTAssertEqual(try ctx.fetchCount(FetchDescriptor<Note>()), 1)
        XCTAssertFalse(NoteActions.update(note, text: "b", in: ctx))

        let live = try ctx.fetch(FetchDescriptor<Note>(predicate: #Predicate { $0.deletedAt == nil }))
        XCTAssertTrue(live.isEmpty)
    }

    func testSearchMatchesAllTermsCaseInsensitive() {
        let note = Note(text: "想做一個 iPhone App 記錄點子")
        XCTAssertTrue(NoteActions.matches(note, query: ""))
        XCTAssertTrue(NoteActions.matches(note, query: "iphone 點子"))
        XCTAssertFalse(NoteActions.matches(note, query: "iphone 心情"))
    }

    func testGroupByDayNewestFirst() {
        let cal = taipei
        let a = Note(text: "a", now: date("2026-11-30T15:00:00Z"))
        let b = Note(text: "b", now: date("2026-11-30T17:00:00Z"))
        let c = Note(text: "c", now: date("2026-12-01T02:00:00Z"))
        let groups = NoteActions.groupByDay([a, b, c], calendar: cal)
        XCTAssertEqual(groups.count, 2)
        XCTAssertEqual(groups[0].notes.map(\.text), ["c", "b"])
        XCTAssertEqual(groups[1].notes.map(\.text), ["a"])
    }

    func testDayTitle() {
        let cal = taipei
        let now = date("2026-12-01T04:00:00Z")
        XCTAssertEqual(NoteActions.dayTitle(cal.startOfDay(for: now), now: now, calendar: cal), "今天")
        XCTAssertEqual(NoteActions.dayTitle(date("2026-11-30T04:00:00Z"), now: now, calendar: cal), "昨天")
        XCTAssertEqual(NoteActions.dayTitle(date("2026-11-20T04:00:00Z"), now: now, calendar: cal), "11月20日 星期五")
        XCTAssertEqual(NoteActions.dayTitle(date("2025-03-02T04:00:00Z"), now: now, calendar: cal), "2025年3月2日")
    }
}
