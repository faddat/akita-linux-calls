// SPDX-License-Identifier: GPL-2.0-only
import SwiftUI
import UniformTypeIdentifiers

private struct MyInviteCode: View {
    let invite: String
    @LocalState private var image: CGImage?
    @LocalState private var failed = false

    var body: some View {
        VStack(spacing: 10) {
            Button {
                if image == nil {
                    image = InviteQR.image(invite)
                    failed = image == nil
                } else {
                    image = nil
                }
            } label: {
                Label(image == nil ? "Show my QR code" : "Hide my QR code", systemImage: "qrcode")
            }.buttonStyle(ActionStyle())
            if let image {
                Image(decorative: image, scale: 1).resizable().interpolation(.none).scaledToFit()
                    .frame(maxWidth: 290).privacySensitive()
                Text("Anyone who sees this code can request a chat.")
                    .font(.callout).foregroundStyle(Ink.muted).multilineTextAlignment(.center)
            } else if failed {
                Text("Couldn’t show this code. Copy the invite instead.")
                    .font(.callout).foregroundStyle(Ink.warm)
            }
        }.onDisappear { image = nil }
    }
}

private struct ImportInviteCode: View {
    @ObservedObject var model: Controller
    @LocalState private var choosing = false
    @LocalState private var job: Task<Void, Never>?
    @LocalState private var problem: QRProblem?
    #if (os(iOS) && !targetEnvironment(simulator)) || (os(macOS) && MM_MAC_SCAN)
    @LocalState private var scan: InviteScan?
    #endif

    var body: some View {
        let sharing = model.state.sharingID
        VStack(alignment: .leading, spacing: 8) {
            #if (os(iOS) && !targetEnvironment(simulator)) || (os(macOS) && MM_MAC_SCAN)
            Button {
                problem = nil
                scan = InviteScan(model.state)
            } label: {
                Label("Scan QR", systemImage: "qrcode.viewfinder")
            }.buttonStyle(ActionStyle()).disabled(choosing || job != nil || scan != nil)
            .sheet(item: $scan) { request in
                InviteScanner(model: model, request: request) { codes in
                    guard scan?.id == request.id else { return }
                    do {
                        try model.state.receiveScan(codes, from: request, pending: &scan)
                    } catch {
                        problem = error as? QRProblem ?? .invalid
                    }
                }
            }
            #endif
            Button {
                problem = nil
                choosing = true
            } label: {
                Label(job == nil ? "Import QR image" : "Reading QR image…", systemImage: "photo")
            }.buttonStyle(ActionStyle()).disabled(job != nil || !model.state.pendingInvite.isEmpty)
            if let problem {
                Text(problem.rawValue).font(.callout).foregroundStyle(Ink.warm)
            }
        }
        .fileImporter(isPresented: $choosing, allowedContentTypes: InviteQR.types) { result in
            guard case .success(let url) = result else { problem = .unreadable; return }
            guard model.state.phase == .listening, model.state.sharingID == sharing,
                  model.state.pendingInvite.isEmpty, job == nil else { return }
            job = Task {
                let decoded = await Task.detached(priority: .userInitiated) {
                    try InviteQR.read(url)
                }.result
                guard !Task.isCancelled else { return }
                job = nil
                do {
                    try model.state.importQR(decoded.get(), sharing: sharing)
                } catch {
                    problem = error as? QRProblem ?? .unreadable
                }
            }
        }
        .onDisappear {
            choosing = false
            job?.cancel()
            job = nil
        }
    }
}

struct CopyButton: View {
    let value: String
    let label: String
    @LocalState private var copied = false

    var body: some View {
        Button {
            #if os(iOS)
            UIPasteboard.general.setItems([["public.utf8-plain-text": value]],
                options: [.localOnly: true, .expirationDate: Date().addingTimeInterval(120)])
            #else
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(value, forType: .string)
            #endif
            copied = true
        } label: {
            Label(copied ? "Copied" : label, systemImage: copied ? "checkmark" : "doc.on.doc")
        }
        .onChange(of: value) { copied = false }
        .task(id: copied) {
            if copied {
                try? await Task.sleep(for: .seconds(2))
                copied = false
            }
        }
    }
}

