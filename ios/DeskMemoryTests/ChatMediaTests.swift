import XCTest
import UIKit
import ImageIO
import UniformTypeIdentifiers
@testable import DeskMemory

final class ChatMediaTests: XCTestCase {
    private func folder() throws -> URL {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: root) }
        return root
    }

    func testNameContainsNoPathsOrDirectionOverride() {
        XCTAssertEqual(ChatMedia.name("/Users/test/附件.txt"), "附件.txt")
        XCTAssertEqual(ChatMedia.name("C:\\me\\bid\u{202e}.txt"), "bid.txt")
        XCTAssertEqual(ChatMedia.name("a\n:b.pdf"), "ab.pdf")
        XCTAssertEqual(ChatMedia.name(".."), "Attachment")
    }

    func testExcerptRemainsWholeUTF8AndLabelsTruncation() {
        let sample = String(repeating: "报价💬", count: 3_000)
        let limited = ChatMedia.excerpt(sample)
        XCTAssertLessThanOrEqual(limited.utf8.count, ChatMedia.textLimit)
        XCTAssertTrue(limited.hasPrefix("报价💬"))
        XCTAssertFalse(limited.contains("\u{FFFD}"))
        XCTAssertTrue(limited.hasSuffix("]"))
        XCTAssertEqual(ChatMedia.excerpt("  准备好了。\n"), "准备好了。")
    }

    func testFileAccessRejectsLinksWebURLsAndOversizedItems() throws {
        let root = try folder()
        let file = root.appendingPathComponent("native.txt")
        let link = root.appendingPathComponent("alias.txt")
        let bytes = Data(repeating: 42, count: 40)
        try bytes.write(to: file)
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: file)
        XCTAssertThrowsError(try ChatMedia.read(URL(string: "https://example.com/sample.txt")!, limit: 100))
        XCTAssertThrowsError(try ChatMedia.read(root, limit: 100))
        XCTAssertThrowsError(try ChatMedia.read(link, limit: 100))
        XCTAssertThrowsError(try ChatMedia.read(file, limit: 39))
        XCTAssertEqual(try ChatMedia.read(file, limit: 40), bytes)
    }

    func testCSVAndUTF16Input() async throws {
        let root = try folder()
        let csv = root.appendingPathComponent("农场.csv")
        let text = "name,cost\n苹果,20"
        try text.write(to: csv, atomically: true, encoding: .utf16)
        let output = try await ChatMedia.file(csv)
        XCTAssertEqual(output.name, "农场.csv")
        XCTAssertEqual(output.mimeType, "text/csv")
        XCTAssertEqual(output.text, text)
        XCTAssertNil(output.preview)
        XCTAssertEqual(try JSONDecoder().decode(ChatAttachment.self, from: JSONEncoder().encode(output)), output)
    }

    func testImageReencodingStripsOriginalMetadataAndBoundsDimensions() throws {
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        let drawing = UIGraphicsImageRenderer(size: CGSize(width: 2000, height: 500), format: format).image { context in
            context.cgContext.setFillColor(red: 0.2, green: 0.1, blue: 0.6, alpha: 1)
            context.cgContext.fill(CGRect(x: 0, y: 0, width: 2000, height: 500))
        }
        let original = NSMutableData()
        let dest = try XCTUnwrap(CGImageDestinationCreateWithData(original as CFMutableData, UTType.jpeg.identifier as CFString, 1, nil))
        let metadata: [CFString: Any] = [kCGImagePropertyGPSDictionary: [
            kCGImagePropertyGPSLatitude: 32.90, kCGImagePropertyGPSLongitude: 122.14
        ]]
        CGImageDestinationAddImage(dest, try XCTUnwrap(drawing.cgImage), metadata as CFDictionary)
        XCTAssertTrue(CGImageDestinationFinalize(dest))
        let bytes = try ChatMedia.jpeg(ChatMedia.thumbnail(original as Data))
        XCTAssertLessThanOrEqual(bytes.count, ChatMedia.jpegLimit)
        let source = try XCTUnwrap(CGImageSourceCreateWithData(bytes as CFData, nil))
        let props = try XCTUnwrap(CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any])
        XCTAssertNil(props[kCGImagePropertyGPSDictionary])
        XCTAssertLessThanOrEqual(try XCTUnwrap(props[kCGImagePropertyPixelWidth] as? Int), 1440)
        XCTAssertNotNil(ChatAttachment(name: "image.jpg", mimeType: "image/jpeg", data: bytes, text: "").preview)
        XCTAssertThrowsError(try ChatMedia.thumbnail(Data("not an image".utf8)))
    }

    func testPDFUsesExtractedTextAndKeepsOnlyLocalURLBasename() async throws {
        let file = try folder().appendingPathComponent("proposal.pdf")
        let data = UIGraphicsPDFRenderer(bounds: CGRect(x: 0, y: 0, width: 380, height: 100)).pdfData { renderer in
            renderer.beginPage()
            ("Order 123" as NSString).draw(at: CGPoint(x: 10, y: 18), withAttributes: [.font: UIFont.systemFont(ofSize: 15)])
        }
        try data.write(to: file)
        let output = try await ChatMedia.file(file)
        XCTAssertEqual(output.name, "proposal.pdf")
        XCTAssertTrue(output.text.contains("Order 123"))
        XCTAssertEqual(output.mimeType, "application/pdf")
        XCTAssertNil(output.preview)
    }

    func testDOCXReadsMainTextOnlyAndRejectsMalformedFiles() async throws {
        // A deflated Word document containing body text and a separate comments part.
        let packed = try XCTUnwrap(Data(base64Encoded: """
        UEsDBBQAAAAIAGlvk128rQkZGgAAABgAAAARAAAAd29yZC9jb21tZW50cy54bWwLKMosSyxJVShK
        LctMLU8tUkjOz81NzSsBAFBLAwQUAAAACABpb5NdauKFYYYAAACmAAAAEQAAAHdvcmQvZG9jdW1l
        bnQueG1ssym3SslPLs1NzStRqMjNySu2KrdVyigpKbDS1y9OzkjNTSzWyy9IzQPKpeUX5SaWALlF
        6frl+UUpBUX5yanFxZl56bk5+kYGBmb6uYmZeUp2NuVWSfkplSC6AEQUgYgSu2ddS5/s3q6glphb
        YK1QkFgJstJGHyQDIovAZAGYhOjWR7jMDgBQSwECFAMUAAAACABpb5NdvK0JGRoAAAAYAAAAEQAA
        AAAAAAAAAAAAgAEAAAAAd29yZC9jb21tZW50cy54bWxQSwECFAMUAAAACABpb5NdauKFYYYAAACm
        AAAAEQAAAAAAAAAAAAAAgAFJAAAAd29yZC9kb2N1bWVudC54bWxQSwUGAAAAAAIAAgB+AAAA/gAA
        AAAA
        """.replacingOccurrences(of: "\n", with: "")))
        let file = try folder().appendingPathComponent("Offer.docx")
        try packed.write(to: file)
        let attachment = try await ChatMedia.file(file)
        XCTAssertEqual(attachment.text, "报价 & payment")
        try packed.dropLast(9).write(to: file)
        do {
            _ = try await ChatMedia.file(file)
            XCTFail("Incomplete DOCX must not be submitted")
        } catch is ChatMediaIssue {}
    }
}
