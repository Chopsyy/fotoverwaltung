import hashlib
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from imagesorter import config, dates, db, dupes, metadata, scanner, search, xmp


class FakeJob:
    def progress(self, done, total=None, message=None):
        pass


def _exif(date: str | None = None, gps: tuple[float, float] | None = None, make: str | None = None):
    img = Image.new("RGB", (1, 1))
    exif = img.getexif()
    if make:
        exif[metadata.TAG_MAKE] = make
    if date:
        exif.get_ifd(metadata.TAG_EXIF_IFD)[metadata.TAG_DATE_ORIGINAL] = date
        exif.get_ifd(metadata.TAG_EXIF_IFD)[metadata.TAG_OFFSET_ORIGINAL] = "+02:00"
    if gps:
        def dms(v):
            v = abs(v)
            d = int(v); m = int((v - d) * 60); s = round(((v - d) * 60 - m) * 60, 2)
            return (float(d), float(m), float(s))
        g = exif.get_ifd(metadata.TAG_GPS_IFD)
        g[1] = "N" if gps[0] >= 0 else "S"
        g[2] = dms(gps[0])
        g[3] = "E" if gps[1] >= 0 else "W"
        g[4] = dms(gps[1])
    return exif


def _picture(seed: int, size=(640, 480)) -> Image.Image:
    rng = np.random.default_rng(seed)
    base = rng.integers(0, 255, (6, 8, 3), dtype=np.uint8)
    return Image.fromarray(base).resize(size, Image.BICUBIC)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    root = tmp_path_factory.mktemp("lib")
    (root / "Urlaub").mkdir()
    (root / "Scans" / "1994").mkdir(parents=True)
    a = root / "Urlaub" / "a.jpg"
    _picture(1).save(a, exif=_exif("2010:05:01 12:00:00", gps=(52.52, 13.405)), quality=95)
    shutil.copy(a, root / "a_copy.jpg")
    _picture(1).resize((480, 360)).save(root / "a_small.jpg", exif=_exif("2010:05:01 12:00:00"), quality=80)
    _picture(2).save(root / "IMG_20150301_101010.jpg")
    _picture(3).save(root / "Scans" / "1994" / "foto_017.jpg", exif=_exif("2021:01:01 10:00:00", make="EPSON Perfection V600"))
    _picture(4).save(root / "nodate.png")
    (root / "broken.jpg").write_bytes(b"\xff\xd8not really a jpeg")

    db.init()
    hashes = {p: _sha(p) for p in root.rglob("*") if p.is_file()}
    scanner.scan(FakeJob(), [str(root)])
    return root, hashes


def _by_name(name):
    return db.get().execute("SELECT * FROM photos WHERE filename=?", (name,)).fetchone()


def test_exif_date_and_offset(library):
    p = _by_name("a.jpg")
    assert p["date_taken"] == "2010-05-01T12:00:00"
    assert p["date_source"] == "exif"
    assert p["date_offset"] == "+02:00"


def test_gps_place_resolved(library):
    p = _by_name("a.jpg")
    assert abs(p["lat"] - 52.52) < 0.01
    assert p["place_country"] == "Deutschland"


def test_filename_date(library):
    p = _by_name("IMG_20150301_101010.jpg")
    assert p["date_taken"] == "2015-03-01T10:10:10"
    assert p["date_source"] == "filename"


def test_scan_uses_folder_year_not_scan_date(library):
    p = _by_name("foto_017.jpg")
    assert p["is_scan"] == 1
    assert p["date_taken"].startswith("1994")
    assert p["date_precision"] == "year"


def test_unreliable_date_flagged(library):
    p = _by_name("nodate.png")
    assert p["date_source"] == "file_mtime"
    res = search.run(search.Query(flags=["missing_date"]))
    assert "nodate.png" in {x["filename"] for x in res["photos"]}


def test_corrupt_detected(library):
    assert _by_name("broken.jpg")["is_corrupt"] == 1


