// Adapta el logo original a un lienzo cuadrado, conservando su proporción y transparencia.
import Cocoa

let image = NSImage(contentsOfFile: CommandLine.arguments[1])!
let edge = 1024
let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: edge, pixelsHigh: edge,
    bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
    colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
NSGraphicsContext.current!.imageInterpolation = .high
let bounds = CGFloat(edge)
let scale = min(bounds / image.size.width, bounds / image.size.height)
let size = NSSize(width: image.size.width * scale, height: image.size.height * scale)
let destination = NSRect(x: (bounds - size.width) / 2, y: (bounds - size.height) / 2,
                         width: size.width, height: size.height)
image.draw(in: destination, from: .zero, operation: .copy, fraction: 1)
try bitmap.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[2]))
