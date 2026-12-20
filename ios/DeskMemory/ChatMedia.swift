import SwiftUI
import AVFoundation
import CoreTransferable
import ImageIO
import Compression
import PDFKit
import PhotosUI
import UniformTypeIdentifiers
import Vision

/// A draft attachment stays on the device until the user actually sends a message.
/// The relay may consume only the stripped JPEG or extracted text, never the file URL.
struct ChatAttachment: Identifiable, Codable, Hashable, Sendable {
    static let maxCount = 4
    let id: UUID
    let name: String
    let mimeType: String
    let data: Data
    let text: String

    init(id: UUID = UUID(), name: String, mimeType: String, data: Data, text: String) {
        self.id = id
        self.name = name
        self.mimeType = mimeType
        self.data = data
        self.text = text
    }

    var preview: UIImage? { mimeType == "image/jpeg" ? UIImage(data: data) : nil }
}

enum ChatMediaPicker: Equatable { case file, photo, camera }

enum ChatMediaIssue: LocalizedError {
    case count, size, unsupported, unreadable, empty, lockedPDF, noCamera, denied
    var errorDescription: String? {
        switch self {
        case .count:
            return wording("Attach up to four items.", "一次最多添加 4 项。")
        case .size:
            return wording("Choose a photo under 32 MB or a document under 8 MB.", "图片请控制在 32 MB 内，文档在 8 MB 内。")
        case .unsupported:
            return wording("Choose a photo, PDF, DOCX, text, CSV or JSON file.", "请选择图片、PDF、DOCX、文本、CSV 或 JSON 文件。")
        case .unreadable:
            return wording("Can’t read this file. Download it and try again.", "无法读取文件，请先下载再重试。")
        case .empty:
            return wording("No readable text. Try a clearer photo.", "未读到文字，请换一张清晰照片。")
        case .lockedPDF:
            return wording("Choose an unlocked PDF.", "请选择未加密的 PDF。")
        case .noCamera:
            return wording("Camera unavailable. Choose a photo instead.", "相机不可用，请从相册选择。")
        case .denied:
            return wording("Allow camera access in iPhone Settings.", "请在 iPhone 设置中允许访问相机。")
        }
    }
}

enum ChatMedia {
    static let jpegLimit = 96_000
    static let textLimit = 12_000
    static let imageLimit = 32 * 1024 * 1024
    static let documentLimit = 8 * 1024 * 1024
    static let allowed: [UTType] = [.image, .pdf, .plainText, .json]
        + ["md", "markdown", "log", "csv", "tsv", "docx"].compactMap { UTType(filenameExtension: $0) }

    /// No controls, bidirectional overrides or parent paths in a file name displayed in chat.
    static func name(_ original: String) -> String {
        let component = original.replacingOccurrences(of: "\\", with: "/").split(separator: "/").last ?? ""
        let scalars = component.unicodeScalars.filter {
            !CharacterSet.controlCharacters.contains($0) && !CharacterSet.illegalCharacters.contains($0)
                && !CharacterSet.newlines.contains($0) && $0.properties.generalCategory != .format && $0 != ":"
        }
        let result = String(String.UnicodeScalarView(scalars)).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !result.isEmpty, result != ".", result != ".." else { return "Attachment" }
        return String(result.suffix(128))
    }

    static func excerpt(_ input: String, partial: Bool = false) -> String {
        let trimmed = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard partial || trimmed.utf8.count > textLimit else { return trimmed }
        let marker = wording("\n[Excerpt]", "\n[内容节选]")
        var result = ""
        var left = textLimit - marker.utf8.count
        for scalar in trimmed.unicodeScalars {
            left -= scalar.utf8.count
            if left < 0 { break }
            result.unicodeScalars.append(scalar)
        }
        return result + marker
    }

