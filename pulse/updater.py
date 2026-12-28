"""Checks GitHub for a newer Pulse, downloads it and checks it.

Only talks to api.github.com and GitHub's download servers. Sends nothing about the laptop:
just a normal web request for the public list of Pulse releases. Off switch in Settings.
"""
import glob
import hashlib
import json
import os
import re
import threading
import time
import urllib.request

from . import VERSION

REPO = "Dr-Pmosh/pulse"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
UA = {"User-Agent": f"Pulse/{VERSION}", "Accept": "application/vnd.github+json"}
EVERY = 6 * 3600          # look for a new version at most every 6 hours
DL_DIR = os.path.expanduser("~/Downloads")
ASSET_RE = re.compile(r"^pulse-(\d+(?:\.\d+)*)\.run$")
STATE = {"checked": 0, "latest": None, "error": None, "downloading": False}
LOCK = threading.Lock()


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "0"))


def newer(v, than=VERSION):
    return vtuple(v) > vtuple(than)


def parse_release(rel):
    """Pick the pulse-x.y.z.run file out of a GitHub release answer."""
    if not isinstance(rel, dict) or rel.get("draft") or rel.get("prerelease"):
        return None
    for a in rel.get("assets") or []:
        m = ASSET_RE.match(a.get("name", ""))
        if not m:
            continue
        digest = a.get("digest") or ""
        return {"version": m.group(1), "file": a["name"], "url": a.get("browser_download_url", ""),
                "size": a.get("size") or 0, "sha256": digest[7:] if digest.startswith("sha256:") else None,
                "notes": (rel.get("body") or "").strip()[:1500], "page": rel.get("html_url", "")}
    return None


def _get(url, timeout=15):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def check(force=False, fetch=_get):
    """Ask GitHub for the newest release (cached for 6 hours)."""
    with LOCK:
        if not force and time.time() - STATE["checked"] < EVERY:
            return STATE
        STATE["checked"] = time.time()
    try:
        latest = parse_release(json.loads(fetch(API)))
        STATE.update(latest=latest, error=None)
    except Exception as e:  # offline, GitHub down, repo private…
        STATE["error"] = str(e)[:200]
    return STATE


def local_file():
    """A newer pulse-x.y.run already in Downloads (downloaded by hand or by Pulse)."""
    best = None
    for f in glob.glob(os.path.join(DL_DIR, "pulse-*.run")):
        m = ASSET_RE.match(os.path.basename(f))
        if m and newer(m.group(1)) and (not best or vtuple(m.group(1)) > vtuple(best[1])):
            best = (f, m.group(1))
    return best


def status(settings, force=False):
    on = settings.get("update_check", True)
    if on:
        check(force)
    latest = STATE["latest"] if on else None
    loc = local_file()
    upd = None
    if latest and newer(latest["version"]) and (not loc or vtuple(latest["version"]) >= vtuple(loc[1])):
        upd = dict(latest, source="github")
    elif loc:
        upd = {"version": loc[1], "file": os.path.basename(loc[0]), "source": "downloads", "notes": ""}
    return {"version": VERSION, "update": upd, "auto": on, "checked": int(STATE["checked"]) or None,
            "error": STATE["error"] if on else None, "downloading": STATE["downloading"]}


def download(info, fetch_stream=None):
    """Download the release file to ~/Downloads and check its fingerprint. Returns the file path."""
    if not info.get("url", "").startswith("https://github.com/" + REPO + "/releases/download/"):
        raise ValueError("Unexpected download address")
    os.makedirs(DL_DIR, exist_ok=True)
    dest = os.path.join(DL_DIR, info["file"])
    tmp = dest + ".part"
    h = hashlib.sha256()
    STATE["downloading"] = True
    try:
        req = urllib.request.Request(info["url"], headers={"User-Agent": UA["User-Agent"]})
        with (fetch_stream or urllib.request.urlopen)(req, timeout=60) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(65536)
                if not chunk:
                    break
                h.update(chunk)
                f.write(chunk)
        if info.get("sha256") and h.hexdigest() != info["sha256"].lower():
            raise ValueError("The download was damaged (fingerprint didn't match). Try again.")
        with open(tmp, "rb") as f:
            if not f.read(64).startswith(b"#!/usr/bin/env bash\n# Pulse "):
                raise ValueError("That file isn't a Pulse installer")
        os.chmod(tmp, 0o755)
        os.replace(tmp, dest)
        return dest
    finally:
        STATE["downloading"] = False
        if os.path.exists(tmp):
            os.remove(tmp)
