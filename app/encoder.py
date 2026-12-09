"""Speaker embedding extraction (ECAPA-TDNN via SpeechBrain).

The model is loaded lazily on first use so the web server starts instantly and
the ~80 MB download only happens when someone actually enrolls or marks.
"""
from __future__ import annotations

import threading
from typing import Optional

import numpy as np

from .config import EMBEDDING_DIM, ENCODER_SOURCE, MODEL_DIR, SAMPLE_RATE

_lock = threading.Lock()
_model = None
_load_error: Optional[str] = None


def model_name() -> str:
    return ENCODER_SOURCE


def is_loaded() -> bool:
    return _model is not None


def load_error() -> Optional[str]:
    return _load_error


def _load():
    """Fetch and instantiate the encoder. Safe to call from multiple threads."""
    global _model, _load_error
    if _model is not None:
        return _model
    with _lock:
        if _model is not None:
            return _model
        try:
            import torch
            from speechbrain.inference.speaker import EncoderClassifier

            torch.set_num_threads(max(1, (torch.get_num_threads() or 4) // 2))
            _model = EncoderClassifier.from_hparams(
                source=ENCODER_SOURCE,
                savedir=str(MODEL_DIR / ENCODER_SOURCE.replace("/", "__")),
                run_opts={"device": "cpu"},
            )
            _model.eval()
            _load_error = None
        except Exception as exc:  # noqa: BLE001 - reported through the health endpoint
            _load_error = f"{type(exc).__name__}: {exc}"
            raise RuntimeError(
                f"Could not load the speaker encoder '{ENCODER_SOURCE}'. "
                f"First use needs internet to download it. Details: {_load_error}"
            ) from exc
    return _model


def warmup() -> None:
    """Pre-load on a background thread so the first real request isn't slow."""
    try:
        embed(np.zeros(SAMPLE_RATE, dtype=np.float32))
    except Exception:  # noqa: BLE001 - startup warmup is best-effort
        pass


def embed(wav: np.ndarray) -> np.ndarray:
    """One L2-normalised embedding for a mono 16 kHz float32 clip."""
    import torch

    model = _load()
    signal = torch.from_numpy(np.ascontiguousarray(wav, dtype=np.float32)).unsqueeze(0)
    with torch.no_grad():
        emb = model.encode_batch(signal).squeeze().cpu().numpy().astype(np.float32)
    emb = emb.reshape(-1)
    norm = float(np.linalg.norm(emb))
    if norm < 1e-9:
        raise RuntimeError("Encoder returned a degenerate embedding for this clip.")
    return emb / norm


def embed_windows(wav: np.ndarray, window: float = 3.0, hop: float = 1.5) -> np.ndarray:
    """Embeddings for overlapping windows, stacked (n, dim).

    Averaging several windows is more stable than one embedding over a long
    clip, and it lets a single enrollment recording contribute varied views.
    """
    w, h = int(window * SAMPLE_RATE), int(hop * SAMPLE_RATE)
    if len(wav) <= w:
        return embed(wav).reshape(1, -1)
    out = []
    for start in range(0, len(wav) - w + 1, h):
        out.append(embed(wav[start : start + w]))
    if not out:
        return embed(wav).reshape(1, -1)
    return np.vstack(out)


def pooled_embedding(wav: np.ndarray) -> np.ndarray:
    """A single robust embedding: mean of windowed embeddings, re-normalised."""
    stack = embed_windows(wav)
    pooled = stack.mean(axis=0)
    norm = float(np.linalg.norm(pooled))
    return (pooled / norm).astype(np.float32) if norm > 1e-9 else stack[0]


def dim() -> int:
    return EMBEDDING_DIM
