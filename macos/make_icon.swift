// Draws the ClassJudge app icon (1024x1024 PNG). Usage: swift make_icon.swift out.png
import AppKit

let size: CGFloat = 1024
let out = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "icon.png"
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size), pixelsHigh: Int(size), bitsPerSample: 8,
                           samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                           bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)

// macOS icon grid: 824pt rounded square centred in 1024
let inset: CGFloat = 100
let rect = NSRect(x: inset, y: inset, width: size - 2 * inset, height: size - 2 * inset)
let path = NSBezierPath(roundedRect: rect, xRadius: 185, yRadius: 185)
NSGraphicsContext.current?.saveGraphicsState()
let shadow = NSShadow()
shadow.shadowColor = NSColor.black.withAlphaComponent(0.3)
shadow.shadowBlurRadius = 24
shadow.shadowOffset = NSSize(width: 0, height: -10)
shadow.set()
NSColor.white.setFill()
path.fill()
NSGraphicsContext.current?.restoreGraphicsState()
NSGradient(colors: [NSColor(srgbRed: 0.18, green: 0.44, blue: 0.93, alpha: 1),
                    NSColor(srgbRed: 0.48, green: 0.35, blue: 0.97, alpha: 1)])!.draw(in: path, angle: -60)

// "</>" glyph
let para = NSMutableParagraphStyle()
para.alignment = .center
let attrs: [NSAttributedString.Key: Any] = [
    .font: NSFont.monospacedSystemFont(ofSize: 330, weight: .bold),
    .foregroundColor: NSColor.white,
    .paragraphStyle: para,
]
let text = NSAttributedString(string: "</>", attributes: attrs)
let th = text.size().height
text.draw(in: NSRect(x: rect.minX, y: rect.midY - th / 2 + 40, width: rect.width, height: th))

// check mark badge
let badge = NSRect(x: rect.maxX - 300, y: rect.minY + 70, width: 230, height: 230)
NSColor(srgbRed: 0.07, green: 0.62, blue: 0.38, alpha: 1).setFill()
NSBezierPath(ovalIn: badge).fill()
let check = NSBezierPath()
check.move(to: NSPoint(x: badge.minX + 58, y: badge.midY + 2))
check.line(to: NSPoint(x: badge.minX + 100, y: badge.minY + 64))
check.line(to: NSPoint(x: badge.maxX - 52, y: badge.maxY - 66))
check.lineWidth = 30
check.lineCapStyle = .round
check.lineJoinStyle = .round
NSColor.white.setStroke()
check.stroke()

NSGraphicsContext.restoreGraphicsState()
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
