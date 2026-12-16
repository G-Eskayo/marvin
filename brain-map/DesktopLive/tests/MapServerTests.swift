// MapServerTests.swift — Tests for MapServer.swift. Run via ../test.sh.
import Foundation

var failures = 0
func check(_ cond: Bool, _ msg: String, line: Int = #line) {
    if !cond { failures += 1; print("FAIL line \(line): \(msg)") }
}

// ── mapServerURL ──────────────────────────────────────────────────────────

let url = mapServerURL(port: 8488)
check(url.scheme == "http", "URL scheme should be http: \(url.scheme ?? "nil")")
check(url.host == "127.0.0.1", "URL host should be 127.0.0.1: \(url.host ?? "nil")")
check(url.port == 8488, "URL port should be 8488: \(url.port ?? 0)")
check(url.path == "/index.html", "URL path should be /index.html: \(url.path)")
check(url.query == "wallpaper=1", "URL query should include wallpaper=1: \(url.query ?? "nil")")

// Different ports should produce different URLs
let altURL = mapServerURL(port: 9000)
check(altURL.port == 9000, "Different port should be used: \(altURL.port ?? 0)")
check(url != altURL, "Different ports should produce different URLs")

// ── mapServerDownHTML ─────────────────────────────────────────────────────

let html = mapServerDownHTML()
check(html.contains("<html>"), "HTML should contain <html>")
check(html.contains("</html>"), "HTML should contain </html>")
check(html.contains("MARVIN"), "HTML should contain MARVIN")
check(html.contains("BRAIN MAP"), "HTML should contain BRAIN MAP")
check(html.contains("unavailable"), "HTML should indicate server is unavailable")
check(html.contains("background:"), "HTML should include background color styling")
check(html.contains("#000"), "HTML should include dark background (#000)")

// ── no external resources ──────────────────────────────────────────────

check(!html.contains("http://"), "HTML should not contain http:// (external resources)")
check(!html.contains("https://"), "HTML should not contain https:// (external resources)")
check(!html.contains("cdn."), "HTML should not reference CDNs")
check(!html.contains("external"), "HTML should not reference external resources")
check(!html.contains("<link"), "HTML should not use external stylesheets")
check(!html.contains("<script"), "HTML should not use external scripts (embedded styles only)")

// mapServerURL should only reference localhost
let testURL = mapServerURL(port: 8488)
check(testURL.host == "127.0.0.1", "URL should use localhost only: \(testURL.host ?? "nil")")
check(testURL.scheme == "http", "URL should use http (local network): \(testURL.scheme ?? "nil")")

if failures > 0 { print("\(failures) failure(s)"); exit(1) }
print("MapServerTests: all passed")
