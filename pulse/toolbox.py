"""Toolbox: phones (Android + iPhone) and "what's plugged in".

Uses well-known open-source tools: adb + scrcpy (Android), libimobiledevice (iPhone).
Every action works only on a phone that's currently connected and allowed.
"""
import os
import re
import shutil
import subprocess
import time

BACKUPS = os.path.expanduser("~/PhoneBackups")


def sh(cmd, timeout=15):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "", str(e)


def tools():
    return {k: shutil.which(v) is not None for k, v in
            {"adb": "adb", "scrcpy": "scrcpy", "iphone": "ideviceinfo"}.items()}


# ------------------------------------------------------------------ Android
def android():
    if not shutil.which("adb"):
        return []
    rc, out, _ = sh(["adb", "devices", "-l"])
    phones = []
    for line in out.splitlines()[1:]:
        f = line.split()
        if len(f) < 2:
            continue
        serial, st = f[0], f[1]
        p = {"serial": serial, "state": st, "model": next((x[6:].replace("_", " ") for x in f if x.startswith("model:")), "Android phone")}
        if st == "device":
            g = lambda prop: sh(["adb", "-s", serial, "shell", "getprop", prop])[1]
            p.update(maker=g("ro.product.manufacturer").title(), model=g("ro.product.model") or p["model"],
                     android=g("ro.build.version.release"), rom=g("ro.lineage.version") and "LineageOS " + g("ro.lineage.version"))
            _, bat, _ = sh(["adb", "-s", serial, "shell", "dumpsys", "battery"])
            lvl = re.search(r"level: (\d+)", bat)
            tmp = re.search(r"temperature: (\d+)", bat)
            p["battery"] = int(lvl.group(1)) if lvl else None
            p["battery_temp"] = int(tmp.group(1)) / 10 if tmp else None
            _, df, _ = sh(["adb", "-s", serial, "shell", "df", "-k", "/data"])
            rows = [l.split() for l in df.splitlines()[1:] if len(l.split()) >= 4]
            if rows and rows[-1][1].isdigit():
                p["storage_total"] = int(rows[-1][1]) * 1024
                p["storage_free"] = int(rows[-1][3]) * 1024
            _, ir, _ = sh(["adb", "-s", serial, "shell", "pm", "list", "features"])
            p["ir_blaster"] = "android.hardware.consumerir" in ir
        phones.append(p)
    return phones


def _terminal(cmd):
    full = cmd + "; echo; read -p 'Done. Press Enter to close.'"
    subprocess.Popen(["x-terminal-emulator", "-e", "bash", "-c", full], start_new_session=True)


def android_action(serial, action):
    if serial not in {p["serial"] for p in android() if p["state"] == "device"}:
        return False, "That phone isn't connected (or not allowed yet)."
    q = lambda s: "'" + s.replace("'", "'\\''") + "'"
    if action == "mirror":
        if not shutil.which("scrcpy"):
            return False, "Install the phone tools first."
        subprocess.Popen(["scrcpy", "-s", serial], start_new_session=True)
        return True, "Phone screen opening in a new window"
    if action == "backup_photos":
        dest = os.path.join(BACKUPS, f"android-{serial[-6:]}-{time.strftime('%Y-%m-%d')}")
        os.makedirs(dest, exist_ok=True)
        _terminal(f"echo 'Copying photos to {dest} ...'; adb -s {q(serial)} pull /sdcard/DCIM {q(dest)}; "
                  f"adb -s {q(serial)} pull /sdcard/Pictures {q(dest)}")
        return True, f"Copying photos to {dest}"
    if action in ("reboot", "reboot_recovery", "reboot_bootloader"):
        mode = {"reboot": [], "reboot_recovery": ["recovery"], "reboot_bootloader": ["bootloader"]}[action]
        rc, _, err = sh(["adb", "-s", serial, "reboot", *mode])
        return rc == 0, "Restarting phone" if rc == 0 else err
    return False, "Unknown action"


# ------------------------------------------------------------------ iPhone
def iphones():
    if not shutil.which("idevice_id"):
        return []
    rc, out, _ = sh(["idevice_id", "-l"])
    phones = []
    for udid in [l.strip() for l in out.splitlines() if l.strip()]:
        p = {"udid": udid, "state": "ok"}
        rc, info, err = sh(["ideviceinfo", "-u", udid])
        if rc != 0:
            p["state"] = "locked"
            phones.append(p)
            continue
        kv = dict(l.split(": ", 1) for l in info.splitlines() if ": " in l)
        p.update(model=kv.get("ProductType", "iPhone"), ios=kv.get("ProductVersion"), name="iPhone")
        rc, b, _ = sh(["ideviceinfo", "-u", udid, "-q", "com.apple.mobile.battery", "-k", "BatteryCurrentCapacity"])
        p["battery"] = int(b) if b.isdigit() else None
        phones.append(p)
    return phones


def iphone_action(udid, action):
    if udid not in {p["udid"] for p in iphones() if p["state"] == "ok"}:
        return False, "That iPhone isn't connected (or not trusted yet)."
    if action == "backup":
        dest = os.path.join(BACKUPS, f"iphone-{time.strftime('%Y-%m-%d')}")
        os.makedirs(dest, exist_ok=True)
        _terminal(f"echo 'Full iPhone backup to {dest} (can take a while) ...'; idevicebackup2 -u '{udid}' backup --full '{dest}'")
        return True, f"Backing up to {dest}"
    return False, "Unknown action"


# ------------------------------------------------------------------ USB
def usb():
    rc, out, _ = sh(["lsusb"])
    devs = []
    for line in out.splitlines():
        m = re.match(r"Bus (\d+) Device (\d+): ID (\w{4}):(\w{4}) ?(.*)", line)
        if not m or "root hub" in m.group(5).lower():
            continue
        name = m.group(5).strip() or "Unknown device"
        devs.append({"id": f"{m.group(3)}:{m.group(4)}", "name": name, "builtin": any(
            w in name.lower() for w in ("bluetooth", "integrated camera", "fingerprint", "synaptics", "chicony", "realtek card"))})
    return devs


def everything():
    return {"tools": tools(), "android": android(), "iphones": iphones(), "usb": usb()}
