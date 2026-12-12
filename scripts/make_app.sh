#!/bin/bash
# Build a small "ClassJudge.app" launcher you can keep in /Applications or the Dock.
# It opens a Terminal window running start.command from this folder (so you can see
# the student address and stop the server with Ctrl+C).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:-$ROOT/dist}"
APP="$OUT/ClassJudge.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>ClassJudge</string>
  <key>CFBundleDisplayName</key><string>ClassJudge</string>
  <key>CFBundleIdentifier</key><string>io.github.classjudge.launcher</string>
  <key>CFBundleVersion</key><string>1.0.0</string>
  <key>CFBundleShortVersionString</key><string>1.0.0</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>ClassJudge</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
</dict></plist>
PLIST
cat > "$APP/Contents/MacOS/ClassJudge" <<LAUNCH
#!/bin/bash
open -a Terminal "$ROOT/start.command"
LAUNCH
chmod +x "$APP/Contents/MacOS/ClassJudge"
echo "Built $APP"
echo "Drag it to /Applications or the Dock. Keep the ClassJudge folder at: $ROOT"
