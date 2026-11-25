"""Reading metadata from image files and deriving the effective capture date."""
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PIL import Image

TAG_MAKE = 0x010F
TAG_MODEL = 0x0110
TAG_DATETIME = 0x0132  # last modification in IFD0
TAG_EXIF_IFD = 0x8769
TAG_GPS_IFD = 0x8825
TAG_DATE_ORIGINAL = 0x9003
TAG_DATE_DIGITIZED = 0x9004
TAG_OFFSET_ORIGINAL = 0x9011
TAG_OFFSET = 0x9010
TAG_SOFTWARE = 0x0131

SCANNER_HINTS = ("scan", "epson perfection", "canoscan", "plustek", "reflecta", "nikon scan", "vuescan")

_FILENAME_DATE = re.compile(
    r"(?<!\d)((?:19|20)\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])"
    r"(?:[-_ T.]?([01]\d|2[0-3])[-_.]?([0-5]\d)[-_.]?([0-5]\d))?(?!\d)"
)
_FOLDER_YEAR = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")
_FOLDER_YEAR_MONTH = re.compile(r"(?<!\d)(19\d{2}|20\d{2})[-_. ](0[1-9]|1[0-2])(?!\d)")


@dataclass
class Meta:
    width: int | None = None
    height: int | None = None
    camera_make: str | None = None
    camera_model: str | None = None
    software: str | None = None
    exif_date: str | None = None
    exif_offset: str | None = None
    digitized_date: str | None = None
    modify_date: str | None = None
    lat: float | None = None
    lon: float | None = None
    extra: dict = field(default_factory=dict)


def parse_exif_datetime(value) -> str | None:
    if not value:
        return None
    if isinstance(value, bytes):
        value = value.decode("ascii", "ignore")
    value = str(value).strip().replace("\x00", "")
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(value[:19], fmt)
        except ValueError:
            continue
        if dt.year < 1830 or dt.year > datetime.now().year + 1:
            return None
        return dt.isoformat(timespec="seconds")
    return None


def _clean(s) -> str | None:
    if s is None:
        return None
    if isinstance(s, bytes):
        s = s.decode("utf-8", "ignore")
    s = str(s).replace("\x00", "").strip()
    return s or None


def _gps_to_deg(values, ref) -> float | None:
    try:
        d, m, s = (float(v) for v in values)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    deg = d + m / 60 + s / 3600
    if isinstance(ref, bytes):
        ref = ref.decode("ascii", "ignore")
    if ref in ("S", "W"):
        deg = -deg
    return deg


def read_meta(img: Image.Image) -> Meta:
    meta = Meta(width=img.width, height=img.height)
    try:
        exif = img.getexif()
    except Exception:
        return meta
    if not exif:
        return meta
    meta.camera_make = _clean(exif.get(TAG_MAKE))
    meta.camera_model = _clean(exif.get(TAG_MODEL))
    meta.software = _clean(exif.get(TAG_SOFTWARE))
    meta.modify_date = parse_exif_datetime(exif.get(TAG_DATETIME))
    try:
        ifd = exif.get_ifd(TAG_EXIF_IFD)
    except Exception:
        ifd = {}
    meta.exif_date = parse_exif_datetime(ifd.get(TAG_DATE_ORIGINAL))
    meta.digitized_date = parse_exif_datetime(ifd.get(TAG_DATE_DIGITIZED))
    meta.exif_offset = _clean(ifd.get(TAG_OFFSET_ORIGINAL) or ifd.get(TAG_OFFSET))
    try:
        gps = exif.get_ifd(TAG_GPS_IFD)
    except Exception:
        gps = {}
    if gps and 2 in gps and 4 in gps:
        lat = _gps_to_deg(gps.get(2), gps.get(1))
        lon = _gps_to_deg(gps.get(4), gps.get(3))
        if lat is not None and lon is not None and not (lat == 0 and lon == 0) \
                and -90 <= lat <= 90 and -180 <= lon <= 180:
            meta.lat, meta.lon = lat, lon
    return meta


def date_from_filename(name: str) -> str | None:
    m = _FILENAME_DATE.search(name)
    if not m:
        return None
    y, mo, d, hh, mi, ss = m.groups()
    try:
        dt = datetime(int(y), int(mo), int(d), int(hh or 0), int(mi or 0), int(ss or 0))
    except ValueError:
        return None
    if dt > datetime.now():
        return None
    return dt.isoformat(timespec="seconds")


def date_from_folders(path: Path) -> tuple[str, str] | None:
    """Return (iso_date, precision) derived from the nearest parent folder with a year."""
    for part in reversed(path.parent.parts):
        m = _FOLDER_YEAR_MONTH.search(part)
        if m:
            return f"{m.group(1)}-{m.group(2)}-01T00:00:00", "month"
        m = _FOLDER_YEAR.search(part)
        if m and int(m.group(1)) <= datetime.now().year:
            return f"{m.group(1)}-01-01T00:00:00", "year"
    return None


def looks_like_scan(path: Path, meta: Meta) -> bool:
    haystack = " ".join(filter(None, [path.as_posix().lower(), (meta.camera_make or "").lower(),
                                      (meta.camera_model or "").lower(), (meta.software or "").lower()]))
    return any(h in haystack for h in SCANNER_HINTS)


@dataclass
class ResolvedDate:
    date: str | None
    source: str
    precision: str


def resolve_date(path: Path, meta: Meta, file_date: str, is_scan: bool) -> ResolvedDate:
    """Pick the most trustworthy capture date. The file modification date is only a last resort."""
    from_name = date_from_filename(path.name)
    from_folder = date_from_folders(path)

    if is_scan:
        # EXIF dates of a scan describe the scan, not the original photo.
        if from_name:
            return ResolvedDate(from_name, "filename", "day")
        if from_folder:
            return ResolvedDate(from_folder[0], "folder", from_folder[1])
        return ResolvedDate(None, "unknown", "unknown")

    if meta.exif_date:
        return ResolvedDate(meta.exif_date, "exif", "exact")
    if meta.digitized_date:
        return ResolvedDate(meta.digitized_date, "exif_digitized", "exact")
    if from_name:
        return ResolvedDate(from_name, "filename", "exact" if from_name[11:] != "00:00:00" else "day")
    if from_folder:
        return ResolvedDate(from_folder[0], "folder", from_folder[1])
    return ResolvedDate(file_date, "file_mtime", "exact")
