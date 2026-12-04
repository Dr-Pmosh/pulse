"""Internet speed test, capped so it never uses much data.

Uses Cloudflare's public speed endpoints (plain HTTPS, no account, no tracking cookies).
The only thing the server learns is your IP address - the same as visiting any website.

Like the big speed-test sites it uses several connections at once (so fast fibre is measured
correctly), measures jitter (how steady the ping is) and "lag when busy" (ping while downloading:
high values mean video calls and games stutter when someone downloads).
"""
import os
import socket
import statistics
import threading
import time
import urllib.request

HOST = "speed.cloudflare.com"
UA = {"User-Agent": "Pulse/1.8 (local laptop dashboard)"}
STREAMS = 4
TIME_LIMIT = 8.0
WARMUP = 1.0  # ignore the first second (connections are still speeding up)


def _connect_ms():
    t = time.perf_counter()
    try:
        s = socket.create_connection((HOST, 443), timeout=3)
        s.close()
        return (time.perf_counter() - t) * 1000
    except OSError:
        return None


def _ping(n=10):
    times = [x for x in (_connect_ms() for _ in range(n)) if x is not None]
    if not times:
        return None, None
    jitter = statistics.mean(abs(a - b) for a, b in zip(times, times[1:])) if len(times) > 1 else 0
    return round(statistics.median(times), 1), round(jitter, 1)


class _Meter:
    """Counts bytes from several connections and works out the speed after the warm-up."""

    def __init__(self):
        self.lock = threading.Lock()
        self.total = 0
        self.start = time.perf_counter()
        self.mark = None  # (time, bytes) when warm-up ended
        self.stop = threading.Event()

    def add(self, n):
        with self.lock:
            self.total += n
            now = time.perf_counter()
            if self.mark is None and now - self.start >= WARMUP:
                self.mark = (now, self.total)
            if now - self.start >= TIME_LIMIT:
                self.stop.set()

    def mbps(self):
        now = time.perf_counter()
        t0, b0 = self.mark or (self.start, 0)
        el = now - t0
        return round((self.total - b0) * 8 / el / 1e6, 1) if el > 0.2 else None


def _down_stream(meter, nbytes):
    req = urllib.request.Request(f"https://{HOST}/__down?bytes={nbytes}", headers=UA)
    with urllib.request.urlopen(req, timeout=15) as r:
        while not meter.stop.is_set():
            chunk = r.read(128 * 1024)
            if not chunk:
                break
            meter.add(len(chunk))


class _Body:
    """Upload body that reports progress as it's sent and stops at the time limit."""

    def __init__(self, meter, nbytes):
        self.meter, self.left = meter, nbytes
        self.block = os.urandom(64 * 1024)

    def read(self, n=-1):
        if self.left <= 0 or self.meter.stop.is_set():
            return b""
        n = min(len(self.block), self.left)
        self.left -= n
        self.meter.add(n)
        return self.block[:n]


def _up_stream(meter, nbytes):
    req = urllib.request.Request(f"https://{HOST}/__up", data=_Body(meter, nbytes), method="POST",
                                 headers={**UA, "Content-Type": "application/octet-stream", "Content-Length": str(nbytes)})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            r.read()
    except Exception:
        if not meter.stop.is_set():
            raise


def _parallel(fn, total_bytes, progress, base, span, label):
    meter = _Meter()
    errors = []

    def worker():
        try:
            fn(meter, max(1_000_000, total_bytes // STREAMS))
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(STREAMS)]
    for t in threads:
        t.start()
    try:
        while any(t.is_alive() for t in threads):
            time.sleep(0.25)
            el = time.perf_counter() - meter.start
            if progress:
                sp = meter.mbps()
                progress(base + span * min(1, el / TIME_LIMIT), f"{label}… {sp:.0f} Mbps" if sp else f"{label}…")
    finally:
        meter.stop.set()
    if not meter.total and errors:
        raise errors[0]
    return meter.mbps(), meter.total


def run(max_mb=40, progress=None):
    max_mb = max(5, min(int(max_mb), 200))
    result = {"server": HOST, "down_mbps": None, "up_mbps": None, "ping_ms": None, "jitter_ms": None,
              "loaded_ms": None, "bytes_used": 0, "error": None}
    try:
        if progress:
            progress(0.02, "Measuring ping…")
        result["ping_ms"], result["jitter_ms"] = _ping()
        busy = []
        stop = threading.Event()

        def loaded_ping():  # ping while the download runs
            time.sleep(WARMUP)
            while not stop.is_set():
                x = _connect_ms()
                if x is not None:
                    busy.append(x)
                time.sleep(0.4)

        lp = threading.Thread(target=loaded_ping, daemon=True)
        lp.start()
        result["down_mbps"], got = _parallel(_down_stream, max_mb * 1_000_000, progress, 0.1, 0.5, "Download")
        stop.set()
        result["bytes_used"] += got
        if busy:
            result["loaded_ms"] = round(statistics.median(busy), 1)
        result["up_mbps"], sent = _parallel(_up_stream, max(4, max_mb // 2) * 1_000_000, progress, 0.6, 0.4, "Upload")
        result["bytes_used"] += sent
    except InterruptedError:
        raise
    except Exception as e:  # network down, captive portal, etc.
        result["error"] = str(e)[:200]
    return result
