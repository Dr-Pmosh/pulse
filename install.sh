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
# Offline (e.g. from the rescue kit)? Carry on with what's already installed.
sudo apt-get update -qq || echo "(No internet: skipping the package list update)"
# --no-install-recommends stops smartmontools from pulling in a mail server
sudo apt-get install -y --no-install-recommends $PKGS || echo "(Some packages couldn't be installed now; Pulse still works, try again when online)"

say "Installing the admin helper (the only part that can change system settings)"
sudo install -D -o root -g root -m 755 "$SRC/helper/pulse-helper" /usr/local/libexec/pulse-helper
# "pulse-rescue": the Laptop Fixer for a terminal, for when the window won't open (sudo pulse-rescue)
sudo tee /usr/local/bin/pulse-rescue >/dev/null <<'RESCUE'
#!/bin/sh
# Pulse Laptop Fixer in a terminal.  sudo pulse-rescue  = check and fix;  pulse-rescue check  = only look
if [ "$1" = "check" ]; then exec /usr/bin/python3 -I /usr/local/libexec/pulse-helper --text check; fi
exec /usr/bin/python3 -I /usr/local/libexec/pulse-helper --text fix
RESCUE
sudo chmod 755 /usr/local/bin/pulse-rescue

# The watchdog changes network settings by itself, so new installs leave it off (switch: Fix it > Watchdog).
# Where it's already on, updating Pulse keeps it on and refreshes it.
if [ -f /etc/systemd/system/pulse-watchdog.timer ]; then
  say "Keeping the watchdog on (repairs internet/DNS by itself; off switch in Fix it)"
  sudo /usr/local/libexec/pulse-helper watchdog_set:on >/dev/null 2>&1 || true
fi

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
# full copy of Pulse for the rescue kit (USB stick / offline copy, made from Fix it)
mkdir -p "$APP/kit"
tar -C "$SRC" --exclude=.git --exclude='__pycache__' --exclude='*.run' -cf - . | tar -C "$APP/kit" -xf -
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
Comment=Health, usage and tune-ups for this computer
Exec=$APP/bin/pulse
StartupNotify=true
Icon=$ICON_FILE
Terminal=false
Categories=System;Monitor;Utility;
Keywords=battery;internet;usage;speed;health;temperature;ssd;
StartupWMClass=pulse
Actions=bored;working;relaxing;

[Desktop Action bored]
Name=I'm bored
Exec=$APP/bin/pulse-mood bored

[Desktop Action working]
Name=I'm working
Exec=$APP/bin/pulse-mood working

[Desktop Action relaxing]
Name=I'm relaxing
Exec=$APP/bin/pulse-mood relaxing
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

# "Fix my laptop" menu entry: opens Pulse straight on the Fix it tab
cat > "$HOME/.local/share/applications/pulse-fix.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Fix my laptop
GenericName=Laptop Fixer
Comment=Something wrong? Check and fix internet, Wi-Fi, DNS, disk and more
Exec=$APP/bin/pulse --fix
Icon=$ICON_FILE
Terminal=false
Categories=System;Utility;
Keywords=fix;repair;internet;wifi;dns;rescue;broken;help;
DESK
update-desktop-database -q "$HOME/.local/share/applications" 2>/dev/null || true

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
# phone rescue page (off until you turn it on in Fix it; listens on Tailscale only)
cat > "$HOME/.config/systemd/user/pulse-phone.service" <<UNIT
[Unit]
Description=Pulse phone rescue page (Tailscale only, your devices only)

[Service]
ExecStart=$APP/bin/pulse-phone
Restart=on-failure
RestartSec=30
Nice=10
MemoryMax=80M

[Install]
WantedBy=default.target
UNIT
# time tracking (off until you turn it on in the Time tab)
cat > "$HOME/.config/systemd/user/pulse-activity.service" <<UNIT
[Unit]
Description=Pulse time tracking (which window, how long, how many clicks)

[Service]
ExecStart=$APP/bin/pulse-activity
Restart=on-failure
RestartSec=30
Nice=10
MemoryMax=120M

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user try-restart pulse-activity.service 2>/dev/null || true
systemctl --user try-restart pulse-phone.service 2>/dev/null || true
systemctl --user enable --now pulse-collector.service
systemctl --user restart pulse-collector.service

say "Done!"
echo "If the panel still shows an old icon, log out and back in once."
echo "Open Pulse from the menu (search 'Pulse') or the icon on your desktop."
echo "To remove Pulse later: bash ~/.local/share/pulse-app/uninstall.sh"
