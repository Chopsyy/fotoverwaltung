"""Traceable date corrections. Every change is logged in date_edits and can be reverted."""
from datetime import datetime, timedelta

from . import db, xmp

PRECISIONS = ("exact", "day", "month", "year", "range")


def _normalize(date: str, precision: str) -> str:
    """Accept '1994', '1994-07', '1994-07-12' or full ISO and return a full ISO timestamp."""
    date = date.strip().replace(" ", "T")
    parts = {4: "%Y", 7: "%Y-%m", 10: "%Y-%m-%d", 16: "%Y-%m-%dT%H:%M", 19: "%Y-%m-%dT%H:%M:%S"}
    fmt = parts.get(len(date))
    if fmt is None:
        raise ValueError(f"Unbekanntes Datumsformat: {date}")
    return datetime.strptime(date, fmt).isoformat(timespec="seconds")


def set_date(photo_ids: list[int], date: str, precision: str = "exact", offset: str | None = None,
             date_to: str | None = None, reason: str = "") -> int:
    if precision not in PRECISIONS:
        raise ValueError("invalid precision")
    new_date = _normalize(date, precision)
    date_from = new_date if precision == "range" else None
    date_to_iso = _normalize(date_to, "exact") if (precision == "range" and date_to) else None
    with db.tx() as c:
        for pid in photo_ids:
            old = c.execute("SELECT date_taken, date_source, date_precision FROM photos WHERE id=?",
                            (pid,)).fetchone()
            if old is None:
                continue
            c.execute("UPDATE photos SET date_taken=?, date_offset=?, date_source='manual', date_precision=?, "
                      "date_from=?, date_to=? WHERE id=?",
                      (new_date, offset, precision, date_from, date_to_iso, pid))
            c.execute("INSERT INTO date_edits(photo_id, old_date, new_date, old_source, new_source, "
                      "old_precision, new_precision, reason, edited_at) VALUES(?,?,?,?,?,?,?,?,?)",
                      (pid, old["date_taken"], new_date, old["date_source"], "manual",
                       old["date_precision"], precision, reason, db.now_iso()))
    for pid in photo_ids:
        xmp.write_for(pid)
    return len(photo_ids)


def shift(photo_ids: list[int], seconds: int, reason: str = "") -> int:
    """Shift dates, e.g. for a camera with the wrong clock or time zone."""
    count = 0
    with db.tx() as c:
        for pid in photo_ids:
            old = c.execute("SELECT date_taken, date_source, date_precision FROM photos WHERE id=?",
                            (pid,)).fetchone()
            if old is None or not old["date_taken"]:
                continue
            new = (datetime.fromisoformat(old["date_taken"]) + timedelta(seconds=seconds)).isoformat(
                timespec="seconds")
            c.execute("UPDATE photos SET date_taken=?, date_source='manual' WHERE id=?", (new, pid))
            c.execute("INSERT INTO date_edits(photo_id, old_date, new_date, old_source, new_source, "
                      "old_precision, new_precision, reason, edited_at) VALUES(?,?,?,?,?,?,?,?,?)",
                      (pid, old["date_taken"], new, old["date_source"], "manual", old["date_precision"],
                       old["date_precision"], reason or f"Verschiebung {seconds:+d}s", db.now_iso()))
            count += 1
    for pid in photo_ids:
        xmp.write_for(pid)
    return count


def revert(edit_id: int) -> None:
    with db.tx() as c:
        e = c.execute("SELECT * FROM date_edits WHERE id=?", (edit_id,)).fetchone()
        if e is None:
            return
        c.execute("UPDATE photos SET date_taken=?, date_source=?, date_precision=? WHERE id=?",
                  (e["old_date"], e["old_source"], e["old_precision"], e["photo_id"]))
        c.execute("INSERT INTO date_edits(photo_id, old_date, new_date, old_source, new_source, "
                  "old_precision, new_precision, reason, edited_at) VALUES(?,?,?,?,?,?,?,?,?)",
                  (e["photo_id"], e["new_date"], e["old_date"], e["new_source"], e["old_source"],
                   e["new_precision"], e["old_precision"], f"Rückgängig #{edit_id}", db.now_iso()))
    xmp.write_for(e["photo_id"])


def history(photo_id: int) -> list[dict]:
    return [dict(r) for r in db.get().execute(
        "SELECT * FROM date_edits WHERE photo_id=? ORDER BY id DESC", (photo_id,))]
