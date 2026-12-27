import XCTest
@testable import SugarClockCore

final class PixelPetArtworkTests:XCTestCase {
    private struct Fixtures:Decodable {
        struct Frame:Decodable {let id:Int;let frame:Int;let rows:[String]}
        let palette:[String:UInt32]
        let frames:[Frame]
    }
    func testAllSevenProductionNamesAndStableIDs() {
        XCTAssertEqual(PixelPetArtwork.allCases.map(\.rawValue),Array(0...6))
        XCTAssertEqual(PixelPetArtwork.allCases.map(\.name),["Pip","Boo","Mochi","Sprout","Pebble","Inky","Maple"])
        XCTAssertEqual(PixelPetArtwork.ghost.species,"Ghost")
        XCTAssertEqual(PixelPetArtwork.redPanda.species,"Red panda")
        XCTAssertNil(PixelPetArtwork(rawValue:7))
    }
    func testPixelsMatchSharedFirmwareFixtures() throws {
        let root=URL(fileURLWithPath:#filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let fixtures=try JSONDecoder().decode(Fixtures.self,from:Data(contentsOf:root.appendingPathComponent("protocol/fixtures/companions.json")))
        XCTAssertEqual(fixtures.frames.count,77)
        for sample in fixtures.frames {
            let pet=try XCTUnwrap(PixelPetArtwork(rawValue:sample.id))
            let expected=sample.rows.flatMap {$0.map {fixtures.palette[String($0)] ?? 0}}
            XCTAssertEqual(pet.pixels(frame:sample.frame<0 ? nil:sample.frame),expected,"Pet \(sample.id), frame \(sample.frame)")
        }
    }
    func testReduceMotionKeepsDistinctStaticPoses() {
        let poses=PixelPetArtwork.allCases.map {$0.pixels(frame:nil)}
        XCTAssertEqual(Set(poses).count,7)
        for pet in PixelPetArtwork.allCases {
            XCTAssertEqual(pet.pixels(frame:nil).count,256)
            XCTAssertEqual(pet.rows.count,8)
            XCTAssertTrue(pet.rows.allSatisfy {$0.count==32})
            XCTAssertEqual(pet.pixels(frame:nil),pet.rows.flatMap {$0.map {PixelPetArtwork.palette[$0] ?? 0}})
            XCTAssertNotEqual(pet.pixels(frame:0),pet.pixels(frame:7))
        }
    }
    func testFrameLimitsAndHappyTransitions() {
        for pet in PixelPetArtwork.allCases {
            for frame in [Int.min,-1] {
                XCTAssertEqual(pet.pixels(frame:frame),pet.pixels(frame:0))
            }
            for frame in [0,2,3,13,14,15,16,19,20,79,80,95,96,999_999] {
                XCTAssertEqual(pet.pixels(frame:1_000_000+frame),pet.pixels(frame:frame))
            }
            XCTAssertEqual(pet.pixels(frame:Int.max),pet.pixels(frame:Int.max % 1_000_000))
            XCTAssertEqual(pet.pixels(frame:3),pet.pixels(frame:7))
            XCTAssertNotEqual(pet.pixels(frame:95),pet.pixels(frame:96))
            XCTAssertEqual(pet.pixels(frame:96),pet.pixels(frame:nil))
        }
    }
    func testBobbingPreservesPhaseAndExpression() {
        // Each pair has the same expression and phase, one row lower in the second frame.
        let pairs:[(PixelPetArtwork,Int,Int)] = [
            (.fish,7,20), (.ghost,33,20), (.ghost,7,82), (.ghost,0,14)
        ]
        for (pet,upper,lower) in pairs {
            let shifted=Array(repeating:UInt32(0),count:32)+pet.pixels(frame:upper).dropLast(32)
            XCTAssertEqual(pet.pixels(frame:lower),shifted)
        }
    }
}
