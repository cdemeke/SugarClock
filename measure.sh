#!/bin/bash
# Run from a SugarClock checkout on macOS with Xcode, passing the revision to measure.
set -eu
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
app=onboarding/TC001Setup/TC001Setup
rev=${1:-HEAD}
git show "$rev:$app/Models/SetupState.swift" > "$out/SetupState.swift"
git show "$rev:$app/Views/WiFiView.swift" | sed '/^#Preview/,$d' > "$out/View.swift"
cat > "$out/Helper.swift" <<'SWIFT'
import Combine
import Foundation
final class WiFiHelper {
    static var delay = 1.5
    static func currentSSID() -> String? { nil }
    static func scanForNetworks(including current: String?) -> [String] {
        Thread.sleep(forTimeInterval: delay)
        return ["Nearby"]
    }
}
SWIFT
git show "$rev:$app/Helpers/WiFiHelper.swift" | sed -n '/^\/\/\/ A scan belongs/,$p' >> "$out/Helper.swift"
cat > "$out/Bench.swift" <<'SWIFT'
import SwiftUI
extension NSView {
    var descendants: [NSView] { subviews.flatMap { [$0] + $0.descendants } }
}
@main @MainActor struct Bench {
 static func main() {
    _ = NSApplication.shared
    for i in 0...5 {
      WiFiHelper.delay = i == 0 ? 0.15 : 1.5
      let state=SetupState()
      state.currentStep=2
      let t0=ProcessInfo.processInfo.systemUptime
      func ms() -> Double { (ProcessInfo.processInfo.systemUptime - t0)*1000 }
      let view=NSHostingView(rootView: WiFiView().padding(28).frame(width:579,height:600).environmentObject(state))
      view.frame=NSRect(x:0,y:0,width:579,height:600)
      let win=NSWindow(contentRect:view.frame,styleMask:.borderless,backing:.buffered,defer:false)
      win.contentView=view
      var action=0.0, field=0.0, accepted=0.0
      while ms() < WiFiHelper.delay*1000+300 {
         view.layoutSubtreeIfNeeded()
         let children = view.descendants
         let buttons = children.compactMap { $0 as? NSButton }.filter { $0.isEnabled && !$0.isHiddenOrHasHiddenAncestor }
         if action == 0 && buttons.count == 2 {
            let b = buttons.max { $0.frame.width < $1.frame.width }!
            action=ms()
            b.performClick(nil)
         } else if action > 0, field == 0, let tf = children.compactMap({ $0 as? NSTextField }).first(where: { $0.isEnabled && $0.isEditable && !($0 is NSSecureTextField) && !$0.isHiddenOrHasHiddenAncestor }) {
            precondition(win.makeFirstResponder(tf))
            let editor = tf.currentEditor()!
            field=ms()
            editor.insertText("Studio")
         }
         if state.wifiSSID == "Studio" && accepted == 0 {accepted=ms()}
         RunLoop.main.run(until:Date().addingTimeInterval(0.002))
      }
      precondition(action > 0 && field > 0 && accepted > 0 && state.wifiSSID == "Studio" && state.canAdvance)
      print(i, action,field,accepted,state.wifiSSID, state.canAdvance)
      win.contentView=nil
    }
 }
}
SWIFT
swiftc -swift-version 5 -parse-as-library "$out"/{SetupState,View,Helper,Bench}.swift -o "$out/bench"
echo "run (0 warmup) | enabled button ms | editor ms | name accepted ms | name | can advance"
"$out/bench"
