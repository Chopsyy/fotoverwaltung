import io
import json
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query as Q
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

from . import clip_search, config, dates, db, dupes, faces, imaging, places, scanner, search, updater, xmp
from .version import VERSION
from .jobs import get_runner

STATIC = Path(__file__).parent / "static"
BROWSER_TYPES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

last_ping: float | None = None
restart_requested = False


@asynccontextmanager
async def lifespan(_app):
    db.init()
    get_runner()
    if _roots():
        start_auto()
    updater.check_in_background()
    yield


def _auto(job, roots):
    """Everything needed after start: import new photos and analyze what is still pending."""
    new = scanner.scan(job, roots)
    faces.detect_all(job)
    clip_search.embed_all(job)
    if new or not db.get().execute("SELECT 1 FROM dup_groups LIMIT 1").fetchone():
        dupes.find_groups(job)


def start_auto():
    r = get_runner()
    if any(j["name"] == AUTO_JOB and j["state"] in ("queued", "running") for j in r.list()):
        return
    r.submit(AUTO_JOB, _auto, _roots())


AUTO_JOB = "Fotos vorbereiten"


app = FastAPI(title="Image Sorter", lifespan=lifespan)


def _photo_or_404(pid: int):
    row = db.get().execute("SELECT * FROM photos WHERE id=?", (pid,)).fetchone()
    if row is None:
        raise HTTPException(404)
    return row


def _roots() -> list[str]:
    return json.loads(db.get_setting("roots", "[]"))


# ---------- settings & jobs ----------

class RootsIn(BaseModel):
    roots: list[str]


@app.get("/api/ping")
def ping():
    global last_ping
    last_ping = time.monotonic()
    return {"app": "imagesorter"}


@app.get("/api/settings")
def get_settings():
    return {"roots": [{"path": r, "available": Path(r).is_dir()} for r in _roots()],
            "write_xmp": config.WRITE_XMP, "data_dir": str(config.DATA_DIR), "version": VERSION}


@app.get("/api/update")
def update_state():
    return updater.state


@app.post("/api/update/check")
def update_check():
    return updater.check()


@app.post("/api/update/install")
def update_install():
    if not updater.install_in_background():
        raise HTTPException(409, "Gerade ist kein Update verfügbar.")
    return updater.state


@app.post("/api/update/restart")
def update_restart():
    """Ask the launcher to restart the app with the new version (the window stays open and reconnects)."""
    global restart_requested
    if updater.state["status"] != "ready":
        raise HTTPException(409, "Es wurde noch kein Update installiert.")
    restart_requested = True
    return {"ok": True}


@app.post("/api/settings/roots")
def set_roots(body: RootsIn):
    roots = [str(Path(r).expanduser()) for r in body.roots if r.strip()]
    bad = [r for r in roots if not Path(r).is_dir()]
    if bad:
        raise HTTPException(400, f"Ordner nicht gefunden: {', '.join(bad)}")
    db.set_setting("roots", json.dumps(roots))
    return {"roots": roots}


_PICK_SCRIPT = r"""
Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$d = New-Object System.Windows.Forms.FolderBrowserDialog
$d.Description = 'Wähle den Ordner, in dem deine Fotos liegen'
$d.ShowNewFolderButton = $false
$d.RootFolder = 'MyComputer'
$owner = New-Object System.Windows.Forms.Form -Property @{TopMost = $true}
if ($d.ShowDialog($owner) -eq 'OK') { Write-Output $d.SelectedPath }
"""


