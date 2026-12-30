// SPDX-License-Identifier: GPL-2.0-only
import Foundation

enum Profile {
    case direct, relay

    var name: String { self == .relay ? "Internet relay" : "Local network" }
    var icon: String { self == .relay ? "globe" : "antenna.radiowaves.left.and.right" }

    func acceptsInvite(_ invite: String) -> Bool {
        guard Session.validInvite(invite) else { return false }
        let prefix = "mmr1."
        if self == .direct { return !invite.hasPrefix(prefix) }
        guard invite.hasPrefix(prefix), invite.count > prefix.count else { return false }
        return invite.utf8.dropFirst(prefix.count).allSatisfy {
            Self.hostCharacter($0) || $0 == 95
        }
    }

    private static func hostCharacter(_ byte: UInt8) -> Bool {
        (65...90).contains(byte) || (97...122).contains(byte) || (48...57).contains(byte) || byte == 45
    }

    func endpoint(_ event: Event) -> String? {
        switch self {
        case .direct:
            guard [nil, "direct", "lan"].contains(event.profile), event.relay == nil,
                  let addr = event.addr, !addr.isEmpty else { return nil }
            return addr
        case .relay:
            guard event.profile == "relay", event.addr == nil, let host = event.relay,
                  (1...253).contains(host.utf8.count),
                  host.split(separator: ".", omittingEmptySubsequences: false).allSatisfy({ label in
                      (1...63).contains(label.utf8.count) && label.first != "-" && label.last != "-" &&
                      label.utf8.allSatisfy(Self.hostCharacter)
                  }) else { return nil }
            return host
        }
    }
}

struct Command: Encodable {
    let type: String
    var profile: String?
    var dir: String?
    var bind: String?
    var port: Int?
    var invite: String?
    var peer: String?
    var tag: Int?
    var text: String?
    #if MM_VOICE
    var voice: Bool?
    var relay_voice: Bool?
    var session: String?
    var call: Int?
    var muted: Bool?
    var data: String?
    #endif
}

struct Event: Decodable, Sendable {
    let type: String
    var id: String?
    var profile: String?
    var relay: String?
    var addr: String?
    var invite: String?
    var peer: String?
    var tag: Int?
    var text: String?
    var code: String?
    var reason: String?
    #if MM_VOICE
    var state: String?
    var session: String?
    var call: Int?
    var muted: Bool?
    var data: String?
    var seq: UInt64?
    #endif
}

struct Message: Identifiable {
    enum Delivery { case incoming, pending, delivered }
    let id = UUID()
    let tag: Int
    let text: String
    let sentAt = Date()
    var delivery: Delivery
    var mine: Bool { delivery != .incoming }
}

struct Session {
    let sharingID = UUID()
    enum Phase { case offline, starting, listening, incoming, dialing, accepting, connected, ending, stopping }
    var phase = Phase.offline
    #if MM_VOICE
    var profile = Profile.direct {
        didSet { if profile != oldValue { relayVoice = false } }
    }
    private(set) var relayVoice = false
    var voiceEnabled: Bool { profile == .direct || relayVoice }

    // Consent belongs to this share, including any subsequent chats on its invite.
    mutating func setRelayVoice(_ enabled: Bool) {
        guard phase == .offline, profile == .relay else { return }
        relayVoice = enabled
    }
    #else
    var profile = Profile.direct
    #endif
    var myID = ""
    var address = ""
    var invite = ""
    var peer = ""
    var notice: String?
    var pendingInvite = ""
    var draft = ""
    var messages: [Message] = []
    private var tag = 0

    static func validID(_ id: String) -> Bool {
        id.utf8.count == 64 && id.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
    }

    static func validInvite(_ value: String) -> Bool {
        (1...256).contains(value.utf8.count) && value.utf8.allSatisfy { (33...126).contains($0) }
    }

    static func validText(_ text: String) -> Bool {
        (1...4096).contains(text.utf8.count) &&
            !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
            text.unicodeScalars.allSatisfy {
                $0 == "\t" || $0 == "\n" || $0.properties.generalCategory != .control
            }
    }

    var cleanInvite: String { pendingInvite.trimmingCharacters(in: .whitespacesAndNewlines) }
    var cleanDraft: String { draft.replacingOccurrences(of: "\r\n", with: "\n") }

