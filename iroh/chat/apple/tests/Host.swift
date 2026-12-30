// SPDX-License-Identifier: GPL-2.0-only
import Foundation

// Link the real ABI but never start an endpoint or inspect interfaces.
@main enum Host {
    @MainActor static func main() throws {
        #if MM_VOICE
        precondition(mm_voice_version() == 1)
        #endif
        let controller = Controller()
        precondition(controller.state.phase == .offline && controller.state.profile == .direct)
        controller.select(.relay)
        precondition(controller.state.phase == .offline && controller.state.profile == .relay)
        controller.state.setTryDirect(true)
        precondition(controller.state.profile == .peer)
        controller.select(.relay)
        precondition(controller.state.profile == .relay)
        controller.state.setTryDirect(true)
        controller.stop()
        precondition(controller.state.profile == .relay && controller.state.phase == .offline)
        precondition(controller.state.invite.isEmpty && controller.state.myID.isEmpty)
        precondition(!Bridge.submit(Command(type: "disconnect")) && Bridge.poll() == nil)
        controller.state.phase = .starting
        controller.select(.direct)
        precondition(controller.state.profile == .relay)
        precondition(controller.state.consume(Event(type: "error", code: "relay_unavailable")) != nil)
        Bridge.stop()
        print("Swift host library checks passed with no endpoint started.")
    }
}