@app.post("/api/pick-folder")
def pick_folder():
    """Open the normal Windows folder dialog and add the chosen folder."""
    res = subprocess.run(
        ["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-Command", _PICK_SCRIPT],
        capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    path = res.stdout.decode("utf-8", "ignore").strip().lstrip("﻿")
    if not path:
        return {"added": None, "roots": _roots()}
    roots = _roots()
    norm = str(Path(path))
    if any(norm == r or norm.startswith(r.rstrip("\\") + "\\") for r in roots):
        return {"added": None, "already": True, "roots": roots}
    roots = [r for r in roots if not r.startswith(norm.rstrip("\\") + "\\")] + [norm]
    db.set_setting("roots", json.dumps(roots))
    return {"added": norm, "roots": roots}


class RootIn(BaseModel):
    path: str


@app.post("/api/settings/roots/remove")
def remove_root(body: RootIn):
    roots = [r for r in _roots() if r != body.path]
    db.set_setting("roots", json.dumps(roots))
    # Hide its photos; names, dates and albums stay stored in case the folder is added again.
    prefix = body.path.rstrip("\\/") + "\\"
    with db.tx() as c:
        c.execute("UPDATE photos SET missing=1 WHERE substr(path, 1, ?) = ?", (len(prefix), prefix))
    return {"roots": roots}


@app.post("/api/refresh")
def refresh():
    """Look for new photos and analyze them (same as on every start)."""
    if not _roots():
        raise HTTPException(400, "Bitte zuerst einen Fotoordner auswählen.")
    start_auto()
    return {"ok": True}


@app.post("/api/jobs/{kind}")
def start_job(kind: str, threshold: int | None = None):
    r = get_runner()
    roots = _roots()
    jobs = {
        "scan": ("Ordner einlesen", scanner.scan, roots),
        "faces": ("Gesichter erkennen", faces.detect_all),
        "recluster": ("Gesichter gruppieren", faces.cluster),
        "clip": ("Bildinhalte analysieren", clip_search.embed_all),
        "dupes": ("Duplikate suchen", lambda job: dupes.find_groups(job, threshold or config.NEAR_DUP_THRESHOLD)),
        "all": (AUTO_JOB, _auto, roots),
    }
    if kind not in jobs:
        raise HTTPException(404)
    if kind in ("scan", "all") and not roots:
        raise HTTPException(400, "Bitte zuerst Bildordner festlegen.")
    name, fn, *args = jobs[kind]
    return r.submit(name, fn, *args).as_dict()


@app.get("/api/jobs")
def list_jobs():
    return get_runner().list()


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: int):
    get_runner().cancel(job_id)
    return {"ok": True}


@app.post("/api/backup")
def backup():
    return {"path": str(db.backup())}


@app.get("/api/stats")
def stats():
    c = db.get()
    one = lambda sql: c.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "photos": one("SELECT COUNT(*) FROM photos WHERE missing=0"),
        "missing_files": one("SELECT COUNT(*) FROM photos WHERE missing=1"),
        "blurry": one(f"SELECT COUNT(*) FROM photos WHERE missing=0 AND rejected=0 AND blur_score < "
                      f"{float(config.BLUR_THRESHOLD)}"),
        "open_dup_groups": dupes.list_groups(limit=0)["total"],
        "last_backup": max((p.name[8:23] for p in config.BACKUP_DIR.glob("library-*.db")), default=None),
        "no_date": one("SELECT COUNT(*) FROM photos WHERE missing=0 AND rejected=0 AND "
                       "(date_taken IS NULL OR date_source IN ('file_mtime','unknown'))"),
        "corrupt": one("SELECT COUNT(*) FROM photos WHERE is_corrupt=1 AND missing=0"),
        "scans": one("SELECT COUNT(*) FROM photos WHERE is_scan=1 AND missing=0"),
        "faces": one("SELECT COUNT(*) FROM faces WHERE ignored=0"),
        "persons": one("SELECT COUNT(*) FROM persons WHERE name IS NOT NULL"),
        "faces_pending": one("SELECT COUNT(*) FROM photos WHERE faces_done=0 AND missing=0 AND is_corrupt=0"),
        "clip_pending": one("SELECT COUNT(*) FROM photos WHERE clip_done=0 AND missing=0 AND is_corrupt=0"),
        "dup_groups": one("SELECT COUNT(DISTINCT group_id) FROM dup_groups"),
        "rejected": one("SELECT COUNT(*) FROM photos WHERE rejected=1 AND missing=0"),
    }


# ---------- images ----------

@app.get("/thumb/{pid}")
def thumb(pid: int):
    p = imaging.thumb_path(pid)
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


