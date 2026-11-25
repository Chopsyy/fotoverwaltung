"""Combined filter + content search over the library."""
from dataclasses import dataclass, field

from . import config, db

CLIP_MIN = 0.22
CLIP_STRONG = 0.27
UNRELIABLE_DATE_SOURCES =("file_mtime", "unknown")
LIST_COLUMNS = ("p.id, p.filename, p.date_taken, p.date_precision, p.date_source, p.width, p.height, "
                "p.place_city, p.place_country, p.is_scan, p.rejected")


@dataclass
class Query:
    q: str | None = None              # single search box: text matches + image content
    text: str | None = None           # filename / description / keyword
    content: str | None = None        # CLIP content query, e.g. "Hund am Strand"
    similar_to: int | None = None
    person_ids: list[int] = field(default_factory=list)
    date_from: str | None = None
    date_to: str | None = None
    country: str | None = None
    city: str | None = None
    keyword: str | None = None
    color: str | None = None
    album_id: int | None = None
    ids: list[int] | None = None
    flags: list[str] = field(default_factory=list)  # missing_date, blurry, scans, groups, no_gps, corrupt, rejected
    order: str = "asc"
    offset: int = 0
    limit: int = 200


def _where(q: Query) -> tuple[str, list]:
    cond = ["p.missing=0"]
    args: list = []
    if "rejected" in q.flags:
        cond.append("p.rejected=1")
    elif "with_rejected" not in q.flags:
        cond.append("p.rejected=0")
    if q.text:
        like = f"%{q.text}%"
        cond.append("(p.filename LIKE ? OR p.path LIKE ? OR p.description LIKE ? OR p.back_note LIKE ? OR "
                    "EXISTS (SELECT 1 FROM photo_keywords pk JOIN keywords k ON k.id=pk.keyword_id "
                    "WHERE pk.photo_id=p.id AND k.name LIKE ?))")
        args += [like] * 5
    for pid in q.person_ids:
        cond.append("EXISTS (SELECT 1 FROM faces f WHERE f.photo_id=p.id AND f.person_id=? AND f.ignored=0)")
        args.append(pid)
    if q.date_from:
        cond.append("p.date_taken >= ?")
        args.append(q.date_from)
    if q.date_to:
        cond.append("p.date_taken < ?")
        args.append(q.date_to + "￿")
    if q.country:
        cond.append("p.place_country = ?")
        args.append(q.country)
    if q.city:
        cond.append("p.place_city = ?")
        args.append(q.city)
    if q.keyword:
        cond.append("EXISTS (SELECT 1 FROM photo_keywords pk JOIN keywords k ON k.id=pk.keyword_id "
                    "WHERE pk.photo_id=p.id AND k.name=?)")
        args.append(q.keyword)
    if q.color:
        cond.append("(',' || p.avg_color || ',') LIKE ?")
        args.append(f"%,{q.color},%")
    if q.album_id:
        cond.append("EXISTS (SELECT 1 FROM album_photos ap WHERE ap.photo_id=p.id AND ap.album_id=?)")
        args.append(q.album_id)
    if q.ids is not None:
        cond.append(f"p.id IN ({','.join(str(int(i)) for i in q.ids) or 'NULL'})")
    flag_sql = {
        "missing_date": f"(p.date_taken IS NULL OR p.date_source IN {UNRELIABLE_DATE_SOURCES})",
        "blurry": f"p.blur_score IS NOT NULL AND p.blur_score < {float(config.BLUR_THRESHOLD)}",
        "scans": "p.is_scan=1",
        "groups": "(SELECT COUNT(*) FROM faces f WHERE f.photo_id=p.id AND f.ignored=0) >= 3",
        "no_gps": "p.lat IS NULL",
        "corrupt": "p.is_corrupt=1",
        "unnamed_faces": "EXISTS (SELECT 1 FROM faces f LEFT JOIN persons ps ON ps.id=f.person_id "
                         "WHERE f.photo_id=p.id AND f.ignored=0 AND ps.name IS NULL)",
    }
    for f in q.flags:
        if f in flag_sql:
            cond.append(flag_sql[f])
    return " AND ".join(cond), args


def run(q: Query) -> dict:
    conn = db.get()
    where, args = _where(q)
    direction = "DESC" if q.order == "desc" else "ASC"
    order_sql = f"ORDER BY p.date_taken IS NULL, p.date_taken {direction}, p.id"

    scores = None
    if q.similar_to:
        from . import clip_search
        scores = {pid: s for pid, s in clip_search.similar_scores(q.similar_to).items() if s >= 0.80}
    elif q.q or q.content:
        scores = _search_scores(conn, q.q or q.content, where, args, with_text=bool(q.q))

    if scores is None:
        total = conn.execute(f"SELECT COUNT(*) FROM photos p WHERE {where}", args).fetchone()[0]
        rows = conn.execute(f"SELECT {LIST_COLUMNS} FROM photos p WHERE {where} {order_sql} LIMIT ? OFFSET ?",
                            [*args, q.limit, q.offset]).fetchall()
        return {"total": total, "photos": [dict(r) for r in rows]}

    candidates = {r[0] for r in conn.execute(f"SELECT p.id FROM photos p WHERE {where}", args)}
    ranked = sorted(((s, pid) for pid, s in scores.items() if pid in candidates), reverse=True)
    total = len(ranked)
    page = ranked[q.offset:q.offset + q.limit]
    if not page:
        return {"total": total, "photos": []}
    marks = ",".join("?" * len(page))
    by_id = {r["id"]: dict(r) for r in conn.execute(
        f"SELECT {LIST_COLUMNS} FROM photos p WHERE p.id IN ({marks})", [pid for _, pid in page])}
    photos = []
    for s, pid in page:
        if pid in by_id:
            by_id[pid]["score"] = round(s, 3)
            photos.append(by_id[pid])
    return {"total": total, "photos": photos}