struct Identity: View {
    let title: String
    let value: String
    private var lines: String {
        stride(from: 0, to: value.count, by: 16).map { start in
            let line = value.dropFirst(start).prefix(16)
            return String(line.prefix(8)) + " " + String(line.dropFirst(8))
        }.joined(separator: "\n")
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(title).font(.headline)
                Spacer()
                CopyButton(value: value, label: "Copy").buttonStyle(.plain).foregroundStyle(Ink.jade)
                    .font(.callout)
            }
            Text(verbatim: lines).font(.system(.body, design: .monospaced).weight(.medium))
                .lineSpacing(4).fixedSize(horizontal: false, vertical: true)
                .accessibilityLabel(value)
        }.card()
    }
}

private struct InternetSetup: View {
    @ObservedObject var model: Controller

    var body: some View {
        let sharing = model.state.sharingID
        let profile = model.state.profile
        let peerMode = profile == .peer
        #if MM_VOICE
        let allowCalls = model.state.relayVoice
        #endif
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 6) {
                Label("Internet required", systemImage: "globe").font(.headline).foregroundStyle(Ink.jade)
                #if MM_VOICE
                Text("The n0 public relay is for development only. It can see your IP address, IDs, chat and call timing, and traffic sizes. Messages and audio are encrypted.")
                #else
                Text("The n0 public relay can see your IP address and chat ID, plus traffic timing and volume. Message content is encrypted.")
                #endif
                Text("Both Internet modes share one ID, separate from your local ID.")
            }.font(.callout).foregroundStyle(Ink.muted).fixedSize(horizontal: false, vertical: true)
            Divider()
            VStack(alignment: .leading, spacing: 6) {
                Toggle("Try a direct connection", isOn: Binding(
                    get: { model.state.profile == .peer },
                    set: { enabled in
                        if model.state.sharingID == sharing { model.state.setTryDirect(enabled) }
                    }
                )).toggleStyle(.switch).font(.headline)
                Text("Both devices must enable this. After the inviter accepts, each person can see the other’s public and local IP addresses. Iroh may still use public relays. Share only with someone you trust.")
                    .font(.callout).foregroundStyle(peerMode ? .white : Ink.muted)
            }.fixedSize(horizontal: false, vertical: true)
            #if MM_VOICE
            Divider()
            VStack(alignment: .leading, spacing: 6) {
                Toggle(peerMode ? "Allow test calls" : "Allow test calls over relay", isOn: Binding(
                    get: { model.state.relayVoice },
                    set: { enabled in
                        if model.state.sharingID == sharing { model.state.setRelayVoice(enabled) }
                    }
                )).toggleStyle(.switch).font(.headline)
                Text("Both people must opt in. Calls may use mobile data. Only Call or Answer asks for microphone access.")
                    .font(.callout).foregroundStyle(Ink.muted)
            }.fixedSize(horizontal: false, vertical: true)
            #endif
            Button(peerMode ? "Start Internet peer mode" : "Start Internet relay") {
                // Only start with the choices shown alongside this button.
                guard model.state.sharingID == sharing, model.state.profile == profile else { return }
                #if MM_VOICE
                guard model.state.relayVoice == allowCalls else { return }
                #endif
                model.start()
            }.buttonStyle(ActionStyle(primary: true))
        }
    }
}

