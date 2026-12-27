"""Duplicate, similar-photo and big-file finder.

Exact copies: same size -> same first/last 64 KB -> same full fingerprint (BLAKE2), using several
threads at once. Fingerprints are remembered, so scanning the same folders again takes seconds.
Similar photos: a tiny "picture fingerprint" (difference hash) that survives resizing and re-saving.
Also finds empty folders and broken shortcuts. Nothing is ever deleted: chosen items go to the Trash.
"""
import hashlib
import heapq
import io
import os
import sqlite3
import stat
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import store

HOME = os.path.expanduser("~")
BIG_KEEP = 300      # how many of the largest files to remember
BIG_SHOW = 0.05     # show files at least 5% the size of the biggest one
TIERS = ((0.5, "huge", "Huge"), (0.2, "very", "Very big"), (BIG_SHOW, "big", "Big"))
KINDS = {"Video": {".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".wmv", ".flv", ".ts"},
         "Disk image": {".iso", ".img", ".qcow2", ".vdi", ".vmdk", ".appimage"},
         "Archive": {".zip", ".7z", ".rar", ".tar", ".gz", ".xz", ".zst", ".bz2", ".tgz"},
         "Photo": {".jpg", ".jpeg", ".png", ".heic", ".raw", ".cr2", ".nef", ".tif", ".tiff"}, "Music": {".flac", ".mp3", ".wav", ".ogg", ".m4a", ".opus"},
         "Document": {".pdf", ".epub", ".djvu", ".docx", ".pptx", ".xlsx"},
         "Installer": {".deb", ".exe", ".msi", ".run", ".flatpak"}}
COLD_MIN = 50 * 1000 * 1000
COLD_DAYS = 180
IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
IMG_MIN = 20 * 1000
SIMILAR_BITS = 4  # how different two picture fingerprints may be (out of 64)
WORKERS = max(2, min(8, (os.cpu_count() or 4)))
SKIP_DIRS = {".cache", ".local/share/Trash", ".steam", ".var/app", "snap", ".mozilla", ".config/google-chrome",
             ".config/chromium", ".config/BraveSoftware", ".thunderbird", ".local/share/pulse"}
CACHE_SCHEMA = ("CREATE TABLE IF NOT EXISTS file_hash(path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, "
                "part TEXT, full TEXT, phash TEXT, dims TEXT)")

try:
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 200_000_000
except ImportError:
    Image = None

state = {"running": False}
_lock = threading.Lock()
_thumbs = {}


def allowed_root(path):
    """Only scan/trash inside your home folder or external drives."""
    real = os.path.realpath(os.path.expanduser(path))
    user = os.path.basename(HOME)
    ok = (real == HOME or real.startswith(HOME + "/") or real.startswith(f"/media/{user}/") or real.startswith("/mnt/")
          or real.startswith(f"/run/media/{user}/"))
    return real if ok and os.path.isdir(real) else None


def _check():
    if state.get("cancel"):
        raise InterruptedError


def _fingerprint(path, size, full):
    h = hashlib.blake2b(digest_size=20)
    with open(path, "rb") as f:
        if not full:
            h.update(f.read(65536))
            if size > 131072:
                f.seek(-65536, 2)
                h.update(f.read(65536))
            return h.hexdigest()
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
            with _lock:
                state["hashed"] = state.get("hashed", 0) + len(chunk)
            _check()
    return h.hexdigest()


def _dhash(path):
    with Image.open(path) as im:
        dims = f"{im.size[0]}x{im.size[1]}"
        im.draft("L", (160, 160))  # JPEGs decode at low resolution: much faster
        g = im.convert("L").resize((9, 8))
        px = list(g.getdata())
    bits = 0
    for r in range(8):
        for c in range(8):
            bits = (bits << 1) | (px[r * 9 + c] > px[r * 9 + c + 1])
    return f"{bits:016x}", dims


class _Cache:
    """Remembers fingerprints by (path, size, modified time)."""

    def __init__(self):
        self.con = store.connect()
        self.con.execute(CACHE_SCHEMA)
        self.rows = {}
        self.dirty = {}
        self.lock = threading.Lock()

    def load(self, paths):
        q = "SELECT path, size, mtime, part, full, phash, dims FROM file_hash WHERE path IN (%s)"
        paths = list(paths)
        for i in range(0, len(paths), 500):
            chunk = paths[i:i + 500]
            for r in self.con.execute(q % ",".join("?" * len(chunk)), chunk):
                self.rows[r[0]] = list(r[1:])

    def get(self, path, size, mtime, field):
        r = self.rows.get(path)
        if r and r[0] == size and r[1] == mtime:
            return r[{"part": 2, "full": 3, "phash": 4, "dims": 5}[field]]
        return None

    def put(self, path, size, mtime, **kw):
        with self.lock:
            r = self.rows.get(path)
            if not r or r[0] != size or r[1] != mtime:
                r = [size, mtime, None, None, None, None]
                self.rows[path] = r
            for k, v in kw.items():
                r[{"part": 2, "full": 3, "phash": 4, "dims": 5}[k]] = v
            self.dirty[path] = r

    def save(self):
        with self.lock:
            rows = [(p, *r) for p, r in self.dirty.items()]
            self.dirty = {}
        if rows:
            self.con.executemany("INSERT OR REPLACE INTO file_hash VALUES(?,?,?,?,?,?,?)", rows)
            self.con.commit()

    def close(self):
        self.save()
        self.con.close()


def _walk(root, min_size, hidden):
    by_size, big, cold, imgs, empty, broken, seen = {}, [], [], [], [], [], set()
    skip = {os.path.join(HOME, s) for s in SKIP_DIRS}
    cold_cut = time.time() - COLD_DAYS * 86400
    stack = [(root, False)]
    while stack:
        _check()
        d, app = stack.pop()  # app=True: hidden/app folder, only looked at for the biggest files
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        if not entries and d != root and not app:
            empty.append(d)
        for e in entries:
            e_app = app or (not hidden and e.name.startswith("."))
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                if not os.path.exists(e.path):
                    broken.append(e.path)
            elif stat.S_ISDIR(st.st_mode):
                stack.append((e.path, e_app or e.path in skip))
            elif stat.S_ISREG(st.st_mode) and st.st_size > 0:
                state["files"] += 1
                if e_app:
                    if st.st_size >= 1_000_000 and (len(big) < BIG_KEEP or st.st_size > big[0][0]):
                        (heapq.heappush if len(big) < BIG_KEEP else heapq.heappushpop)(
                            big, (st.st_size, e.path, int(st.st_mtime), int(max(st.st_atime, st.st_mtime))))
                    continue
                if (st.st_dev, st.st_ino) in seen:
                    continue  # hard link to a file we already have: not a real copy
                seen.add((st.st_dev, st.st_ino))
                f = (e.path, st.st_size, int(st.st_mtime))
                if st.st_size >= min_size:
                    by_size.setdefault(st.st_size, []).append(f)
                if st.st_size >= IMG_MIN and os.path.splitext(e.name)[1].lower() in IMG_EXT:
                    imgs.append(f)
                used = max(st.st_atime, st.st_mtime)
                if st.st_size >= COLD_MIN and used < cold_cut:
                    (heapq.heappush if len(cold) < 150 else heapq.heappushpop)(cold, (st.st_size, e.path, int(used)))
                if len(big) < BIG_KEEP:
                    heapq.heappush(big, (st.st_size, e.path, int(st.st_mtime), int(used)))
                elif st.st_size > big[0][0]:
                    heapq.heappushpop(big, (st.st_size, e.path, int(st.st_mtime), int(used)))
    return by_size, big, cold, imgs, empty, broken


def _exact(by_size, cache, ex):
    cands = [(s, fs) for s, fs in by_size.items() if len(fs) > 1]
    state["to_hash"] = sum(s * len(fs) for s, fs in cands)
    state["stage"] = "Comparing files"

    def fp(item, kind):
        path, size, mt = item
        v = cache.get(path, size, mt, kind)
        if v is None:
            try:
                v = _fingerprint(path, size, kind == "full")
            except OSError:
                return None
            cache.put(path, size, mt, **{kind: v})
        elif kind == "full":
            with _lock:
                state["hashed"] = state.get("hashed", 0) + size
        return v

    groups = []
    for size, files in cands:
        _check()
        kinds = ("full",) if size <= 131072 else ("part", "full")
        for kind in kinds:
            buckets = {}
            for item, v in zip(files, ex.map(lambda it: fp(it, kind), files)):
                if v:
                    buckets.setdefault(v, []).append(item)
            files = [x for fs in buckets.values() if len(fs) > 1 for x in fs]
            if not files:
                break
        for v, fs in buckets.items():
            if len(fs) > 1 and kind == "full":
                fs.sort(key=lambda x: x[2])  # oldest first
                groups.append({"id": v, "size": size, "files": [{"path": p, "mtime": m} for p, _, m in fs]})
    groups.sort(key=lambda g: g["size"] * (len(g["files"]) - 1), reverse=True)
    return groups


def _similar(imgs, cache, ex, exact_groups):
    if Image is None or not imgs:
        return []
    state["stage"] = "Comparing photos"
    state["img_total"], state["img_done"] = len(imgs), 0

    def ph(item):
        path, size, mt = item
        v, dims = cache.get(path, size, mt, "phash"), cache.get(path, size, mt, "dims")
        if v is None:
            try:
                v, dims = _dhash(path)
            except Exception:
                v, dims = "", ""
            cache.put(path, size, mt, phash=v, dims=dims)
        with _lock:
            state["img_done"] += 1
        _check()
        return v, dims

    hashed = [(it, v, dims) for it, (v, dims) in zip(imgs, ex.map(ph, imgs)) if v]
    # pigeonhole: if two 64-bit fingerprints differ in <=4 bits, at least one of 5 slices is identical
    slices = [(0, 13), (13, 26), (26, 39), (39, 52), (52, 64)]
    parent = list(range(len(hashed)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    ints = [int(v, 16) for _, v, _ in hashed]
    for a, b in slices:
        mask = ((1 << (b - a)) - 1) << (64 - b)
        buckets = {}
        for i, n in enumerate(ints):
            buckets.setdefault(n & mask, []).append(i)
        for idx in buckets.values():
            if len(idx) < 2 or len(idx) > 400:  # huge buckets = plain/blank images; skip
                continue
            for x in range(len(idx)):
                for y in range(x + 1, len(idx)):
                    i, j = idx[x], idx[y]
                    if bin(ints[i] ^ ints[j]).count("1") <= SIMILAR_BITS:
                        parent[find(i)] = find(j)
    clusters = {}
    for i in range(len(hashed)):
        clusters.setdefault(find(i), []).append(i)
    exact_of = {f["path"]: g["id"] for g in exact_groups for f in g["files"]}
    out = []
    for idx in clusters.values():
        if len(idx) < 2:
            continue
        members = [hashed[i] for i in idx]
        if len({exact_of.get(m[0][0], m[0][0]) for m in members}) < 2:
            continue  # all exact copies: already listed under Copies
        files = []
        for (path, size, mt), _, dims in members:
            w, _, h = (dims or "0x0").partition("x")
            files.append({"path": path, "size": size, "mtime": mt, "dims": dims, "px": int(w or 0) * int(h or 0)})
        files.sort(key=lambda f: (-f["px"], -f["size"]))  # best quality first
        out.append({"id": "sim-" + files[0]["path"], "files": files, "size": sum(f["size"] for f in files[1:])})
    out.sort(key=lambda g: -g["size"])
    return out[:500]


def _kind(path):
    ext = os.path.splitext(path)[1].lower()
    return next((k for k, exts in KINDS.items() if ext in exts), "Other")


def _app_owner(path):
    """For files inside hidden/app folders: who owns it (these are shown, but not moved or deleted from Pulse)."""
    if "/.local/share/Trash/" in path:
        return "In the Trash: empty the Trash to free this"
    rel = os.path.relpath(path, HOME) if path.startswith(HOME + "/") else path.lstrip("/")
    parts = rel.split("/")[:-1]
    i = next((n for n, x in enumerate(parts) if x.startswith(".")), None)
    if i is None:
        if not any(rel.startswith(x + "/") for x in SKIP_DIRS):
            return None
        i = 0
    names = {".var": "a Flatpak app", ".steam": "Steam", "snap": "a Snap app", ".cache": "app caches",
             ".mozilla": "Firefox", ".thunderbird": "Thunderbird", ".config": "an app (settings folder)", ".local": "an app"}
    who = names.get(parts[i], "an app or setting")
    if parts[i] == ".var" and len(parts) > i + 2:
        who = parts[i + 2].split(".")[-1]
    return f"Used by {who}: remove it from inside that app"


def _relative(big):
    """Biggest files, sized against the biggest one found (so 'big' adapts as your files change)."""
    big = sorted(big, reverse=True)
    if not big:
        return []
    top = big[0][0]
    out = []
    for s, p, m, u in big:
        rel = s / top
        if rel < BIG_SHOW or s < 1_000_000:
            break
        tier = next(t for t in TIERS if rel >= t[0])
        out.append({"path": p, "size": s, "mtime": m, "used": u, "rel": round(rel, 3), "tier": tier[1],
                    "tier_name": tier[2], "kind": _kind(p), "app": _app_owner(p)})
    return out[:150]


def _scan(root, min_size, hidden):
    cache = _Cache()
    try:
        by_size, big, cold, imgs, empty, broken = _walk(root, min_size, hidden)
        cache.load([f[0] for fs in by_size.values() if len(fs) > 1 for f in fs] + [f[0] for f in imgs])
        with ThreadPoolExecutor(WORKERS) as ex:
            groups = _exact(by_size, cache, ex)
            cache.save()
            similar = _similar(imgs, cache, ex, groups)
        state["cold"] = [{"path": p, "size": s, "used": u} for s, p, u in sorted(cold, reverse=True)]
        state["similar"] = similar
        state["empty"] = sorted(empty)[:500]
        state["broken"] = sorted(broken)[:500]
        return groups, _relative(big)
    finally:
        cache.close()


def start(path, min_size, hidden):
    root = allowed_root(path)
    if not root:
        return {"error": "Choose a folder inside your home folder or on an external drive."}
    with _lock:
        if state.get("running"):
            return {"error": "A scan is already running."}
        state.clear()
        state.update({"running": True, "cold": [], "similar": [], "empty": [], "broken": [], "root": root,
                      "stage": "Looking through folders", "files": 0, "hashed": 0, "to_hash": 0, "started": int(time.time())})
    _thumbs.clear()

    def job():
        try:
            groups, big = _scan(root, max(1, int(min_size)), bool(hidden))
            state.update({"groups": groups, "big": big, "error": None})
        except InterruptedError:
            state.update({"error": "Scan stopped.", "groups": [], "big": []})
        except Exception as e:
            state.update({"error": str(e)[:200], "groups": [], "big": []})
        finally:
            state.update({"running": False, "finished": int(time.time()), "stage": "Done",
                          "took": round(time.time() - state["started"], 1)})

    threading.Thread(target=job, daemon=True).start()
    return status()


def status():
    s = {k: v for k, v in state.items() if k != "cancel"}
    if "groups" in s:
        s["wasted"] = sum(g["size"] * (len(g["files"]) - 1) for g in s["groups"])
    s["photos"] = Image is not None
    return s


def cancel():
    state["cancel"] = True
    return status()


def drives():
    """Other drives you can move files to: USB drives, the second SSD, anything mounted under /media or /mnt."""
    user = os.path.basename(HOME)
    home_dev = os.stat(HOME).st_dev
    out, seen = [], set()
    try:
        with open("/proc/mounts") as f:
            mounts = [l.split()[1].replace("\\040", " ") for l in f]
    except OSError:
        mounts = []
    for m in mounts:
        if not (m.startswith((f"/media/{user}/", f"/run/media/{user}/", "/mnt/")) and os.path.isdir(m)) or m in seen:
            continue
        seen.add(m)
        try:
            st = os.statvfs(m)
            writable = os.access(m, os.W_OK)
        except OSError:
            continue
        out.append({"path": m, "name": os.path.basename(m) or m, "free": st.f_bavail * st.f_frsize,
                    "total": st.f_blocks * st.f_frsize, "writable": writable, "same": os.stat(m).st_dev == home_dev})
    return out


def _target(dest_root, src):
    rel = os.path.relpath(src, HOME) if src.startswith(HOME + "/") else os.path.basename(src)
    t = os.path.join(dest_root, "From laptop", rel)
    base, ext = os.path.splitext(t)
    n = 2
    while os.path.exists(t):
        t = f"{base} ({n}){ext}"
        n += 1
    return t


def _discard(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def move(paths, dest_root, job):
    """Move files to another drive, keeping their folders (Videos/trip.mp4 -> <drive>/From laptop/Videos/trip.mp4).
    Each file is copied, checked, and only then taken off the laptop."""
    dests = {d["path"]: d for d in drives()}
    if dest_root not in dests or not dests[dest_root]["writable"]:
        raise ValueError("That drive isn't connected or can't be written to")
    allowed = known_paths()
    files = [p for p in dict.fromkeys(paths) if p in allowed and os.path.isfile(p) and not os.path.islink(p)]
    total = sum(os.path.getsize(p) for p in files)
    if total > dests[dest_root]["free"] - 200_000_000:
        raise ValueError(f"Not enough space on {dests[dest_root]['name']}")
    done, moved_bytes, failed = [], 0, []
    for i, src in enumerate(files):
        dst = _target(dest_root, src)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        size = os.path.getsize(src)
        job.update(moved_bytes / total if total else None, f"{i + 1} of {len(files)}: {os.path.basename(src)}")
        tmp = dst + ".pulse-part"
        try:
            if os.stat(src).st_dev == os.stat(os.path.dirname(dst)).st_dev:
                os.rename(src, dst)
            else:
                with open(src, "rb") as fi, open(tmp, "wb") as fo:
                    copied = 0
                    while True:
                        chunk = fi.read(4 << 20)
                        if not chunk:
                            break
                        fo.write(chunk)
                        copied += len(chunk)
                        job.update((moved_bytes + copied) / total if total else None)
                    fo.flush()
                    os.fsync(fo.fileno())
                if os.path.getsize(tmp) != size:
                    _discard(tmp)
                    raise OSError("copy incomplete")
                st = os.stat(src)
                os.utime(tmp, (st.st_atime, st.st_mtime))
                os.rename(tmp, dst)
                os.unlink(src)  # only after the copy is complete and checked
            done.append(src)
            moved_bytes += size
        except InterruptedError:
            _discard(tmp)
            raise
        except OSError:
            _discard(tmp)
            failed.append(src)
    gone = set(done)
    for key in ("groups", "similar"):
        for g in state.get(key, []):
            g["files"] = [f for f in g["files"] if f["path"] not in gone]
        state[key] = [g for g in state.get(key, []) if len(g["files"]) > 1]
    for key in ("big", "cold"):
        state[key] = [b for b in state.get(key, []) if b["path"] not in gone]
    return {"moved": len(done), "bytes": moved_bytes, "failed": len(failed), "folder": os.path.join(dest_root, "From laptop")}


def known_paths():
    return ({f["path"] for g in state.get("groups", []) for f in g["files"]} | {b["path"] for b in state.get("big", []) if not b.get("app")}
            | {c["path"] for c in state.get("cold", [])} | {f["path"] for g in state.get("similar", []) for f in g["files"]}
            | set(state.get("empty", [])) | set(state.get("broken", [])))


def thumb(path):
    """Small preview of a photo from the last scan (never any other file)."""
    if Image is None or path not in {f["path"] for g in state.get("similar", []) for f in g["files"]}:
        return None
    if path not in _thumbs:
        try:
            with Image.open(path) as im:
                im.draft("RGB", (240, 240))
                im = im.convert("RGB")
                im.thumbnail((240, 240))
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=80)
                _thumbs[path] = buf.getvalue()
        except Exception:
            return None
        if len(_thumbs) > 600:
            _thumbs.pop(next(iter(_thumbs)))
    return _thumbs[path]


def trash(paths):
    """Move items from the last scan to the Trash. Refuses to remove every copy of something."""
    groups = state.get("groups", []) + state.get("similar", [])
    known = {f["path"]: g for g in groups for f in g["files"]}
    allowed = known_paths()
    paths = [p for p in dict.fromkeys(paths) if p in allowed]
    for g in {id(known[p]): known[p] for p in paths if p in known}.values():
        if not [f for f in g["files"] if f["path"] not in paths]:
            return {"error": "That would remove every copy of a file. Keep at least one."}
    done, failed, freed = [], [], 0
    for p in paths:
        if not allowed_root(os.path.dirname(p)):
            failed.append(p)
            continue
        try:
            size = os.path.getsize(p) if not os.path.islink(p) and os.path.isfile(p) else 0
            r = subprocess.run(["gio", "trash", "--", p], capture_output=True, text=True, timeout=30)
            if r.returncode == 0:
                done.append(p)
                freed += size
            else:
                failed.append(p)
        except (OSError, subprocess.TimeoutExpired):
            failed.append(p)
    gone = set(done)
    for key in ("groups", "similar"):
        for g in state.get(key, []):
            g["files"] = [f for f in g["files"] if f["path"] not in gone]
        state[key] = [g for g in state.get(key, []) if len(g["files"]) > 1]
    for key in ("big", "cold"):
        state[key] = [b for b in state.get(key, []) if b["path"] not in gone]
    for key in ("empty", "broken"):
        state[key] = [p for p in state.get(key, []) if p not in gone]
    return {"trashed": len(done), "failed": len(failed), "freed": freed, "status": status()}