    /// Read a security-scoped URL only while the scope is valid. Bound the read even
    /// if a file provider changes its reported size after selection.
    static func read(_ url: URL, limit: Int) throws -> Data {
        guard url.isFileURL, url.host == nil || url.host == "" || url.host == "localhost" else {
            throw ChatMediaIssue.unreadable
        }
        let access = url.startAccessingSecurityScopedResource()
        defer { if access { url.stopAccessingSecurityScopedResource() } }
        let attributes = try url.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey])
        guard attributes.isRegularFile == true, attributes.isSymbolicLink != true else { throw ChatMediaIssue.unreadable }
        if let bytes = attributes.fileSize, bytes > limit { throw ChatMediaIssue.size }
        let stream = try FileHandle(forReadingFrom: url)
        defer { try? stream.close() }
        var data = Data()
        while data.count <= limit {
            try Task.checkCancellation()
            guard let chunk = try stream.read(upToCount: min(128 * 1024, limit + 1 - data.count)),
                  !chunk.isEmpty else { break }
            data.append(chunk)
        }
        if data.count > limit { throw ChatMediaIssue.size }
        guard !data.isEmpty, attributes.fileSize == nil || attributes.fileSize == data.count else {
            throw ChatMediaIssue.unreadable
        }
        return data
    }

    /// Nonisolated async helpers keep file I/O, PDF extraction, image encoding and
    /// on-device OCR off the main actor. At most one input is prepared at a time.
    static func file(_ url: URL) async throws -> ChatAttachment {
        let ext = url.pathExtension.lowercased()
        let image = UTType(filenameExtension: ext)?.conforms(to: .image) == true
        let raw = try read(url, limit: image ? imageLimit : documentLimit)
        try Task.checkCancellation()
        if image { return try prepareImage(thumbnail(raw), name: url.deletingPathExtension().lastPathComponent + ".jpg") }
        let text: String
        let type: String
        switch ext {
        case "docx":
            text = try ChatWordText.extract(raw)
            type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        case "pdf":
            text = try pdfText(raw)
            type = "application/pdf"
        case "txt", "md", "markdown", "log", "csv", "tsv", "json", "text":
            let encoding: String.Encoding = raw.starts(with: [0xff, 0xfe]) || raw.starts(with: [0xfe, 0xff]) ? .utf16 : .utf8
            guard let value = String(data: raw, encoding: encoding), !value.contains("\u{0}") else {
                throw ChatMediaIssue.unsupported
            }
            text = excerpt(value.trimmingCharacters(in: CharacterSet(charactersIn: "\u{feff}")))
            type = ["json":"application/json", "md":"text/markdown", "markdown":"text/markdown",
                    "csv":"text/csv", "tsv":"text/tab-separated-values"][ext] ?? "text/plain"
        default: throw ChatMediaIssue.unsupported
        }
        guard !text.isEmpty else { throw ChatMediaIssue.empty }
        return ChatAttachment(name: name(url.lastPathComponent), mimeType: type, data: raw, text: text)
    }

    static func photo(_ data: Data) async throws -> ChatAttachment {
        try prepareImage(thumbnail(data), name: "Photo.jpg")
    }

    static func camera(_ image: UIImage) async throws -> ChatAttachment {
        try prepareImage(resized(image, to: 1800), name: "Camera.jpg")
    }

    private static func pdfText(_ data: Data) throws -> String {
        guard let document = PDFDocument(data: data) else { throw ChatMediaIssue.unreadable }
        guard !document.isLocked, document.allowsCopying else { throw ChatMediaIssue.lockedPDF }
        var text = ""
        var scans = 0
        var partial = false
        for index in 0..<document.pageCount {
            try Task.checkCancellation()
            if index >= 24 || text.utf8.count >= textLimit { partial = true; break }
            guard let page = document.page(at: index) else { partial = true; continue }
            var words = page.string?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if words.isEmpty {
                guard scans < 3 else { partial = true; continue }
                scans += 1
                words = autoreleasepool {
                    let size = page.bounds(for: .cropBox).size
                    guard size.width.isFinite, size.height.isFinite, size.width > 0, size.height > 0 else { return "" }
                    let ratio = 1200 / max(size.width, size.height)
                    let target = CGSize(width: max(1, size.width * ratio), height: max(1, size.height * ratio))
                    guard let image = page.thumbnail(of: target, for: .cropBox).cgImage else { return "" }
                    return recognize(image)
                }
                if words.isEmpty { partial = true }
            }
            if !words.isEmpty { text += (text.isEmpty ? "" : "\n") + words }
        }
        guard !text.isEmpty else { throw ChatMediaIssue.empty }
        return excerpt(text, partial: partial)
    }

    static func thumbnail(_ raw: Data) throws -> UIImage {
        guard raw.count <= imageLimit else { throw ChatMediaIssue.size }
        guard let source = CGImageSourceCreateWithData(raw as CFData, [kCGImageSourceShouldCache: false] as CFDictionary),
              let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
              let width = props[kCGImagePropertyPixelWidth] as? Int,
              let height = props[kCGImagePropertyPixelHeight] as? Int, width > 0, height > 0 else {
            throw ChatMediaIssue.unreadable
        }
        guard width <= 32000, height <= 32000, width * height <= 100_000_000 else { throw ChatMediaIssue.size }
        let options: [CFString: Any] = [
            kCGImageSourceShouldCacheImmediately: true, kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true, kCGImageSourceThumbnailMaxPixelSize: 1800
        ]
        guard let thumbnail = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
        else { throw ChatMediaIssue.unreadable }
        return UIImage(cgImage: thumbnail)
    }

    /// Redrawing into an opaque bitmap applies camera orientation and discards
    /// original EXIF, GPS and embedded thumbnails before producing the JPEG.
    private static func resized(_ image: UIImage, to edge: CGFloat) throws -> UIImage {
        let width = image.size.width, height = image.size.height
        guard width > 0, height > 0, width.isFinite, height.isFinite else { throw ChatMediaIssue.unreadable }
        let scale = min(1, edge / max(width, height))
        let size = CGSize(width: max(1, (width * scale).rounded()), height: max(1, (height * scale).rounded()))
        let format = UIGraphicsImageRendererFormat()
        format.opaque = true
        format.scale = 1
        format.preferredRange = .standard
        return UIGraphicsImageRenderer(size: size, format: format).image { context in
            context.cgContext.setFillColor(red: 1, green: 1, blue: 1, alpha: 1)
            context.cgContext.fill(CGRect(origin: .zero, size: size))
            image.draw(in: CGRect(origin: .zero, size: size))
        }
    }

    static func jpeg(_ image: UIImage) throws -> Data {
        for edge in [1440, 1080, 800, 600, 420, 280] {
            try Task.checkCancellation()
            let bitmap = try resized(image, to: CGFloat(edge))
            for quality: CGFloat in [0.82, 0.58, 0.4] {
                if let data = bitmap.jpegData(compressionQuality: quality), data.count <= jpegLimit { return data }
            }
        }
        throw ChatMediaIssue.size
    }

    private static func recognize(_ image: CGImage) -> String {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["zh-Hans", "en-US"]
        request.usesLanguageCorrection = true
        do {
            try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
            return (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
        } catch { return "" }
    }

    private static func prepareImage(_ image: UIImage, name: String) throws -> ChatAttachment {
        try Task.checkCancellation()
        let text = image.cgImage.map(recognize) ?? ""
        return try ChatAttachment(name: Self.name(name), mimeType: "image/jpeg", data: jpeg(image), text: excerpt(text))
    }
}

