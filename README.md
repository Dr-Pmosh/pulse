<img src="pulse/web/png/128.png" width="96" alt="Pulse icon">

# Pulse

**Finds what's wrong with your Linux Mint laptop, and fixes it with one click.**

No internet? Slow? Disk full? No sound? Pulse checks the computer, tells you what's wrong in plain words and offers a
fix. The checks work offline, and nothing it records leaves your laptop unless you turn on a feature that sends it.

> **Beta.** Pulse is a personal project and has only been tried on a few laptops. It can change system settings, so make
> a Timeshift snapshot first. If something breaks, please [open an issue](https://github.com/Dr-Pmosh/pulse/issues).

![The Fix it page: Pulse found that the VPN broke name lookups, and offers a Fix it button](docs/images/fix.png)

<details>
<summary>More screenshots</summary>

**Home**

![The Home page, with internet use, speed, battery, temperature and what needs attention](docs/images/home.png)

**Usage**

![The Usage page, with 30 days of internet use as a bar chart](docs/images/usage.png)

</details>

The screenshots show a made-up laptop with sample data.

## What it does

- **Fix it:** finds internet, disk, memory, battery and update problems. It backs up what a repair changes, so you can undo it.
- **Checks:** battery and drive health, heat, updates, firewall and firmware.
- **Usage:** internet, speed, temperature, battery and memory over time.
- **Clean-up:** duplicates, similar photos, big files and old caches. What you pick goes to the Trash.
- **Time:** where your screen time goes. Off until you turn it on.
- **More:** Home Assistant, Android and iPhone tools, and rescuing another laptop.

[Every feature in detail](docs/DETAILS.md)

## Install

You need Linux Mint. Ubuntu and Debian should work too.

1. Download the newest `.run` file from [Releases](https://github.com/Dr-Pmosh/pulse/releases/latest).
2. Open a terminal and run this, with the version you downloaded:

       bash ~/Downloads/pulse-1.13.3.run

3. Type your password when it asks. Then open **Pulse** from the menu.

Pulse tells you when there's a new version, and you choose when to install it.

## Good to know before you install

- **The watchdog is off until you turn it on.** Once it's on, it checks your internet every 2 minutes and repairs it if
  it's broken, at most 3 times an hour. It also sets 2 GB of drive space aside and, if the drive fills up, gives that back,
  clears update downloads and old logs, and releases space the system reserves. It never deletes your files.
  The switch is in **Fix it**.
- **Pulse asks for your password before other system changes.** Only a daily drive-health reading, and the
  watchdog if you turn it on, run by themselves.
- **No account, no analytics.** By default, Pulse checks GitHub for updates every 6 hours and runs a speed test with
  Cloudflare every 6 hours while plugged in. You can turn both off in Settings. The internet checks also contact
  public DNS servers (Cloudflare, Google and Quad9).
- **AI help is optional.** It needs your own Anthropic key and only sends when you press the button.

More in [privacy and security](docs/DETAILS.md#privacy-and-security).

## Remove

    bash ~/.local/share/pulse-app/uninstall.sh

## License

MIT, see [LICENSE](LICENSE). It's plain Python, HTML, CSS and JavaScript, so you can read all of it.
