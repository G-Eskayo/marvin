// Tests for stage view flag watcher and JS call generation (Activity.swift pattern).
// Run via ../test.sh
import Foundation

var failures = 0
func check(_ cond: Bool, _ msg: String, line: Int = #line) {
    if !cond { failures += 1; print("FAIL line \(line): \(msg)") }
}

// The JS argument decoded back, the way the page would receive it.
func argument(_ js: String?) -> Bool? {
    guard let js = js,
          let open = js.range(of: "window.setStageView("), js.hasSuffix(");") else { return nil }
    let body = String(js[open.upperBound..<js.index(js.endIndex, offsetBy: -2)])
    return body == "true" ? true : (body == "false" ? false : nil)
}

// Test that stageCall formats valid JS calls
let enableCall = "true"
let got = argument(stageCall(text: enableCall))
check(got == true, "stageCall(true) generates window.setStageView(true): \(String(describing: got))")

let disableCall = "false"
let disableGot = argument(stageCall(text: disableCall))
check(disableGot == false, "stageCall(false) generates window.setStageView(false): \(String(describing: disableGot))")

// Test that invalid input returns nil
check(stageCall(text: "maybe") == nil, "invalid bool returns nil")
check(stageCall(text: "1") == nil, "numeric bool-like strings return nil")
check(stageCall(text: "") == nil, "empty string returns nil")

if failures > 0 { print("\(failures) failure(s)"); exit(1) }
print("StageViewTests: all passed")
