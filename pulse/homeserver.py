"""Home server: Home Assistant health, quick controls and updates, at a glance.

Talks to Home Assistant's own API with a key you create in Home Assistant (nothing is installed
on the server). The key is kept in ~/.config/pulse/server-secrets.json (readable only by you),
is never sent to the window, and only goes to the server address you set. Away from home,
reach the server through Tailscale instead of opening ports on the router.
"""
import json
import os
import re
import urllib.error
import urllib.request

from . import store

SECRETS = os.path.join(store.CONFIG_DIR, "server-secrets.json")
ENTITY = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")

# What Pulse may ask Home Assistant to do. Nothing else gets through.
SERVICES = {
    "light": {"turn_on", "turn_off", "toggle"},
    "switch": {"turn_on", "turn_off", "toggle"},
    "input_boolean": {"turn_on", "turn_off", "toggle"},
    "fan": {"turn_on", "turn_off", "toggle"},
    "automation": {"turn_on", "turn_off", "trigger"},
    "scene": {"turn_on"},
    "script": {"turn_on"},
    "button": {"press"},
    "input_button": {"press"},
    "cover": {"open_cover", "close_cover", "stop_cover"},
    "lock": {"lock", "unlock"},
    "media_player": {"media_play_pause", "turn_on", "turn_off"},
    "update": {"install"},
}
SERVER_SERVICES = {("homeassistant", "restart"), ("hassio", "backup_full")}
CONTROL_DOMAINS = ["light", "switch", "input_boolean", "fan", "cover", "lock", "media_player",
                   "scene", "script", "automation", "button", "input_button"]
SENSOR_CLASSES = {"temperature", "humidity", "battery", "power", "energy", "illuminance", "pressure",
                  "carbon_dioxide", "pm25", "voltage"}
BINARY_CLASSES = {"door", "window", "motion", "occupancy", "presence", "moisture", "smoke", "garage_door", "opening"}


