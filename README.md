# Image Sorter

Local, offline photo manager for large private collections (40k+ photos, 1994 – today).
Python + FastAPI backend, SQLite, browser UI on `http://127.0.0.1:8765` (German UI).

## Setup

```powershell
G:\Python312\python.exe -m venv .venv
.venv\Scripts\python.exe -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Run

```powershell
.venv\Scripts\python.exe -m imagesorter
```

Then in *Einstellungen & Aufgaben*: add photo folders, start *Alles: Einlesen + Analyse*.
Models (YuNet/SFace face models, CLIP) are downloaded once on first use; photos never leave the PC.

## Principles

- **Originals are never modified.** Files are opened read-only. Edits go to `data/library.db`
  and to `<file>.xmp` sidecars (readable by digiKam, Lightroom, exiftool). Foreign sidecars are never overwritten.
- **Nothing is deleted.** Duplicate cleanup only flags photos as *aussortiert*.
- **Date changes are traceable.** Every change is logged with old/new value and reason and can be reverted.
- The database is backed up to `data/backups/` after each scan (last 10 kept).

## Features (MVP)

| Area | What it does |
|---|---|
| Dates | EXIF `DateTimeOriginal` + offset, fallbacks: filename → folder year/month → file date (flagged as unreliable). Scans ignore EXIF (scan date) and use filename/folder. Manual dates with precision (exact/day/month/year/range), time shift for wrong camera clocks, history + revert. |
| Faces | Local detection (YuNet) + embeddings (SFace), automatic clustering, naming, merge, move/remove faces, review suggestions, person filter, group photo filter. |
| Search | Content search via multilingual CLIP (German queries work), similar photos, filename/description/keyword, date range, country/city (offline GPS reverse geocoding), dominant color, keyword. |
| Duplicates | Exact (SHA-256) and near-identical (perceptual hash) groups, best-quality suggestion. |
| Organization | Timeline by year/month, automatic events and trips, manual albums, keywords, scan flag, back-of-photo notes. |
| Checks | Missing/unreliable dates, blurry, corrupt files, missing files, moved files keep their data. |

## Not yet implemented

Photo restoration (fading, scratches), automatic backup of the photo files themselves,
videos and RAW formats, smart (saved-search) albums in the UI.

## Tests

```powershell
.venv\Scripts\python.exe -m pytest tests
```
