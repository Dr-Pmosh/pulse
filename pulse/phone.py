"""Phone rescue page: check and fix this computer from your phone, over Tailscale only.

Runs as a small background service of yours (turn it on in Pulse > Fix it). It listens only on this
laptop's Tailscale address, so nothing on the home network or the internet can reach it, and it answers
only devices signed in to Tailscale with YOUR account (checked with `tailscale whois` on every request).
It can do two things: show the diagnosis, and ask the watchdog to repair the internet now.
"""
import html
import json
import os
import secrets
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from . import fixer

PORT = 8484
REQ_FILE = "/var/lib/pulse/requests/fix-now"
TOKEN = secrets.token_urlsafe(24)
LAST_FIX = [0.0]


def _ts(args, timeout=8):
    try:
        r = subprocess.run(["tailscale", *args], capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def me():
    """This computer's Tailscale address, names and the account it's signed in with."""
    try:
        j = json.loads(_ts(["status", "--json"]) or "{}")
    except ValueError:
        return None
    self_ = j.get("Self") or {}
    ips = [i for i in self_.get("TailscaleIPs") or [] if "." in i]
    user = (j.get("User") or {}).get(str(self_.get("UserID")), {}).get("LoginName")
    if j.get("BackendState") != "Running" or not ips or not user:
        return None
    return {"ip": ips[0], "user": user, "names": {self_.get("HostName", "").lower(), (self_.get("DNSName") or "").rstrip(".").lower()}}


def caller_is_owner(ip, owner):
    try:
        j = json.loads(_ts(["whois", "--json", ip]) or "{}")
    except ValueError:
        return False
    return bool(owner) and (j.get("UserProfile") or {}).get("LoginName") == owner


CSS = ("body{font:16px/1.45 system-ui,sans-serif;background:#111;color:#eee;margin:0;padding:18px;max-width:640px}"
       "h1{font-size:22px;margin:4px 0 2px}.m{color:#aaa;font-size:14px}.c{background:#1c1c22;border-radius:12px;padding:14px;margin:14px 0}"
       "li{margin:6px 0}.bad{color:#ff6b6b}.warn{color:#f5b942}.ok{color:#5ccf6b}.info{color:#9aa}"
       "button{font:inherit;font-weight:600;padding:12px 18px;border-radius:10px;border:0;background:#9b8bff;color:#0d0a24;margin:4px 6px 4px 0}"
       "button.s{background:#2b2b35;color:#eee}code{background:#2b2b35;padding:2px 6px;border-radius:6px}")
SYM = {"ok": "✓", "info": "i", "warn": "!", "bad": "✗"}


def page(note=""):
    d = fixer.diagnose()
    wd = fixer.watchdog()
    e = html.escape
    parts = [f"<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'><title>Pulse rescue</title><style>{CSS}</style>"]
    if d.get("error"):
        parts.append(f"<h1>Pulse</h1><p class=bad>{e(d['error'])}</p>")
    else:
        parts.append(f"<p class=m>Pulse rescue · {e(d['host'])}</p><h1 class={e(d['level'])}>{e(d['verdict'])}</h1>")
    if note:
        parts.append(f"<p class=c>{e(note)}</p>")
    parts.append(f"<form method=post><input type=hidden name=t value='{TOKEN}'>"
                 "<button name=a value=fix>Fix the internet now</button><button class=s name=a value=check>Check again</button></form>")
    if not d.get("error"):
        parts.append("<div class=c><ul style='list-style:none;padding:0;margin:0'>")
        for i in d["items"]:
            if i["level"] == "ok":
                continue
            parts.append(f"<li><b class={e(i['level'])}>{SYM[i['level']]}</b> {e(i['title'])}"
                         + (f"<br><span class=m>{e(i['detail'])}</span>" if i.get("detail") else "") + "</li>")
        n_ok = sum(1 for i in d["items"] if i["level"] == "ok")
        parts.append(f"<li class=m>{n_ok} other checks passed</li></ul></div>")
    if wd["events"]:
        parts.append("<div class=c><b>Watchdog</b> " + ("(on)" if wd["on"] else "(off)") + "<ul>")
        for ev in wd["events"][:6]:
            parts.append(f"<li class=m>{time.strftime('%d %b %H:%M', time.localtime(ev['ts']))} · {e(ev['detail'])}</li>")
        parts.append("</ul></div>")
    parts.append("<div class=c><b>Need more?</b><p class=m>Use an SSH app (Termius or JuiceSSH) with Tailscale on: connect to "
                 f"this computer's Tailscale name as your user, then type <code>sudo pulse-rescue</code>. It checks, fixes and asks before anything else.</p></div>")
    return "".join(parts)


class Handler(BaseHTTPRequestHandler):
    server_version = "Pulse"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'")
        self.end_headers()
        self.wfile.write(data)

    def _guard(self):
        m = self.server.me
        host = (self.headers.get("Host") or "").lower().rsplit(":", 1)[0]
        if host not in m["names"] | {m["ip"]}:  # blocks DNS-rebinding tricks
            self._send(403, "Wrong address")
            return False
        if not caller_is_owner(self.client_address[0], m["user"]):
            self._send(403, "Only your own Tailscale devices can use this page")
            return False
        return True

    def do_GET(self):
        if self._guard():
            self._send(200, page())

    def do_POST(self):
        if not self._guard():
            return
        n = min(int(self.headers.get("Content-Length") or 0), 2000)
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode(errors="replace")).items()}
        if not secrets.compare_digest(form.get("t", ""), TOKEN):
            return self._send(403, "Reload the page and try again")
        note = ""
        if form.get("a") == "fix":
            if time.time() - LAST_FIX[0] < 30:
                note = "Already working on it. Wait half a minute, then Check again."
            else:
                try:
                    with open(REQ_FILE, "w") as f:
                        f.write(str(int(time.time())))
                    LAST_FIX[0] = time.time()
                    time.sleep(12)  # give the watchdog time to work
                    note = "The watchdog ran its repairs. Here's how it looks now."
                except OSError:
                    note = "The watchdog isn't set up on this computer. Turn it on in Pulse > Fix it."
        self._send(200, page(note))


def main():
    while True:  # wait for Tailscale to be up; re-check if it changes address
        m = me()
        if not m:
            time.sleep(30)
            continue
        try:
            srv = ThreadingHTTPServer((m["ip"], PORT), Handler)
        except OSError:
            time.sleep(30)
            continue
        srv.me = m
        srv.timeout = 60
        while me() == m:
            srv.handle_request()
        srv.server_close()


if __name__ == "__main__":
    main()
