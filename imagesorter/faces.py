"""Local face detection (YuNet), embedding (SFace) and clustering into persons. Runs fully offline."""
import urllib.request
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from . import config, db, imaging, xmp

DETECTOR_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
                "face_detection_yunet_2023mar.onnx")
RECOGNIZER_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/"
                  "face_recognition_sface_2021dec.onnx")
MAX_SIDE = 1600
MIN_FACE_PX = 36
MIN_SCORE = 0.82
SUGGEST_THRESHOLD = 0.30

FACE_DIR = config.DATA_DIR / "faces"


def _model(url: str) -> str:
    target = config.MODELS_DIR / url.rsplit("/", 1)[-1]
    if not target.exists():
        config.ensure_dirs()
        tmp = target.with_suffix(".part")
        urllib.request.urlretrieve(url, tmp)
        tmp.replace(target)
    return str(target)


class FaceEngine:
    def __init__(self):
        self.detector = cv2.FaceDetectorYN.create(_model(DETECTOR_URL), "", (320, 320), MIN_SCORE, 0.3, 5000)
        self.recognizer = cv2.FaceRecognizerSF.create(_model(RECOGNIZER_URL), "")

    def detect(self, img: Image.Image) -> list[dict]:
        scale = min(1.0, MAX_SIDE / max(img.size))
        if scale < 1:
            img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
        bgr = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)
        h, w = bgr.shape[:2]
        self.detector.setInputSize((w, h))
        _, found = self.detector.detect(bgr)
        out = []
        if found is None:
            return out
        for f in found:
            fx, fy, fw, fh = (float(v) for v in f[:4])
            if min(fw, fh) < MIN_FACE_PX:
                continue
            aligned = self.recognizer.alignCrop(bgr, f)
            emb = self.recognizer.feature(aligned).flatten().astype(np.float32)
            emb /= np.linalg.norm(emb) + 1e-9
            out.append({"x": max(0.0, fx / w), "y": max(0.0, fy / h), "w": fw / w, "h": fh / h,
                        "score": float(f[-1]), "embedding": emb,
                        "crop": cv2.cvtColor(aligned, cv2.COLOR_BGR2RGB)})
        return out


def face_crop_path(face_id: int) -> Path:
    return FACE_DIR / f"{face_id // 1000:03d}" / f"{face_id}.jpg"


def detect_all(job) -> None:
    conn = db.get()
    todo = [r["id"] for r in conn.execute(
        "SELECT id FROM photos WHERE faces_done=0 AND missing=0 AND is_corrupt=0 ORDER BY id")]
    total = len(todo)
    if not total:
        return
    job.progress(0, total, "Gesichter werden erkannt")
    engine = FaceEngine()
    for i, pid in enumerate(todo, 1):
        path = conn.execute("SELECT path FROM photos WHERE id=?", (pid,)).fetchone()["path"]
        try:
            with Image.open(path) as raw:
                raw.draft("RGB", (MAX_SIDE, MAX_SIDE))
                img = imaging.normalized(raw)
            found = engine.detect(img)
        except Exception:
            found = []
        with db.tx() as c:
            c.execute("DELETE FROM faces WHERE photo_id=? AND confirmed=0", (pid,))
            for f in found:
                cur = c.execute("INSERT INTO faces(photo_id, x, y, w, h, score, embedding) VALUES(?,?,?,?,?,?,?)",
                                (pid, f["x"], f["y"], f["w"], f["h"], f["score"], f["embedding"].tobytes()))
                target = face_crop_path(cur.lastrowid)
                target.parent.mkdir(parents=True, exist_ok=True)
                Image.fromarray(f["crop"]).save(target, "JPEG", quality=88)
            c.execute("UPDATE photos SET faces_done=1 WHERE id=?", (pid,))
        if i % 25 == 0 or i == total:
            job.progress(i, total, "Gesichter werden erkannt")
    cluster(job)


def _load(where: str, params=()) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rows = db.get().execute(f"SELECT id, person_id, embedding FROM faces WHERE ignored=0 AND {where}",
                            params).fetchall()
    if not rows:
        return np.zeros(0, int), np.zeros(0, int), np.zeros((0, 128), np.float32)
    ids = np.array([r["id"] for r in rows])
    pids = np.array([r["person_id"] or 0 for r in rows])
    embs = np.stack([np.frombuffer(r["embedding"], np.float32) for r in rows])
    return ids, pids, embs


def _centroids() -> tuple[np.ndarray, np.ndarray]:
    _, pids, embs = _load("person_id IS NOT NULL")
    if len(pids) == 0:
        return np.zeros(0, int), np.zeros((0, 128), np.float32)
    persons = np.unique(pids)
    cents = np.stack([embs[pids == p].mean(0) for p in persons])
    cents /= np.linalg.norm(cents, axis=1, keepdims=True) + 1e-9
    return persons, cents