/// Read only the main Word XML stream. Do not unpack the archive, follow
/// relationships, or send comments, metadata and embedded media to a model.
private final class ChatWordText: NSObject, XMLParserDelegate {
    private var text = ""
    private var reading = false
    private var partial = false

    private static func document(_ archive: Data) throws -> Data {
        let bytes = Array(archive)
        let invalid = ChatMediaIssue.unreadable
        func short(_ i: Int) -> Int { Int(bytes[i]) | (Int(bytes[i + 1]) << 8) }
        func long(_ i: Int) -> Int { short(i) | (short(i + 2) << 16) }
        guard bytes.count >= 22 else { throw invalid }
        let start = max(0, bytes.count - 65_557)
        guard let trailer = stride(from: bytes.count - 22, through: start, by: -1).first(where: {
            long($0) == 0x06054b50 && $0 + 22 + short($0 + 20) == bytes.count
        }), long(trailer + 4) == 0, short(trailer + 10) <= 4096 else { throw invalid }
        let name = Array("word/document.xml".utf8)
        var pos = long(trailer + 16)
        let directory = pos
        for _ in 0..<short(trailer + 10) {
            guard pos + 46 <= trailer, long(pos) == 0x02014b50 else { throw invalid }
            let end = pos + 46 + short(pos + 28)
            guard end <= trailer else { throw invalid }
            if !bytes[(pos + 46)..<end].elementsEqual(name) {
                pos = end + short(pos + 30) + short(pos + 32)
                continue
            }
            let local = long(pos + 42)
            let packed = long(pos + 20), size = long(pos + 24), method = short(pos + 10)
            guard local + 30 + name.count <= directory, long(local) == 0x04034b50,
                  short(local + 26) == name.count, bytes[(local + 30)..<(local + 30 + name.count)].elementsEqual(name),
                  short(local + 6) & 1 == 0, short(pos + 8) & 1 == 0, short(local + 8) == method,
                  size > 0, size <= ChatMedia.documentLimit, packed > 0 else { throw invalid }
            let payload = local + 30 + name.count + short(local + 28)
            guard payload + packed <= directory else { throw invalid }
            if method == 0, packed == size { return Data(bytes[payload..<(payload + size)]) }
            guard method == 8 else { throw invalid }
            var raw = [UInt8](repeating: 0, count: size + 1)
            let count = bytes.withUnsafeBufferPointer { input in
                compression_decode_buffer(&raw, size + 1, input.baseAddress!.advanced(by: payload), packed, nil, COMPRESSION_ZLIB)
            }
            guard count == size else { throw invalid }
            return Data(raw.prefix(size))
        }
        throw invalid
    }

