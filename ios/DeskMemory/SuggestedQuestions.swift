import SwiftUI

/// Only instantiated for an empty conversation. Keep the fixed prompt immediately
/// available and compute local suggestions once per change to the source data.
struct SuggestedQuestions: View {
    @EnvironmentObject private var connection: Connection
    @EnvironmentObject private var store: ChatStore
    let select: (String) -> Void

    private struct Key: Equatable {
        let mode: UUID
        let snapshot: Date?
        let language: AppLanguage
        let revision: UUID
    }
    @State private var result: (Key, [String])?

    var body: some View {
        let key = Key(mode: connection.modeID, snapshot: connection.snapshotDate,
                      language: AppLanguage.current, revision: store.suggestionRevision)
        let prompts = result?.0 == key ? (result?.1 ?? []) : [ChatSuggestions.today(language: key.language)]
        VStack(spacing: 10) {
            ForEach(Array(prompts.prefix(3).enumerated()), id: \.element) { index, question in
                Button { select(question) } label: {
                    HStack(spacing: 10) {
                        Image(systemName: index == 0 ? "clock.arrow.circlepath" : "sparkles")
                            .foregroundStyle(Paper.accent).frame(width: 18)
                        Text(question).font(.subheadline.weight(.medium)).multilineTextAlignment(.leading)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 0)
                        Image(systemName: "arrow.up.left").font(.footnote).foregroundStyle(Paper.muted)
                    }
                    .padding(.horizontal, 14).padding(.vertical, 12).frame(minHeight: 48)
                    .outlined(depth: 1.5)
                }
                .buttonStyle(.plain).accessibilityLabel(question)
                .accessibilityIdentifier("chat.suggestion.\(index)")
            }
        }
        .task(id: key) {
            let records = connection.chatContext.records
            let threads = store.threads
            let worker = Task.detached(priority: .utility) {
                ChatSuggestions.questions(records: records, threads: threads, language: key.language)
            }
            let questions = await withTaskCancellationHandler(operation: { await worker.value },
                                                              onCancel: { worker.cancel() })
            guard !Task.isCancelled, connection.modeID == key.mode else { return }
            result = (key, questions)
        }
    }
}
