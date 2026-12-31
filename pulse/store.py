"""Local storage: one SQLite file and one JSON settings file. Nothing leaves the laptop."""
import json
import os
import sqlite3
import time

DATA_DIR = os.environ.get("PULSE_DATA") or os.path.expanduser("~/.local/share/pulse")
CONFIG_DIR = os.environ.get("PULSE_CONFIG") or os.path.expanduser("~/.config/pulse")
DB_PATH = os.path.join(DATA_DIR, "pulse.db")
CONFIG_PATH = os.path.join(CONFIG_DIR, "settings.json")

DEFAULTS = {
    "speedtest_enabled": True,
    "speedtest_every_hours": 6,
    "speedtest_max_mb": 40,
    "speedtest_on_battery": False,
    "keep_days": 400,
    "advanced": False,
    "battery_limit": 80,
    "server_host": "homeassistant.local:8123",
    "lan_autoscan": True,
    "photos_url": "",
    "fix_history_server": True,
    "fix_alerts_phone": True,
    "alert_service": "notify.notify",
    "update_check": True,
    "update_skip": "",
    "theme": "midnight",
    "themes_open": False,
    "track_on": False,
    "track_ignore": "keepassxc, bitwarden, 1password, seahorse",
    "track_themes": ("Video: youtube, netflix, twitch, vlc, celluloid, tiktok, mpv\n"
                     "Social: facebook, instagram, reddit, twitter, mastodon, linkedin, pinterest\n"
                     "Chat & mail: whatsapp, telegram, signal, discord, gmail, thunderbird, messages\n"
                     "Work & making: github, terminal, code, xed, libreoffice, claude, wikipedia\n"
                     "Music: spotify, rhythmbox, music\n"
                     "Shopping: amazon, ebay, aliexpress"),
    "track_phone_dir": "~/ActivityWatchSync",
    "track_nudge": False,
    "track_videos": ("Music: music, official video, official audio, lyrics, remix, album, lofi, lo-fi, live set, playlist, song\n"
                     "How-to: how to, tutorial, guide, diy, course, lesson, repair, fix, recipe, explained\n"
                     "News: news, election, politics, parliament, war, breaking\n"
                     "Gaming: gameplay, gaming, walkthrough, minecraft, fortnite, speedrun, let's play\n"
                     "Tech: review, unboxing, linux, android, iphone, laptop, setup\n"
                     "Talks: podcast, interview, talk, ted, lecture, documentary\n"
                     "Funny: funny, comedy, prank, meme, memes, fails, compilation, reaction\n"
                     "Sport: highlights, football, match, goals, nba, ufc"),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS samples(
  ts INTEGER PRIMARY KEY, rx INTEGER, tx INTEGER, cpu_pct REAL, cpu_temp REAL,
  fan INTEGER, bat_pct REAL, power_w REAL, on_ac INTEGER, mem_pct REAL, throttle INTEGER);
CREATE TABLE IF NOT EXISTS net_iface(ts INTEGER, iface TEXT, rx INTEGER, tx INTEGER);
CREATE INDEX IF NOT EXISTS net_iface_ts ON net_iface(ts);
CREATE TABLE IF NOT EXISTS speedtests(
  ts INTEGER PRIMARY KEY, down_mbps REAL, up_mbps REAL, ping_ms REAL,
  server TEXT, iface TEXT, bytes_used INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS battery(
  ts INTEGER, name TEXT, wear_pct REAL, cycles INTEGER, full_wh REAL, design_wh REAL,
  PRIMARY KEY(ts, name));
CREATE TABLE IF NOT EXISTS disk(ts INTEGER PRIMARY KEY, used INTEGER, total INTEGER);
CREATE TABLE IF NOT EXISTS actions(ts INTEGER, action TEXT, ok INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS app_net(ts INTEGER, app TEXT, rx INTEGER, tx INTEGER);
CREATE INDEX IF NOT EXISTS app_net_ts ON app_net(ts);
CREATE TABLE IF NOT EXISTS focus(ts REAL, dur REAL, app TEXT, title TEXT, clicks INTEGER);
CREATE INDEX IF NOT EXISTS focus_ts ON focus(ts);
CREATE TABLE IF NOT EXISTS unlocks(ts REAL, device TEXT);
CREATE TABLE IF NOT EXISTS pings(ts REAL, app TEXT);
CREATE TABLE IF NOT EXISTS moods(ts INTEGER, mood TEXT);
CREATE TABLE IF NOT EXISTS ui_use(ts INTEGER, what TEXT);
CREATE TABLE IF NOT EXISTS app_peers(app TEXT, ip TEXT, host TEXT, first_seen INTEGER, last_seen INTEGER, PRIMARY KEY(app, ip));
"""


def connect():
    os.makedirs(DATA_DIR, mode=0o700, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=15)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(speedtests)")}
    for c in ("jitter_ms", "loaded_ms"):  # added in 1.8
        if c not in cols:
            con.execute(f"ALTER TABLE speedtests ADD COLUMN {c} REAL")
    return con


def kv_get(con, key, default=None):
    row = con.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row[0])
    except ValueError:
        return default


def kv_set(con, key, value):
    con.execute("INSERT OR REPLACE INTO kv(k, v) VALUES(?, ?)", (key, json.dumps(value)))
    con.commit()


def log_action(con, action, ok, detail=""):
    con.execute("INSERT INTO actions VALUES(?,?,?,?)", (int(time.time()), action, 1 if ok else 0, detail[:2000]))
    con.commit()


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH) as f:
            s.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return s


def save_settings(new):
    s = load_settings()
    for k, v in new.items():
        if k in DEFAULTS and type(v) is type(DEFAULTS[k]):
            s[k] = v
    os.makedirs(CONFIG_DIR, mode=0o700, exist_ok=True)
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, indent=2)
    os.replace(tmp, CONFIG_PATH)
    return s