def _search_scores(conn, term: str, where: str, args: list, with_text: bool) -> dict[int, float]:
    """Text matches (names, places, notes, keywords, people) rank first, then image-content matches."""
    scores: dict[int, float] = {}
    clip: dict[int, float] = {}
    try:
        from . import clip_search
        clip = clip_search.text_scores(term)
    except Exception:
        clip = {}
    text_hits = []
    if with_text:
        like = f"%{term}%"
        hits = conn.execute(
            f"SELECT p.id FROM photos p WHERE {where} AND (p.filename LIKE ? OR p.description LIKE ? OR "
            "p.back_note LIKE ? OR p.place_city LIKE ? OR p.place_country LIKE ? OR "
            "EXISTS (SELECT 1 FROM photo_keywords pk JOIN keywords k ON k.id=pk.keyword_id "
            "        WHERE pk.photo_id=p.id AND k.name LIKE ?) OR "
            "EXISTS (SELECT 1 FROM faces f JOIN persons ps ON ps.id=f.person_id "
            "        WHERE f.photo_id=p.id AND f.ignored=0 AND ps.name LIKE ?))",
            [*args, *([like] * 7)]).fetchall()
        text_hits = [pid for (pid,) in hits]
    if clip:
        # Multilingual CLIP similarities: real matches ~0.24+, unrelated images ~0.20.
        candidates = {r[0] for r in conn.execute(f"SELECT p.id FROM photos p WHERE {where}", args)}
        values = [s for pid, s in clip.items() if pid in candidates]
        if values:
            floor = CLIP_STRONG if text_hits else CLIP_MIN
            cutoff = max(floor, max(values) - 0.05)
            scores = {pid: s for pid, s in clip.items() if s >= cutoff}
    for pid in text_hits:
        scores[pid] = 1.0 + clip.get(pid, 0.0)
    return scores


def timeline() -> list[dict]:
    rows = db.get().execute(
        "SELECT substr(date_taken,1,4) AS year, substr(date_taken,6,2) AS month, COUNT(*) AS n "
        "FROM photos WHERE missing=0 AND rejected=0 AND date_taken IS NOT NULL "
        "GROUP BY year, month ORDER BY year, month").fetchall()
    return [dict(r) for r in rows]


def events(min_photos: int = 8, gap_hours: float = 6) -> list[dict]:
    """Automatic events: runs of photos without a long time gap, plus trips abroad."""
    from datetime import datetime, timedelta
    conn = db.get()
    rows = conn.execute(
        "SELECT id, date_taken, place_city, place_country FROM photos "
        "WHERE missing=0 AND rejected=0 AND date_taken IS NOT NULL AND date_source NOT IN ('file_mtime','unknown') "
        "AND date_precision IN ('exact','day') ORDER BY date_taken").fetchall()
    home = conn.execute("SELECT place_country FROM photos WHERE place_country IS NOT NULL "
                        "GROUP BY place_country ORDER BY COUNT(*) DESC LIMIT 1").fetchone()
    home = home[0] if home else None

    def finish(run, kind):
        countries = [r["place_country"] for r in run if r["place_country"]]
        cities = [r["place_city"] for r in run if r["place_city"]]
        place = max(set(cities), key=cities.count) if cities else (
            max(set(countries), key=countries.count) if countries else None)
        return {"kind": kind, "start": run[0]["date_taken"], "end": run[-1]["date_taken"], "count": len(run),
                "place": place, "country": max(set(countries), key=countries.count) if countries else None,
                "cover_id": run[len(run) // 2]["id"], "ids": [r["id"] for r in run]}

    out = []
    gap = timedelta(hours=gap_hours)
    run: list = []
    for r in rows:
        if run and datetime.fromisoformat(r["date_taken"]) - datetime.fromisoformat(run[-1]["date_taken"]) > gap:
            if len(run) >= min_photos:
                out.append(finish(run, "event"))
            run = []
        run.append(r)
    if len(run) >= min_photos:
        out.append(finish(run, "event"))

    if home:
        trip: list = []
        for r in rows:
            abroad = r["place_country"] and r["place_country"] != home
            if trip and (datetime.fromisoformat(r["date_taken"]) - datetime.fromisoformat(trip[-1]["date_taken"])
                         > timedelta(days=3) or (r["place_country"] == home)):
                if len(trip) >= min_photos:
                    out.append(finish(trip, "trip"))
                trip = []
            if abroad:
                trip.append(r)
        if len(trip) >= min_photos:
            out.append(finish(trip, "trip"))
    out.sort(key=lambda e: e["start"], reverse=True)
    return out
