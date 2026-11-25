"""Content search with CLIP. Text queries work in German and other languages (multilingual text encoder)."""
import threading

import numpy as np
from PIL import Image

from . import db, imaging

IMAGE_MODEL = "clip-ViT-B-32"
TEXT_MODEL = "sentence-transformers/clip-ViT-B-32-multilingual-v1"
BATCH = 64

_lock = threading.Lock()
_models: dict = {}
_index: dict = {"ids": None, "vecs": None, "count": -1}


def _device() -> str:
    import torch
    return "cuda" if torch.cuda.is_available() else "cpu"


def _model(name: str):
    with _lock:
        if name not in _models:
            from sentence_transformers import SentenceTransformer
            _models[name] = SentenceTransformer(name, device=_device())
        return _models[name]


def _load_thumb(pid: int) -> Image.Image | None:
    try:
        with Image.open(imaging.thumb_path(pid)) as im:
            return im.convert("RGB")
    except OSError:
        return None


def embed_all(job) -> None:
    conn = db.get()
    todo = [r["id"] for r in conn.execute(
        "SELECT id FROM photos WHERE clip_done=0 AND missing=0 AND is_corrupt=0 ORDER BY id")]
    total = len(todo)
    if not total:
        return
    job.progress(0, total, "Bildinhalte werden erkannt")
    model = _model(IMAGE_MODEL)
    for start in range(0, total, BATCH):
        ids = todo[start:start + BATCH]
        pairs = [(pid, _load_thumb(pid)) for pid in ids]
        pairs = [(pid, im) for pid, im in pairs if im is not None]
        if pairs:
            vecs = model.encode([im for _, im in pairs], batch_size=BATCH, convert_to_numpy=True,
                                normalize_embeddings=True, show_progress_bar=False).astype(np.float32)
        with db.tx() as c:
            for (pid, _), v in zip(pairs, vecs if pairs else []):
                c.execute("INSERT OR REPLACE INTO clip_embeddings(photo_id, vec) VALUES(?,?)", (pid, v.tobytes()))
            c.executemany("UPDATE photos SET clip_done=1 WHERE id=?", [(pid,) for pid in ids])
        job.progress(min(start + BATCH, total), total, "Bildinhalte werden erkannt")
    _index["count"] = -1


def _get_index() -> tuple[np.ndarray, np.ndarray]:
    conn = db.get()
    count = conn.execute("SELECT COUNT(*) FROM clip_embeddings").fetchone()[0]
    if _index["count"] != count:
        rows = conn.execute("SELECT photo_id, vec FROM clip_embeddings").fetchall()
        _index["ids"] = np.array([r[0] for r in rows], dtype=np.int64)
        _index["vecs"] = (np.stack([np.frombuffer(r[1], np.float32) for r in rows])
                          if rows else np.zeros((0, 512), np.float32))
        _index["count"] = count
    return _index["ids"], _index["vecs"]


def text_scores(query: str) -> dict[int, float]:
    ids, vecs = _get_index()
    if len(ids) == 0:
        return {}
    q = _model(TEXT_MODEL).encode([query], convert_to_numpy=True, normalize_embeddings=True)[0]
    sims = vecs @ q.astype(np.float32)
    return dict(zip(ids.tolist(), sims.tolist()))


def similar_scores(photo_id: int) -> dict[int, float]:
    ids, vecs = _get_index()
    hit = np.nonzero(ids == photo_id)[0]
    if len(hit) == 0:
        return {}
    sims = vecs @ vecs[hit[0]]
    return dict(zip(ids.tolist(), sims.tolist()))
