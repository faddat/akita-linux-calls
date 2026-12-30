// SPDX-License-Identifier: GPL-2.0-only
import SwiftUI

#if os(macOS)
@MainActor final class AppDelegate: NSObject, NSApplicationDelegate {
    let model = Controller()
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard model.state.phase != .offline else { return .terminateNow }
        model.stop()
        model.afterShutdown { NSApp.reply(toApplicationShouldTerminate: true) }
        return .terminateLater
    }
}
#endif

#if !MM_WINDOW_CHECK
@main
#endif
struct MobileChat: App {
    #if os(macOS)
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    #else
    @StateObject private var model = Controller()
    #endif
    var body: some Scene {
        #if os(macOS)
        #if MM_VOICE
        let title = "Manjaro Voice Lab"
        #else
        let title = "Manjaro Mobile Chat"
        #endif
        Window(title, id: "chat") {
            ChatShell(model: delegate.model).frame(minWidth: 870, minHeight: 630)
        }.defaultSize(width: 1010, height: 710)
        #else
        WindowGroup { ChatShell(model: model) }
        #endif
    }
}

enum Ink {
    static let navy = Color(red: 0.039, green: 0.082, blue: 0.137)
    static let panel = Color(red: 0.071, green: 0.133, blue: 0.204)
    static let field = Color(red: 0.104, green: 0.181, blue: 0.253)
    static let muted = Color(red: 0.698, green: 0.779, blue: 0.851)
    static let jade = Color(red: 0.228, green: 0.900, blue: 0.673)
    static let warm = Color(red: 1, green: 0.713, blue: 0.566)
}

struct ActionStyle: ButtonStyle {
    var primary = false
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.body.weight(.semibold))
            .foregroundStyle(primary ? Ink.navy : configuration.role == .destructive ? Ink.warm : .white)
            .frame(maxWidth: .infinity, minHeight: 44)
            .background(primary ? Ink.jade : Ink.field, in: RoundedRectangle(cornerRadius: 13))
            .opacity(!enabled ? 0.46 : configuration.isPressed ? 0.76 : 1)
            .contentShape(Rectangle())
    }
}

extension View {
    func card() -> some View {
        padding(18).frame(maxWidth: .infinity, alignment: .leading)
            .background(Ink.panel, in: RoundedRectangle(cornerRadius: 20))
    }

    func plainInput() -> some View {
        #if os(iOS)
        self.textInputAutocapitalization(.never).autocorrectionDisabled()
        #else
        self.autocorrectionDisabled()
        #endif
    }
}

struct Brand: View {
    var body: some View {
        HStack(spacing: 12) {
            Canvas { context, size in
                context.withCGContext { drawMark($0, side: size.width, desktop: false) }
            }.frame(width: 52, height: 52).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text("MANJARO").font(.caption.bold()).tracking(2.2).foregroundStyle(Ink.jade)
                #if MM_VOICE
                Text("Voice Lab").font(.title2.bold())
                #else
                Text("Mobile Chat").font(.title2.bold())
                #endif
            }
        }.accessibilityElement(children: .combine)
    }
}

struct ChatShell: View {
    @ObservedObject var model: Controller
    @Environment(\.scenePhase) private var scenePhase
    @LocalState private var showingIDs = false

    var body: some View {
        ZStack {
            Ink.navy.ignoresSafeArea()
            if scenePhase != .background {
                #if os(macOS)
                HStack(spacing: 0) {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 18) {
                            Brand()
                            LocalPanel(model: model)
                            if !model.state.peer.isEmpty { Identity(title: "Peer ID", value: model.state.peer) }
                            footer
                        }.padding(22)
                    }.frame(width: 352)
                    Divider()
                    if model.state.phase == .connected {
                        Conversation(model: model, showingIDs: $showingIDs)
                    } else {
                        ScrollView {
                            VStack(alignment: .leading, spacing: 20) {
                                notice
                                RemotePanel(model: model)
                            }.frame(maxWidth: 490).padding(30).frame(maxWidth: .infinity)
                        }
                    }
                }
                #else
                if model.state.phase == .connected {
                    Conversation(model: model, showingIDs: $showingIDs)
                } else {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 18) {
                            Brand()
                            if model.state.phase != .offline {
                                Label(model.state.profile.name, systemImage: model.state.profile.icon)
                                    .font(.callout.bold()).foregroundStyle(Ink.jade)
                            }
                            notice
                            if model.state.phase == .offline {
                                LocalPanel(model: model)
                                RemotePanel(model: model)
                            } else {
                                RemotePanel(model: model)
                                LocalPanel(model: model)
                            }
                            footer
                        }.frame(maxWidth: 510).padding(18).frame(maxWidth: .infinity)
                    }.scrollDismissesKeyboard(.interactively)
                }
                #endif
            } else { Brand() }
        }
        .sheet(isPresented: $showingIDs) {
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    Text("Check both IDs").font(.title.bold())
                    Label(model.state.profile.name, systemImage: model.state.profile.icon).foregroundStyle(Ink.jade)
                    Text("Compare all four lines on each device over a separate trusted channel.")
                        .foregroundStyle(Ink.muted)
                    Identity(title: "Peer ID", value: model.state.peer)
                    Identity(title: "Your ID", value: model.state.myID)
                    Button("Done") { showingIDs = false }.buttonStyle(ActionStyle(primary: true))
                }.padding(20)
            }
            .background(Ink.navy).preferredColorScheme(.dark)
            #if os(macOS)
            .frame(width: 390, height: 540)
            #endif
        }
        .privacySensitive()
        .preferredColorScheme(.dark).foregroundStyle(.white).tint(Ink.jade)
        .onAppear { model.refresh() }
        .onChange(of: model.state.phase) { _, next in
            if next != .connected { showingIDs = false }
            #if os(iOS)
            // A quick return to the app can precede completion of Bridge.stop().
            if next == .offline && scenePhase == .active { model.refresh() }
            #endif
        }
        .onChange(of: scenePhase) { _, phase in
            #if MM_VOICE
            model.voice.setForeground(phase == .active)
            #endif
            if phase == .background { endForegroundSession() }
            if phase == .active { model.refresh() }
        }
        .onDisappear { endForegroundSession() }
    }

    private func endForegroundSession() {
        #if os(iOS)
        model.stop("Sharing stopped when you left Chat. Start sharing again to get a fresh invite.")
        #else
        model.stop()
        #endif
    }

    @ViewBuilder private var notice: some View {
        if let status = model.state.notice {
            Label(status, systemImage: "info.circle.fill").foregroundStyle(Ink.warm)
        }
    }

    private var footer: some View {
        Label("Foreground only. Keep the app open on both devices. Disconnecting clears this chat.",
              systemImage: "clock")
            .font(.callout).foregroundStyle(Ink.muted).fixedSize(horizontal: false, vertical: true)
    }
}

typealias LocalState<Value> = SwiftUI.State<Value>