struct LocalPanel: View {
    @ObservedObject var model: Controller
    var body: some View {
        switch model.state.phase {
        case .offline:
            VStack(alignment: .leading, spacing: 15) {
                Text("Connection").font(.headline)
                Picker("Connection mode", selection: Binding(
                    get: { model.state.profile.isInternet ? Profile.relay : .direct }, set: model.select
                )) {
                    Text("Local").tag(Profile.direct)
                    Text("Internet relay").tag(Profile.relay)
                }.pickerStyle(.segmented).labelsHidden()
                if model.state.profile.isInternet {
                    InternetSetup(model: model)
                } else {
                    #if MM_VOICE
                    Text("Calls are optional. Only Call or Answer asks for microphone access.")
                        .font(.callout).foregroundStyle(Ink.muted).fixedSize(horizontal: false, vertical: true)
                    #endif
                    if model.interfaces.isEmpty {
                        Text("No local IPv4 address. Join the same Wi-Fi as the other device or connect Ethernet, then refresh.")
                            .foregroundStyle(Ink.warm).fixedSize(horizontal: false, vertical: true)
                        Button(action: model.refresh) {
                            Label("Refresh addresses", systemImage: "arrow.clockwise")
                        }.buttonStyle(ActionStyle())
                    } else {
                        Text(Interface.offersLoopback
                             ? "Choose the Wi-Fi or wired network you share. Loopback stays on this device."
                             : "Choose the Wi-Fi or wired network you share with the other device.")
                            .foregroundStyle(Ink.muted)
                        HStack {
                            Picker("Local address", selection: $model.selected) {
                                ForEach(model.interfaces) { item in Text(item.label).tag(Optional(item)) }
                            }.labelsHidden().pickerStyle(.menu).frame(maxWidth: .infinity, alignment: .leading)
                            Button(action: model.refresh) { Image(systemName: "arrow.clockwise").frame(width: 38, height: 42) }
                                .buttonStyle(.plain).accessibilityLabel("Refresh addresses")
                        }
                    }
                    Button("Start sharing", action: model.start).buttonStyle(ActionStyle(primary: true))
                        .disabled(model.selected == nil)
                }
            }.card()
        case .starting, .stopping:
            VStack(alignment: .leading, spacing: 14) {
                Label(model.state.profile.name, systemImage: model.state.profile.icon).foregroundStyle(Ink.jade)
                HStack {
                    ProgressView()
                    Text(model.state.phase == .starting ? "Starting…" : "Stopping…")
                }
                if model.state.phase == .starting {
                    Button("Cancel") { model.stop() }.buttonStyle(ActionStyle())
                }
            }.card()
        default:
            VStack(alignment: .leading, spacing: 15) {
                VStack(alignment: .leading, spacing: 7) {
                    Label(model.state.profile.name, systemImage: model.state.profile.icon)
                        .font(.headline).foregroundStyle(Ink.jade)
                    Text(verbatim: model.state.address).font(.system(.callout, design: .monospaced))
                    if model.state.phase == .listening {
                        #if MM_VOICE
                        if model.state.relayVoice {
                            Label(model.state.profile == .peer ? "Test calls enabled" : "Relay test calls enabled",
                                  systemImage: "phone")
                                .font(.callout).foregroundStyle(Ink.jade)
                        }
                        #endif
                        #if os(iOS)
                        Text("Use Share or show the QR code privately. Copies stay on this device. If Chat goes into the background, this invite expires.")
                            .foregroundStyle(Ink.muted).fixedSize(horizontal: false, vertical: true)
                        #else
                        Text("Share your invite privately with one person.").foregroundStyle(Ink.muted)
                        #endif
                        HStack {
                            CopyButton(value: model.state.invite, label: "Copy")
                            ShareLink(item: model.state.invite) {
                                Label("Share", systemImage: "square.and.arrow.up")
                            }
                        }.buttonStyle(ActionStyle())
                        MyInviteCode(invite: model.state.invite).id(model.state.sharingID)
                    }
                }.card()
                Identity(title: "Your ID", value: model.state.myID)
                Button("Stop sharing") { model.stop() }.buttonStyle(ActionStyle())
            }
        }
    }
}

struct RemotePanel: View {
    @ObservedObject var model: Controller

