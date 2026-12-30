// SPDX-License-Identifier: GPL-2.0-only
import SwiftUI

struct Conversation: View {
    @ObservedObject var model: Controller
    @Binding var showingIDs: Bool
    private var state: Session { model.state }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                Button { showingIDs = true } label: {
                    HStack(spacing: 10) {
                        Image(systemName: "person.fill").foregroundStyle(Ink.jade)
                            .frame(width: 40, height: 40).background(Ink.field, in: Circle())
                        VStack(alignment: .leading, spacing: 3) {
                            Text(verbatim: state.peer.prefix(6) + "…" + state.peer.suffix(4))
                                .font(.system(.headline, design: .monospaced))
                            Label(state.profile.name, systemImage: state.profile.icon)
                                .foregroundStyle(Ink.jade).font(.caption)
                            Text("Compare IDs").font(.caption)
                        }
                    }
                }.buttonStyle(.plain)
                Spacer()
                Button("Disconnect", action: model.disconnect)
                    .buttonStyle(.plain).foregroundStyle(Ink.warm).padding(.vertical, 10)
            }.padding(.horizontal, 16).padding(.vertical, 10).background(Ink.panel)
            if state.profile == .peer, let route = state.route {
                Group {
                    switch route {
                    case .checking: Label("Checking route…", systemImage: "ellipsis.circle")
                    case .direct: Label("Direct connection", systemImage: "arrow.left.and.right")
                    case .relay: Label("Connected via relay", systemImage: "server.rack")
                    }
                }.font(.caption.weight(.medium))
                    .foregroundStyle(route == .checking ? Ink.muted : Ink.jade)
                    .frame(maxWidth: .infinity).padding(.vertical, 5).background(Ink.field)
            }
            #if MM_VOICE
            if state.voiceEnabled { VoiceControls(voice: model.voice) }
            #endif
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(spacing: 4) {
                        if state.messages.isEmpty {
                            VStack(spacing: 14) {
                                Image(systemName: "bubble.left.and.bubble.right")
                                    .font(.largeTitle).foregroundStyle(Ink.jade)
                                Text("Connected").font(.title2.bold())
                                Text("Compare the full IDs first. Keep both apps open. Messages clear on disconnect.")
                                    .foregroundStyle(Ink.muted).multilineTextAlignment(.center)
                                Button("Compare IDs") { showingIDs = true }.buttonStyle(.bordered)
                            }.frame(maxWidth: 360).padding(.vertical, 46)
                        }
                        ForEach(state.messages) { message in
                            let index = state.messages.firstIndex { $0.id == message.id } ?? 0
                            let start = index == 0 || state.messages[index - 1].mine != message.mine
                            Bubble(message: message, start: start).id(message.id)
                        }
                    }.padding(16)
                }.scrollDismissesKeyboard(.interactively)
                .onChange(of: state.messages.last?.id) { _, id in
                    if let id { proxy.scrollTo(id, anchor: .bottom) }
                }
            }
            Divider()
            VStack(alignment: .leading, spacing: 6) {
                HStack(alignment: .bottom, spacing: 10) {
                    TextField("Message", text: $model.state.draft, axis: .vertical)
                        .plainInput().lineLimit(1...5).textFieldStyle(.plain)
                        .padding(13).background(Ink.field, in: RoundedRectangle(cornerRadius: 20))
                    Button(action: model.send) {
                        Image(systemName: "arrow.up").font(.title3.bold()).foregroundStyle(Ink.navy)
                            .frame(width: 44, height: 44).background(Ink.jade, in: Circle())
                    }.buttonStyle(.plain).accessibilityLabel("Send message")
                        .disabled(!state.canSend)
                        .opacity(state.canSend ? 1 : 0.45)
                }
                if state.waitingForReceipts {
                    Text("Waiting for delivery confirmations…").font(.caption).foregroundStyle(Ink.muted)
                } else if !state.draft.isEmpty && !Session.validText(state.cleanDraft) {
                    Text("Use 1–4096 UTF-8 bytes of text. Only tabs and newlines are allowed as controls.")
                        .font(.caption).foregroundStyle(Ink.warm)
                } else {
                    Text("Delivered means received by the device. Foreground only.")
                        .font(.caption).foregroundStyle(Ink.muted)
                }
            }.padding(14)
        }
    }
}

struct Bubble: View {
    let message: Message
    let start: Bool
    var body: some View {
        HStack {
            if message.mine { Spacer(minLength: 32) }
            VStack(alignment: message.mine ? .trailing : .leading, spacing: 5) {
                if start {
                    Text(message.mine ? "You" : "Peer").font(.caption.bold()).foregroundStyle(Ink.muted)
                }
                Text(verbatim: message.text).fixedSize(horizontal: false, vertical: true)
                    .foregroundStyle(message.mine ? Ink.navy : .white)
                    .padding(.horizontal, 15).padding(.vertical, 10)
                    .background(message.mine ? Ink.jade : Ink.field, in: RoundedRectangle(cornerRadius: 17))
                HStack(spacing: 5) {
                    Text(message.sentAt, style: .time)
                    if message.mine {
                        Text(message.delivery == .delivered ? "Delivered" : "Sending")
                        Image(systemName: message.delivery == .delivered ? "checkmark.circle" : "clock")
                    }
                }.font(.caption).foregroundStyle(Ink.muted)
            }.frame(maxWidth: 480, alignment: message.mine ? .trailing : .leading)
            if !message.mine { Spacer(minLength: 32) }
        }.padding(.top, start ? 12 : 2)
    }
}
