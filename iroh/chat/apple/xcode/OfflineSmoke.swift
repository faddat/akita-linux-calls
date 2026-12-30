// SPDX-License-Identifier: GPL-2.0-only
#if os(iOS) && targetEnvironment(simulator)
import XCTest

final class OfflineSmoke: XCTestCase {
    @MainActor
    func testOfflineModeSelection() throws {
        continueAfterFailure = false
        // The opt-in command passes the ID of its newly created simulator
        // into this bundle. Refuse other destinations before opening the app.
        let settings = Bundle(for: OfflineSmoke.self)
        let expected = settings.object(forInfoDictionaryKey: "MMExpectedSimulator") as? String
        let actual = ProcessInfo.processInfo.environment["SIMULATOR_UDID"]
        guard let expected, let id = UUID(uuidString: expected),
              let actual, UUID(uuidString: actual) == id else {
            XCTFail("Use the offline smoke command with a fresh disposable iOS Simulator.")
            return
        }

        let app = XCUIApplication()
        app.launch()
        defer { app.terminate() }

        let selector = app.segmentedControls.firstMatch
        let local = selector.buttons["Local"]
        let relay = selector.buttons["Internet relay"]
        let localStart = app.buttons["Start sharing"]
        let relayStart = app.buttons["Start Internet relay"]
        let direct = app.switches["Try a direct connection"].firstMatch
        let peerStart = app.buttons["Start Internet peer mode"]
        XCTAssertTrue(local.waitForExistence(timeout: 8))
        XCTAssertTrue(local.isSelected)
        XCTAssertTrue(localStart.exists)
        XCTAssertFalse(relayStart.exists)
        XCTAssertFalse(direct.exists)
        XCTAssertFalse(peerStart.exists)
        XCTAssertFalse(app.buttons["Stop sharing"].exists)

        relay.tap()
        XCTAssertTrue(relayStart.waitForExistence(timeout: 3))
        XCTAssertTrue(relay.isSelected)
        XCTAssertFalse(localStart.exists)
        XCTAssertFalse(app.buttons["Stop sharing"].exists)
        XCTAssertTrue(direct.waitForExistence(timeout: 3))
        XCTAssertFalse(peerStart.exists)
        // Start buttons are assertions only. Exercise the switch at its
        // trailing edge, where the native switch sits in a SwiftUI row.
        direct.coordinate(withNormalizedOffset: CGVector(dx: 0.92, dy: 0.5)).tap()
        XCTAssertTrue(peerStart.waitForExistence(timeout: 3))
        XCTAssertTrue(relay.isSelected)
        XCTAssertFalse(relayStart.exists)
        XCTAssertFalse(app.buttons["Stop sharing"].exists)

        local.tap()
        XCTAssertTrue(localStart.waitForExistence(timeout: 3))
        XCTAssertTrue(local.isSelected)
        XCTAssertFalse(relayStart.exists)
        XCTAssertFalse(direct.exists)
        XCTAssertFalse(peerStart.exists)
        // Leaving the Internet profile clears direct consent.
        relay.tap()
        XCTAssertTrue(relayStart.waitForExistence(timeout: 3))
        XCTAssertTrue(direct.exists)
        XCTAssertFalse(peerStart.exists)
        local.tap()
        XCTAssertTrue(localStart.waitForExistence(timeout: 3))
        XCTAssertFalse(app.buttons["Stop sharing"].exists)
    }
}
#else
#error("The offline smoke test requires iOS Simulator.")
#endif
