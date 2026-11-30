import SwiftUI
import SwiftData

struct RootView: View {
    @Environment(\.modelContext) private var context
    @Query(filter: #Predicate<Note> { $0.deletedAt == nil }, sort: \Note.createdAt, order: .reverse)
    private var notes: [Note]

    @State private var draft = ""
    @State private var query = ""
    @FocusState private var composerFocused: Bool

    private var visible: [Note] {
        query.isEmpty ? notes : notes.filter { NoteActions.matches($0, query: query) }
    }

    var body: some View {
        NavigationStack {
            ScrollViewReader { proxy in
                List {
                    ForEach(NoteActions.groupByDay(visible), id: \.day) { group in
                        Section(NoteActions.dayTitle(group.day)) {
                            ForEach(group.notes) { note in
                                NavigationLink(value: note) {
                                    NoteRow(note: note)
                                }
                                .id(note.id)
                                .swipeActions {
                                    Button(role: .destructive) {
                                        NoteActions.delete(note, in: context)
                                    } label: {
                                        Label("刪除", systemImage: "trash")
                                    }
                                }
                            }
                        }
                    }
                }
                .listStyle(.insetGrouped)
                .overlay {
                    if notes.isEmpty {
                        ContentUnavailableView("想到什麼就寫", systemImage: "lightbulb",
                                               description: Text("不用分類，之後交給 AI 整理。"))
                    } else if visible.isEmpty {
                        ContentUnavailableView.search(text: query)
                    }
                }
                .scrollDismissesKeyboard(.interactively)
                .searchable(text: $query, prompt: "搜尋")
                .navigationTitle("JasMind")
                .navigationBarTitleDisplayMode(.inline)
                .navigationDestination(for: Note.self) { note in
                    NoteDetailView(note: note)
                }
                .safeAreaInset(edge: .bottom) {
                    composer { id in
                        withAnimation { proxy.scrollTo(id, anchor: .top) }
                    }
                }
            }
        }
        .task { composerFocused = true }
    }

    private func composer(onSend: @escaping (UUID) -> Void) -> some View {
        HStack(alignment: .bottom, spacing: 8) {
            TextField("想到什麼就寫…", text: $draft, axis: .vertical)
                .lineLimit(1...6)
                .focused($composerFocused)
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 18))
            Button {
                if let note = NoteActions.create(draft, in: context) {
                    draft = ""
                    query = ""
                    onSend(note.id)
                }
            } label: {
                Image(systemName: "arrow.up.circle.fill")
                    .font(.system(size: 32))
            }
            .disabled(draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            .accessibilityLabel("送出")
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(.bar)
    }
}

struct NoteRow: View {
    let note: Note

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(note.text)
                .lineLimit(4)
            Text(note.createdAt, format: .dateTime.hour().minute())
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        .padding(.vertical, 2)
    }
}
