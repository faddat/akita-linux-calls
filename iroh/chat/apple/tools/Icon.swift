// SPDX-License-Identifier: GPL-2.0-only
import Foundation
import CoreGraphics
import ImageIO

// ICNS stores each resolution as a tagged PNG. Keep distinct retina slots
// even when their pixel dimensions match a standard-density image.
func chunk(_ code: String, _ payload: Data) -> Data {
    var length = UInt32(8 + payload.count).bigEndian
    return Data(code.utf8) + withUnsafeBytes(of: &length) { Data($0) } + payload
}

@main enum Icon {
    static func main() throws {
        let desktop = CommandLine.arguments[1] == "mac"
        let directory = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
        let sizes = desktop ?
            [("icp4", 16), ("ic11", 32), ("icp5", 32), ("ic12", 64),
             ("ic07", 128), ("ic13", 256), ("ic08", 256), ("ic14", 512),
             ("ic09", 512), ("ic10", 1024)] :
            [("AppIcon60@2x", 120), ("AppIcon60@3x", 180),
             ("AppIcon76@2x", 152), ("AppIcon83@2x", 167)]
        var body = Data()
        for (name, pixels) in sizes {
            let alpha: CGImageAlphaInfo = desktop ? .premultipliedLast : .noneSkipLast
            let c = CGContext(data: nil, width: pixels, height: pixels, bitsPerComponent: 8,
                              bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                              bitmapInfo: alpha.rawValue)!
            c.translateBy(x: 0, y: CGFloat(pixels))
            c.scaleBy(x: 1, y: -1)
            drawMark(c, side: CGFloat(pixels), desktop: desktop)
            let png = NSMutableData()
            let file = CGImageDestinationCreateWithData(png, "public.png" as CFString, 1, nil)!
            CGImageDestinationAddImage(file, c.makeImage()!, nil)
            precondition(CGImageDestinationFinalize(file))
            if desktop {
                body.append(chunk(name, png as Data))
            } else {
                try (png as Data).write(to: directory.appendingPathComponent(name + ".png"))
            }
        }
        if desktop {
            let file = directory.appendingPathComponent("Chat.icns")
            try chunk("icns", body).write(to: file)
            let source = CGImageSourceCreateWithURL(file as CFURL, nil)!
            precondition(CGImageSourceGetCount(source) == sizes.count)
        }
    }
}
