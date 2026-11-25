"""Offline reverse geocoding (GeoNames data bundled with reverse_geocoder)."""
import gettext

from . import db

_geocoder = None
_country_names: dict[str, str] | None = None


def _country_name(cc: str) -> str:
    global _country_names
    if _country_names is None:
        _country_names = {}
        try:
            import pycountry
            try:
                de = gettext.translation("iso3166-1", pycountry.LOCALES_DIR, languages=["de"]).gettext
            except OSError:
                de = lambda s: s  # noqa: E731
            for c in pycountry.countries:
                _country_names[c.alpha_2] = de(c.name)
        except ImportError:
            pass
    return _country_names.get(cc, cc)


def _lookup(coords: list[tuple[float, float]]) -> list[dict]:
    global _geocoder
    if _geocoder is None:
        import reverse_geocoder
        _geocoder = reverse_geocoder.RGeocoder(mode=1, verbose=False)
    return _geocoder.query(coords)


def resolve_missing() -> int:
    conn = db.get()
    rows = conn.execute("SELECT id, lat, lon FROM photos WHERE lat IS NOT NULL AND place_country IS NULL").fetchall()
    if not rows:
        return 0
    results = _lookup([(r["lat"], r["lon"]) for r in rows])
    with db.tx() as c:
        c.executemany(
            "UPDATE photos SET place_city=?, place_admin=?, country_code=?, place_country=? WHERE id=?",
            [(res.get("name"), res.get("admin1"), res.get("cc"), _country_name(res.get("cc", "")), r["id"])
             for r, res in zip(rows, results)])
    return len(rows)
