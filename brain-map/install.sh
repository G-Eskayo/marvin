#!/usr/bin/env bash
# Build DesktopLive and install it as a launchd agent — the MARVIN brain map
# rendered as live desktop wallpaper (RunAtLoad + KeepAlive, survives logout).
set -euo pipefail

BRAIN_MAP_DIR="$HOME/.agents/brain-map"
PLIST_SRC="$BRAIN_MAP_DIR/launchd/com.marvin.desktoplive.plist"
PLIST_DEST="$HOME/Library/LaunchAgents/com.marvin.desktoplive.plist"
OLD_RESTART_PLIST="$HOME/Library/LaunchAgents/com.marvin.desktoplive-restart.plist"
LOG_DIR="$HOME/.claude/logs"

mkdir -p "$LOG_DIR"

echo "→ Generating the graph from the live manifest..."
~/.agents/venv/bin/python "$BRAIN_MAP_DIR/generate.py"

echo "→ Compiling DesktopLive..."
APP_BUNDLE="$BRAIN_MAP_DIR/DesktopLive/DesktopLive.app"
APP_BIN_DIR="$APP_BUNDLE/Contents/MacOS"
mkdir -p "$APP_BIN_DIR"
( cd "$BRAIN_MAP_DIR/DesktopLive" && swiftc -O main.swift EventLog.swift Recovery.swift Activity.swift -o "$APP_BIN_DIR/DesktopLive" )

# A bare binary (no .app bundle) leaves LSUIElement/accessory status to a
# runtime NSApp.setActivationPolicy() call inside applicationDidFinishLaunching
# — which runs *after* the OS has already registered the process, so there's
# a real window where it can flash into the Dock/menu bar (seen live on two
# machines). Info.plist's LSUIElement is read before the app's own code runs
# at all, closing that gap for good.
cat > "$APP_BUNDLE/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key>
    <string>DesktopLive</string>
    <key>CFBundleIdentifier</key>
    <string>com.marvin.desktoplive</string>
    <key>CFBundleName</key>
    <string>DesktopLive</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>1.0</string>
    <key>LSUIElement</key>
    <true/>
</dict>
</plist>
PLIST

# Unload first if already installed (allows re-install)
if launchctl list | grep -q "com.marvin.desktoplive"; then
    launchctl bootout "gui/$(id -u)/com.marvin.desktoplive" 2>/dev/null || true
    echo "Unloaded existing agent."
fi

cp "$PLIST_SRC" "$PLIST_DEST"
launchctl bootstrap "gui/$(id -u)" "$PLIST_DEST"

# The old daily 4 a.m. kill (com.marvin.desktoplive-restart) is gone: the app
# now reloads a page that stops drawing by itself (#176). Remove it wherever
# an earlier install left it.
# Only suppress "not loaded" (normal when the old job was never installed or already removed).
# Real failures (permissions, etc.) should be visible.
out=$(launchctl bootout "gui/$(id -u)/com.marvin.desktoplive-restart" 2>&1)
rc=$?
# Exit code 0: successfully unloaded.
# Non-zero: either not loaded (expected) or a real error. Check if it's just "not loaded".
if [ $rc -ne 0 ] && ! echo "$out" | grep -qE "(No such process|Could not find service|not in a loaded state)"; then
    # It's a real error, not just "not loaded"
    echo "ERROR: Failed to unload com.marvin.desktoplive-restart (a real error, not just 'not loaded')"
    echo "$out"
    exit 1
fi
rm -f "$OLD_RESTART_PLIST"

echo "✓ com.marvin.desktoplive installed."
echo "  Runs at every login, restarts on crash. Logs → $LOG_DIR/desktoplive*.log"
echo "  Regenerate the graph after skill changes: ~/.agents/venv/bin/python $BRAIN_MAP_DIR/generate.py"
echo "  (this now also runs automatically via the rebuild-manifest hook — see architecture.md ADR notes)"
echo "  Showcase without touching anything real: ~/.agents/venv/bin/python $BRAIN_MAP_DIR/demo.py"
echo "  To uninstall: launchctl bootout gui/\$(id -u)/com.marvin.desktoplive && rm $PLIST_DEST"
