import Foundation
import SwiftData

@Model
final class Note {
    @Attribute(.unique) var id: UUID
    var text: String
    var createdAt: Date
    var updatedAt: Date
    var deletedAt: Date?
    var needsSync: Bool
    var source: String

    init(text: String, now: Date = .now, source: String = "app") {
        self.id = UUID()
        self.text = text
        self.createdAt = now
        self.updatedAt = now
        self.deletedAt = nil
        self.needsSync = true
        self.source = source
    }

    init(dto: NoteDTO) {
        self.id = dto.id
        self.text = dto.text
        self.createdAt = dto.createdAt
        self.updatedAt = dto.updatedAt
        self.deletedAt = dto.deletedAt
        self.needsSync = false
        self.source = dto.source
    }
}

enum NoteActions {
    @discardableResult
    static func create(_ text: String, in context: ModelContext, now: Date = .now, source: String = "app") -> Note? {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let note = Note(text: trimmed, now: now, source: source)
        context.insert(note)
        try? context.save()
        return note
    }

    @discardableResult
    static func update(_ note: Note, text: String, in context: ModelContext, now: Date = .now) -> Bool {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed != note.text, note.deletedAt == nil else { return false }
        note.text = trimmed
        note.updatedAt = now
        note.needsSync = true
        try? context.save()
        return true
    }

    static func delete(_ note: Note, in context: ModelContext, now: Date = .now) {
        guard note.deletedAt == nil else { return }
        note.deletedAt = now
        note.updatedAt = now
        note.needsSync = true
        try? context.save()
    }

    static func matches(_ note: Note, query: String) -> Bool {
        let terms = query.split(whereSeparator: \.isWhitespace)
        guard !terms.isEmpty else { return true }
        return terms.allSatisfy { note.text.localizedCaseInsensitiveContains($0) }
    }

    static func groupByDay(_ notes: [Note], calendar: Calendar = .current) -> [(day: Date, notes: [Note])] {
        let grouped = Dictionary(grouping: notes) { calendar.startOfDay(for: $0.createdAt) }
        return grouped.keys.sorted(by: >).map { day in
            (day, grouped[day]!.sorted { $0.createdAt > $1.createdAt })
        }
    }

    static func dayTitle(_ day: Date, now: Date = .now, calendar: Calendar = .current) -> String {
        if calendar.isDate(day, inSameDayAs: now) { return "今天" }
        if let yesterday = calendar.date(byAdding: .day, value: -1, to: now),
           calendar.isDate(day, inSameDayAs: yesterday) { return "昨天" }
        let f = DateFormatter()
        f.calendar = calendar
        f.timeZone = calendar.timeZone
        f.locale = Locale(identifier: "zh_TW")
        f.dateFormat = calendar.isDate(day, equalTo: now, toGranularity: .year) ? "M月d日 EEEE" : "yyyy年M月d日"
        return f.string(from: day)
    }
}
