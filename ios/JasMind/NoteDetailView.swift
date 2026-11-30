import SwiftUI
import SwiftData

struct NoteDetailView: View {
    @Environment(\.modelContext) private var context
    @Environment(\.dismiss) private var dismiss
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
            Section {
                Button("刪除這則", role: .destructive) { confirmDelete = true }
            }
        }
        .navigationTitle("想法")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear { draft = note.text }
        .onDisappear {
            if !deleted { NoteActions.update(note, text: draft, in: context) }
        }
        .confirmationDialog("刪除這則想法？", isPresented: $confirmDelete, titleVisibility: .visible) {
            Button("刪除", role: .destructive) {
                deleted = true
                NoteActions.delete(note, in: context)
                dismiss()
            }
        }
    }
}