    var body: some View {
        switch model.state.phase {
        case .offline:
            VStack(alignment: .leading, spacing: 16) {
                Image(systemName: model.state.profile.icon)
                    .font(.system(size: 42)).foregroundStyle(Ink.jade)
                if model.state.profile.isInternet {
                    Text("Chat across networks").font(.largeTitle.bold())
                    Text(model.state.profile == .peer
                         ? "Turn on “Try a direct connection” on both devices. Exchange a peer invite privately and compare both Internet IDs before chatting."
                         : "Choose Internet relay on both devices and exchange a relay invite privately. Compare the relay IDs before chatting.")
                        .foregroundStyle(Ink.muted)
                } else {
                    Text("Chat on the same network").font(.largeTitle.bold())
                    Text("No internet connection needed. Allow local network access on each device, then exchange a private invite.")
                        .foregroundStyle(Ink.muted)
                }
                Label("One person at a time", systemImage: "person.2")
                Label("No saved chat history", systemImage: "clock.arrow.circlepath")
            }.card()
        case .listening:
            VStack(alignment: .leading, spacing: 14) {
                Text("Join a chat").font(.title2.bold())
                if model.state.profile == .peer {
                    Text("Use a peer invite (mmp1.) from someone you trust.").font(.callout).foregroundStyle(Ink.jade)
                }
                #if (os(iOS) && !targetEnvironment(simulator)) || (os(macOS) && MM_MAC_SCAN)
                Text("Scan a private QR code, import an image or paste an invite. Compare the full IDs before chatting.")
                    .foregroundStyle(Ink.muted)
                #else
                Text("Paste a private invite or choose a QR image from Files. Compare the full IDs on both devices before chatting.")
                    .foregroundStyle(Ink.muted)
                #endif
                TextField("Paste invite", text: $model.state.pendingInvite, axis: .vertical)
                    .plainInput().textFieldStyle(.plain).lineLimit(2...5).padding(12)
                    .background(Ink.navy, in: RoundedRectangle(cornerRadius: 12))
                if model.state.pendingInvite.isEmpty {
                    ImportInviteCode(model: model).id(model.state.sharingID)
                } else {
                    let valid = model.state.profile.acceptsInvite(model.state.cleanInvite)
                    HStack {
                        Text(valid ? "Review the invite before connecting." : "Check the invite and sharing mode.")
                            .foregroundStyle(valid ? Ink.muted : Ink.warm)
                        Spacer()
                        Button("Clear") { model.state.pendingInvite = "" }.foregroundStyle(Ink.jade)
                            .accessibilityLabel("Clear invite")
                    }.font(.callout)
                }
                Button("Connect", action: model.connect).buttonStyle(ActionStyle(primary: true))
                    .disabled(!model.state.profile.acceptsInvite(model.state.cleanInvite))
            }.card()
        case .incoming:
            let expected = model.state.peer
            VStack(alignment: .leading, spacing: 16) {
                Text("Chat request").font(.title.bold())
                Text("Compare every line with the other person's ID over a separate trusted channel. Decline if anything differs.")
                    .foregroundStyle(Ink.muted)
                Identity(title: "Request from", value: expected)
                if model.state.profile == .peer {
                    Text("Accepting lets this person see your public and local IP addresses.")
                        .font(.callout).foregroundStyle(Ink.warm).fixedSize(horizontal: false, vertical: true)
                }
                Text("Requests expire after 60 seconds.").font(.callout).foregroundStyle(Ink.muted)
                HStack {
                    Button("Decline") { model.answer(false, expected: expected) }.buttonStyle(ActionStyle())
                    Button("Accept") { model.answer(true, expected: expected) }.buttonStyle(ActionStyle(primary: true))
                }
            }.id(expected)
        case .accepting, .dialing, .ending:
            VStack(alignment: .leading, spacing: 16) {
                ProgressView()
                Text(model.state.phase == .ending ? "Disconnecting…" : "Waiting for the other device…")
                    .font(.title2.bold())
                if !model.state.peer.isEmpty {
                    Identity(title: "Peer ID", value: model.state.peer)
                    Text("Confirm the full ID separately.").foregroundStyle(Ink.muted)
                }
                if model.state.phase != .ending {
                    Button("Cancel", action: model.disconnect).buttonStyle(ActionStyle())
                }
            }
        default:
            EmptyView()
        }
    }
}
