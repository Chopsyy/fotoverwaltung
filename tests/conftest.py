import os
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="imagesorter-test-"))
os.environ["IMAGESORTER_DATA"] = str(_tmp / "data")
os.environ.setdefault("IMAGESORTER_MODELS", str(Path(__file__).resolve().parent.parent / "models"))
