// MARVIN Calendar: the one program that reads and changes the owner's calendar for MARVIN. macOS gives calendar access
// to an app, never to a script, so this is an app with no window. lib/calendar_app.py builds and calls it:
//     open -W -g -n -a "MARVIN Calendar.app" --args <request.json> <answer.json>
// Operations: status, ask (shows macOS's own prompt), list, add, move, remove. It refuses to change an event that has
// other people on it (they would be told), and only ever touches one date of a repeating event.
import AppKit
import EventKit

struct Refused: Error { let code: String }

let store = EKEventStore()

func seconds(_ r: [String: Any], _ key: String) throws -> Date {
    guard let n = r[key] as? NSNumber else { throw Refused(code: "bad-request") }
    return Date(timeIntervalSince1970: n.doubleValue)
}

func describe(_ e: EKEvent) -> [String: Any] {
    ["id": e.eventIdentifier ?? "", "title": e.title ?? "", "start": e.startDate.timeIntervalSince1970,
     "end": e.endDate.timeIntervalSince1970, "allDay": e.isAllDay, "repeats": e.hasRecurrenceRules || e.isDetached,
     "people": e.hasAttendees, "writable": e.calendar.allowsContentModifications, "calendar": e.calendar.title]
}

/// The date of event `id` that starts at `start`: an identifier alone names a whole repeating series.
func find(_ r: [String: Any]) throws -> EKEvent {
    let start = try seconds(r, "start")
    let near = store.predicateForEvents(withStart: start.addingTimeInterval(-60), end: start.addingTimeInterval(60), calendars: nil)
    guard let id = r["id"] as? String,
          let e = store.events(matching: near).first(where: { $0.eventIdentifier == id && abs($0.startDate.timeIntervalSince(start)) < 1 })
    else { throw Refused(code: "not-found") }
    if e.hasAttendees { throw Refused(code: "has-people") }
    if !e.calendar.allowsContentModifications { throw Refused(code: "read-only") }
    return e
}

func perform(_ r: [String: Any]) throws -> [String: Any] {
    let op = r["op"] as? String ?? ""
    let access = EKEventStore.authorizationStatus(for: .event)
    if op == "status" { return ["access": access == .fullAccess, "undecided": access == .notDetermined] }
    if op == "ask" {
        NSApplication.shared.setActivationPolicy(.accessory)
        NSApplication.shared.activate(ignoringOtherApps: true)
        var done = false, granted = false
        store.requestFullAccessToEvents { ok, _ in granted = ok; done = true }
        while !done { RunLoop.current.run(until: Date().addingTimeInterval(0.1)) }
        return ["access": granted]
    }
    guard access == .fullAccess else { throw Refused(code: "no-access") }
    switch op {
    case "list":
        let from = try seconds(r, "from"), to = try seconds(r, "to")
        guard to > from, to.timeIntervalSince(from) <= 62 * 86400 else { throw Refused(code: "bad-request") }
        let found = store.events(matching: store.predicateForEvents(withStart: from, end: to, calendars: nil))
        return ["events": found.sorted { $0.startDate < $1.startDate }.map(describe)]
    case "add":
        guard let title = r["title"] as? String, !title.isEmpty else { throw Refused(code: "bad-request") }
        guard let calendar = store.defaultCalendarForNewEvents else { throw Refused(code: "no-calendar") }
        let e = EKEvent(eventStore: store)
        e.title = title; e.startDate = try seconds(r, "start"); e.endDate = try seconds(r, "end"); e.calendar = calendar
        guard e.endDate > e.startDate else { throw Refused(code: "bad-request") }
        try store.save(e, span: .thisEvent, commit: true)
        return ["event": describe(e)]
    case "move":
        let e = try find(r)
        let start = try seconds(r, "newStart"), end = try seconds(r, "newEnd")
        guard end > start else { throw Refused(code: "bad-request") }
        e.startDate = start; e.endDate = end
        try store.save(e, span: .thisEvent, commit: true)
        return ["event": describe(e)]
    case "remove":
        let e = try find(r)
        // Only what MARVIN itself just added is ever removed: the caller passes the title it added.
        guard let title = r["title"] as? String, title == e.title, !e.hasRecurrenceRules else { throw Refused(code: "not-found") }
        try store.remove(e, span: .thisEvent, commit: true)
        return ["removed": true]
    default: throw Refused(code: "bad-request")
    }
}

let args = CommandLine.arguments
guard args.count == 3, let data = FileManager.default.contents(atPath: args[1]),
      let request = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { exit(2) }
var answer: [String: Any]
do { answer = try perform(request); answer["ok"] = true }
catch let r as Refused { answer = ["ok": false, "code": r.code] }
catch { answer = ["ok": false, "code": "failed", "why": error.localizedDescription] }
let out = try JSONSerialization.data(withJSONObject: answer)
try out.write(to: URL(fileURLWithPath: args[2]), options: .atomic)
