import AVFoundation
import Combine
import Speech
import UIKit

// AVAudioEngine calls its tap off the main actor. This object owns one recording
// only. The tap passes buffers directly to Speech without writing an audio file.
private final class VoiceCapture {
    private let recognizer: SFSpeechRecognizer
    private let engine = AVAudioEngine()
    private let request = SFSpeechAudioBufferRecognitionRequest()
    private var task: SFSpeechRecognitionTask?
    private var tapping = false

    init(_ recognizer: SFSpeechRecognizer) {
        self.recognizer = recognizer
        request.requiresOnDeviceRecognition = true
        request.shouldReportPartialResults = true
        request.addsPunctuation = true
        request.taskHint = .dictation
    }

    func start(_ update: @escaping @MainActor (String?, Bool, Bool) -> Void) throws {
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard input.inputFormat(forBus: 0).channelCount > 0,
              format.sampleRate > 0, format.channelCount > 0 else { throw VoiceFailure.unavailable }

        task = recognizer.recognitionTask(with: request) { result, error in
            let text = result?.bestTranscription.formattedString
            let final = result?.isFinal == true
            let failed = error != nil
            Task { @MainActor in update(text, final, failed) }
        }
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { [request] buffer, _ in
            request.append(buffer)
        }
        tapping = true
        engine.prepare()
        try engine.start()
    }

    func finish() {
        guard tapping else { return }
        tapping = false
        engine.stop()
        engine.inputNode.removeTap(onBus: 0)
        request.endAudio()
    }

    func cancel() {
        finish()
        task?.cancel()
        task = nil
    }

    deinit { cancel() }
}

private enum VoiceFailure: Error {
    case unavailable
}

/// A transcript remains a draft. Neither this controller nor the speech
/// recognizer has access to the send action, the account, or the Drive queue.
@MainActor
final class ChatVoice: NSObject, ObservableObject, AVSpeechSynthesizerDelegate {
    @Published private(set) var isListening = false
    @Published private(set) var isRequesting = false
    @Published private(set) var speakingID: String?
    @Published var problem: String?

    private var capture: VoiceCapture?
    private var revision = UUID()
    private var receivedText = false
    private var deadline: Task<Void, Never>?
    private var speech: AVSpeechSynthesizer?
    private var sessionActive = false
    private var observers = Set<AnyCancellable>()

    override init() {
        super.init()
        let center = NotificationCenter.default
        center.publisher(for: UIApplication.didEnterBackgroundNotification)
            .merge(with: center.publisher(for: AVAudioSession.interruptionNotification)
                .filter { ($0.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt) == AVAudioSession.InterruptionType.began.rawValue })
            .merge(with: center.publisher(for: AVAudioSession.routeChangeNotification)
                .filter { ($0.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt) == AVAudioSession.RouteChangeReason.oldDeviceUnavailable.rawValue })
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in self?.stop() }
            .store(in: &observers)
    }

    private static func speechAllowed() async -> Bool {
        let status = SFSpeechRecognizer.authorizationStatus()
        if status != .notDetermined { return status == .authorized }
        return await withCheckedContinuation { completion in
            SFSpeechRecognizer.requestAuthorization { result in
                completion.resume(returning: result == .authorized)
            }
        }
    }

    func toggleListening(_ onText: @escaping (String) -> Void) {
        if isListening { finishDictation(); return }
        if isRequesting { stop(); return }
        stop()
        problem = nil
        let token = revision
        isRequesting = true
        Task { [weak self] in
            let authorized = await Self.speechAllowed()
            guard let self, self.revision == token else { return }
            guard authorized else {
                self.fail(wording("Allow Speech Recognition for DeskMemory in Settings.",
                                  "请在系统设置里允许 DeskMemory 使用语音识别。"))
                return
            }
            let locale = Locale(identifier: AppLanguage.current.speechIdentifier)
            guard let recognizer = SFSpeechRecognizer(locale: locale), recognizer.supportsOnDeviceRecognition,
                  recognizer.isAvailable else {
                self.fail(wording("On-device speech is unavailable. Try keyboard dictation.",
                                  "本机语音识别不可用，可尝试键盘听写。"))
                return
            }
            let microphone = await AVAudioApplication.requestRecordPermission()
            guard self.revision == token else { return }
            guard microphone else {
                self.fail(wording("Allow microphone access for DeskMemory in Settings.",
                                  "请在系统设置里允许 DeskMemory 使用麦克风。"))
                return
            }
            guard UIApplication.shared.applicationState != .background else { self.stop(); return }
            do {
                let audio = AVAudioSession.sharedInstance()
                try audio.setCategory(.record, mode: .measurement)
                try audio.setActive(true)
                self.sessionActive = true
                let input = VoiceCapture(recognizer)
                self.capture = input
                try input.start { [weak self] text, final, failed in
                    guard let self, token == self.revision else { return }
                    if let text, !text.isEmpty {
                        self.receivedText = true
                        onText(text)
                    }
                    guard token == self.revision, final || failed else { return }
                    if !self.receivedText {
                        self.problem = wording("No speech detected. Try again.", "没有听清，请重试。")
                    }
                    self.stop()
                }
                self.isRequesting = false
                self.isListening = true
                self.deadline = Task { [weak self] in
                    do { try await Task.sleep(for: .seconds(55)) } catch { return }
                    if self?.revision == token { self?.finishDictation() }
                }
            } catch {
                self.fail(wording("Couldn’t start the microphone. Try again.", "无法启动麦克风，请重试。"))
            }
        }
    }

    // End recording immediately, allowing only the recognition task time
    // to finish its last word. stop() invalidates any late partial results.
    private func finishDictation() {
        capture?.finish()
        releaseAudio()
        isListening = false
        isRequesting = true
        deadline?.cancel()
        let token = revision
        deadline = Task { [weak self] in
            do { try await Task.sleep(for: .milliseconds(1200)) } catch { return }
            guard let self, self.revision == token else { return }
            self.stop()
        }
    }

    func toggleSpeech(id: String, text: String) {
        let same = speakingID == id
        stop()
        problem = nil
        guard !same, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        let synth = AVSpeechSynthesizer()
        synth.delegate = self
        let utterance = AVSpeechUtterance(string: text)
        utterance.voice = AVSpeechSynthesisVoice(language: AppLanguage.current.speechIdentifier)
        do {
            let audio = AVAudioSession.sharedInstance()
            try audio.setCategory(.playback, mode: .spokenAudio, options: [.duckOthers])
            try audio.setActive(true)
            sessionActive = true
            speech = synth
            speakingID = id
            synth.speak(utterance)
        } catch {
            fail(wording("Can’t play audio right now.", "暂时无法播放声音。"))
        }
    }

    private func releaseAudio() {
        guard sessionActive else { return }
        sessionActive = false
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    private func fail(_ message: String) {
        problem = message
        stop()
    }

    func stop() {
        revision = UUID()
        deadline?.cancel()
        deadline = nil
        capture?.cancel()
        capture = nil
        speech?.delegate = nil
        speech?.stopSpeaking(at: .immediate)
        speech = nil
        releaseAudio()
        receivedText = false
        if isListening { isListening = false }
        if isRequesting { isRequesting = false }
        if speakingID != nil { speakingID = nil }
    }

    nonisolated func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        finished(synthesizer)
    }

    nonisolated func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) {
        finished(synthesizer)
    }

    private nonisolated func finished(_ synth: AVSpeechSynthesizer) {
        Task { @MainActor [weak self, weak synth] in
            guard let self, let synth, self.speech === synth else { return }
            self.speech = nil
            self.speakingID = nil
            self.releaseAudio()
        }
    }
}
