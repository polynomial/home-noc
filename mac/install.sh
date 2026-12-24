#!/bin/bash
# Build LightBar.app and start it now and at every login.
#   mac/install.sh http://mon.local/lights/
#   mac/install.sh --uninstall
# Needs the Swift compiler from Apple's command line tools (xcode-select --install).
set -euo pipefail

id=org.home-noc.LightBar
app="${LIGHTBAR_APP:-$HOME/Applications/LightBar.app}"
agent="$HOME/Library/LaunchAgents/$id.plist"

if [ "${1:-}" = --uninstall ]; then
  launchctl bootout "gui/$(id -u)/$id" 2>/dev/null || true
  rm -rf "$app" "$agent"
  echo "Removed $app"
  exit
fi
url="${1:?usage: mac/install.sh http://mon.local/lights/ | --uninstall}"
[[ "$url" =~ ^https?://[A-Za-z0-9.:/_-]+/$ ]] || { echo "The address must look like http://mon.local/lights/ and end in a slash" >&2; exit 2; }

mkdir -p "$app/Contents/MacOS"
/usr/bin/xcrun swiftc -O -o "$app/Contents/MacOS/LightBar" "$(dirname "$0")/LightBar.swift"
cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>$id</string>
  <key>CFBundleName</key><string>LightBar</string>
  <key>CFBundleExecutable</key><string>LightBar</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSUIElement</key><true/>
  <key>LightsURL</key><string>$url</string>
  <key>NSLocalNetworkUsageDescription</key><string>To reach the lights controller at $url</string>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
PLIST
codesign --force --sign - "$app"
[ -n "${LIGHTBAR_BUILD_ONLY:-}" ] && { echo "Built $app"; exit; }

mkdir -p "$(dirname "$agent")"
cat > "$agent" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$id</string>
  <key>ProgramArguments</key><array><string>$app/Contents/MacOS/LightBar</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
</dict></plist>
PLIST
launchctl bootout "gui/$(id -u)/$id" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$agent"
echo "LightBar is running. If macOS asks, allow it to find devices on your local network."