@app.get("/face/{fid}")
def face_crop(fid: int):
    p = faces.face_crop_path(fid)
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


@app.get("/original/{pid}")
def original(pid: int, view: bool = True):
    row = _photo_or_404(pid)
    path = Path(row["path"])
    if not path.exists():
        raise HTTPException(404, "Datei fehlt")
    if not view or path.suffix.lower() in BROWSER_TYPES:
        return FileResponse(path)
    # Formats the browser cannot show (HEIC, TIFF) are converted on the fly; the original is not changed.
    with Image.open(path) as im:
        img = imaging.normalized(im)
    img.thumbnail((2560, 2560))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return Response(buf.getvalue(), media_type="image/jpeg")


# ---------- photos ----------

@app.post("/api/photos/{pid}/reveal")
def reveal(pid: int):
    """Show the original file in Windows Explorer."""
    path = Path(_photo_or_404(pid)["path"])
    if not path.exists():
        raise HTTPException(404, "Die Datei ist gerade nicht erreichbar.")
    subprocess.Popen(["explorer", "/select,", str(path)])
    return {"ok": True}


@app.get("/api/photos")
def list_photos(q: str | None = None, text: str | None = None, content: str | None = None, similar_to: int | None = None,
                persons: str | None = None, date_from: str | None = None, date_to: str | None = None,
                country: str | None = None, city: str | None = None, keyword: str | None = None,
                color: str | None = None, album_id: int | None = None, flags: str | None = None,
                ids: str | None = None,
                order: str = "asc", offset: int = 0, limit: int = Q(200, le=1000)):
    query = search.Query(
        q=q or None, text=text or None, content=content or None, similar_to=similar_to,
        person_ids=[int(x) for x in persons.split(",") if x] if persons else [],
        date_from=date_from or None, date_to=date_to or None, country=country or None, city=city or None,
        keyword=keyword or None, color=color or None, album_id=album_id,
        ids=[int(x) for x in ids.split(",") if x] if ids else None,
        flags=[f for f in (flags or "").split(",") if f], order=order, offset=offset, limit=limit)
    return search.run(query)


@app.get("/api/timeline")
def timeline():
    return search.timeline()


@app.get("/api/events")
def events(min_photos: int = 8):
    return search.events(min_photos)


@app.get("/api/photos/{pid}")
def photo_detail(pid: int):
    row = dict(_photo_or_404(pid))
    c = db.get()
    row["keywords"] = [r[0] for r in c.execute(
        "SELECT k.name FROM keywords k JOIN photo_keywords pk ON pk.keyword_id=k.id WHERE pk.photo_id=? "
        "ORDER BY k.name", (pid,))]
    row["faces"] = [dict(r) for r in c.execute(
        "SELECT f.id, f.x, f.y, f.w, f.h, f.person_id, f.confirmed, p.name FROM faces f "
        "LEFT JOIN persons p ON p.id=f.person_id WHERE f.photo_id=? AND f.ignored=0", (pid,))]
    row["albums"] = [dict(r) for r in c.execute(
        "SELECT a.id, a.name FROM albums a JOIN album_photos ap ON ap.album_id=a.id WHERE ap.photo_id=?", (pid,))]
    row["history"] = dates.history(pid)
    row["duplicates"] = [r[0] for r in c.execute(
        "SELECT photo_id FROM dup_groups WHERE group_id IN (SELECT group_id FROM dup_groups WHERE photo_id=?) "
        "AND photo_id<>?", (pid, pid))]
    row["sidecar"] = xmp.sidecar_path(row["path"]).exists()
    return row


class PhotoPatch(BaseModel):
    description: str | None = None
    back_note: str | None = None
    is_scan: bool | None = None
    rejected: bool | None = None


@app.patch("/api/photos/{pid}")
def patch_photo(pid: int, body: PhotoPatch):
    _photo_or_404(pid)
    fields = body.model_dump(exclude_none=True)
    if fields:
        with db.tx() as c:
            c.execute(f"UPDATE photos SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?",
                      [*(int(v) if isinstance(v, bool) else v for v in fields.values()), pid])
        xmp.write_for(pid)
    return photo_detail(pid)