    mutating func connect() -> Command? {
        guard phase == .listening, profile.acceptsInvite(cleanInvite) else { return nil }
        let value = cleanInvite
        pendingInvite = ""
        notice = nil
        phase = .dialing
        return Command(type: "connect", invite: value)
    }

    mutating func answer(_ accept: Bool, expected: String) -> Command? {
        guard phase == .incoming, peer == expected, Self.validID(peer) else { return nil }
        phase = accept ? .accepting : .ending
        return Command(type: accept ? "accept" : "decline", peer: peer)
    }

    mutating func disconnect() -> Command? {
        guard [.dialing, .accepting, .connected].contains(phase) else { return nil }
        phase = .ending
        return Command(type: "disconnect")
    }

    var waitingForReceipts: Bool { messages.filter { $0.delivery == .pending }.count >= 32 }

    var canSend: Bool {
        phase == .connected && Self.validText(cleanDraft) && tag < 2_147_483_647 && !waitingForReceipts
    }

    mutating func send() -> Command? {
        guard canSend else { return nil }
        tag += 1
        let text = cleanDraft
        draft = ""
        notice = nil
        append(Message(tag: tag, text: text, delivery: .pending))
        return Command(type: "send", tag: tag, text: text)
    }

    private mutating func append(_ message: Message) {
        messages.append(message)
        if messages.count > 500 { messages.removeFirst() }
    }

    private mutating func listen(_ status: String) {
        phase = .listening
        peer = ""
        draft = ""
        pendingInvite = ""
        messages = []
        notice = status
    }

    // Return a safe, fixed failure description if the endpoint must be stopped.
    mutating func consume(_ event: Event) -> String? {
        let invalid = "Unexpected chat state. Start sharing again."
        guard phase != .offline, phase != .stopping else { return nil }
        switch event.type {
        case "ready":
            guard phase == .starting, let id = event.id, Self.validID(id),
                  let ticket = event.invite, profile.acceptsInvite(ticket),
                  let addr = profile.endpoint(event) else { return invalid }
            myID = id
            invite = ticket
            address = addr
            phase = .listening
        case "incoming", "connecting":
            if phase == .ending { return nil }
            let incoming = event.type == "incoming"
            guard (incoming ? phase == .listening : phase == .dialing),
                  let id = event.peer, Self.validID(id), id != myID else { return invalid }
            peer = id
            phase = incoming ? .incoming : .dialing
            pendingInvite = ""
            notice = nil
        case "connected":
            if phase == .ending { return nil }
            guard phase == .dialing || phase == .accepting, event.peer == peer,
                  Self.validID(peer) else { return invalid }
            phase = .connected
        case "message":
            if phase == .ending { return nil }
            guard phase == .connected, event.peer == peer, let text = event.text,
                  Self.validText(text), let tag = event.tag, tag > 0 else { return invalid }
            append(Message(tag: tag, text: text, delivery: .incoming))
        case "delivered":
            if phase == .connected,
               let i = messages.lastIndex(where: { $0.tag == event.tag && $0.delivery == .pending }) {
                messages[i].delivery = .delivered
            }
        case "disconnected":
            guard !myID.isEmpty else { return invalid }
            let statuses = ["cancelled": "Request cancelled.", "declined": "Request declined.",
                            "ended": "Chat ended.", "timeout": "Request timed out.",
                            "unreachable": profile == .relay ? "Peer unavailable. Check Internet access."
                                                            : "Can't reach that device. Check the local network.",
                            "lost": "Connection lost.", "busy": "That device is busy.",
                            "protocol": "The devices could not agree on a chat protocol."]
            listen(statuses[event.reason ?? ""] ?? "Disconnected.")
        case "error":
            if event.code == "relay_unavailable" { return "Public relay unavailable. Check Internet access." }
            if event.code == "relay_lost" { return "Relay connection lost. Sharing stopped." }
            let errors = ["invalid_invite": "Check the invite and try again.",
                          "self_peer": "Use an invite from a different device.",
                          "invalid_text": "Check message length and control characters.",
                          "identity_failed": "Could not load a private identity.",
                          "bind_failed": "Check local network permission and select a current address.",
                          "busy": "The endpoint is busy."]
            let description = errors[event.code ?? ""] ?? "The chat request failed."
            if phase == .starting { return description }
            if phase == .dialing && peer.isEmpty { listen(description) }
            else if phase == .listening { notice = description }
            else { return description }
        case "stopped":
            return "Sharing stopped."
        default:
            break
        }
        return nil
    }
}
