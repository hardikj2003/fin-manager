#!/bin/zsh
# Build "Fin Manager.app" and install it into /Applications.
# The app runs the code in this project folder, so re-run this after pulling changes
# (or just rebuild the dashboard; the app picks up Python changes on its next launch).
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$ROOT/build"
APP="$BUILD/Fin Manager.app"
cd "$ROOT"

echo "→ Python environment"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q --upgrade pip
fi
.venv/bin/pip install -q -r requirements.txt

echo "→ Dashboard"
(cd web && { [ -d node_modules ] || npm install --silent; } && npx vite build --logLevel error)

echo "→ Native wrapper"
mkdir -p "$BUILD"
swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos13.0" -o "$BUILD/FinManager" \
  macapp/FinManager.swift -framework Cocoa -framework WebKit
# offline OCR for image-only PDF statements (used by finmgr/importers/ocr.py)
swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos13.0" -o "$BUILD/fm-ocr" \
  macapp/ocr.swift -framework AppKit -framework PDFKit -framework Vision

echo "→ Icon"
if [ ! -f "$BUILD/AppIcon.icns" ] || [ macapp/make_icon.py -nt "$BUILD/AppIcon.icns" ]; then
  ICONSET="$BUILD/AppIcon.iconset"
  rm -rf "$ICONSET" && mkdir -p "$ICONSET"
  .venv/bin/python macapp/make_icon.py "$BUILD/icon_1024.png"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$BUILD/icon_1024.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
    sips -z $((s * 2)) $((s * 2)) "$BUILD/icon_1024.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$ICONSET" -o "$BUILD/AppIcon.icns"
fi

echo "→ App bundle"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BUILD/FinManager" "$APP/Contents/MacOS/FinManager"
cp "$BUILD/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Fin Manager</string>
  <key>CFBundleDisplayName</key><string>Fin Manager</string>
  <key>CFBundleIdentifier</key><string>com.finmanager.app</string>
  <key>CFBundleExecutable</key><string>FinManager</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>$(date +%Y%m%d%H%M)</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.finance</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>NSDesktopFolderUsageDescription</key><string>Fin Manager keeps its data and statement inbox in your project folder.</string>
  <key>FMProjectPath</key><string>$ROOT</string>
</dict>
</plist>
PLIST
codesign --force --sign - "$APP" >/dev/null 2>&1

echo "→ Installing to /Applications"
rm -rf "/Applications/Fin Manager.app"
cp -R "$APP" "/Applications/Fin Manager.app"
echo "Done. Open “Fin Manager” from Applications or Spotlight."
