// check_matrix_preview.sh appends this to the view so the checks can exercise
// both private column builders without changing the app's access control.
import AppKit

extension PixelMatrixPreview {
    @inline(never) fileprivate func uncached() -> [[Color?]] {
        Self.makeColumns(for: segments, tone: tone)
    }

    @inline(never) fileprivate func prepared() -> [[Color?]] {
        buildColumns()
    }
}

@main
@MainActor
struct MatrixPreviewCheck {
    static func main() throws {
        var cases: [PixelMatrixPreview] = []
        for tone: LEDTone in [.on, .low, .amber] {
            for text in ["HI!", "---", "hi!", "HI! ", "", "120 >", "6.7 >", "68", "8.2", "201 >", "09:41"] {
                cases.append(PixelMatrixPreview(text: text, tone: tone))
                for segmentTone: LEDTone? in [nil, .on, .low, .amber] {
                    let segment = LEDSegment.text(text, segmentTone)
                    cases.append(PixelMatrixPreview(segments: [segment], tone: tone))
                    cases.append(PixelMatrixPreview(segments: [segment, .sun], tone: tone))
                    cases.append(PixelMatrixPreview(segments: [.bar(45, tone), segment], tone: tone))
                }
            }
        }
        for pet in PixelPetArtwork.allCases {
            cases.append(PixelMatrixPreview(segments: [.pet(pet)], columns: 12))
            cases.append(PixelMatrixPreview(segments: [.text("HI!"), .pet(pet)]))
        }
        for preview in cases {
            precondition(preview.prepared() == preview.uncached(), "Column mismatch for \(preview.segments), \(preview.tone)")
        }
        print("Matched \(cases.count) column matrices")

        if let path = ProcessInfo.processInfo.environment["MATRIX_PREVIEW_PNG"] {
            let renderer = ImageRenderer(content: HStack(spacing: 12) {
                ForEach(["HI!", "---", "120 >"], id: \.self) { text in
                    PixelMatrixPreview(text: text, dim: text == "HI!", cornerRadius: 11)
                        .frame(width: 116)
                }
            }.padding(14).background(Color.white))
            renderer.scale = 3
            guard let image = renderer.cgImage,
                  let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])
            else { fatalError("Could not render My Clocks previews") }
            try png.write(to: URL(fileURLWithPath: path))
        }

        for size in [1, 3, 100, 1_000, 10_000] {
            let rows = (0..<size).map { i in
                let text = i == 0 ? "120 >" : (i.isMultiple(of: 2) ? "HI!" : "---")
                return PixelMatrixPreview(text: text, dim: text == "HI!", cornerRadius: 11)
            }
            let before = measure(rows) { $0.uncached() }
            let after = measure(rows) { $0.prepared() }
            precondition(before.checksum == after.checksum)
            print("\(size) previews, median ms for columns only, uncached \(before.ms), prepared \(after.ms)")
        }
    }

    // One warm-up, then nine samples. No machine-dependent timing assertions.
    static func measure(
        _ rows: [PixelMatrixPreview],
        build: (PixelMatrixPreview) -> [[Color?]]
    ) -> (ms: Double, checksum: Int) {
        let repeats = 10_000 / rows.count
        var samples: [Double] = []
        var checksum = 0
        for run in 0...9 {
            let start = DispatchTime.now().uptimeNanoseconds
            for _ in 0..<repeats {
                for row in rows {
                    let columns = build(row)
                    checksum &+= columns.count + (columns[0][0] == nil ? 0 : 1)
                }
            }
            let elapsed = DispatchTime.now().uptimeNanoseconds - start
            if run > 0 { samples.append(Double(elapsed) / 1e6 / Double(repeats)) }
        }
        return (samples.sorted()[4], checksum)
    }
}
