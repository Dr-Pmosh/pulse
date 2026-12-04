"""Home network: who's on it, router health, Wi-Fi signal, and the home server.

The device scan only runs when you press the button, or automatically (every 30 min)
on the network you marked as home. It just pings addresses on your own network.
"""
import ipaddress
import json
import os
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

from . import sensors, store

SCHEMA = ("CREATE TABLE IF NOT EXISTS devices(mac TEXT PRIMARY KEY, ip TEXT, name TEXT, vendor TEXT, label TEXT, "
          "first_seen INTEGER, last_seen INTEGER)")
OUI_FILES = ["/usr/share/ieee-data/oui.txt", "/usr/share/misc/oui.txt", "/var/lib/ieee-data/oui.txt"]
_oui = None


def sh(cmd, timeout=10):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def route():
    try:
        routes = json.loads(sh(["ip", "-j", "-4", "route", "show", "default"]) or "[]")
        if not routes:
            return None
        dev, gw = routes[0].get("dev"), routes[0].get("gateway")
        addrs = json.loads(sh(["ip", "-j", "-4", "addr", "show", "dev", dev]) or "[]")
        info = addrs[0]["addr_info"][0]
        return {"dev": dev, "gateway": gw, "ip": info["local"], "prefix": info["prefixlen"]}
    except (ValueError, KeyError, IndexError):
        return None


def gateway_mac(gw):
    for n in json.loads(sh(["ip", "-j", "neigh", "show", gw]) or "[]"):
        if n.get("lladdr"):
            return n["lladdr"].lower()
    return None


def ping(ip, wait=1):
    t = time.perf_counter()
    ok = subprocess.run(["ping", "-n", "-c", "1", "-W", str(wait), ip], capture_output=True).returncode == 0
    return round((time.perf_counter() - t) * 1000, 1) if ok else None


def vendor(mac):
    global _oui
    if int(mac[1], 16) & 2:
        return "Private address (phone, tablet or laptop)"
    if _oui is None:
        _oui = {}
        for f in OUI_FILES:
            if os.path.exists(f):
                with open(f, errors="replace") as fh:
                    for line in fh:
                        if "(hex)" in line:
                            pre, _, name = line.partition("(hex)")
                            _oui[pre.strip().replace("-", ":").lower()] = name.strip()
                break
    return _oui.get(mac[:8], "")


def wifi():
    out = sh(["nmcli", "-t", "-f", "ACTIVE,SIGNAL,FREQ,RATE", "dev", "wifi"])
    for line in out.splitlines():
        f = line.split(":")
        if f and f[0] == "yes" and len(f) >= 4:
            freq = int(f[2].split()[0]) if f[2].split() and f[2].split()[0].isdigit() else 0
            return {"signal": int(f[1]) if f[1].isdigit() else None,
                    "band": "5 GHz" if freq >= 4900 else "2.4 GHz" if freq else "", "rate": f[3]}
    return None


def scan(con):
    con.execute(SCHEMA)
    r = route()
    if not r:
        return {"error": "Not connected to a network."}
    net = ipaddress.ip_network(f"{r['ip']}/{max(r['prefix'], 24)}", strict=False)
    if not net.is_private:
        return {"error": "This doesn't look like a home network, so Pulse won't scan it."}
    hosts = [str(h) for h in net.hosts()]
    with ThreadPoolExecutor(64) as ex:
        list(ex.map(lambda ip: ping(ip, 1), hosts))
    now = int(time.time())
    seen = []
    for n in json.loads(sh(["ip", "-j", "neigh"]) or "[]"):
        ip, mac = n.get("dst"), (n.get("lladdr") or "").lower()
        if not mac or ip not in hosts or "FAILED" in n.get("state", []) or "INCOMPLETE" in n.get("state", []):
            continue
        seen.append((ip, mac))
    own = (sensors.read(f"/sys/class/net/{r['dev']}/address", "") or "").strip().lower()
    if own:
        seen.append((r["ip"], own))

    def name_of(ip):
        try:
            return socket.gethostbyaddr(ip)[0].split(".")[0]
        except OSError:
            return ""

    with ThreadPoolExecutor(32) as ex:
        names = dict(zip([ip for ip, _ in seen], ex.map(name_of, [ip for ip, _ in seen])))
    for ip, mac in seen:
        con.execute("INSERT INTO devices(mac, ip, name, vendor, first_seen, last_seen) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(mac) DO UPDATE SET ip=excluded.ip, name=COALESCE(NULLIF(excluded.name,''), devices.name), "
                    "last_seen=excluded.last_seen", (mac, ip, names.get(ip, ""), vendor(mac), now, now))
    gmac = gateway_mac(r["gateway"])
    if gmac:
        store.kv_set(con, "home_gateway", gmac)
    store.kv_set(con, "last_scan", now)
    con.commit()
    return {"ok": True, "found": len(seen)}


def devices(con):
    con.execute(SCHEMA)
    r = route() or {}
    last = store.kv_get(con, "last_scan", 0)
    rows = con.execute("SELECT mac, ip, name, vendor, label, first_seen, last_seen FROM devices ORDER BY last_seen DESC, ip").fetchall()
    week = time.time() - 7 * 86400
    first = min((r[5] for r in rows), default=0)  # devices from the very first check aren't "new"
    return [{"mac": m, "ip": ip, "name": n, "vendor": v, "label": l, "first_seen": f, "last_seen": ls,
             "online": ls >= last - 5, "new": f >= week and f > first + 3600,
             "this": ip == r.get("ip"), "router": ip == r.get("gateway")} for m, ip, n, v, l, f, ls in rows]


def label(con, mac, text):
    con.execute(SCHEMA)
    con.execute("UPDATE devices SET label=? WHERE mac=?", (text.strip()[:60] or None, mac))
    con.commit()


def on_home_network(con):
    r = route()
    home = store.kv_get(con, "home_gateway")
    return bool(r and home and gateway_mac(r["gateway"]) == home)


def server(host):
    host = (host or "").strip()
    if not host:
        return {"configured": False}
    name, _, port = host.partition(":")
    port = int(port) if port.isdigit() else 8123
    t = time.perf_counter()
    try:
        socket.create_connection((name, port), timeout=3).close()
        return {"configured": True, "online": True, "ms": round((time.perf_counter() - t) * 1000, 1),
                "url": f"http://{name}:{port}"}
    except OSError:
        return {"configured": True, "online": False, "url": f"http://{name}:{port}"}


def overview(con, settings):
    r = route()
    out = {"route": None, "wifi": wifi(), "home": on_home_network(con), "server": server(settings.get("server_host")),
           "last_scan": store.kv_get(con, "last_scan", 0), "devices": devices(con)}
    if r:
        out["route"] = {"gateway": r["gateway"], "ping": ping(r["gateway"], 2), "kind": "Wi-Fi" if out["wifi"] else "Cable"}
    return out