class BulkFlag(BaseModel):
    ids: list[int]
    field: str
    value: bool


@app.post("/api/photos/flag")
def bulk_flag(body: BulkFlag):
    if body.field not in ("rejected", "is_scan"):
        raise HTTPException(400)
    with db.tx() as c:
        c.executemany(f"UPDATE photos SET {body.field}=? WHERE id=?", [(int(body.value), i) for i in body.ids])
    for i in body.ids:
        xmp.write_for(i)
    return {"updated": len(body.ids)}


class DateIn(BaseModel):
    ids: list[int]
    date: str
    precision: str = "exact"
    offset: str | None = None
    date_to: str | None = None
    reason: str = ""


@app.post("/api/photos/date")
def set_date(body: DateIn):
    try:
        n = dates.set_date(body.ids, body.date, body.precision, body.offset, body.date_to, body.reason)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"updated": n}


class ShiftIn(BaseModel):
    ids: list[int]
    seconds: int
    reason: str = ""


@app.post("/api/photos/shift")
def shift_date(body: ShiftIn):
    return {"updated": dates.shift(body.ids, body.seconds, body.reason)}


@app.post("/api/date-edits/{edit_id}/revert")
def revert_edit(edit_id: int):
    dates.revert(edit_id)
    return {"ok": True}


# ---------- keywords & albums ----------

class KeywordsIn(BaseModel):
    ids: list[int]
    add: list[str] = []
    remove: list[str] = []


@app.post("/api/photos/keywords")
def edit_keywords(body: KeywordsIn):
    with db.tx() as c:
        for name in {k.strip() for k in body.add if k.strip()}:
            c.execute("INSERT OR IGNORE INTO keywords(name) VALUES(?)", (name,))
            kid = c.execute("SELECT id FROM keywords WHERE name=?", (name,)).fetchone()[0]
            c.executemany("INSERT OR IGNORE INTO photo_keywords(photo_id, keyword_id) VALUES(?,?)",
                          [(i, kid) for i in body.ids])
        for name in body.remove:
            c.executemany("DELETE FROM photo_keywords WHERE photo_id=? AND keyword_id="
                          "(SELECT id FROM keywords WHERE name=?)", [(i, name) for i in body.ids])
    for i in body.ids:
        xmp.write_for(i)
    return {"ok": True}


@app.get("/api/keywords")
def keywords():
    return [dict(r) for r in db.get().execute(
        "SELECT k.name, COUNT(pk.photo_id) AS n FROM keywords k LEFT JOIN photo_keywords pk ON pk.keyword_id=k.id "
        "GROUP BY k.id HAVING n > 0 ORDER BY k.name")]


@app.get("/api/places")
def place_list():
    return [dict(r) for r in db.get().execute(
        "SELECT place_country AS country, place_city AS city, COUNT(*) AS n FROM photos "
        "WHERE missing=0 AND place_country IS NOT NULL GROUP BY place_country, place_city "
        "ORDER BY place_country, n DESC")]


class AlbumIn(BaseModel):
    name: str
    query: dict | None = None


@app.get("/api/albums")
def albums():
    return [dict(r) for r in db.get().execute(
        "SELECT a.id, a.name, a.query, COUNT(ap.photo_id) AS n, MIN(ap.photo_id) AS cover_id FROM albums a "
        "LEFT JOIN album_photos ap ON ap.album_id=a.id GROUP BY a.id ORDER BY a.name")]


@app.post("/api/albums")
def create_album(body: AlbumIn):
    with db.tx() as c:
        aid = c.execute("INSERT INTO albums(name, query, created_at) VALUES(?,?,?)",
                        (body.name, json.dumps(body.query) if body.query else None, db.now_iso())).lastrowid
    return {"id": aid}


@app.delete("/api/albums/{aid}")
def delete_album(aid: int):
    with db.tx() as c:
        c.execute("DELETE FROM albums WHERE id=?", (aid,))
    return {"ok": True}


