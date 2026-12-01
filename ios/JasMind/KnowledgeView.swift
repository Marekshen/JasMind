import SwiftData
import SwiftUI

enum Labels {
    static func kind(_ kind: String) -> String {
        switch kind {
        case "idea": "點子"
        case "mood": "心情"
        case "todo": "待辦"
        case "question": "疑問"
        default: "紀錄"
        }
    }

    static func insight(_ kind: String) -> (String, String) {
        switch kind {
        case "duplicate": ("重複的想法", "square.on.square")
        case "contradiction": ("互相矛盾", "arrow.left.arrow.right")
        case "open_question": ("還沒有答案", "questionmark.bubble")
        case "extension": ("可以延伸", "arrow.up.forward")
        case "merge_suggestion": ("可以合併", "arrow.triangle.merge")
        default: ("洞察", "sparkles")
        }
    }
}

struct AIBadge: View {
    var model: String = ""

    var body: some View {
        Label(model.isEmpty ? "AI" : "AI · \(model)", systemImage: "sparkles")
            .font(.caption2.weight(.medium))
            .foregroundStyle(.purple)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(.purple.opacity(0.12), in: Capsule())
    }
}

struct KnowledgeView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.modelContext) private var context
    @Query(filter: #Predicate<Note> { $0.deletedAt == nil }, sort: \Note.createdAt, order: .reverse)
    private var notes: [Note]
    @State private var showSettings = false

    private var unorganized: [Note] {
        notes.filter { note in
            model.index.themesByNote[note.id] == nil && model.index.analysis[note.id]?.kind != "mood"
        }
    }

    var body: some View {
        List {
            organizeSection
            if let k = model.knowledge {
                if !k.insights.isEmpty {
                    Section("洞察") {
                        ForEach(k.insights) { insight in
                            InsightRow(insight: insight)
                                .swipeActions {
                                    Button("隱藏", systemImage: "eye.slash") {
                                        Task { await model.dismiss(insight) }
                                    }
                                }
                        }
                    }
                }
                Section("主題") {
                    if k.themes.isEmpty {
                        Text("還沒有主題。筆記多一點，再按一次整理。").foregroundStyle(.secondary)
                    }
                    ForEach(k.themes) { theme in
                        NavigationLink(value: theme) {
                            ThemeRow(theme: theme)
                        }
                    }
                }
            }
            if !unorganized.isEmpty {
                Section {
                    NavigationLink {
                        NoteListView(title: "尚未歸入主題", notes: unorganized)
                    } label: {
                        LabeledContent("尚未歸入主題", value: "\(unorganized.count) 則")
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("知識庫")
        .refreshable { await model.refreshAll(context: context) }
        .sheet(isPresented: $showSettings) { SettingsView() }
        .task {
            model.resumePollingIfNeeded()
            if model.isPaired { await model.refreshKnowledge() }
        }
    }

    @ViewBuilder
    private var organizeSection: some View {
        Section {
            if !model.isPaired {
                Button("配對家裡的電腦") { showSettings = true }
            } else if let run = model.run, run.isActive {
                HStack {
                    ProgressView()
                    VStack(alignment: .leading) {
                        Text(run.stepTitle)
                        Text("可以先離開，整理會在電腦上繼續").font(.caption).foregroundStyle(.secondary)
                    }
                    .padding(.leading, 8)
                }
            } else {
                Button {
                    Task { await model.organize(context: context) }
                } label: {
                    Label("立即整理", systemImage: "wand.and.stars")
                }
                .disabled(model.isSyncing)
            }
        } footer: {
            VStack(alignment: .leading, spacing: 4) {
                if let run = model.run, !run.isActive {
                    switch run.status {
                    case "done": Text("整理完成：處理 \(run.notesProcessed) 則筆記，更新 \(run.themesChanged) 個主題。")
                    case "deferred": Text("部分步驟延後（Claude 額度暫時用完），之後會自動補上。")
                    default: Text("整理失敗：\(run.error ?? "未知錯誤")")
                    }
                } else if let finished = model.knowledge?.lastRun?.finishedAt {
                    Text("上次整理：\(finished.formatted(.relative(presentation: .named)))，每天凌晨 2 點也會自動整理。")
                }
                if let error = model.lastError {
                    Text(error).foregroundStyle(.red)
                }
            }
        }
    }
}

struct ThemeRow: View {
    let theme: Knowledge.Theme

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(theme.title).font(.headline)
                Spacer()
                Text("\(theme.noteIds.count)").font(.subheadline).foregroundStyle(.secondary)
            }
            Text(theme.summary)
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .lineLimit(2)
        }
        .padding(.vertical, 2)
    }
}

struct InsightRow: View {
    let insight: Knowledge.Insight

    var body: some View {
        let (title, icon) = Labels.insight(insight.kind)
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Label(title, systemImage: icon).font(.subheadline.weight(.semibold))
                Spacer()
                AIBadge()
            }
            Text(insight.text).font(.subheadline)
        }
        .padding(.vertical, 2)
    }
}

