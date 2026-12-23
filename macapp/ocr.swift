// fm-ocr: offline OCR for image-only PDF statements using macOS Vision.
// Usage: fm-ocr <file.pdf>   (password, if any, in env FM_PDF_PASSWORD)
// Prints JSON: [{"width":..,"height":..,"items":[{"text","x0","x1","top","bottom","conf"}]}]
// Coordinates are PDF points with the origin at the top-left, like pdfplumber.

import AppKit
import Foundation
import PDFKit
import Vision

let args = CommandLine.arguments
guard args.count > 1, let doc = PDFDocument(url: URL(fileURLWithPath: args[1])) else {
    FileHandle.standardError.write("usage: fm-ocr <file.pdf>\n".data(using: .utf8)!)
    exit(2)
}
if doc.isLocked {
    let pw = ProcessInfo.processInfo.environment["FM_PDF_PASSWORD"] ?? ""
    if !doc.unlock(withPassword: pw) {
        FileHandle.standardError.write("locked\n".data(using: .utf8)!)
        exit(3)
    }
}

let scale: CGFloat = 3  // ~216 dpi: small statement fonts stay legible
var pages: [[String: Any]] = []

for i in 0..<doc.pageCount {
    guard let page = doc.page(at: i) else { continue }
    let bounds = page.bounds(for: .mediaBox)
    let w = Int(bounds.width * scale), h = Int(bounds.height * scale)
    guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                              space: CGColorSpaceCreateDeviceRGB(),
                              bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { continue }
    ctx.setFillColor(CGColor(gray: 1, alpha: 1))
    ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
    ctx.scaleBy(x: scale, y: scale)
    page.draw(with: .mediaBox, to: ctx)
    guard let image = ctx.makeImage() else { continue }

    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false  // keep account numbers and amounts verbatim
    request.recognitionLanguages = ["en-US"]
    do {
        try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
    } catch {
        FileHandle.standardError.write("ocr failed on page \(i + 1): \(error)\n".data(using: .utf8)!)
        continue
    }

    var items: [[String: Any]] = []
    for obs in request.results ?? [] {
        guard let top = obs.topCandidates(1).first else { continue }
        let b = obs.boundingBox  // normalized, origin bottom-left
        items.append([
            "text": top.string,
            "x0": Double(b.minX * bounds.width), "x1": Double(b.maxX * bounds.width),
            "top": Double((1 - b.maxY) * bounds.height), "bottom": Double((1 - b.minY) * bounds.height),
            "conf": Double(top.confidence),
        ])
    }
    pages.append(["width": Double(bounds.width), "height": Double(bounds.height), "items": items])
}

let data = try JSONSerialization.data(withJSONObject: pages, options: [])
FileHandle.standardOutput.write(data)