class AlbumPhotosIn(BaseModel):
    ids: list[int]
    remove: bool = False


@app.post("/api/albums/{aid}/photos")
def album_photos(aid: int, body: AlbumPhotosIn):
    with db.tx() as c:
        if body.remove:
            c.executemany("DELETE FROM album_photos WHERE album_id=? AND photo_id=?", [(aid, i) for i in body.ids])
        else:
            c.executemany("INSERT OR IGNORE INTO album_photos(album_id, photo_id) VALUES(?,?)",
                          [(aid, i) for i in body.ids])
    return {"ok": True}


# ---------- persons & faces ----------

@app.get("/api/persons")
def persons(include_unnamed: bool = True):
    where = "" if include_unnamed else "WHERE p.name IS NOT NULL"
    return [dict(r) for r in db.get().execute(
        f"SELECT p.id, p.name, COUNT(f.id) AS n, MAX(f.id) AS cover_face, "
        f"MIN(ph.date_taken) AS first_date, MAX(ph.date_taken) AS last_date "
        f"FROM persons p JOIN faces f ON f.person_id=p.id AND f.ignored=0 JOIN photos ph ON ph.id=f.photo_id "
        f"{where} GROUP BY p.id ORDER BY p.name IS NULL, p.name, n DESC")]


@app.get("/api/persons/{person_id}/faces")
def person_faces(person_id: int, limit: int = 500):
    return [dict(r) for r in db.get().execute(
        "SELECT f.id, f.photo_id, f.confirmed, ph.date_taken FROM faces f JOIN photos ph ON ph.id=f.photo_id "
        "WHERE f.person_id=? AND f.ignored=0 ORDER BY ph.date_taken LIMIT ?", (person_id, limit))]


@app.get("/api/persons/{person_id}/suggestions")
def person_suggestions(person_id: int):
    return faces.suggestions(person_id)


class NameIn(BaseModel):
    name: str


@app.patch("/api/persons/{person_id}")
def rename_person(person_id: int, body: NameIn):
    existing = db.get().execute("SELECT id FROM persons WHERE name=? COLLATE NOCASE AND id<>?",
                                (body.name.strip(), person_id)).fetchone()
    if existing:
        # Same name already exists: merge instead of creating a duplicate person.
        faces.merge(existing["id"], [person_id])
        return {"id": existing["id"], "merged": True}
    faces.rename(person_id, body.name)
    return {"id": person_id, "merged": False}


class MergeIn(BaseModel):
    target: int
    sources: list[int]


@app.post("/api/persons/merge")
def merge_persons(body: MergeIn):
    faces.merge(body.target, body.sources)
    return {"ok": True}


class AssignIn(BaseModel):
    face_ids: list[int]
    person_id: int | None = None
    name: str | None = None


@app.post("/api/faces/assign")
def assign(body: AssignIn):
    return {"person_id": faces.assign_faces(body.face_ids, body.person_id, body.name)}


class FaceIdsIn(BaseModel):
    face_ids: list[int]


@app.post("/api/faces/ignore")
def ignore(body: FaceIdsIn):
    faces.ignore_faces(body.face_ids)
    return {"ok": True}


@app.get("/api/faces/unassigned")
def unassigned(limit: int = 200):
    return [dict(r) for r in db.get().execute(
        "SELECT f.id, f.photo_id FROM faces f WHERE f.person_id IS NULL AND f.ignored=0 "
        "ORDER BY f.score DESC LIMIT ?", (limit,))]


# ---------- duplicates ----------

@app.get("/api/duplicates")
def duplicates(kind: str | None = None, offset: int = 0, limit: int = 30):
    return dupes.list_groups(kind, offset, limit)


@app.post("/api/duplicates/{group_id}/keep/{photo_id}")
def keep(group_id: int, photo_id: int):
    return {"rejected": dupes.reject_others(group_id, photo_id)}


@app.post("/api/places/resolve")
def resolve_places():
    return {"resolved": places.resolve_missing()}


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
