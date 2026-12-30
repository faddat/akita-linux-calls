// SPDX-License-Identifier: GPL-2.0-only
import Foundation
import Darwin

// The process has one endpoint. All calls are serialized by the caller.
enum Bridge {
    static func submit(_ command: Command) -> Bool {
        guard let data = try? JSONEncoder().encode(command),
              let json = String(data: data, encoding: .utf8) else { return false }
        return json.withCString { command.type == "start" ? mm_start($0) == 0 : mm_command($0) == 0 }
    }

    static func poll() -> Event? {
        guard let raw = mm_poll() else { return nil }
        defer { mm_free(raw) }
        let bytes = Data(bytes: raw, count: strlen(raw))
        return (try? JSONDecoder().decode(Event.self, from: bytes)) ?? Event(type: "stopped")
    }

    static func stop() { mm_stop() }
}

enum LocalError: Error { case unavailable }

extension Command {
    #if MM_VOICE
    static func start(_ profile: Profile, in base: URL, host: String? = nil, relayVoice: Bool) throws -> Command {
        guard relayVoice else { return try start(profile, in: base, host: host) }
        guard profile.isInternet, host == nil, mm_voice_version() == 1 else { throw LocalError.unavailable }
        var command = try start(profile, in: base)
        command.relay_voice = true
        return command
    }
    #endif

    static func start(_ profile: Profile, in base: URL, host: String? = nil) throws -> Command {
        switch profile {
        case .direct:
            guard let host, Interface.allowed(host),
                  Interface.offersLoopback || host != Interface.loopback.host else { throw LocalError.unavailable }
            #if MM_VOICE
            guard mm_voice_version() == 1 else { throw LocalError.unavailable }
            #endif
            let dir = try privateDirectory(in: base, profile: .direct)
            #if MM_VOICE
            return Command(type: "start", dir: dir.path, bind: host, port: 0, voice: true)
            #else
            return Command(type: "start", dir: dir.path, bind: host, port: 0)
            #endif
        case .relay, .peer:
            guard profile != .peer || host == nil else { throw LocalError.unavailable }
            let dir = try privateDirectory(in: base, profile: profile)
            return Command(type: "start", profile: profile.rawValue, dir: dir.path)
        }
    }
}

func privateDirectory(in base: URL, profile: Profile = .direct) throws -> URL {
    #if MM_VOICE
    let name = profile.isInternet ? "ManjaroMobileChatVoiceRelay" : "ManjaroMobileChatVoice"
    #else
    let name = profile.isInternet ? "ManjaroMobileChatRelay" : "ManjaroMobileChat"
    #endif
    var folder = base.appendingPathComponent(name, isDirectory: true)
    let path = folder.path
    guard mkdir(path, 0o700) == 0 || errno == EEXIST else { throw LocalError.unavailable }
    let fd = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
    guard fd >= 0 else { throw LocalError.unavailable }
    defer { close(fd) }
    var state = stat()
    guard fstat(fd, &state) == 0, state.st_uid == getuid(), state.st_mode & 0o7777 == 0o700 else {
        throw LocalError.unavailable
    }
    var values = URLResourceValues()
    values.isExcludedFromBackup = true
    try folder.setResourceValues(values)
    return folder
}

struct Interface: Hashable, Identifiable {
    let name: String
    let host: String
    var id: String { name + host }
    var label: String {
        if host == "127.0.0.1" { return "Loopback · " + host }
        #if os(iOS)
        if name == "en0" { return "Wi-Fi · " + host }
        #endif
        return name + " · " + host
    }

    static func allowed(_ host: String) -> Bool {
        let octets = host.split(separator: ".", omittingEmptySubsequences: false).compactMap { UInt8($0) }
        guard octets.count == 4, octets.map(String.init).joined(separator: ".") == host else { return false }
        switch (octets[0], octets[1]) {
        case (10, _), (172, 16...31), (192, 168): return true
        case (169, 254): return (1...254).contains(octets[2])
        default: return host == "127.0.0.1"
        }
    }

    static let loopback = Interface(name: "lo0", host: "127.0.0.1")
    #if os(iOS) && !targetEnvironment(simulator)
    static let offersLoopback = false
    #else
    static let offersLoopback = true
    #endif

    // A physical phone or tablet needs a LAN address to reach a second device.
    static func available(_ found: Set<Interface>, includeLoopback: Bool = offersLoopback) -> [Interface] {
        let lan = found.filter { allowed($0.host) && $0.host != loopback.host }
        return lan.sorted { $0.label < $1.label } + (includeLoopback ? [loopback] : [])
    }

    static func choices() -> [Interface] {
        var list: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&list) == 0 else { return available([]) }
        let first = list
        defer { freeifaddrs(first) }
        var result = Set<Interface>()
        while let item = list {
            let link = item.pointee
            list = link.ifa_next
            guard link.ifa_flags & UInt32(IFF_UP) != 0, let addr = link.ifa_addr,
                  addr.pointee.sa_family == AF_INET else { continue }
            let name = String(cString: link.ifa_name)
            guard name.hasPrefix("en") || name.hasPrefix("bridge") else { continue }
            var buffer = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
            guard getnameinfo(addr, socklen_t(addr.pointee.sa_len), &buffer, socklen_t(buffer.count),
                              nil, 0, NI_NUMERICHOST) == 0 else { continue }
            let host = String(decoding: buffer.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self)
            result.insert(Interface(name: name, host: host))
        }
        return available(result)
    }
}