    static func extract(_ data: Data) throws -> String {
        let body = try document(data)
        guard let xml = String(data: body, encoding: .utf8), !xml.contains("<!"), !xml.contains("\u{0}") else {
            throw ChatMediaIssue.unreadable
        }
        let parser = XMLParser(data: body)
        let delegate = ChatWordText()
        parser.delegate = delegate
        parser.shouldProcessNamespaces = true
        parser.shouldResolveExternalEntities = false
        guard parser.parse() || delegate.partial else { throw ChatMediaIssue.unreadable }
        return ChatMedia.excerpt(delegate.text, partial: delegate.partial)
    }

    func parser(_ parser: XMLParser, didStartElement elementName: String, namespaceURI: String?,
                qualifiedName qName: String?, attributes attributeDict: [String: String] = [:]) {
        guard namespaceURI == "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
                || namespaceURI == "http://purl.oclc.org/ooxml/wordprocessingml/main" else { return }
        if text.utf8.count >= ChatMedia.textLimit {
            partial = true
            parser.abortParsing()
        } else if elementName == "t" { reading = true }
        else if elementName == "p" || elementName == "br" { text.append("\n") }
        else if elementName == "tab" { text.append("\t") }
    }
    func parser(_ parser: XMLParser, foundCharacters string: String) {
        if reading { text += string }
    }
    func parser(_ parser: XMLParser, didEndElement elementName: String, namespaceURI: String?, qualifiedName qName: String?) {
        if elementName == "t" { reading = false }
    }
}

/// PhotosPicker hands us a temporary URL. Read it within the provider callback,
/// without requesting access to the user's library or making a copy on disk.
private struct ChatPhotoInput: Transferable {
    let bytes: Data
    static var transferRepresentation: some TransferRepresentation {
        FileRepresentation(importedContentType: .image) { file in
            ChatPhotoInput(bytes: try ChatMedia.read(file.file, limit: ChatMedia.imageLimit))
        }
    }
}

private struct ChatCamera: UIViewControllerRepresentable {
    let finish: (UIImage?) -> Void
    func makeCoordinator() -> Coordinator { Coordinator(finish: finish) }
    func makeUIViewController(context: Context) -> UIImagePickerController {
        let picker = UIImagePickerController()
        picker.sourceType = .camera
        picker.mediaTypes = [UTType.image.identifier]
        picker.cameraCaptureMode = .photo
        picker.delegate = context.coordinator
        return picker
    }
    func updateUIViewController(_ picker: UIImagePickerController, context: Context) {}

    final class Coordinator: NSObject, UIImagePickerControllerDelegate, UINavigationControllerDelegate {
        let finish: (UIImage?) -> Void
        init(finish: @escaping (UIImage?) -> Void) { self.finish = finish }
        func imagePickerControllerDidCancel(_ picker: UIImagePickerController) { finish(nil) }
        func imagePickerController(_ picker: UIImagePickerController,
                                   didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]) {
            finish(info[.originalImage] as? UIImage)
        }
    }
}

@MainActor
private struct ChatMediaModifier: ViewModifier {
    @Binding var picker: ChatMediaPicker?
    let existingCount: Int
    @Binding var busy: Bool
    let completion: (Result<[ChatAttachment], Error>) -> Void

    @State private var showFiles = false
    @State private var showPhotos = false
    @State private var showCamera = false
    @State private var photos: [PhotosPickerItem] = []
    @State private var job: Task<Void, Never>?
    @State private var progress = ""

