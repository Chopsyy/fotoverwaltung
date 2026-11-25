"""Index library folders. Originals are opened read-only and never modified."""
import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from PIL import Image

from . import config, db, imaging, metadata, places


def iter_images(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for f in filenames:
            if Path(f).suffix.lower() in config.IMAGE_EXTENSIONS:
                yield Path(dirpath) / f


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def analyze(path: Path) -> dict:
    """Read everything we need from one file. Runs in worker threads."""
    st = path.stat()
    file_date = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
    rec = {"path": str(path), "filename": path.name, "ext": path.suffix.lower(), "size": st.st_size,
           "mtime": st.st_mtime, "file_date": file_date, "is_corrupt": 0, "error": None}
    try:
        rec["sha256"] = sha256_file(path)
    except OSError as e:
        rec.update(is_corrupt=1, error=f"read: {e}")
        return rec
    try:
        with Image.open(path) as raw:
            meta = metadata.read_meta(raw)
            raw.draft("RGB", (1600, 1600))
            raw.load()
            img = imaging.normalized(raw)
    except Exception as e:
        rec.update(is_corrupt=1, error=f"decode: {e}")
        img, meta = None, metadata.Meta()

    is_scan = metadata.looks_like_scan(path, meta)
    resolved = metadata.resolve_date(path, meta, file_date, is_scan)
    w, h = meta.width, meta.height
    if img is not None and w and h and (img.width > img.height) != (w > h):
        w, h = h, w  # rotated by EXIF orientation
    rec.update(
        width=w, height=h, camera_make=meta.camera_make, camera_model=meta.camera_model,
        exif_date=meta.exif_date, exif_offset=meta.exif_offset,
        date_taken=resolved.date, date_offset=meta.exif_offset if resolved.source == "exif" else None,
        date_source=resolved.source, date_precision=resolved.precision,
        lat=meta.lat, lon=meta.lon, is_scan=int(is_scan),
    )
    if img is not None:
        rec["phash"] = imaging.phash(img)
        rec["blur_score"] = imaging.blur_score(img)
        rec["avg_color"] = imaging.dominant_colors(img)
        rec["_img"] = img
    return rec


_KEEP_IF_MANUAL = {"date_taken", "date_offset", "date_source", "date_precision", "is_scan"}
_COLUMNS = ["path", "filename", "ext", "size", "mtime", "sha256", "phash", "width", "height",
            "camera_make", "camera_model", "exif_date", "exif_offset", "file_date", "date_taken",
            "date_offset", "date_source", "date_precision", "lat", "lon", "is_scan", "blur_score",
            "is_corrupt", "error", "avg_color"]


def _store(conn, rec: dict) -> int:
    existing = conn.execute("SELECT id, date_source, sha256 FROM photos WHERE path=?", (rec["path"],)).fetchone()
    if existing is None and rec.get("sha256"):
        # A file that was moved/renamed: re-attach the old record so edits, faces and albums survive.
        moved = conn.execute("SELECT id, date_source, sha256 FROM photos WHERE sha256=? AND missing=1 LIMIT 1",
                             (rec["sha256"],)).fetchone()
        if moved:
            existing = moved
    values = {c: rec.get(c) for c in _COLUMNS}
    if existing is None:
        values["added_at"] = db.now_iso()
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        cur = conn.execute(f"INSERT INTO photos({cols}) VALUES({marks})", list(values.values()))
        return cur.lastrowid
    if existing["date_source"] == "manual":
        for k in _KEEP_IF_MANUAL:
            values.pop(k, None)
    values["missing"] = 0
    if existing["sha256"] != rec.get("sha256"):
        # Content changed: re-run analysis and drop stale unconfirmed faces.
        values.update(faces_done=0, clip_done=0)
        conn.execute("DELETE FROM faces WHERE photo_id=? AND confirmed=0", (existing["id"],))
        conn.execute("DELETE FROM clip_embeddings WHERE photo_id=?", (existing["id"],))
    sets = ", ".join(f"{k}=?" for k in values)
    conn.execute(f"UPDATE photos SET {sets} WHERE id=?", [*values.values(), existing["id"]])
    return existing["id"]


def scan(job, roots: list[str]) -> int:
    """Index new/changed files. Returns the number of files (re-)indexed."""
    conn = db.get()
    known = {r["path"]: (r["size"], r["mtime"]) for r in conn.execute(
        "SELECT path, size, mtime FROM photos WHERE missing=0")}
    seen: set[str] = set()
    todo: list[Path] = []
    # A folder that is currently unreachable (e.g. unplugged drive) is skipped, not treated as empty.
    roots = [r for r in roots if Path(r).is_dir()]
    job.progress(0, 0, "Suche nach Fotos …")
    for root in roots:
        for p in iter_images(Path(root)):
            sp = str(p)
            seen.add(sp)
            try:
                st = p.stat()
            except OSError:
                continue
            if known.get(sp) != (st.st_size, st.st_mtime):
                todo.append(p)
            if len(seen) % 2000 == 0:
                job.progress(0, 0, f"{len(seen):,} Fotos gefunden …".replace(",", "."))

    # Mark vanished files first so moved files can be re-attached to their old record below.
    root_prefixes = tuple(str(Path(r)) for r in roots)
    gone = [p for p in known if p.startswith(root_prefixes) and p not in seen]
    with db.tx() as c:
        c.executemany("UPDATE photos SET missing=1 WHERE path=?", [(p,) for p in gone])

    total = len(todo)
    if not total and not gone:
        return 0
    job.progress(0, total, "Fotos werden eingelesen")
    done = 0
    workers = max(2, min(12, (os.cpu_count() or 4)))
    with ThreadPoolExecutor(workers) as pool:
        batch_start = 0
        while batch_start < total:
            batch = todo[batch_start:batch_start + 200]
            batch_start += len(batch)
            results = list(pool.map(analyze, batch))
            with db.tx() as c:
                for rec in results:
                    img = rec.pop("_img", None)
                    pid = _store(c, rec)
                    if img is not None:
                        imaging.save_thumbnail(img, pid)
            done += len(batch)
            job.progress(done, total, "Fotos werden eingelesen")

    job.progress(done, total, "Orte werden erkannt")
    places.resolve_missing()
    db.backup()
    return total
