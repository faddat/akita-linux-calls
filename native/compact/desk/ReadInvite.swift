// SPDX-License-Identifier: GPL-2.0-only
import Darwin
import Foundation
import ImageIO
import zlib

private struct Unreadable: Error {}

private func privatePipe(_ fd: Int32) -> Bool {
    var info = stat()
    return isatty(fd) == 0 && fstat(fd, &info) == 0 && info.st_mode & S_IFMT == S_IFIFO
        && info.st_nlink == 0 && info.st_uid == getuid()
}

// ImageIO can stop at the first image. Require one static PNG ending at EOF.
private func singlePNG(_ data: Data) -> Bool {
    guard data.starts(with: [137, 80, 78, 71, 13, 10, 26, 10]) else { return false }
    func word(_ start: Int) -> Int {
        data[start..<(start + 4)].reduce(0) { ($0 << 8) | Int($1) }
    }
    var offset = 8
    while data.count - offset >= 12 {
        let size = word(offset)
        let type = data[(offset + 4)..<(offset + 8)]
        guard size <= data.count - offset - 12, !type.elementsEqual("acTL".utf8) else { return false }
        let checksum = data[(offset + 4)..<(offset + 8 + size)].withUnsafeBytes {
            crc32(0, $0.bindMemory(to: UInt8.self).baseAddress, UInt32($0.count))
        }
        guard checksum == word(offset + 8 + size) else { return false }
        offset += size + 12
        if type.elementsEqual("IEND".utf8) { return size == 0 && offset == data.count }
    }
    return false
}

private func screenshot() throws -> Data {
    let limit = InviteQR.byteLimit
    var data = Data()
    while let part = try FileHandle.standardInput.read(upToCount: min(65536, limit + 1 - data.count)) {
        guard !part.isEmpty, data.count + part.count <= limit else { throw Unreadable() }
        data.append(part)
    }
    let options = [kCGImageSourceShouldCache: false] as CFDictionary
    guard singlePNG(data), let source = CGImageSourceCreateWithData(data as CFData, options),
          CGImageSourceGetType(source) as String? == "public.png", CGImageSourceGetCount(source) == 1,
          let info = CGImageSourceCopyPropertiesAtIndex(source, 0, options) as? [CFString: Any],
          info[kCGImagePropertyPixelWidth] as? Int == 1080, info[kCGImagePropertyPixelHeight] as? Int == 2400,
          CGImageSourceGetStatusAtIndex(source, 0) == .statusComplete else { throw Unreadable() }
    return data
}

private func invite(_ png: Data) throws -> Data {
    let text = try InviteQR.decode(png)
    // The app enforces a canonical LAN envelope. Only the first virtual
    // phone and its unprivileged UDP endpoint are eligible for this preview.
    guard text.utf8.count == 76 else { throw Unreadable() }
    _ = try InviteQR.peerID(text, profile: .direct, address: "10.77.0.254")
    let body = text.dropFirst(4).replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
    guard let raw = Data(base64Encoded: body), raw.count == 54,
          raw.prefix(32).contains(where: { $0 != 0 }), raw[32..<36].elementsEqual([10, 77, 0, 1]),
          Int(raw[36]) * 256 + Int(raw[37]) >= 1024, raw.suffix(16).contains(where: { $0 != 0 })
        else { throw Unreadable() }
    return Data(text.utf8)
}

@main enum ReadInvite {
    static func main() {
        do {
            guard CommandLine.arguments.count == 1, privatePipe(STDIN_FILENO), privatePipe(STDOUT_FILENO)
                else { throw Unreadable() }
            let result = try invite(screenshot())
            try FileHandle.standardOutput.write(contentsOf: result)
        } catch {
            try? FileHandle.standardError.write(contentsOf: Data("Could not read preview invite.\n".utf8))
            exit(EXIT_FAILURE)
        }
    }
}
