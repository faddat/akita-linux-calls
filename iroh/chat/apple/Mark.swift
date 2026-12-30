// SPDX-License-Identifier: GPL-2.0-only
import CoreGraphics

// One vector mark for the app and the launch icons. Y increases downwards.
func drawMark(_ c: CGContext, side: CGFloat, desktop: Bool) {
    c.saveGState()
    defer { c.restoreGState() }
    c.scaleBy(x: side / 100, y: side / 100)
    if desktop {
        c.translateBy(x: 8, y: 8)
        c.scaleBy(x: 0.84, y: 0.84)
    }
    let base = CGColor(red: 0.039, green: 0.082, blue: 0.137, alpha: 1)
    let jade = CGColor(red: 0.228, green: 0.900, blue: 0.673, alpha: 1)
    let corners: CGFloat = desktop ? 22 : 0
    let bg = CGPath(roundedRect: CGRect(x: 0, y: 0, width: 100, height: 100),
                    cornerWidth: corners, cornerHeight: corners, transform: nil)
    c.setFillColor(base)
    c.addPath(bg)
    c.fillPath()
    c.setFillColor(jade)
    let bubble = CGPath(roundedRect: CGRect(x: 14, y: 17, width: 72, height: 58),
                        cornerWidth: 17, cornerHeight: 17, transform: nil)
    c.addPath(bubble)
    c.fillPath()
    c.move(to: CGPoint(x: 28, y: 68))
    c.addLine(to: CGPoint(x: 28, y: 86))
    c.addLine(to: CGPoint(x: 51, y: 68))
    c.closePath()
    c.fillPath()
    c.setFillColor(base)
    c.fill(CGRect(x: 30, y: 31, width: 24, height: 8))
    c.fill(CGRect(x: 30, y: 38, width: 9, height: 23))
    c.fill(CGRect(x: 45, y: 45, width: 9, height: 16))
    c.fill(CGRect(x: 60, y: 31, width: 10, height: 30))
}
