#!/bin/bash
# Build dist/ClassJudge.app (universal: Apple silicon + Intel), dist/ClassJudge-<version>.dmg
# and dist/ClassJudge-<version>-macOS.zip.
#
# Needs: Xcode Command Line Tools (swiftc, iconutil, hdiutil, codesign) and internet
# access once, to download the editor libraries that are bundled into the app.
#
# Optional: SIGN_IDENTITY="Developer ID Application: …" to sign with a real certificate
# (default: ad-hoc signature).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
VERSION="$(/usr/bin/python3 -c 'import classjudge; print(classjudge.__version__)')"
DIST="$ROOT/dist"
BUILD="$ROOT/dist/build"
APP="$DIST/ClassJudge.app"
SIGN_IDENTITY="${SIGN_IDENTITY:--}"

echo "==> ClassJudge $VERSION"
rm -rf "$BUILD" "$APP" "$DIST"/ClassJudge-*.dmg "$DIST"/ClassJudge-*.zip
mkdir -p "$BUILD" "$APP/Contents/MacOS" "$APP/Contents/Resources/app"

echo "==> Front-end libraries"
/usr/bin/python3 -m classjudge.vendor

echo "==> Bundling server"
RES="$APP/Contents/Resources/app"
rsync -a --exclude '__pycache__' --exclude '*.pyc' --exclude '.DS_Store' \
  classjudge web include examples mcp_stdio.py LICENSE README.md "$RES/"

echo "==> Compiling app (arm64 + x86_64)"
for arch in arm64 x86_64; do
  swiftc -O -swift-version 5 -target "$arch-apple-macos12.0" \
    -o "$BUILD/ClassJudge-$arch" macos/ClassJudgeApp.swift -framework AppKit -framework WebKit
done
lipo -create -output "$APP/Contents/MacOS/ClassJudge" "$BUILD/ClassJudge-arm64" "$BUILD/ClassJudge-x86_64"

echo "==> Icon"
swift macos/make_icon.swift "$BUILD/icon-1024.png"
ICONSET="$BUILD/AppIcon.iconset"
mkdir -p "$ICONSET"
for s in 16 32 128 256 512; do
  sips -z $s $s "$BUILD/icon-1024.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  d=$((s * 2))
  sips -z $d $d "$BUILD/icon-1024.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>ClassJudge</string>
  <key>CFBundleDisplayName</key><string>ClassJudge</string>
  <key>CFBundleIdentifier</key><string>io.github.orangetheorange.classjudge</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>ClassJudge</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.education</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSHumanReadableCopyright</key><string>MIT License</string>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>NSLocalNetworkUsageDescription</key><string>ClassJudge serves coding problems to students on your local network.</string>
</dict></plist>
PLIST

echo "==> Signing ($SIGN_IDENTITY)"
codesign --force --deep --options runtime --timestamp=none -s "$SIGN_IDENTITY" "$APP"
codesign --verify --deep --strict "$APP"

echo "==> Zip"
ditto -c -k --sequesterRsrc --keepParent "$APP" "$DIST/ClassJudge-$VERSION-macOS.zip"

echo "==> DMG"
STAGE="$BUILD/dmg"
mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
cat > "$STAGE/READ ME FIRST.txt" <<TXT
ClassJudge $VERSION

1. Drag ClassJudge into the Applications folder.
2. The first time, right-click ClassJudge in Applications and choose Open, then
   click Open again. (The app is not notarized by Apple, so a plain double-click
   is blocked the first time.)
   If macOS says the app is damaged, run in Terminal:
       xattr -dr com.apple.quarantine /Applications/ClassJudge.app
3. If asked, install Apple's Command Line Tools (Python 3 and the C++ compiler).
4. Install a JDK (for example Temurin 25 from adoptium.net) for Java support.

Your data is kept in ~/Library/Application Support/ClassJudge.
More: https://github.com/orangetheorange/CodeChef
TXT
hdiutil create -quiet -volname "ClassJudge $VERSION" -srcfolder "$STAGE" -ov -format UDZO \
  "$DIST/ClassJudge-$VERSION.dmg"
hdiutil verify -quiet "$DIST/ClassJudge-$VERSION.dmg"

rm -rf "$BUILD"
echo "==> Done"
ls -lh "$DIST"
