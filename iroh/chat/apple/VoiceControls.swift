// SPDX-License-Identifier: GPL-2.0-only
#if MM_VOICE
import SwiftUI

struct VoiceControls: View {
    @ObservedObject var voice: VoiceCall

    private var status: String {
        switch voice.phase {
        case .waiting: return "Checking voice support…"
        case .unavailable: return "Text chat only"
        case .ready: return "Voice call · Use a headset"
        case .askingCall, .askingAnswer: return "Checking microphone access…"
        case .requesting, .dialing: return "Calling…"
        case .ringing: return "Incoming voice call"
        case .answering: return "Answering…"
        case .active:
            if voice.mutePending { return voice.muted ? "Unmuting…" : "Muting…" }
            return voice.muted ? "Muted · Mic still open" : "In call · Mic on"
        case .ending: return "Ending call…"
        }
    }

    var body: some View {
        let rendered = voice.controls
        VStack(alignment: .leading, spacing: 6) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 12) {
                    statusLabel.fixedSize()
                    Spacer(minLength: 0)
                    buttons(rendered).frame(maxWidth: 228)
                }
                VStack(alignment: .leading, spacing: 6) { statusLabel; buttons(rendered) }
            }
            if voice.phase == .active && voice.noIncomingAudio {
                Text("No incoming audio · They may be muted")
                    .font(.caption).foregroundStyle(Ink.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let notice = voice.notice {
                Text(notice).font(.caption).foregroundStyle(Ink.warm)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.horizontal, 16).padding(.vertical, 8).background(Ink.panel)
    }

    private var statusLabel: some View {
        Label(status, systemImage: voice.muted ? "mic.slash.fill" : "phone.fill")
            .foregroundStyle(voice.phase == .active || voice.phase == .ringing ? Ink.jade : Ink.muted)
            .font(.callout.weight(.medium))
    }

    private func buttons(_ rendered: VoiceCall.Controls) -> some View {
        HStack(spacing: 10) {
            switch rendered.phase {
            case .ready:
                Button("Call") { voice.perform(.call, for: rendered) }
                    .buttonStyle(ActionStyle(primary: true))
            case .ringing:
                Button("Answer") { voice.perform(.answer, for: rendered) }
                    .buttonStyle(ActionStyle(primary: true))
                Button("Decline", role: .destructive) { voice.perform(.end, for: rendered) }
            case .active:
                Button(rendered.muted ? "Unmute" : "Mute") { voice.perform(.toggleMute, for: rendered) }
                    .disabled(rendered.mutePending)
                Button("End call", role: .destructive) { voice.perform(.end, for: rendered) }
            case .askingCall, .requesting, .dialing, .askingAnswer, .answering:
                Button("Cancel") { voice.perform(.end, for: rendered) }
            case .ending, .waiting, .unavailable:
                EmptyView()
            }
        }.buttonStyle(ActionStyle()).disabled(!rendered.foreground).id(rendered.id)
    }
}
#endif
