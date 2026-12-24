// A menu bar icon for the lights, and the heartbeat behind `presence = true`.
//
// It talks only to the controller's HTTP API, so it holds no schedule and no list of bulbs.
// While the Mac is unlocked with its displays on it says so once a minute; when it locks, or the
// displays sleep, it says that once, and the controller turns the lights off a few minutes later.
import AppKit

let server = URL(string: Bundle.main.object(forInfoDictionaryKey: "LightsURL") as? String
                 ?? ProcessInfo.processInfo.environment["LIGHTS_URL"] ?? "http://mon.local/lights/")!

struct Command {
    let title: String, path: String, body: [String: Any], key: String
}

let commands: [[Command]] = [
    [Command(title: "Resume schedule", path: "resume", body: [:], key: "r"),
     Command(title: "Sunrise now", path: "sunrise", body: [:], key: "")],
    [Command(title: "Brighter", path: "set", body: ["step": 0.15], key: "="),
     Command(title: "Dimmer", path: "set", body: ["step": -0.15], key: "-")],
    [Command(title: "Bright", path: "set", body: ["bri": 1, "kelvin": 5000], key: "1"),
     Command(title: "Reading", path: "set", body: ["bri": 0.7, "kelvin": 3500], key: "2"),
     Command(title: "Evening", path: "set", body: ["bri": 0.25, "kelvin": 2200], key: "3"),
     Command(title: "Red", path: "set", body: ["bri": 0.15, "hue": 0, "sat": 1], key: "4")],
    [Command(title: "On", path: "set", body: ["on": true], key: "o"),
     Command(title: "Off", path: "set", body: ["on": false], key: "f")],
]

/// GET when body is nil, POST otherwise. Calls back on the main queue with the reply or a message.
func call(_ path: String, _ body: [String: Any]?, done: @escaping ([String: Any]?, String) -> Void) {
    var request = URLRequest(url: server.appendingPathComponent("api/" + path), timeoutInterval: 10)
    if let body {
        request.httpMethod = "POST"
        request.setValue("1", forHTTPHeaderField: "X-Home-Noc")
        request.httpBody = try? JSONSerialization.data(withJSONObject: body)
    }
    URLSession.shared.dataTask(with: request) { data, response, error in
        let code = (response as? HTTPURLResponse)?.statusCode ?? 0
        let reply = data.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
        DispatchQueue.main.async {
            done(code == 200 ? reply : nil, error?.localizedDescription ?? "HTTP \(code)")
        }
    }.resume()
}

func summary(_ state: [String: Any]) -> String {
    let bulbs = state["bulbs"] as? [[String: Any]] ?? []
    let texts = bulbs.map { $0["text"] as? String ?? "?" }
    let hand = bulbs.filter { $0["hand"] is String }.count
    let on = texts.filter { $0 != "off" && $0 != "not answering" }.count
    return "\(on) of \(bulbs.count) on" + (hand > 0 ? ", \(hand) set by hand" : "")
}

final class App: NSObject, NSApplicationDelegate, NSMenuDelegate {
    let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    let status = NSMenuItem(title: "…", action: nil, keyEquivalent: "")
    var locked = false, asleep = false, here = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        item.button?.image = NSImage(systemSymbolName: "sun.max", accessibilityDescription: "Lights")
        let menu = NSMenu()
        menu.delegate = self
        menu.addItem(status)
        for group in commands {
            menu.addItem(.separator())
            for command in group {
                let entry = NSMenuItem(title: command.title, action: #selector(run(_:)), keyEquivalent: command.key)
                entry.target = self
                entry.representedObject = command
                menu.addItem(entry)
            }
        }
        menu.addItem(.separator())
        let page = NSMenuItem(title: "Open page", action: #selector(openPage), keyEquivalent: "")
        page.target = self
        menu.addItem(page)
        menu.addItem(NSMenuItem(title: "Quit", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))
        item.menu = menu

        let session = CGSessionCopyCurrentDictionary() as? [String: Any]
        locked = session?["CGSSessionScreenIsLocked"] as? Bool ?? false
        let lock = DistributedNotificationCenter.default(), power = NSWorkspace.shared.notificationCenter
        lock.addObserver(forName: .init("com.apple.screenIsLocked"), object: nil, queue: .main) { _ in self.locked = true; self.presence() }
        lock.addObserver(forName: .init("com.apple.screenIsUnlocked"), object: nil, queue: .main) { _ in self.locked = false; self.presence() }
        for (name, value) in [(NSWorkspace.screensDidSleepNotification, true), (NSWorkspace.screensDidWakeNotification, false),
                              (NSWorkspace.willSleepNotification, true), (NSWorkspace.didWakeNotification, false)] {
            power.addObserver(forName: name, object: nil, queue: .main) { _ in self.asleep = value; self.presence() }
        }
        Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { _ in self.presence() }
        presence()
    }

    func presence() {
        let now = !locked && !asleep
        if now || here { call("presence", ["here": now]) { _, _ in } }
        here = now
    }

    func menuWillOpen(_ menu: NSMenu) {
        call("state", nil) { state, problem in self.status.title = state.map(summary) ?? "No answer: \(problem)" }
    }

    @objc func run(_ sender: NSMenuItem) {
        guard let command = sender.representedObject as? Command else { return }
        call(command.path, command.body) { state, _ in
            self.item.button?.image = NSImage(systemSymbolName: state == nil ? "exclamationmark.triangle" : "sun.max",
                                              accessibilityDescription: "Lights")
        }
    }

    @objc func openPage() { NSWorkspace.shared.open(server) }
}

// `LightBar dimmer` does the same as the menu entry; `LightBar status` prints the summary.
if let word = CommandLine.arguments.dropFirst().first {
    let command = commands.joined().first { $0.title.lowercased().hasPrefix(word.lowercased()) }
    guard command != nil || word == "status" else {
        print("usage: LightBar [status | \(commands.joined().map { $0.title.lowercased().components(separatedBy: " ")[0] }.joined(separator: " | "))]")
        exit(2)
    }
    call(command?.path ?? "state", command?.body) { state, problem in
        print(state.map(summary) ?? "no answer from \(server): \(problem)")
        exit(state == nil ? 1 : 0)
    }
    RunLoop.main.run()
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
