"""Write XMP sidecar files (<file>.xmp) so edits stay portable. Originals are never touched."""
from pathlib import Path
from xml.sax.saxutils import escape

from . import config, db

MARKER = "http://imagesorter.local/ns/1.0/"


def sidecar_path(photo_path: str) -> Path:
    return Path(photo_path + ".xmp")


def _is_ours(path: Path) -> bool:
    try:
        return MARKER in path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False


def _xmp_date(date: str | None, precision: str, offset: str | None) -> str | None:
    if not date:
        return None
    if precision == "year":
        return date[:4]
    if precision == "month":
        return date[:7]
    if precision == "day":
        return date[:10]
    return date + (offset or "")


def _bag(tag: str, items: list[str]) -> str:
    if not items:
        return ""
    lis = "".join(f"<rdf:li>{escape(i)}</rdf:li>" for i in items)
    return f"<{tag}><rdf:Bag>{lis}</rdf:Bag></{tag}>"


def build(photo, keywords: list[str], faces: list) -> str:
    reliable = photo["date_source"] not in ("file_mtime", "unknown")
    created = reliable and _xmp_date(photo["date_taken"], photo["date_precision"] or "exact", photo["date_offset"])
    props = []
    if created:
        props.append(f"<photoshop:DateCreated>{escape(created)}</photoshop:DateCreated>")
        if (photo["date_precision"] or "exact") == "exact":
            props.append(f"<exif:DateTimeOriginal>{escape(created)}</exif:DateTimeOriginal>")
    if photo["description"]:
        props.append('<dc:description><rdf:Alt><rdf:li xml:lang="x-default">'
                     f'{escape(photo["description"])}</rdf:li></rdf:Alt></dc:description>')
    props.append(_bag("dc:subject", keywords))
    people = sorted({f["name"] for f in faces if f["name"]})
    props.append(_bag("Iptc4xmpExt:PersonInImage", people))
    named = [f for f in faces if f["name"]]
    if named:
        regions = "".join(
            "<rdf:li rdf:parseType=\"Resource\">"
            f"<mwg-rs:Name>{escape(f['name'])}</mwg-rs:Name><mwg-rs:Type>Face</mwg-rs:Type>"
            f"<mwg-rs:Area stArea:x=\"{f['x'] + f['w'] / 2:.5f}\" stArea:y=\"{f['y'] + f['h'] / 2:.5f}\" "
            f"stArea:w=\"{f['w']:.5f}\" stArea:h=\"{f['h']:.5f}\" stArea:unit=\"normalized\"/>"
            "</rdf:li>" for f in named)
        props.append("<mwg-rs:Regions rdf:parseType=\"Resource\">"
                     f"<mwg-rs:RegionList><rdf:Bag>{regions}</rdf:Bag></mwg-rs:RegionList></mwg-rs:Regions>")
    custom = {
        "DateSource": photo["date_source"],
        "DatePrecision": photo["date_precision"],
        "DateFrom": photo["date_from"],
        "DateTo": photo["date_to"],
        "IsScan": "True" if photo["is_scan"] else None,
        "BackNote": photo["back_note"],
    }
    for k, v in custom.items():
        if v:
            props.append(f"<imagesorter:{k}>{escape(str(v))}</imagesorter:{k}>")
    body = "\n      ".join(p for p in props if p)
    return f"""<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
    <rdf:Description rdf:about=""
        xmlns:dc="http://purl.org/dc/elements/1.1/"
        xmlns:exif="http://ns.adobe.com/exif/1.0/"
        xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/"
        xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/"
        xmlns:mwg-rs="http://www.metadataworkinggroup.com/schemas/regions/"
        xmlns:stArea="http://ns.adobe.com/xmp/sType/Area#"
        xmlns:imagesorter="{MARKER}">
      {body}
    </rdf:Description>
  </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>
"""


def write_for(photo_id: int) -> bool:
    """Write the sidecar for one photo. Foreign sidecars (from other tools) are never overwritten."""
    if not config.WRITE_XMP:
        return False
    conn = db.get()
    photo = conn.execute("SELECT * FROM photos WHERE id=?", (photo_id,)).fetchone()
    if photo is None or photo["missing"]:
        return False
    target = sidecar_path(photo["path"])
    if target.exists() and not _is_ours(target):
        return False
    keywords = [r["name"] for r in conn.execute(
        "SELECT k.name FROM keywords k JOIN photo_keywords pk ON pk.keyword_id=k.id "
        "WHERE pk.photo_id=? ORDER BY k.name", (photo_id,))]
    faces = conn.execute(
        "SELECT f.x, f.y, f.w, f.h, p.name FROM faces f LEFT JOIN persons p ON p.id=f.person_id "
        "WHERE f.photo_id=? AND f.ignored=0", (photo_id,)).fetchall()
    content = build(photo, keywords, faces)
    tmp = target.with_suffix(target.suffix + ".tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(target)
    except OSError:
        return False
    return True
