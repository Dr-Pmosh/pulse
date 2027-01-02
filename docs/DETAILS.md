# Pulse: every feature in detail

The short version is in the [README](../README.md).

- **Home**: everything at a glance; only shows problems.
- **Fix it** (Laptop Fixer): "Something wrong? Fix it." Checks the internet step by step (network service, Wi-Fi radio,
  connection, router, internet, DNS, Tailscale VPN, clock), plus disk, memory/swap, battery, failed services and stuck updates,
  all **offline**, and gives one plain verdict. One-click repairs (restore DNS, undo a VPN DNS takeover, restart the network,
  Wi-Fi on, free space, finish interrupted updates, restart a failed service, Bluetooth, printing), password once.
  Every repair backs up what it changes first; **Backups and undo** puts it back with one click.
  **Problem solver**: pick a symptom (no internet, slow, disk full, no sound, printer…) or describe it; Pulse runs the related
  checks, shows fixes and plain steps. **AI help** (optional, online): sends the diagnosis (no names, addresses or files) to Claude
  and shows the answer; or copy the problem into any AI chat. **Watchdog** (optional): checks every 2 minutes and repairs
  internet/DNS by itself (max 3 times an hour), with a log. **Rescue another laptop**: check and fix another home laptop over
  the home network or Tailscale (SSH); nobody types commands. If the window won't open: `sudo pulse-rescue` in a terminal.
  For internet trouble the problem solver walks the ladder step by step (network, Wi-Fi, router, internet, DNS), spots hotel/cafe
  Wi-Fi login pages, checks Wi-Fi signal and speed against your usual for "slow internet", and tests one website ("is it that
  site or me?"). The watchdog is **off** until you turn it on in Fix it (updating Pulse keeps your choice).
  **Rescue kit**: put everything on a USB stick (or an offline copy in your home folder): fixes any Linux laptop, even without
  Pulse, and can reinstall Pulse offline. **Fix history**: every laptop logs what broke and what fixed it to Home Assistant's
  Logbook, shown in Fix it for all laptops, plus a health sensor per laptop. **Phone alerts** through the Home Assistant app
  when the watchdog fixes something or can't. **From your phone**: a small rescue page over Tailscale (only your own Tailscale
  account gets in) with "Fix the internet now", or SSH from Termius/JuiceSSH and type `sudo pulse-rescue`.
- **Home**: what needs attention, one **Updates** card (computer, firmware, home server) and **Clean now** (update
  downloads, old logs, picture previews, app caches).
- **Full drive**: the watchdog also looks after the drive. While there's plenty of room it sets 2 GB aside. Below 10 GB free it
  clears update downloads and old logs and warns you; below 1 GB it gives those 2 GB back at once and releases most of the
  space ext4 reserves for the system. It never deletes your files or snapshots by itself. Pulse still opens on a
  completely full drive: it works from memory, goes straight to **Fix it** and offers **Make room now**. Timeshift
  snapshots on the same drive are pointed out, with buttons to skip Flatpak apps and to delete the oldest (never the last one).
  The automatic part needs the watchdog switched on; the pop-up warning and the buttons don't.
- **Usage**: internet use (per minute / hour / day / month, any period), internet speed history,
  internet use per app (estimate, or exact with NetHogs), speed tests with several connections, jitter and lag-when-busy, temperature, battery, power use, processor, memory and disk, as graphs or tables.
  **Right now**, every second: each processor core, temperatures, fan, memory, drive and internet speed, graphics, power; program list with End.
- **Checks**: battery health, heat and slow-downs, drive health (SSD wear), TRIM,
  updates, firmware, firewall, encryption, snapshots, clean-up and tune-ups.
  "Fix the safe things" applies only safe fixes; everything else is one button at a time.
  Below the checks, **your hardware**: model, processor, graphics, memory, batteries and drives, "Copy report for AI"
  (personal details left out), drive health details and self-tests, and battery modes (Saver/Balanced/Performance via TLP).
  Settings a computer can't use (no battery, or no charge limit) are hidden.
- **Time** (off until you turn it on): where your screen time goes. Every app and website with its seconds, visits and
  clicks, sorted into themes you can edit; your day on a timeline; when you use the laptop; how long you stay on one
  thing; your "boredom loop" (quick hops round the same places); notifications and which ones pulled you in; one-tap
  moods (also by right-clicking the Pulse icon); video time sorted into kinds (music, how-to, news, gaming and so on, editable); an optional
  nudge when you keep hopping round the same places; and which parts of Pulse you use. Pulse warns you if the phone's data stops arriving. Android phones (LineageOS too) show up
  through ActivityWatch's sync folder. It records window titles, never what you type, and only on this laptop.
  Needs the normal X11 session.
- **GitHub** (bottom left): opens Pulse's page on GitHub in your browser.
- **Colours**: sixteen dark themes. Open **Themes** at the bottom of the sidebar to pick one.
- **Clean-up**: exact duplicates (parallel, remembers files so re-scans take seconds), similar photos (resized/re-saved), empty folders,
  broken shortcuts, biggest files (ranked against your current biggest file: Huge / Very big / Big); moves chosen ones to the Trash (never every copy).