def test_duplicates(library):
    dupes.find_groups(FakeJob())
    groups = dupes.list_groups()["groups"]
    names = [{p["filename"] for p in g["photos"]} for g in groups]
    assert any({"a.jpg", "a_copy.jpg", "a_small.jpg"} <= n for n in names)
    g = next(g for g in groups if "a.jpg" in {p["filename"] for p in g["photos"]})
    keep = next(p["id"] for p in g["photos"] if p["filename"] == "a.jpg")
    assert dupes.reject_others(g["group_id"], keep) == 2
    root, _ = library
    assert (root / "a_copy.jpg").exists()  # flagged only, never deleted


def test_date_edit_logged_revertible_and_sidecar(library):
    root, _ = library
    p = _by_name("nodate.png")
    dates.set_date([p["id"]], "1996-08", "month", reason="Rückseite")
    p2 = _by_name("nodate.png")
    assert p2["date_taken"] == "1996-08-01T00:00:00" and p2["date_source"] == "manual"
    sidecar = xmp.sidecar_path(p2["path"])
    assert "<photoshop:DateCreated>1996-08</photoshop:DateCreated>" in sidecar.read_text(encoding="utf-8")
    hist = dates.history(p["id"])
    assert hist[0]["reason"] == "Rückseite"
    dates.revert(hist[0]["id"])
    assert _by_name("nodate.png")["date_source"] == "file_mtime"


def test_manual_date_survives_rescan(library):
    root, _ = library
    p = _by_name("IMG_20150301_101010.jpg")
    dates.shift([p["id"]], 3600, "Zeitzone")
    path = Path(p["path"])
    _picture(5).save(path)  # file content changes
    scanner.scan(FakeJob(), [str(root)])
    p2 = _by_name("IMG_20150301_101010.jpg")
    assert p2["date_taken"] == "2015-03-01T11:10:10"
    assert p2["date_source"] == "manual"


def test_moved_file_keeps_record(library):
    root, _ = library
    p = _by_name("foto_017.jpg")
    dates.set_date([p["id"]], "1994-07-12", "day")
    new = root / "Scans" / "foto_017_moved.jpg"
    shutil.move(root / "Scans" / "1994" / "foto_017.jpg", new)
    scanner.scan(FakeJob(), [str(root)])
    moved = _by_name("foto_017_moved.jpg")
    assert moved["id"] == p["id"]
    assert moved["date_taken"] == "1994-07-12T00:00:00"


def test_originals_untouched(library):
    root, hashes = library
    for path, h in hashes.items():
        if path.exists() and path.name not in ("IMG_20150301_101010.jpg",):
            assert _sha(path) == h, path


def test_single_search_box_finds_text(library):
    p = _by_name("a.jpg")
    from imagesorter import api
    api.edit_keywords(api.KeywordsIn(ids=[p["id"]], add=["Strandurlaub"]))
    res = search.run(search.Query(q="strand"))
    assert [x["filename"] for x in res["photos"]] == ["a.jpg"]


def test_unreachable_folder_keeps_photos(library, tmp_path):
    root, _ = library
    before = search.run(search.Query())["total"]
    scanner.scan(FakeJob(), [str(root), str(tmp_path / "unplugged-drive")])
    scanner.scan(FakeJob(), [str(tmp_path / "unplugged-drive")])
    assert search.run(search.Query())["total"] == before


def test_api_smoke(library):
    from fastapi.testclient import TestClient
    from imagesorter.api import app
    with TestClient(app) as c:
        assert c.get("/api/stats").json()["photos"] >= 6
        res = c.get("/api/photos", params={"text": "a_"}).json()
        assert res["total"] >= 1
        pid = res["photos"][0]["id"]
        assert c.get(f"/thumb/{pid}").status_code == 200
        assert c.get(f"/api/photos/{pid}").json()["id"] == pid
        assert c.get("/api/timeline").status_code == 200
        assert c.get("/api/events").status_code == 200
        assert c.get("/").status_code == 200
