import SwiftUI
import SwiftData

@main
struct JasMindApp: App {
    @State private var model = AppModel()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(model)
        }
        .modelContainer(for: Note.self)
    }
}
