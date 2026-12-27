# Pulse

A quiet, private health dashboard for a laptop running Linux Mint.

- **Home**: everything at a glance; only shows problems.
- **Usage**: internet use (per minute / hour / day / month, any period), internet speed history,
  internet use per app (estimate, or exact with NetHogs), speed tests with several connections, jitter and lag-when-busy, temperature, battery, power use, processor, memory and disk, as graphs or tables.
- **Checks**: battery health (both batteries), heat and slow-downs, drive health (SSD wear), TRIM,
  updates, firmware (incl. the Thunderbolt fix), firewall, encryption, snapshots, clean-up and tune-ups.
  "Fix the safe things" applies only safe fixes; everything else is one button at a time.
- **Live**: every second: each processor core, temperatures, fan, memory, drive and internet speed, graphics, power; program list with End.
- **Clean-up**: exact duplicates (parallel, remembers files so re-scans take seconds), similar photos (resized/re-saved), empty folders,
  broken shortcuts, biggest files (ranked against your current biggest file: Huge / Very big / Big); moves chosen ones to the Trash (never every copy).
- Suggested junk: one button finds installers (and which apps are already installed), unfinished downloads, files downloaded twice, archives already unpacked, old Pulse installers, crash logs, torrents and old downloads. Nothing is pre-ticked; review and tick each one, or tick the "very likely junk" groups.
- Biggest files (any big file, also inside hidden app folders and the Trash; scan your other drive too) and files not opened in 6+ months: tick them, then Move to Trash or Move to another drive (lands in "From laptop", same folders; copied and checked before removal).
- Also: app caches cleared with BleachBit (caches only), Disk Usage Analyzer shortcut, right-click "Find duplicates here" in Files.
- **Network**: which internet services each app talks to (+ OpenSnitch to block apps), who's on the home network (named, "new" badge), Wi-Fi signal, router response, router settings link.
- **Server**: is the home server (Home Assistant) up? One click to open it.
- **Toolbox**: Android phones (screen mirroring, photo backup, restart modes) and iPhone backup, via adb/scrcpy/libimobiledevice;
  what's plugged in over USB; IR remote tips; KDE Connect (phone over Wi-Fi: ring, message, pair).
- **Projector**: smart (Android) projector over Wi-Fi: remote (also keyboard arrows), type text, open apps, open YouTube/web links, send videos/music/photos (auto-play) or install .apk, see its screen, control it from the laptop (scrcpy), sleep/wake/restart, temperature and storage. HDMI projector mode (mirror / extra screen / projector only, no sleep or lock, no pop-ups, sound to HDMI, one click back to normal). Wireless display (Miracast/Chromecast) via GNOME Network Displays. Background music: keep your own songs on the projector, play shuffled or in order, volume, stop; silence the home screen's (or any app's) own music and turn it back on. Works with the Wii Menu Music home-screen app: pick any song as the home-screen music (converted to Ogg automatically, original kept and restorable), silence it or turn it back on. Find scans the whole home network. No software sleep/wake (it can silence some projectors' speakers).
- **Laptop**: battery modes (Saver/Balanced/Performance via TLP, full TLP report), drive health details
  (every SMART value, error and self-test log) and drive self-tests (quick/full, progress shown); hardware details + "Copy report for AI" (personal details left out).

## Install / update
Download `pulse-x.y.run` to Downloads and run:

    bash ~/Downloads/pulse-x.y.run

(Later updates: Settings → Updates → Install update. From source: `bash install.sh`; build the .run with `./make-run.sh`.)

It asks for your password once. Then open **Pulse** from the menu or the desktop icon.

## Remove

    bash ~/.local/share/pulse-app/uninstall.sh

## License
MIT, see [LICENSE](LICENSE).

## Privacy and security
- Everything stays on the laptop (`~/.local/share/pulse`). No accounts, cloud, analytics or tracking.
- The only internet traffic is the optional speed test to speed.cloudflare.com (adjustable or off in Settings).
- The network check only pings addresses inside your own home network, and only runs automatically on the
  network where you first ran it by hand.
- Per-app internet use is read from your own connections (`ss`), no admin rights, nothing captured.
- The window talks to Pulse over a private local connection protected by a random key.
- System changes go through one small helper (`/usr/local/libexec/pulse-helper`) that can only
  perform a fixed list of actions, and only after you type your password.
- Open source: every file here is readable Python, HTML, CSS and JavaScript. No third-party code.

## What runs in the background
`pulse-collector` (a systemd user service) wakes once a minute, saves one small row of numbers and sleeps.
Lowest priority, max 10% of one CPU core, typically under 30 MB of memory. No pop-ups, ever.
Check it with `systemctl --user status pulse-collector`.

## Multitasking
Long jobs (copy search, speed test, network check, cache clean, drive test, installs) run in the background,
several at once. The sidebar shows what's running, with progress and Stop.
