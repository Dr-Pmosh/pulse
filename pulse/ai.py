"""Optional AI help (only when online, only when you press the button).

Offline, Pulse explains problems with its own built-in texts. With an Anthropic API key, "Ask AI" sends the
diagnosis (no names, addresses or files) to Claude and shows the answer. AI suggestions are shown, never run.
The SDK lives in Pulse's own environment so nothing is added to the system Python.
"""
import json
import os
import subprocess
import sys

from . import store

ENV_DIR = os.path.join(store.DATA_DIR, "ai-env")
PY = os.path.join(ENV_DIR, "bin", "python")
SECRETS = os.path.join(store.CONFIG_DIR, "ai-secrets.json")
WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ai_worker.py")


def _key():
    try:
        with open(SECRETS) as f:
            return json.load(f).get("anthropic_key") or ""
    except (OSError, ValueError):
        return ""


def status():
    venv_ok = subprocess.run([sys.executable, "-c", "import venv, ensurepip"], capture_output=True).returncode == 0
    return {"has_key": bool(_key()), "ready": os.path.exists(PY), "can_setup": venv_ok}


def save_key(key):
    key = (key or "").strip()
    if key and not key.startswith("sk-ant-"):
        return {"ok": False, "detail": "That doesn't look like an Anthropic API key (it starts with sk-ant-)"}
    os.makedirs(store.CONFIG_DIR, mode=0o700, exist_ok=True)
    if not key:
        if os.path.exists(SECRETS):
            os.remove(SECRETS)
        return {"ok": True, "detail": "AI key removed"}
    fd = os.open(SECRETS + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"anthropic_key": key}, f)
    os.replace(SECRETS + ".tmp", SECRETS)
    return {"ok": True, "detail": "AI key saved on this laptop"}


def setup(job):
    """Create Pulse's own Python environment and install the official Anthropic SDK into it."""
    job.update(0.1, "Making a private Python environment…")
    r = subprocess.run([sys.executable, "-m", "venv", ENV_DIR], capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError("Python's venv tool is missing. Press 'Install AI tools' first.")
    job.update(0.4, "Downloading the Anthropic SDK…")
    r = subprocess.run([PY, "-m", "pip", "install", "--quiet", "--upgrade", "anthropic"], capture_output=True, text=True, timeout=900)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "pip failed").strip().splitlines()[-1][:300])
    return {"ok": True}


def ask(report):
    key = _key()
    if not key:
        return {"ok": False, "text": "Add your AI key first."}
    if not os.path.exists(PY):
        return {"ok": False, "text": "Set up AI help first."}
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.path.expanduser("~"), "ANTHROPIC_API_KEY": key,
           "LANG": "C.UTF-8"}
    try:
        r = subprocess.run([PY, "-I", WORKER], input=json.dumps({"report": report}), capture_output=True, text=True,
                           timeout=200, env=env)
        return json.loads(r.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {"ok": False, "text": "The AI didn't answer in time. Try again later."}
