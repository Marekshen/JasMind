import SwiftUI
import SwiftData

@main
struct JasMindApp: App {
    var body: some Scene {
        WindowGroup {
            RootView()
        }
        .modelContainer(for: Note.self)
    }
}
