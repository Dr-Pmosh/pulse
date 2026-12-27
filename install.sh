#!/usr/bin/env bash
# Pulse installer for Linux Mint (also works on Ubuntu / Debian-based systems).
# Run it from this folder:   bash install.sh
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP="$HOME/.local/share/pulse-app"
say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }

if [ "$(id -u)" = 0 ]; then echo "Please run this as your normal user (not with sudo)."; exit 1; fi

say "Installing the few system parts Pulse needs (asks for your password once)"
PKGS="python3 python3-gi python3-pil smartmontools"
if apt-cache show gir1.2-webkit2-4.1 >/dev/null 2>&1; then PKGS="$PKGS gir1.2-webkit2-4.1"; else PKGS="$PKGS gir1.2-webkit2-4.0"; fi
command -v pkexec >/dev/null || PKGS="$PKGS pkexec"
command -v ffmpeg >/dev/null || PKGS="$PKGS ffmpeg"  # converts songs for the projector's home-screen music
sudo apt-get update -qq
# --no-install-recommends stops smartmontools from pulling in a mail server
sudo apt-get install -y --no-install-recommends $PKGS

say "Installing the admin helper (the only part that can change system settings)"
sudo install -D -o root -g root -m 755 "$SRC/helper/pulse-helper" /usr/local/libexec/pulse-helper

say "Setting up daily drive-health reading (lets Pulse show drive details without a password)"
sudo tee /etc/systemd/system/pulse-smart.service >/dev/null <<UNIT
[Unit]
Description=Pulse: read drive health

[Service]
Type=oneshot
Nice=19
IOSchedulingClass=idle
ExecStart=/usr/local/libexec/pulse-helper smart_dump
UNIT
sudo tee /etc/systemd/system/pulse-smart.timer >/dev/null <<UNIT
[Unit]
Description=Pulse: read drive health daily

[Timer]
OnBootSec=10min
OnUnitActiveSec=1d
Persistent=true

[Install]
WantedBy=timers.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now pulse-smart.timer >/dev/null 2>&1 || true
sudo /usr/local/libexec/pulse-helper smart_dump >/dev/null 2>&1 || true
# restart the accurate app tracker (if turned on) so it uses this version
sudo systemctl try-restart pulse-nethogs.service 2>/dev/null || true

say "Copying Pulse to $APP"
rm -rf "$APP"
mkdir -p "$APP"
cp -r "$SRC/bin" "$SRC/pulse" "$APP/"
cp "$SRC/uninstall.sh" "$APP/uninstall.sh"
find "$APP" -name '__pycache__' -prune -exec rm -rf {} +
chmod +x "$APP/bin/"*

say "Adding the app icon and menu entry"
ICONS="$HOME/.local/share/icons/hicolor"
rm -f "$ICONS/scalable/apps/pulse.svg"   # old name from v1.0/1.1
install -D -m 644 "$SRC/pulse/web/icon.svg" "$ICONS/scalable/apps/pulse-laptop-dashboard.svg"
for s in 16 24 32 48 64 128 256; do
  install -D -m 644 "$SRC/pulse/web/png/$s.png" "$ICONS/${s}x${s}/apps/pulse-laptop-dashboard.png"
done
ICON_FILE="$APP/pulse/web/png/256.png"   # direct path: no theme or cache can swap it
mkdir -p "$HOME/.local/share/applications"
# remove any older Pulse launchers that could still carry the old icon
for f in "$HOME/.local/share/applications"/pulse*.desktop; do [ -e "$f" ] && rm -f "$f"; done
cat > "$HOME/.local/share/applications/pulse.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Pulse
GenericName=Laptop health dashboard
Comment=Health, usage and tune-ups for this laptop
Exec=$APP/bin/pulse
StartupNotify=true
Icon=$ICON_FILE
Terminal=false
Categories=System;Monitor;Utility;
Keywords=battery;internet;usage;speed;health;temperature;ssd;
StartupWMClass=pulse
DESK
[ -f "$ICONS/index.theme" ] || cp /usr/share/icons/hicolor/index.theme "$ICONS/" 2>/dev/null || true
gtk-update-icon-cache -f -t -q "$ICONS" 2>/dev/null || true
# remove the panel's cached copy of the old icon (panel launchers / grouped window list)
rm -rf "$HOME/.cache/cinnamon"/*icon* 2>/dev/null || true
update-desktop-database -q "$HOME/.local/share/applications" 2>/dev/null || true
DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || true)"; [ -n "$DESKTOP_DIR" ] || DESKTOP_DIR="$HOME/Desktop"
if [ -d "$DESKTOP_DIR" ]; then
  for f in "$DESKTOP_DIR"/[Pp]ulse*.desktop; do [ -e "$f" ] && rm -f "$f"; done
  cp "$HOME/.local/share/applications/pulse.desktop" "$DESKTOP_DIR/pulse.desktop"
  chmod +x "$DESKTOP_DIR/pulse.desktop"
  gio set "$DESKTOP_DIR/pulse.desktop" metadata::trusted true 2>/dev/null || true
fi

say "Adding 'Find duplicates here' to the right-click menu in Files (Nemo)"
ACT="$HOME/.local/share/nemo/actions"
mkdir -p "$ACT"
cat > "$ACT/pulse-dupes-folder.nemo_action" <<NA
[Nemo Action]
Name=Find duplicates here
Comment=Look for duplicate files in this folder with Pulse
Exec=$APP/bin/pulse --cleanup %F
Icon-Name=pulse-laptop-dashboard
Selection=s
Extensions=dir;
NA
cat > "$ACT/pulse-dupes-here.nemo_action" <<NA
[Nemo Action]
Name=Find duplicates here
Comment=Look for duplicate files in this folder with Pulse
Exec=$APP/bin/pulse --cleanup %P
Icon-Name=pulse-laptop-dashboard
Selection=none
Extensions=any;
NA

say "Starting the quiet background recorder"
mkdir -p "$HOME/.config/systemd/user"
cat > "$HOME/.config/systemd/user/pulse-collector.service" <<UNIT
[Unit]
Description=Pulse background recorder (internet use, temperature, battery)

[Service]
ExecStart=$APP/bin/pulse-collector
Restart=on-failure
RestartSec=30
Nice=19
IOSchedulingClass=idle
CPUQuota=10%
MemoryMax=120M

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user enable --now pulse-collector.service
systemctl --user restart pulse-collector.service

say "Done!"
echo "If the panel still shows an old icon, log out and back in once."
echo "Open Pulse from the menu (search 'Pulse') or the icon on your desktop."
echo "To remove Pulse later: bash ~/.local/share/pulse-app/uninstall.sh"