# ----------------------------------------------------------------- secrets
def _secrets():
    try:
        with open(SECRETS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_secrets(**kw):
    s = _secrets()
    for k, v in kw.items():
        if v is None:
            s.pop(k, None)
        else:
            s[k] = v
    os.makedirs(store.CONFIG_DIR, mode=0o700, exist_ok=True)
    tmp = SECRETS + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(s, f)
    os.replace(tmp, SECRETS)


def host_port(setting):
    """'homeassistant.local:8123' or 'http://x:8123/' -> ('homeassistant.local', 8123)."""
    h = re.sub(r"^https?://", "", (setting or "").strip()).split("/")[0]
    name, _, port = h.rpartition(":") if h.count(":") == 1 else (h, "", "")
    return name, int(port) if port.isdigit() else 8123


def base_url():
    name, port = host_port(store.load_settings().get("server_host"))
    return f"http://{name}:{port}" if name else None


# ----------------------------------------------------------------- Home Assistant API
class HAError(Exception):
    pass


def ha(method, path, body=None, token=None, timeout=8):
    url = base_url()
    token = token or _secrets().get("ha_token")
    if not url:
        raise HAError("Add your server's address first")
    if not token:
        raise HAError("Connect Pulse to Home Assistant first")
    req = urllib.request.Request(url + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise HAError("Home Assistant didn't accept the key. Make a new one and paste it again.")
        raise HAError(f"Home Assistant answered with an error ({e.code})")
    except (urllib.error.URLError, OSError) as e:
        raise HAError("Can't reach the server (switched off, or you're away from home without Tailscale)") from e
    return json.loads(data) if data else None


def connect(token):
    token = (token or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{20,1000}", token):
        return {"ok": False, "detail": "That doesn't look like a Home Assistant key. Copy the whole thing."}
    try:
        ha("GET", "/api/", token=token)
    except HAError as e:
        return {"ok": False, "detail": str(e)}
    _save_secrets(ha_token=token)
    return {"ok": True, "detail": "Connected to Home Assistant"}


def disconnect():
    _save_secrets(ha_token=None)
    return {"ok": True}


def _num(s):
    try:
        return float(s["state"])
    except (TypeError, ValueError, KeyError):
        return None


def _pick(states, words, unit=None):
    """Find a System Monitor sensor by words in its id, e.g. 'processor_use'."""
    for s in states:
        eid = s["entity_id"]
        if eid.startswith("sensor.") and any(w in eid for w in words):
            if unit and s.get("attributes", {}).get("unit_of_measurement") != unit:
                continue
            if _num(s) is not None or "last_boot" in eid:
                return s
    return None


def health(states):
    cpu = _pick(states, ("processor_use", "processor_usage", "cpu_use", "cpu_usage"), "%")
    mem = _pick(states, ("memory_use_percent", "memory_usage", "memory_use"), "%")
    disk = _pick(states, ("disk_use_percent", "disk_usage", "disk_use"), "%")
    temp = _pick(states, ("processor_temperature", "cpu_temperature"))
    free = _pick(states, ("disk_free",))
    boot = _pick(states, ("last_boot",))
    out = {"cpu": _num(cpu) if cpu else None, "mem": _num(mem) if mem else None, "disk": _num(disk) if disk else None,
           "temp": _num(temp) if temp else None, "boot": boot["state"] if boot else None, "free": None}
    if free:
        out["free"] = {"value": _num(free), "unit": free.get("attributes", {}).get("unit_of_measurement", "")}
    out["monitor"] = any(v is not None for k, v in out.items() if k in ("cpu", "mem", "disk"))
    return out


def _name(s):
    return s.get("attributes", {}).get("friendly_name") or s["entity_id"].split(".", 1)[1].replace("_", " ").capitalize()


def overview():
    states = ha("GET", "/api/states", timeout=15) or []
    cfg = ha("GET", "/api/config") or {}
    controls, sensors, updates = [], [], []
    for s in states:
        eid, a = s["entity_id"], s.get("attributes", {})
        dom = eid.split(".", 1)[0]
        if s.get("state") in ("unavailable",) and dom != "update":
            continue
        if dom in CONTROL_DOMAINS:
            controls.append({"id": eid, "domain": dom, "name": _name(s), "state": s.get("state"),
                             "last": s.get("last_changed")})
        elif dom == "update" and s.get("state") == "on":
            updates.append({"id": eid, "name": a.get("title") or _name(s), "from": a.get("installed_version"),
                            "to": a.get("latest_version"), "busy": bool(a.get("in_progress"))})
        elif dom == "sensor" and a.get("device_class") in SENSOR_CLASSES and not eid.startswith("sensor.system_monitor"):
            sensors.append({"id": eid, "name": _name(s), "state": s.get("state"), "unit": a.get("unit_of_measurement", ""),
                            "kind": a.get("device_class")})
        elif dom == "binary_sensor" and a.get("device_class") in BINARY_CLASSES:
            on = s.get("state") == "on"
            word = {"motion": ("Movement", "Still"), "occupancy": ("Someone there", "Empty"), "presence": ("Home", "Away"),
                    "moisture": ("Wet", "Dry"), "smoke": ("Smoke!", "Clear")}.get(a.get("device_class"), ("Open", "Closed"))
            sensors.append({"id": eid, "name": _name(s), "state": word[0 if on else 1], "unit": "", "kind": a.get("device_class"),
                            "alert": on and a.get("device_class") in ("smoke", "moisture")})
    controls.sort(key=lambda c: (CONTROL_DOMAINS.index(c["domain"]), c["name"].lower()))
    sensors.sort(key=lambda c: (c["kind"] or "", c["name"].lower()))
    return {"connected": True, "name": cfg.get("location_name"), "version": cfg.get("version"),
            "health": health(states), "controls": controls[:500], "sensors": sensors[:200], "updates": updates,
            "hassio": "hassio" in (cfg.get("components") or [])}


def call(domain, service, entity_id=None):
    if entity_id is None:
        if (domain, service) not in SERVER_SERVICES:
            return {"ok": False, "detail": "Not allowed"}
        body = {}
    else:
        if service not in SERVICES.get(domain, ()) or not ENTITY.match(entity_id) or not entity_id.startswith(domain + "."):
            return {"ok": False, "detail": "Not allowed"}
        body = {"entity_id": entity_id}
    try:
        ha("POST", f"/api/services/{domain}/{service}", body, timeout=30 if domain == "hassio" else 10)
    except HAError as e:
        if (domain, service) == ("homeassistant", "restart"):  # it often hangs up while restarting
            return {"ok": True, "detail": "Restarting. Give it a minute or two."}
        return {"ok": False, "detail": str(e)}
    return {"ok": True, "detail": "Done"}


def status():
    return {"has_token": bool(_secrets().get("ha_token"))}
