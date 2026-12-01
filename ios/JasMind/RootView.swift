import SwiftUI
import SwiftData

struct RootView: View {
    @Environment(\.modelContext) private var context
    @Environment(\.scenePhase) private var scenePhase
    @Environment(AppModel.self) private var model
    @Query(filter: #Predicate<Note> { $0.deletedAt == nil }, sort: \Note.createdAt, order: .reverse)
    private var notes: [Note]

    @State private var draft = ""
    @State private var query = ""
    @State private var showSettings = false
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
                                        model.scheduleSync(context)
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
                .refreshable { await model.refreshAll(context: context) }
                .toolbar {
                    ToolbarItem(placement: .topBarLeading) {
                        NavigationLink {
                            KnowledgeView()
                        } label: {
                            Image(systemName: "sparkles.rectangle.stack")
                        }
                        .accessibilityLabel("知識庫")
                    }
                    ToolbarItem(placement: .topBarTrailing) {
                        Button {
                            showSettings = true
                        } label: {
                            Image(systemName: model.lastError == nil ? "gearshape" : "exclamationmark.icloud")
                        }
                        .accessibilityLabel("設定")
                    }
                }
                .sheet(isPresented: $showSettings) { SettingsView() }
                .searchable(text: $query, prompt: "搜尋")
                .navigationTitle("JasMind")
                .navigationBarTitleDisplayMode(.inline)
                .navigationDestination(for: Note.self) { note in
                    NoteDetailView(note: note)
                }
                .navigationDestination(for: Knowledge.Theme.self) { theme in
                    ThemeDetailView(themeId: theme.id)
                }
                .safeAreaInset(edge: .bottom) {
                    composer { id in
                        withAnimation { proxy.scrollTo(id, anchor: .top) }
                    }
                }
            }
        }
        .task {
            composerFocused = true
            await model.refreshAll(context: context)
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                Task { await model.refreshAll(context: context) }
            }
        }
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
                    model.scheduleSync(context)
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
    var showDate = false

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(note.text)
                .lineLimit(4)
            Text(note.createdAt, format: showDate ? .dateTime.month().day().hour().minute() : .dateTime.hour().minute())
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        .padding(.vertical, 2)
    }
}
