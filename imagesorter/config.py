import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("IMAGESORTER_DATA", ROOT / "data"))
MODELS_DIR = Path(os.environ.get("IMAGESORTER_MODELS", ROOT / "models"))
DB_PATH = DATA_DIR / "library.db"
THUMB_DIR = DATA_DIR / "thumbs"
BACKUP_DIR = DATA_DIR / "backups"

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".heic", ".heif", ".webp", ".bmp"}
THUMB_SIZE = 400
FACE_CROP_SIZE = 160

# Write .xmp sidecars next to originals (originals are never modified).
WRITE_XMP = os.environ.get("IMAGESORTER_WRITE_XMP", "1") == "1"

# Hamming distance on 64-bit pHash below which images count as near-duplicates.
NEAR_DUP_THRESHOLD = 6
# Cosine similarity for assigning a face to an existing person cluster.
FACE_MATCH_THRESHOLD = 0.42
# Laplacian variance (on 512px grayscale) below which an image counts as blurry.
BLUR_THRESHOLD = 60.0


# Keep downloaded AI models inside the app folder and never contact the internet once they exist.
os.environ.setdefault("HF_HOME", str(MODELS_DIR / "hf"))
if (MODELS_DIR / "prepared").exists():
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_HUB_VERBOSITY", "error")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


def ensure_dirs() -> None:
    for d in (DATA_DIR, THUMB_DIR, BACKUP_DIR, MODELS_DIR):
        d.mkdir(parents=True, exist_ok=True)
