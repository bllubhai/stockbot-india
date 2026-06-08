#!/usr/bin/env bash
#
# Install the weekly StockBot scan as a macOS launchd job.
# ---------------------------------------------------------------------------
# Generates a LaunchAgent plist with absolute paths and loads it. launchd runs
# the scan every Sunday at 18:00 local time; if the Mac is asleep at that time,
# launchd runs it on the next wake (so a closed laptop doesn't miss the window).
#
#   Install:    bash scripts/install_scheduler.sh
#   Uninstall:  bash scripts/install_scheduler.sh --uninstall
#   Run now:    launchctl start com.stockbot.weeklyscan
#   Logs:       ls stockbot/logs/
# ---------------------------------------------------------------------------
set -euo pipefail

PROJ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LABEL="com.stockbot.weeklyscan"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
RUNNER="$PROJ/scripts/weekly_scan.sh"

if [[ "${1:-}" == "--uninstall" ]]; then
    launchctl unload "$PLIST" 2>/dev/null || true
    rm -f "$PLIST"
    echo "Uninstalled $LABEL"
    exit 0
fi

chmod +x "$RUNNER"
mkdir -p "$HOME/Library/LaunchAgents"

cat > "$PLIST" <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>            <string>${LABEL}</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>${RUNNER}</string>
    </array>
    <key>StartCalendarInterval</key>
    <dict>
        <key>Weekday</key> <integer>0</integer>   <!-- 0 = Sunday -->
        <key>Hour</key>    <integer>18</integer>
        <key>Minute</key>  <integer>0</integer>
    </dict>
    <key>StandardOutPath</key>  <string>${PROJ}/logs/launchd.out.log</string>
    <key>StandardErrorPath</key><string>${PROJ}/logs/launchd.err.log</string>
    <key>RunAtLoad</key>        <false/>
</dict>
</plist>
PLIST_EOF

launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"

echo "Installed $LABEL — weekly scan every Sunday 18:00 (catches up on wake)."
echo "  plist:    $PLIST"
echo "  test now: launchctl start $LABEL   (then tail $PROJ/logs/)"
