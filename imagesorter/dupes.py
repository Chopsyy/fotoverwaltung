"""Exact and near-duplicate detection. Nothing is ever deleted; duplicates can only be flagged."""
import numpy as np

from . import config, db


class _UnionFind:
    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, a: int) -> int:
        while self.parent[a] != a:
            self.parent[a] = self.parent[self.parent[a]]
            a = self.parent[a]
        return a

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def find_groups(job, threshold: int = config.NEAR_DUP_THRESHOLD) -> None:
    conn = db.get()
    rows = conn.execute("SELECT id, sha256, phash FROM photos WHERE missing=0 AND phash IS NOT NULL").fetchall()
    n = len(rows)
    ids = [r["id"] for r in rows]
    hashes = np.array([r["phash"] for r in rows], dtype=np.int64).view(np.uint64)
    uf = _UnionFind(n)

    by_sha: dict[str, int] = {}
    for i, r in enumerate(rows):
        if r["sha256"] in by_sha:
            uf.union(by_sha[r["sha256"]], i)
        else:
            by_sha[r["sha256"]] = i

    job.progress(0, n, "Vergleiche ähnliche Bilder …")
    chunk = 256
    for start in range(0, n, chunk):
        block = hashes[start:start + chunk]
        dist = np.bitwise_count(block[:, None] ^ hashes[None, :])
        ii, jj = np.nonzero(dist <= threshold)
        for a, b in zip(ii + start, jj):
            if b > a:
                uf.union(int(a), int(b))
        job.progress(min(start + chunk, n), n)

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(uf.find(i), []).append(i)

    with db.tx() as c:
        c.execute("DELETE FROM dup_groups")
        gid = 0
        for members in groups.values():
            if len(members) < 2:
                continue
            gid += 1
            shas = {rows[m]["sha256"] for m in members}
            kind = "exact" if len(shas) == 1 else "similar"
            c.executemany("INSERT INTO dup_groups(group_id, photo_id, kind) VALUES(?,?,?)",
                          [(gid, ids[m], kind) for m in members])
    job.progress(n, n, f"{gid} Gruppen gefunden")


def _quality_key(p) -> tuple:
    return (
        0 if p["rejected"] else 1,
        (p["width"] or 0) * (p["height"] or 0),
        1 if p["date_source"] in ("exif", "manual") else 0,
        p["blur_score"] or 0,
        p["size"] or 0,
    )


def list_groups(kind: str | None = None, offset: int = 0, limit: int = 50) -> dict:
    conn = db.get()
    # Only open groups: at least two photos that are still present and not sorted out.
    where = ("WHERE group_id IN (SELECT d.group_id FROM dup_groups d JOIN photos p ON p.id=d.photo_id "
             "WHERE p.rejected=0 AND p.missing=0 GROUP BY d.group_id HAVING COUNT(*) > 1)")
    params: list = []
    if kind:
        where += " AND kind=?"
        params.append(kind)
    total = conn.execute(f"SELECT COUNT(DISTINCT group_id) FROM dup_groups {where}", params).fetchone()[0]
    gids = [r[0] for r in conn.execute(
        f"SELECT DISTINCT group_id FROM dup_groups {where} ORDER BY group_id LIMIT ? OFFSET ?",
        [*params, limit, offset])]
    out = []
    for gid in gids:
        photos = conn.execute(
            "SELECT p.id, p.path, p.filename, p.width, p.height, p.size, p.date_taken, p.date_source, "
            "p.blur_score, p.rejected, d.kind FROM dup_groups d JOIN photos p ON p.id=d.photo_id "
            "WHERE d.group_id=?", (gid,)).fetchall()
        best = max(photos, key=_quality_key)
        out.append({"group_id": gid, "kind": photos[0]["kind"], "best_id": best["id"],
                    "photos": [dict(p) for p in photos]})
    return {"total": total, "groups": out}


def reject_others(group_id: int, keep_id: int) -> int:
    """Flag every photo in the group except keep_id as rejected. Files stay on disk."""
    with db.tx() as c:
        cur = c.execute("UPDATE photos SET rejected=1 WHERE id IN "
                        "(SELECT photo_id FROM dup_groups WHERE group_id=?) AND id<>?", (group_id, keep_id))
        c.execute("UPDATE photos SET rejected=0 WHERE id=?", (keep_id,))
        return cur.rowcount
