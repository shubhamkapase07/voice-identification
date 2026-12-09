"""Central configuration and on-disk layout."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("VA_DATA_DIR", BASE_DIR / "data"))
ENROLL_DIR = DATA_DIR / "enrollments"
MARKS_DIR = DATA_DIR / "marks"
MODEL_DIR = DATA_DIR / "models"
DB_PATH = DATA_DIR / "attendance.db"
STATIC_DIR = BASE_DIR / "static"

# Audio contract. The browser downsamples to this rate before upload, and every
# imported file is resampled to it, so embeddings always see the same domain.
SAMPLE_RATE = 16_000
MIN_SPEECH_SECONDS = 1.2      # usable speech left after silence trimming
MAX_CLIP_SECONDS = 15.0       # longer uploads get centre-cropped
MIN_RMS = 0.005               # below this the mic was effectively silent
MAX_CLIP_FRACTION = 0.02      # >2% samples at full scale means clipping

# Enrollment.
MIN_ENROLL_SAMPLES = 3
TARGET_ENROLL_SAMPLES = 5

# Decision thresholds. Cosine similarity on L2-normalised ECAPA embeddings.
# Tunable at runtime from the Settings panel; these are the defaults.
DEFAULT_ACCEPT_THRESHOLD = 0.55   # best score must reach this to auto-mark
DEFAULT_MARGIN_THRESHOLD = 0.06   # best must beat runner-up by this much

# Speaker encoder.
ENCODER_SOURCE = os.environ.get("VA_ENCODER", "speechbrain/spkrec-ecapa-voxceleb")
EMBEDDING_DIM = 192

for _d in (DATA_DIR, ENROLL_DIR, MARKS_DIR, MODEL_DIR):
    _d.mkdir(parents=True, exist_ok=True)
