import Foundation

/// Centered awake samples of the production companion renderer in companion.h.
/// Shared fixtures verify the sprite geometry, animation and palette. No live
/// reading, weather, nighttime or alert state is simulated by these previews.
enum PixelPetArtwork:Int,CaseIterable,Identifiable {
    case fish=0,ghost=1,axolotl=2,dinosaur=3,turtle=4,octopus=5,redPanda=6
    var id:Int {rawValue}
    private var spec:CompanionSpec.PetSpec {CompanionSpec.pets[rawValue]}
    var name:String {spec.name}
    var species:String {spec.species}
    var description:String {spec.description}
    private var sprite:[String] {spec.sprite}

    static let palette:[Character:UInt32] = CompanionSpec.petPalette

    /// A nil frame gives the calm static pose for Reduce Motion. Animated frames
    /// advance at the clock's 100 ms frame cadence, including short happy bursts.
    func pixels(frame:Int?)->[UInt32] {
        let tick=max(0,frame ?? 0)%1_000_000
        let ms=tick*100
        let happy=frame != nil && tick%80<16
        let phase=(ms/(happy ? 220:650))%2
        let sy=bobInterval.map { (ms/$0)%2 } ?? 0
        let poses=poseTable[sy]
        return (happy ? poses.happy : poses.calm)[phase]
    }

    var rows:[String] {glyphs(phase:0,happy:false,sy:0).map {String($0)}}

    private var bobInterval:Int? {
        switch self {
        case .fish: return 1600
        case .ghost: return 1400
        default: return nil
        }
    }

    private struct Poses {
        let calm:[[UInt32]]
        let happy:[[UInt32]]
    }

    // Each static is initialized once, only when that pet is displayed.
    private var poseTable:[Poses] {
        enum Tables {
            static let fish = PixelPetArtwork.fish.makePoses()
            static let ghost = PixelPetArtwork.ghost.makePoses()
            static let axolotl = PixelPetArtwork.axolotl.makePoses()
            static let dinosaur = PixelPetArtwork.dinosaur.makePoses()
            static let turtle = PixelPetArtwork.turtle.makePoses()
            static let octopus = PixelPetArtwork.octopus.makePoses()
            static let redPanda = PixelPetArtwork.redPanda.makePoses()
        }
        switch self {
        case .fish: return Tables.fish
        case .ghost: return Tables.ghost
        case .axolotl: return Tables.axolotl
        case .dinosaur: return Tables.dinosaur
        case .turtle: return Tables.turtle
        case .octopus: return Tables.octopus
        case .redPanda: return Tables.redPanda
        }
    }

    private func makePoses()->[Poses] {
        (0..<(bobInterval == nil ? 1 : 2)).map { sy in
            func phases(happy:Bool)->[[UInt32]] {
                (0...1).map { phase in
                    glyphs(phase:phase,happy:happy,sy:sy).flatMap {$0.map {Self.palette[$0] ?? 0}}
                }
            }
            let calm=phases(happy:false)
            // For these two pets happiness changes only the phase cadence.
            let happy = self == .fish || self == .dinosaur ? calm : phases(happy:true)
            return Poses(calm:calm,happy:happy)
        }
    }

    private func glyphs(phase:Int,happy:Bool,sy:Int)->[[Character]] {
        var pet=Array(repeating:Array(repeating:Character("."),count:14),count:8)
        func put(_ x:Int,_ y:Int,_ color:Character) {
            if (0..<14).contains(x) && (0..<8).contains(y) {pet[y][x]=color}
        }
        func draw(_ x:Int,_ y:Int) {
            for (sy,row) in sprite.enumerated() {
                for (sx,c) in row.enumerated() where c != "." {put(x+sx,y+sy,c)}
            }
        }
        switch self {
        case .fish:
            draw(0,sy)
            if phase==1 {put(12,sy+3,".");put(11,sy,"Y");put(11,sy+6,"Y")}
        case .ghost:
            draw(3,sy)
            for x in 1..<8 {put(3+x,sy+6,(x+phase)%3==0 ? ".":"M")}
            if happy {put(3,sy+3,"W");put(11,sy+3,"W");put(2,sy+(phase==1 ? 2:3),"W");put(12,sy+(phase==1 ? 2:3),"W")}
        case .axolotl:
            draw(2,0)
            if happy {
                put(2,0,"G");put(12,0,"G");put(1,phase==1 ? 1:3,"G");put(13,phase==1 ? 1:3,"G")
                if phase==1 {put(3,0,".");put(11,0,".")}
            } else if phase==1 {put(3,0,".");put(11,0,".");put(2,1,"G");put(12,1,"G")}
        case .dinosaur:
            draw(1,0)
            if phase==1 {put(4,7,".");put(8,7,".");put(6,7,"D");put(9,7,"D")}
        case .turtle:
            draw(0,0)
            if phase==1 {put(2,7,".");put(7,7,".");put(4,7,"L");put(9,7,"L")}
            if happy {put(10,6,"L");put(11,phase==1 ? 5:6,"L")}
        case .octopus:
            draw(0,0)
            if phase==1 {put(1,7,".");put(10,7,".");put(3,7,"V");put(8,7,"V")}
            if happy {put(0,4,"V");put(11,4,"V");put(1,phase==1 ? 3:5,"V");put(10,phase==1 ? 3:5,"V")}
        case .redPanda:
            draw(0,0)
            if phase==1 {put(7,7,".");put(8,7,".");put(9,7,"O");put(10,6,"Y")}
            if happy {put(0,phase==1 ? 4:5,"O");put(6,phase==1 ? 4:5,"O")}
        }
        let columns=pet.flatMap {row in row.indices.filter {row[$0] != "."}}
        guard let left=columns.min(),let right=columns.max() else {return Array(repeating:Array(repeating:".",count:32),count:8)}
        let offset=(32-(right-left+1))/2-left
        var result=Array(repeating:Array(repeating:Character("."),count:32),count:8)
        for y in 0..<8 {for x in 0..<14 where pet[y][x] != "." {result[y][x+offset]=pet[y][x]}}
        return result
    }
}