struct ThemeDetailView: View {
    @Environment(AppModel.self) private var model
    @Query(filter: #Predicate<Note> { $0.deletedAt == nil }, sort: \Note.createdAt, order: .reverse)
    private var allNotes: [Note]
    let themeId: String

    @State private var renaming = false
    @State private var newTitle = ""

    private var theme: Knowledge.Theme? { model.index.themes[themeId] }

    var body: some View {
        if let theme {
            let ids = Set(theme.noteIds)
            let members = allNotes.filter { ids.contains($0.id) }
            let links = (model.knowledge?.links ?? []).filter { $0.from == themeId || $0.to == themeId }
            let insights = (model.knowledge?.insights ?? []).filter { $0.themeId == themeId }
            List {
                Section {
                    VStack(alignment: .leading, spacing: 8) {
                        AIBadge(model: theme.model)
                        Text(theme.summary)
                    }
                    .padding(.vertical, 4)
                }
                if !insights.isEmpty {
                    Section("洞察") {
                        ForEach(insights) { InsightRow(insight: $0) }
                    }
                }
                if !links.isEmpty {
                    Section("相關主題") {
                        ForEach(links, id: \.self) { link in
                            let otherId = link.from == themeId ? link.to : link.from
                            if let other = model.index.themes[otherId] {
                                NavigationLink(value: other) {
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(other.title)
                                        Text(link.relation).font(.caption).foregroundStyle(.secondary)
                                    }
                                }
                            }
                        }
                    }
                }
                Section {
                    ForEach(members) { note in
                        NavigationLink(value: note) {
                            NoteRow(note: note, showDate: true)
                        }
                        .swipeActions {
                            Button("移出主題", systemImage: "minus.circle") {
                                Task { await model.removeNote(note.id, from: theme) }
                            }
                            .tint(.orange)
                        }
                    }
                } header: {
                    Text("原始筆記 \(members.count) 則")
                } footer: {
                    Text("左滑可以把不屬於這個主題的筆記移出，AI 之後不會再放回來。")
                }
            }
            .listStyle(.insetGrouped)
            .navigationTitle(theme.title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                Button("重新命名", systemImage: "pencil") {
                    newTitle = theme.title
                    renaming = true
                }
            }
            .alert("主題名稱", isPresented: $renaming) {
                TextField("名稱", text: $newTitle)
                Button("取消", role: .cancel) {}
                Button("儲存") { Task { await model.rename(theme, to: newTitle) } }
            } message: {
                Text("改名後 AI 不會再更動這個名稱。")
            }
        } else {
            ContentUnavailableView("主題已不存在", systemImage: "questionmark.folder")
        }
    }
}

struct NoteListView: View {
    let title: String
    let notes: [Note]

    var body: some View {
        List(notes) { note in
            NavigationLink(value: note) {
                NoteRow(note: note, showDate: true)
            }
        }
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
    }
}
