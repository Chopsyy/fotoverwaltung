"""Start the photo manager: local server plus its own app window. Closing the window ends the app."""
import argparse
import json
import os
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from . import config

PORT = 8765
IDLE_SECONDS = 180  # no sign of life from the window for this long -> quit


def _redirect_output() -> None:
    """pythonw has no console; write output to a log file instead."""
    config.ensure_dirs()
    log = config.DATA_DIR / "app.log"
    if log.exists() and log.stat().st_size > 5_000_000:
        log.replace(log.with_suffix(".old.log"))
    fh = open(log, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = fh


def _already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1) as r:
            return json.load(r).get("app") == "imagesorter"
    except Exception:
        return False


def _find_browser() -> str | None:
    candidates = []
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            candidates += [Path(base) / "Microsoft/Edge/Application/msedge.exe",
                           Path(base) / "Google/Chrome/Application/chrome.exe"]
    return next((str(c) for c in candidates if c.exists()), None)


def _open_window(url: str):
    import subprocess
    exe = _find_browser()
    if exe is None:
        webbrowser.open(url)
        return None
    return subprocess.Popen([
        exe, f"--app={url}", f"--user-data-dir={config.DATA_DIR / 'fenster'}",
        "--no-first-run", "--no-default-browser-check", "--disable-features=Translate",
        "--window-size=1400,900", "--lang=de",
    ])


def prepare() -> None:
    """Download all AI models once, so the app later works fully offline."""
    from . import faces
    faces.FaceEngine()
    print("Gesichtserkennung bereit.", flush=True)
    from sentence_transformers import SentenceTransformer
    from . import clip_search
    SentenceTransformer(clip_search.IMAGE_MODEL, device="cpu")
    SentenceTransformer(clip_search.TEXT_MODEL, device="cpu")
    (config.MODELS_DIR / "prepared").write_text("ok")
    print("Bildsuche bereit.", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Fotoverwaltung")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--no-window", action="store_true", help="only run the server (development)")
    parser.add_argument("--prepare", action="store_true", help="download models and exit")
    args = parser.parse_args()

    if args.prepare:
        prepare()
        return

    url = f"http://127.0.0.1:{args.port}"
    if _already_running(args.port):
        _open_window(url)
        return
    if sys.stdout is None or sys.executable.lower().endswith("pythonw.exe"):
        _redirect_output()

    import uvicorn
    from . import api
    # Bound to localhost only: the library is never reachable from the network.
    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=args.port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        if not thread.is_alive():
            sys.exit(1)
        time.sleep(0.1)

    if args.no_window:
        thread.join()
        return

    window = _open_window(url)
    opened = time.monotonic()
    while True:
        time.sleep(2)
        # Edge/Chrome in app mode keep this process alive until the window is closed. If it returned
        # immediately (handed over to another process), rely on the window's heartbeat instead.
        if window is not None and window.poll() is not None:
            if time.monotonic() - opened > 10:
                break
            window = None
        ping = api.last_ping
        if ping is not None and time.monotonic() - ping > IDLE_SECONDS:
            break
        if ping is None and time.monotonic() - opened > IDLE_SECONDS:
            break
    server.should_exit = True
    thread.join(timeout=10)
    os._exit(0)


if __name__ == "__main__":
    main()
