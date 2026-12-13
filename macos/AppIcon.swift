// Adaptación del emblema original a los tamaños de las barras y de los iconos de aplicación.
import Cocoa

let image = NSImage(contentsOfFile: CommandLine.arguments[1])!
image.size = NSSize(width: 2336, height: 1752)
let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 1024, pixelsHigh: 1024,
    bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
    colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
NSGraphicsContext.current!.imageInterpolation = .high
let ctx = NSGraphicsContext.current!.cgContext
ctx.scaleBy(x: 0.88, y: 0.88)
ctx.translateBy(x: -586, y: -456)
ctx.addEllipse(in: CGRect(x: 618, y: 475, width: 1100, height: 1072))
for x in [609,1500] { ctx.addEllipse(in: CGRect(x: x, y: 904, width: 226, height: 221)) }
ctx.move(to: CGPoint(x: 1110, y: 1520))
ctx.addLine(to: CGPoint(x: 1168, y: 1600))
ctx.addLine(to: CGPoint(x: 1226, y: 1520))
ctx.closePath()
ctx.clip()
image.draw(at: .zero, from: .zero, operation: .copy, fraction: 1)
try bitmap.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[2]))
