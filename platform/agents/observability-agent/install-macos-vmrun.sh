#!/bin/bash
# Run macos-vmrun-textfile.sh every minute under launchd.
# Re-run after moving the checkout. The job runs the script from this checkout,
# so `git pull` updates it.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
brew_bin=$(command -v brew || true)
for candidate in /opt/homebrew/bin/brew /usr/local/bin/brew; do
  [ -n "$brew_bin" ] || { [ -x "$candidate" ] && brew_bin=$candidate; }
done
[ -n "$brew_bin" ] || { echo "Homebrew is required" >&2; exit 2; }
textfile="$("$brew_bin" --prefix)/var/lib/alloy/textfile"
[ -d "$textfile" ] || { echo "missing $textfile; run install-macos.sh first" >&2; exit 2; }

label=sh.homelab.vmrun-textfile
plist="$HOME/Library/LaunchAgents/$label.plist"
cat > "$plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$here/macos-vmrun-textfile.sh</string>
    <string>$textfile</string>
  </array>
  <key>StartInterval</key><integer>60</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardErrorPath</key><string>/tmp/$label.err</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$plist"
sleep 2
cat "$textfile/vmware.prom"
