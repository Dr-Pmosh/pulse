"""Full drive health details (like GSmartControl), from smartctl's JSON report."""
import json
import os
import time

from . import store

SMART_FILE = "/var/lib/pulse/smart.json"  # written by the admin helper (daily, and while a test runs)

NVME_NAMES = [
    ("critical_warning", "Critical warning", lambda v: "None" if not v else f"Yes ({v})"),
    ("temperature", "Temperature", lambda v: f"{v} °C"),
    ("available_spare", "Spare blocks left", lambda v: f"{v}%"),
    ("available_spare_threshold", "Spare blocks warning level", lambda v: f"{v}%"),
    ("percentage_used", "Wear (life used)", lambda v: f"{v}%"),
    ("data_units_read", "Total read", lambda v: f"{v * 512000 / 1e12:.2f} TB"),
    ("data_units_written", "Total written", lambda v: f"{v * 512000 / 1e12:.2f} TB"),
    ("host_reads", "Read commands", lambda v: f"{v:,}"),
    ("host_writes", "Write commands", lambda v: f"{v:,}"),
    ("controller_busy_time", "Busy time", lambda v: f"{v:,} min"),
    ("power_cycles", "Times switched on", lambda v: f"{v:,}"),
    ("power_on_hours", "Hours powered on", lambda v: f"{v:,}"),
    ("unsafe_shutdowns", "Unsafe shutdowns (power lost)", lambda v: f"{v:,}"),
    ("media_errors", "Media errors", lambda v: f"{v:,}"),
    ("num_err_log_entries", "Error log entries", lambda v: f"{v:,}"),
    ("warning_temp_time", "Minutes above warning temperature", lambda v: f"{v:,}"),
    ("critical_comp_time", "Minutes above critical temperature", lambda v: f"{v:,}"),
]
BAD_NVME = {"critical_warning", "media_errors"}
ATA_WATCH = {5, 10, 184, 187, 188, 196, 197, 198, 199}


def load(con):
    """Newest drive report: from the background file or from the last manual check."""
    best = store.kv_get(con, "smart_last")
    try:
        with open(SMART_FILE) as f:
            fresh = json.load(f)
        if not best or fresh.get("ts", 0) >= best.get("ts", 0):
            best = fresh
    except (OSError, ValueError):
        pass
    return best


def _test_state(j):
    nv = j.get("nvme_self_test_log")
    if nv is not None:
        cur = nv.get("current_self_test_operation") or {}
        running = bool(cur.get("value"))
        log = [{"type": (e.get("self_test_code") or {}).get("string", "?"), "result": (e.get("self_test_result") or {}).get("string", "?"),
                "ok": (e.get("self_test_result") or {}).get("value") == 0, "hours": e.get("power_on_hours")}
               for e in (nv.get("table") or [])]
        return {"supported": True, "running": running, "percent": nv.get("current_self_test_completion_percent") if running else None,
                "kind": cur.get("string") if running else None, "log": log[:10], "short_min": 2, "long_min": None}
    ata = j.get("ata_smart_data") or {}
    st = (ata.get("self_test") or {})
    if not st and not j.get("ata_smart_self_test_log"):
        return {"supported": False}
    status = st.get("status") or {}
    running = 240 < (status.get("value") or 0) < 250
    log = [{"type": (e.get("type") or {}).get("string", "?"), "result": (e.get("status") or {}).get("string", "?"),
            "ok": (e.get("status") or {}).get("passed", True), "hours": e.get("lifetime_hours")}
           for e in ((j.get("ata_smart_self_test_log") or {}).get("standard") or {}).get("table", [])]
    poll = st.get("polling_minutes") or {}
    return {"supported": True, "running": running, "percent": 100 - status.get("remaining_percent", 100) if running else None,
            "kind": status.get("string") if running else None, "log": log[:10],
            "short_min": poll.get("short"), "long_min": poll.get("extended")}


def details(con):
    rep = load(con)
    if not rep:
        return {"ts": None, "disks": []}
    out = []
    for d in rep.get("disks", []):
        j = d.get("data") or {}
        if d.get("error") or not (j.get("nvme_smart_health_information_log") or j.get("ata_smart_attributes")):
            continue
        rows = []
        nv = j.get("nvme_smart_health_information_log")
        if nv:
            for key, label, fmt in NVME_NAMES:
                if nv.get(key) is not None:
                    v = nv[key]
                    bad = (key in BAD_NVME and v) or (key == "percentage_used" and v >= 90) or \
                          (key == "available_spare" and v <= nv.get("available_spare_threshold", 0))
                    rows.append({"name": label, "value": fmt(v), "flag": "bad" if bad else
                                 "warn" if key == "percentage_used" and v >= 70 else None})
        for a in (j.get("ata_smart_attributes") or {}).get("table", []):
            failing = a.get("thresh") and a.get("value") is not None and a["value"] <= a["thresh"]
            rows.append({"name": f"{a.get('id')} {a.get('name', '').replace('_', ' ')}",
                         "value": f"{a.get('value')} (worst {a.get('worst')}, limit {a.get('thresh')}) · raw {(a.get('raw') or {}).get('string', '')}",
                         "flag": "bad" if failing else "warn" if a.get("id") in ATA_WATCH and (a.get("raw") or {}).get("value") else None})
        errors = (j.get("nvme_error_information_log") or {}).get("unread") or \
            ((j.get("ata_smart_error_log") or {}).get("extended") or (j.get("ata_smart_error_log") or {}).get("summary") or {}).get("count")
        out.append({"dev": d.get("dev"), "model": j.get("model_name"), "firmware": j.get("firmware_version"),
                    "capacity": (j.get("user_capacity") or {}).get("bytes") or j.get("nvme_total_capacity"),
                    "passed": (j.get("smart_status") or {}).get("passed"), "rows": rows, "errors": errors or 0,
                    "test": _test_state(j)})
    return {"ts": rep.get("ts"), "disks": out, "auto": os.path.exists(SMART_FILE)}