- Biggest files and files not opened in 6+ months: tick them, then Move to Trash or Move to another drive (lands in "From laptop", same folders; copied and checked before removal).
- Also: app caches cleared with BleachBit (caches only), Disk Usage Analyzer shortcut, right-click "Find duplicates here" in Files.
- **Network**: which internet services each app talks to (+ OpenSnitch to block apps), who's on the home network (named, "new" badge), Wi-Fi signal, router response, router settings link.
- AI help and the rescue tools (phone page, rescue USB, rescuing other computers) are under **Advanced** until set up.
- **Server**: your Home Assistant server at a glance: processor, memory, disk, temperature and uptime (via System Monitor),
  waiting updates with Install, quick on/off (folded away) for lights, switches, locks, blinds, scenes and automations, sensors around the house,
  Restart and Make a backup. Connect once with a Home Assistant key; away from home, use Tailscale (no open ports).
- **Toolbox**: Android phones (screen mirroring, photo backup, restart modes) and iPhone backup, via adb/scrcpy/libimobiledevice;
  what's plugged in over USB; IR remote tips; KDE Connect (phone over Wi-Fi: ring, message, pair).

## Install / update
Download `pulse-x.y.run` to Downloads and run:

    bash ~/Downloads/pulse-x.y.run

**Updates are automatic** (from 1.11): Pulse checks this repository's Releases every 6 hours and shows a banner,
"Pulse x.y is ready → Update now". It downloads the new `.run`, checks its SHA-256 fingerprint, runs it in a terminal
(password once) and reopens Pulse. Only github.com is contacted; nothing about the laptop is sent. Off switch and
"Check now" in Settings → Updates. Offline, a newer `pulse-x.y.run` in Downloads is picked up too.

From source: `bash install.sh`; build the .run with `./make-run.sh`.

## Releasing a new version
Change `VERSION` in `pulse/__init__.py` and merge to `main`. The **Release** GitHub Action runs the tests, builds
`pulse-<version>.run` and publishes it as a GitHub release; every installed Pulse then shows the update banner.

It asks for your password once. Then open **Pulse** from the menu or the desktop icon.

## Tests

    python3 -m unittest discover -s tests

## Remove

    bash ~/.local/share/pulse-app/uninstall.sh

## License
MIT, see [LICENSE](../LICENSE).

## Privacy and security
- Everything stays on the laptop (`~/.local/share/pulse`). No accounts, cloud or analytics.
- Time tracking is off until you turn it on. It reads the front window's title, counts clicks and notification app
  names (not their text), skips private Firefox windows and the words you list, and has a delete-everything button.
  It can't recognise a Chrome/Chromium incognito window, so pause it first if that matters.
- The only internet traffic is the optional speed test to speed.cloudflare.com (adjustable or off in Settings).
- The network check only pings addresses inside your own home network, and only runs automatically on the
  network where you first ran it by hand.
- Per-app internet use is read from your own connections (`ss`), no admin rights, nothing captured.
- The window talks to Pulse over a private local connection protected by a random key.
- System changes go through one small helper (`/usr/local/libexec/pulse-helper`) that can only
  perform a fixed list of actions, and only after you type your password.
- The Home Assistant key is stored in `~/.config/pulse/server-secrets.json` (only you can read it), is never shown
  in the window, and is only sent to your own server's address. Pulse can only use a fixed list of Home Assistant actions.
- Laptop Fixer: diagnosis needs no password. Repairs go through the same helper (fixed list of actions). Backups are kept in
  `/var/lib/pulse/snapshots` (only root can read them). AI help is off until you add your own Anthropic key
  (`~/.config/pulse/ai-secrets.json`, only you can read it); it only sends when you press the button, and its answers are never run.
  Rescue access is off until you turn it on: with Tailscale it uses Tailscale SSH (only your devices, no open ports);
  otherwise SSH, allowed only from the home network and Tailscale addresses.
- The phone page (off until you turn it on) listens only on this laptop's Tailscale address and checks every visitor with
  `tailscale whois`: only devices signed in with your Tailscale account get in. It can show the diagnosis and ask the
  watchdog to run now; nothing else. Fix history and alerts only go to your own Home Assistant, with the key you gave it.
- Open source: every file here is readable Python, HTML, CSS and JavaScript. No third-party code (the optional AI help
  downloads the official Anthropic library into Pulse's own folder when you set it up).

## What runs in the background
`pulse-collector` (a systemd user service) wakes once a minute, saves one small row of numbers and sleeps.
Lowest priority, max 10% of one CPU core, typically under 30 MB of memory. No pop-ups, ever.
Check it with `systemctl --user status pulse-collector`.

## Multitasking
Long jobs (copy search, speed test, network check, cache clean, drive test, installs) run in the background,
several at once. The sidebar shows what's running, with progress and Stop.
