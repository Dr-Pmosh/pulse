#!/usr/bin/env bash
# Removes Pulse. Your recorded history is kept unless you answer "y".
set -uo pipefail
systemctl --user disable --now pulse-collector.service pulse-phone.service pulse-activity.service 2>/dev/null
rm -f "$HOME/.config/systemd/user/pulse-collector.service" "$HOME/.config/systemd/user/pulse-phone.service" "$HOME/.config/systemd/user/pulse-activity.service"
systemctl --user daemon-reload
rm -rf "$HOME/.local/share/pulse-app"
rm -f "$HOME/.local/share/nemo/actions"/pulse-dupes-*.nemo_action
rm -f "$HOME"/.local/share/icons/hicolor/*/apps/pulse-laptop-dashboard.png
rm -f "$HOME/.local/share/applications/pulse.desktop" "$HOME/.local/share/applications/pulse-fix.desktop" "$HOME/.local/share/icons/hicolor/scalable/apps/pulse-laptop-dashboard.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/pulse.svg"
rm -f "$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")/pulse.desktop"
echo "Removing the admin helper and battery-limit service (asks for your password)…"
sudo systemctl disable pulse-battery-limit.service 2>/dev/null
sudo systemctl disable --now pulse-smart.timer pulse-nethogs.service pulse-watchdog.timer pulse-watchdog-now.path 2>/dev/null
[ -f /etc/pulse/rescue-access ] && sudo /usr/local/libexec/pulse-helper rescue_access:off >/dev/null 2>&1
sudo rm -f /etc/systemd/system/pulse-watchdog.service /etc/systemd/system/pulse-watchdog.timer /etc/systemd/system/pulse-watchdog-now.path /usr/local/bin/pulse-rescue
sudo rm -f /etc/systemd/system/pulse-smart.service /etc/systemd/system/pulse-smart.timer /etc/systemd/system/pulse-nethogs.service /etc/tlp.d/50-pulse.conf
sudo rm -rf /var/lib/pulse
sudo rm -f /usr/local/libexec/pulse-helper /etc/systemd/system/pulse-battery-limit.service /etc/pulse/battery-limit
sudo rmdir /etc/pulse 2>/dev/null
sudo systemctl daemon-reload
read -r -p "Also delete your recorded history and settings? [y/N] " a
if [ "${a,,}" = "y" ]; then rm -rf "$HOME/.local/share/pulse" "$HOME/.config/pulse"; echo "History deleted."; fi
echo "Pulse removed. (The battery charge limit stays until the next restart.)"