    func body(content: Content) -> some View {
        content
            .onChange(of: picker) { _, choice in
                guard let choice else { return }
                picker = nil
                guard !busy else { return }
                guard existingCount < ChatAttachment.maxCount else {
                    completion(.failure(ChatMediaIssue.count)); return
                }
                switch choice {
                case .file: showFiles = true
                case .photo: showPhotos = true
                case .camera: camera()
                }
            }
            .fileImporter(isPresented: $showFiles, allowedContentTypes: ChatMedia.allowed,
                          allowsMultipleSelection: true) { result in
                switch result {
                case .success(let urls):
                    prepare(urls) { try await ChatMedia.file($0) }
                case .failure(let error):
                    if (error as NSError).code != NSUserCancelledError {
                        completion(.failure(ChatMediaIssue.unreadable))
                    }
                }
            }
            .photosPicker(isPresented: $showPhotos, selection: $photos,
                          maxSelectionCount: max(1, ChatAttachment.maxCount - existingCount),
                          matching: .images, preferredItemEncoding: .current)
            .onChange(of: photos) { _, selection in
                guard !selection.isEmpty else { return }
                photos = []
                prepare(selection) { item in
                    guard let input = try await item.loadTransferable(type: ChatPhotoInput.self)
                    else { throw ChatMediaIssue.unreadable }
                    return try await ChatMedia.photo(input.bytes)
                }
            }
            .fullScreenCover(isPresented: $showCamera) {
                ChatCamera { image in
                    showCamera = false
                    if let image { prepare([image]) { try await ChatMedia.camera($0) } }
                }.ignoresSafeArea()
            }
            .overlay(alignment: .top) {
                if busy && !progress.isEmpty {
                    HStack(spacing: 10) {
                        ProgressView()
                        Text(progress).font(.callout)
                        Button(action: cancel) {
                            Image(systemName: "xmark").frame(width: 44, height: 44)
                        }
                        .accessibilityLabel(wording("Cancel", "取消"))
                        .accessibilityIdentifier("chat.attachment.cancel")
                    }
                    .padding(.leading, 14)
                    .background(Paper.panel, in: Capsule())
                    .overlay(Capsule().strokeBorder(Paper.line))
                    .accessibilityIdentifier("chat.attachment.progress")
                }
            }
            .onDisappear { if !showCamera { cancel() } }
    }

    private func camera() {
        guard UIImagePickerController.isSourceTypeAvailable(.camera) else {
            completion(.failure(ChatMediaIssue.noCamera)); return
        }
        job = Task { @MainActor in
            var status = AVCaptureDevice.authorizationStatus(for: .video)
            if status == .notDetermined {
                _ = await AVCaptureDevice.requestAccess(for: .video)
                status = AVCaptureDevice.authorizationStatus(for: .video)
            }
            guard !Task.isCancelled else { return }
            job = nil
            if status == .authorized { showCamera = true }
            else { completion(.failure(ChatMediaIssue.denied)) }
        }
    }

    private func cancel() {
        job?.cancel()
        job = nil
        progress = ""
        busy = false
    }

    private func prepare<Input>(_ inputs: [Input], load: @escaping (Input) async throws -> ChatAttachment) {
        guard !busy, !inputs.isEmpty else { return }
        guard inputs.count + existingCount <= ChatAttachment.maxCount else {
            completion(.failure(ChatMediaIssue.count)); return
        }
        busy = true
        job = Task { @MainActor in
            var result: Result<[ChatAttachment], Error>
            do {
                var additions: [ChatAttachment] = []
                for (index, input) in inputs.enumerated() {
                    try Task.checkCancellation()
                    progress = wording("Preparing", "正在准备") + " \(index + 1)/\(inputs.count)"
                    additions.append(try await load(input))
                }
                result = .success(additions)
            } catch {
                // Provider errors can include full local paths and account information.
                result = .failure((error as? ChatMediaIssue) ?? ChatMediaIssue.unreadable)
            }
            guard !Task.isCancelled else { return }
            job = nil
            busy = false
            progress = ""
            completion(result)
        }
    }
}

extension View {
    @MainActor
    func chatMediaPicker(_ picker: Binding<ChatMediaPicker?>, existing: [ChatAttachment], busy: Binding<Bool>,
                         completion: @escaping (Result<[ChatAttachment], Error>) -> Void) -> some View {
        modifier(ChatMediaModifier(picker: picker, existingCount: existing.count, busy: busy, completion: completion))
    }
}
