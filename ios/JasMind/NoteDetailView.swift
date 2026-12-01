import SwiftUI
import SwiftData

struct NoteDetailView: View {
    @Environment(\.modelContext) private var context
    @Environment(\.dismiss) private var dismiss
    @Environment(AppModel.self) private var model
    @Query(filter: #Predicate<Note> { $0.deletedAt == nil }) private var allNotes: [Note]
    let note: Note

    @State private var draft = ""
    @State private var confirmDelete = false
    @State private var deleted = false

    var body: some View {
        Form {
            Section {
                TextField("內容", text: $draft, axis: .vertical)
                    .lineLimit(5...)
            }
            Section {
                LabeledContent("建立", value: note.createdAt.formatted(date: .abbreviated, time: .shortened))
                if note.updatedAt > note.createdAt {
                    LabeledContent("修改", value: note.updatedAt.formatted(date: .abbreviated, time: .shortened))
                }
            }
            if let analysis = model.index.analysis[note.id] {
                Section {
                    LabeledContent("性質", value: Labels.kind(analysis.kind))
                    LabeledContent("重點") {
                        Text(analysis.gist).multilineTextAlignment(.trailing)
                    }
                    if let mood = analysis.mood {
                        LabeledContent("心情", value: mood.label)
                    }
                } header: {
                    HStack {
                        Text("AI 分析")
                        Spacer()
                        AIBadge(model: analysis.model)
                    }
                }
            }
            if let themes = model.index.themesByNote[note.id], !themes.isEmpty {
                Section("所屬主題") {
                    ForEach(themes) { theme in
                        NavigationLink(value: theme) {
                            Text(theme.title)
                        }
                    }
                }
            }
            if let related = model.index.related[note.id] {
                let notes = related.compactMap { id in allNotes.first { $0.id == id } }
                if !notes.isEmpty {
                    Section("相關筆記") {
                        ForEach(notes) { other in
                            NavigationLink(value: other) {
                                NoteRow(note: other, showDate: true)
                            }
                        }
                    }
                }
            }
            Section {
                Button("刪除這則", role: .destructive) { confirmDelete = true }
            }
        }
        .navigationTitle("想法")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear { draft = note.text }
        .onDisappear {
            if !deleted, NoteActions.update(note, text: draft, in: context) {
                model.scheduleSync(context)
            }
        }
        .confirmationDialog("刪除這則想法？", isPresented: $confirmDelete, titleVisibility: .visible) {
            Button("刪除", role: .destructive) {
                deleted = true
                NoteActions.delete(note, in: context)
                model.scheduleSync(context)
                dismiss()
            }
        }
    }
}
