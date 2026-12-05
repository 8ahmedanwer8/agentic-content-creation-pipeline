"""Paths and settings, overridable with environment variables."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("STUDIO_DATA", ROOT / "data"))
DB_PATH = Path(os.environ.get("STUDIO_DB", DATA_DIR / "studio.db"))
CHECKPOINT_DB_PATH = Path(os.environ.get("STUDIO_CHECKPOINT_DB", DATA_DIR / "checkpoints.db"))
MEDIA_ROOT = Path(os.environ.get("STUDIO_MEDIA", DATA_DIR / "media"))

# Where the video-making scripts and guides live (render, narration, thumbnails...).
# Workers get read access to it and are told to use its tools.
TOOLS_DIR = Path(os.environ.get("STUDIO_TOOLS_DIR", Path.home() / "coding" / "try-clipping"))
