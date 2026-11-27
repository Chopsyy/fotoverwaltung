"""Self-update from GitHub releases. Only a version check leaves the PC; photos and data never do.

Flow: check() -> install() downloads the release zip, updates dependencies if needed, backs up the
current program files and copies the new ones over. The launcher then restarts the app.
"""
import json
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import config
from .version import VERSION

REPO = "Chopsyy/fotoverwaltung"
API_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET_NAME = "Fotoverwaltung.zip"
ZIP_ROOT = "Fotoverwaltung/"
KEEP = {"data", "models"}  # never overwritten

UPDATE_DIR = config.DATA_DIR / "update"
TOKEN_FILE = config.DATA_DIR / "github-token.txt"  # optional, only needed for a private repository

state = {"status": "idle", "current": VERSION, "latest": None, "notes": "", "progress": 0, "message": ""}
_lock = threading.Lock()
_asset_url: str | None = None


def enabled() -> bool:
    # Never self-update a development checkout.
    return not (config.ROOT / ".git").exists()


def parse_version(v: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in v.strip().lstrip("vV").split("."))
    except ValueError:
        return (0,)


def _request(url: str, accept: str) -> urllib.request.Request:
    headers = {"User-Agent": "fotoverwaltung-updater", "Accept": accept}
    if TOKEN_FILE.exists():
        headers["Authorization"] = f"Bearer {TOKEN_FILE.read_text(encoding='utf-8').strip()}"
    return urllib.request.Request(url, headers=headers)


def check() -> dict:
    global _asset_url
    if not enabled():
        state.update(status="dev")
        return state
    if state["status"] in ("downloading", "installing", "ready"):
        return state
    state.update(status="checking")
    try:
        with urllib.request.urlopen(_request(API_URL, "application/vnd.github+json"), timeout=10) as r:
            release = json.load(r)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        state.update(status="offline")
        return state
    asset = next((a for a in release.get("assets", []) if a.get("name") == ASSET_NAME), None)
    latest = release.get("tag_name", "")
    if asset and parse_version(latest) > parse_version(VERSION):
        _asset_url = asset["url"]
        state.update(status="available", latest=latest.lstrip("vV"), notes=release.get("body") or "")
    else:
        state.update(status="none", latest=latest.lstrip("vV"))
    return state


def check_in_background() -> None:
    threading.Thread(target=check, daemon=True).start()


def install_in_background() -> bool:
    if state["status"] != "available" or not _lock.acquire(blocking=False):
        return False
    threading.Thread(target=_install_guarded, daemon=True).start()
    return True


def _install_guarded() -> None:
    try:
        _install()
    except Exception as e:
        state.update(status="error", message=f"Das Update hat nicht geklappt ({type(e).__name__}). "
                                             "Die bisherige Version läuft unverändert weiter.")
        print(f"update failed: {e!r}", flush=True)
    finally:
        _lock.release()


def _python_exe() -> str:
    exe = Path(sys.executable)
    console = exe.with_name("python.exe")
    return str(console if console.exists() else exe)


def _install() -> None:
    if UPDATE_DIR.exists():
        shutil.rmtree(UPDATE_DIR / "staging", ignore_errors=True)
    UPDATE_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = UPDATE_DIR / "download.zip"

    state.update(status="downloading", progress=0, message="Update wird heruntergeladen")
    with urllib.request.urlopen(_request(_asset_url, "application/octet-stream"), timeout=30) as r, \
            open(zip_path, "wb") as fh:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(1 << 16):
            fh.write(chunk)
            done += len(chunk)
            if total:
                state["progress"] = round(100 * done / total)

    state.update(status="installing", progress=0, message="Update wird installiert")
    staging = UPDATE_DIR / "staging"
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        if f"{ZIP_ROOT}imagesorter/__main__.py" not in names:
            raise ValueError("unexpected update package")
        zf.extractall(staging)
    new_root = staging / ZIP_ROOT.rstrip("/")

    old_req = (config.ROOT / "requirements.txt").read_text(encoding="utf-8") \
        if (config.ROOT / "requirements.txt").exists() else ""
    new_req = (new_root / "requirements.txt").read_text(encoding="utf-8")
    if new_req != old_req:
        state["message"] = "Zusatzprogramme werden aktualisiert"
        res = subprocess.run(
            [_python_exe(), "-m", "pip", "install", "--disable-pip-version-check", "--no-warn-script-location",
             "-r", str(new_root / "requirements.txt")],
            capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if res.returncode != 0:
            print(res.stdout[-4000:], res.stderr[-4000:], flush=True)
            raise RuntimeError("pip install failed")

    # Keep the current program files so a broken update can be undone by hand.
    previous = UPDATE_DIR / "previous"
    shutil.rmtree(previous, ignore_errors=True)
    previous.mkdir()
    for item in config.ROOT.iterdir():
        if item.name in KEEP:
            continue
        if item.is_dir():
            shutil.copytree(item, previous / item.name, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(item, previous / item.name)

    state["message"] = "Neue Programmdateien werden kopiert"
    for item in new_root.iterdir():
        if item.name in KEEP:
            continue
        target = config.ROOT / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)

    shutil.rmtree(staging, ignore_errors=True)
    zip_path.unlink(missing_ok=True)
    state.update(status="ready", progress=100, message="Update installiert")
