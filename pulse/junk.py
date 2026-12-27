"""Suggested junk: installers, unfinished downloads, second downloads, archives you already unpacked, logs...

Only suggestions: nothing is selected for you, and chosen files go to the Trash (restorable).
Hidden and app folders are never looked at.
"""
import os
import re
import stat
import subprocess
import time

from . import VERSION
from .dupes import HOME, SKIP_DIRS, allowed_root

DOWNLOADS = os.path.join(HOME, "Downloads")
INSTALLER = {".deb", ".rpm", ".exe", ".msi", ".dmg", ".pkg", ".flatpakref", ".snap", ".apk", ".msix"}
PARTIAL = {".part", ".crdownload", ".partial", ".download", ".!qb", ".opdownload"}
ARCHIVE = (".tar.gz", ".tar.xz", ".tar.bz2", ".tar.zst", ".tgz", ".zip", ".7z", ".rar", ".tar")
CRASH = re.compile(r"^(core(\.\d+)?|hs_err_pid\d+\.log|.*\.dmp)$")
SECOND = re.compile(r"^(.*?)(?: ?\((\d+)\)|-(\d))(\.[^.]+)?$")
OLD_DAYS = 90

# id, title, explanation, safe (very likely junk)
CATS = [
    ("partial", "Unfinished downloads", "Leftovers from downloads that stopped or failed.", True),
    ("pulse", "Old Pulse installers", "Pulse is already updated; these old versions aren't needed.", True),
    ("second", "Downloaded twice", "Same name and same size as a file next to it.", True),
    ("unpacked", "Archives you already unpacked", "A folder with the same name sits next to it.", True),
    ("installed", "Installers for apps you already have", "The app is installed; you can download it again if ever needed.", True),
    ("installer", "Other installers", "Setup files. Keep only ones you can't download again.", False),
    ("image", "Disk images in Downloads", "Usually used once to make a USB stick or install something.", False),
    ("crash", "Crash dumps and big logs", "Written when something crashed or logged a lot. Rarely needed.", False),
    ("torrent", "Torrent files", "Just the small link file; the downloaded content is not touched.", False),
    ("olddl", "Downloads not opened in 3+ months", "Look through these; many downloads are used once.", False),
]

state = {"items": [], "scanned": None}


def _installed(debs):
    """Which .deb files are for packages that are already installed."""
    out = set()
    for p in debs[:200]:
        try:
            name = subprocess.run(["dpkg-deb", "-f", p, "Package"], capture_output=True, text=True, timeout=5).stdout.strip()
            if name and subprocess.run(["dpkg-query", "-W", "-f=${Status}", name], capture_output=True, text=True,
                                       timeout=5).stdout.endswith("installed"):
                out.add(p)
        except (OSError, subprocess.TimeoutExpired):
            pass
    return out


def _archive_stem(name):
    low = name.lower()
    for ext in ARCHIVE:
        if low.endswith(ext):
            return name[:-len(ext)]
    return None


def scan(job=None):
    skip = {os.path.join(HOME, s) for s in SKIP_DIRS}
    found, debs = {}, []
    now = time.time()
    stack = [HOME]
    n = 0
    while stack:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        names = {e.name for e in entries}
        sizes = {}
        for e in entries:
            if e.name.startswith("."):
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISDIR(st.st_mode):
                if e.path not in skip:
                    stack.append(e.path)
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            sizes[e.name] = st.st_size
            n += 1
            if job and n % 2000 == 0:
                job.update(None, f"Looked at {n:,} files…")
            name, low = e.name, e.name.lower()
            ext = os.path.splitext(low)[1]
            used = max(st.st_atime, st.st_mtime)
            in_dl = d == DOWNLOADS or d.startswith(DOWNLOADS + "/")
            cat, why = None, ""
            stem = _archive_stem(name)
            if ext in PARTIAL:
                cat = "partial"
            elif re.match(r"^pulse-[\d.]+\.run$", low) and low != f"pulse-{VERSION}.run":
                cat = "pulse"
            elif stem and stem in names and os.path.isdir(os.path.join(d, stem)):
                cat, why = "unpacked", f"Unpacked in “{stem}”"
            elif ext == ".deb":
                cat = "installer"
                debs.append(e.path)
            elif ext in INSTALLER or (ext == ".run" and in_dl) or (ext == ".appimage" and in_dl):
                cat = "installer"
            elif ext in {".iso", ".img"} and in_dl:
                cat = "image"
            elif CRASH.match(low) or (ext == ".log" and st.st_size > 5_000_000):
                cat = "crash"
            elif ext == ".torrent":
                cat = "torrent"
            elif in_dl and now - used > OLD_DAYS * 86400 and st.st_size > 1_000_000:
                cat = "olddl"
            if cat:
                found[e.path] = {"path": e.path, "size": st.st_size, "used": int(used), "cat": cat, "why": why}
        for name, size in sizes.items():  # "file (1).pdf" next to "file.pdf" with the same size
            m = SECOND.match(name)
            if not m:
                continue
            orig = m.group(1) + (m.group(4) or "")
            if orig != name and sizes.get(orig) == size:
                p = os.path.join(d, name)
                it = found.get(p) or {"path": p, "size": size, "used": 0, "why": ""}
                try:
                    st = os.stat(p)
                    it["used"] = int(max(st.st_atime, st.st_mtime))
                except OSError:
                    continue
                it.update(cat="second", why=f"Copy of “{orig}”")
                found[p] = it
    if job:
        job.update(0.9, "Checking which installers you already have…")
    for p in _installed(debs):
        if p in found and found[p]["cat"] == "installer":
            found[p].update(cat="installed", why="Already installed")
    state["items"] = sorted(found.values(), key=lambda x: -x["size"])[:2000]
    state["scanned"] = int(time.time())
    return status()


def status():
    by = {}
    for it in state["items"]:
        by.setdefault(it["cat"], []).append(it)
    cats = [{"id": c, "title": t, "about": a, "safe": s, "items": by[c], "size": sum(i["size"] for i in by[c])}
            for c, t, a, s in CATS if c in by]
    return {"scanned": state["scanned"], "cats": cats, "total": sum(i["size"] for i in state["items"])}


def trash(paths):
    known = {i["path"] for i in state["items"]}
    done, failed, freed = [], 0, 0
    for p in dict.fromkeys(paths):
        if p not in known or not allowed_root(os.path.dirname(p)) or not os.path.isfile(p):
            failed += 1
            continue
        size = os.path.getsize(p)
        try:
            ok = subprocess.run(["gio", "trash", "--", p], capture_output=True, timeout=30).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        if ok:
            done.append(p)
            freed += size
        else:
            failed += 1
    gone = set(done)
    state["items"] = [i for i in state["items"] if i["path"] not in gone]
    return {"trashed": len(done), "failed": failed, "freed": freed, "status": status()}
