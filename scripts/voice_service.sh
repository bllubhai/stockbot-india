#!/usr/bin/env bash
#
# voice_service.sh — turn the StockBot voice assistant into an always-on macOS
# service that starts at login and listens for "Hey StockBot".
#
# Usage:
#   ./scripts/voice_service.sh install     # set up + start autostart (at login)
#   ./scripts/voice_service.sh uninstall   # remove autostart completely
#   ./scripts/voice_service.sh start        # start it now
#   ./scripts/voice_service.sh stop         # stop it now (stays installed)
#   ./scripts/voice_service.sh status       # is it running?
#   ./scripts/voice_service.sh logs         # tail the log
#
# It runs `voice.py --wake`, so nothing happens until you say "Hey StockBot".
#
set -euo pipefail

LABEL="com.stockbot.voice"
PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
LOG="$PROJECT/data/voice.log"

PYTHON="$PROJECT/venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3)"

write_plist() {
  mkdir -p "$HOME/Library/LaunchAgents" "$PROJECT/data"
  cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>            <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${PYTHON}</string>
    <string>${PROJECT}/voice.py</string>
    <string>--wake</string>
  </array>
  <key>WorkingDirectory</key> <string>${PROJECT}</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PYTHONUNBUFFERED</key><string>1</string>
    <key>STOCKBOT_SERVICE</key><string>1</string>
  </dict>
  <key>RunAtLoad</key>        <true/>
  <key>KeepAlive</key>        <true/>
  <key>StandardOutPath</key>  <string>${LOG}</string>
  <key>StandardErrorPath</key><string>${LOG}</string>
  <key>ProcessType</key>      <string>Interactive</string>
</dict>
</plist>
PLIST
}

case "${1:-}" in
  install)
    write_plist
    launchctl unload "$PLIST" 2>/dev/null || true
    launchctl load -w "$PLIST"
    echo "✅ Installed and started. It will also start automatically at login."
    echo "   Say \"Hey StockBot\" then a command (scan / summary / open dashboard)."
    echo "   Log: $LOG"
    ;;
  uninstall)
    launchctl unload -w "$PLIST" 2>/dev/null || true
    rm -f "$PLIST"
    echo "🗑️  Uninstalled. It will no longer start at login."
    ;;
  start)
    [ -f "$PLIST" ] || { echo "Not installed. Run: $0 install"; exit 1; }
    launchctl load -w "$PLIST" 2>/dev/null || launchctl kickstart "gui/$(id -u)/${LABEL}"
    echo "▶️  Started."
    ;;
  stop)
    launchctl unload "$PLIST" 2>/dev/null || launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
    echo "⏹️  Stopped (still installed; use 'start' to resume, 'uninstall' to remove)."
    ;;
  status)
    # Capture the match into a var (no `grep -q` in the pipe — early-exit + pipefail
    # would make launchctl take SIGPIPE and falsely report "not running").
    match="$(launchctl list | grep "$LABEL" || true)"
    if [ -n "$match" ]; then
      echo "🟢 Running (always-on, waiting for \"Hey StockBot\")."
      echo "   $match"
    else
      echo "⚪ Not running."
    fi
    ;;
  logs)
    echo "Tailing $LOG  (Ctrl+C to stop)…"
    touch "$LOG"; tail -f "$LOG"
    ;;
  *)
    echo "Usage: $0 {install|uninstall|start|stop|status|logs}"
    exit 1
    ;;
esac