def cluster(job=None, threshold: float = config.FACE_MATCH_THRESHOLD) -> None:
    """Assign unassigned faces to known persons, then group the rest into new unnamed persons.
    Faces the user explicitly removed from a person (confirmed=1, person_id NULL) are left alone."""
    face_ids, _, embs = _load("person_id IS NULL AND confirmed=0")
    if len(face_ids) == 0:
        return
    if job:
        job.progress(0, len(face_ids), "Gesichter werden sortiert")
    persons, cents = _centroids()
    assign: dict[int, int] = {}
    rest = []
    if len(persons):
        sims = embs @ cents.T
        best = sims.argmax(1)
        for i, fid in enumerate(face_ids):
            if sims[i, best[i]] >= threshold:
                assign[int(fid)] = int(persons[best[i]])
            else:
                rest.append(i)
    else:
        rest = list(range(len(face_ids)))

    # Leader clustering with running centroids for the remaining faces.
    clusters: list[list[int]] = []
    cent_list: list[np.ndarray] = []
    for i in rest:
        e = embs[i]
        if cent_list:
            sims = np.stack(cent_list) @ e
            j = int(sims.argmax())
            if sims[j] >= threshold:
                clusters[j].append(i)
                c = embs[clusters[j]].mean(0)
                cent_list[j] = c / (np.linalg.norm(c) + 1e-9)
                continue
        clusters.append([i])
        cent_list.append(e)

    with db.tx() as c:
        for fid, pid in assign.items():
            c.execute("UPDATE faces SET person_id=? WHERE id=?", (pid, fid))
        for members in clusters:
            if len(members) < 2:
                continue
            pid = c.execute("INSERT INTO persons(created_at) VALUES(?)", (db.now_iso(),)).lastrowid
            c.executemany("UPDATE faces SET person_id=? WHERE id=?", [(pid, int(face_ids[m])) for m in members])
    if job:
        job.progress(len(face_ids), len(face_ids), f"{len(assign)} zugeordnet, {sum(len(m) > 1 for m in clusters)} neue Gruppen")


def suggestions(person_id: int, limit: int = 60) -> list[dict]:
    """Unconfirmed faces that look like this person, for manual review."""
    _, pids, embs = _load("person_id=?", (person_id,))
    if len(pids) == 0:
        return []
    cent = embs.mean(0)
    cent /= np.linalg.norm(cent) + 1e-9
    ids, cur, cand = _load("(person_id IS NULL OR person_id<>?) AND confirmed=0", (person_id,))
    if len(ids) == 0:
        return []
    sims = cand @ cent
    order = np.argsort(-sims)[:limit]
    return [{"face_id": int(ids[i]), "similarity": float(sims[i]), "current_person": int(cur[i]) or None}
            for i in order if sims[i] >= SUGGEST_THRESHOLD]


def _touched_photos(c, face_ids: list[int]) -> list[int]:
    marks = ",".join("?" * len(face_ids))
    return [r[0] for r in c.execute(f"SELECT DISTINCT photo_id FROM faces WHERE id IN ({marks})", face_ids)]


def assign_faces(face_ids: list[int], person_id: int | None, name: str | None = None) -> int:
    """Move faces to a person (or a new person when name is given and person_id is None)."""
    if not face_ids:
        return 0
    if person_id is None and name:
        # Naming a face of an unnamed cluster names (or merges) the whole cluster.
        conn = db.get()
        marks = ",".join("?" * len(face_ids))
        owners = {r[0] for r in conn.execute(f"SELECT person_id FROM faces WHERE id IN ({marks})", face_ids)}
        if len(owners) == 1 and None not in owners:
            cluster_id = owners.pop()
            if conn.execute("SELECT name FROM persons WHERE id=?", (cluster_id,)).fetchone()["name"] is None:
                existing = conn.execute("SELECT id FROM persons WHERE name=? COLLATE NOCASE", (name,)).fetchone()
                if existing:
                    merge(existing["id"], [cluster_id])
                    cluster_id = existing["id"]
                else:
                    rename(cluster_id, name)
                with db.tx() as c:
                    c.execute(f"UPDATE faces SET confirmed=1 WHERE id IN ({marks})", face_ids)
                return cluster_id
    with db.tx() as c:
        if person_id is None and name:
            row = c.execute("SELECT id FROM persons WHERE name=? COLLATE NOCASE", (name,)).fetchone()
            person_id = row["id"] if row else c.execute(
                "INSERT INTO persons(name, created_at) VALUES(?,?)", (name, db.now_iso())).lastrowid
        marks = ",".join("?" * len(face_ids))
        # confirmed=1 also for removals, so automatic clustering does not put the face back.
        c.execute(f"UPDATE faces SET person_id=?, confirmed=1, ignored=0 WHERE id IN ({marks})",
                  [person_id, *face_ids])
        photos = _touched_photos(c, face_ids)
        _drop_empty_persons(c)
    for p in photos:
        xmp.write_for(p)
    return person_id or 0


def ignore_faces(face_ids: list[int]) -> None:
    with db.tx() as c:
        marks = ",".join("?" * len(face_ids))
        c.execute(f"UPDATE faces SET ignored=1, person_id=NULL WHERE id IN ({marks})", face_ids)
        photos = _touched_photos(c, face_ids)
        _drop_empty_persons(c)
    for p in photos:
        xmp.write_for(p)


def merge(target_id: int, source_ids: list[int]) -> None:
    with db.tx() as c:
        for sid in source_ids:
            if sid == target_id:
                continue
            c.execute("UPDATE faces SET person_id=? WHERE person_id=?", (target_id, sid))
            c.execute("DELETE FROM persons WHERE id=?", (sid,))
        photos = [r[0] for r in c.execute("SELECT DISTINCT photo_id FROM faces WHERE person_id=?", (target_id,))]
    for p in photos:
        xmp.write_for(p)


def rename(person_id: int, name: str) -> None:
    with db.tx() as c:
        c.execute("UPDATE persons SET name=? WHERE id=?", (name.strip() or None, person_id))
        photos = [r[0] for r in c.execute("SELECT DISTINCT photo_id FROM faces WHERE person_id=?", (person_id,))]
    for p in photos:
        xmp.write_for(p)


def _drop_empty_persons(c) -> None:
    c.execute("DELETE FROM persons WHERE name IS NULL AND id NOT IN "
              "(SELECT DISTINCT person_id FROM faces WHERE person_id IS NOT NULL)")
