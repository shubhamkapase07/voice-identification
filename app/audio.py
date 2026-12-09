"""Audio decoding, resampling, silence trimming and quality gating.

Every path into the recogniser funnels through `prepare()`, so enrollment and
identification always see identically conditioned audio.
"""
from __future__ import annotations

import io
from typing import Optional

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from .config import (
    MAX_CLIP_FRACTION,
    MAX_CLIP_SECONDS,
    MIN_RMS,
    MIN_SPEECH_SECONDS,
    SAMPLE_RATE,
)


class AudioError(ValueError):
    """Raised when a clip is unusable; the message is shown to the user."""


def decode(raw: bytes) -> "tuple[np.ndarray, int]":
    """Decode WAV/FLAC/OGG bytes to float32 mono. Compressed formats need ffmpeg."""
    try:
        data, sr = sf.read(io.BytesIO(raw), dtype="float32", always_2d=True)
    except Exception as exc:  # noqa: BLE001 - surfaced verbatim to the operator
        raise AudioError(
            f"Could not decode audio ({exc}). Supported: WAV, FLAC, OGG. "
            "Convert MP3/M4A first, or install ffmpeg."
        ) from exc
    if data.size == 0:
        raise AudioError("Audio file is empty.")
    return data.mean(axis=1), int(sr)


def to_target_rate(wav: np.ndarray, sr: int) -> np.ndarray:
    if sr == SAMPLE_RATE:
        return wav
    from math import gcd

    g = gcd(int(sr), SAMPLE_RATE)
    return resample_poly(wav, SAMPLE_RATE // g, sr // g).astype(np.float32)


def _frame_energy(wav: np.ndarray, frame: int, hop: int) -> "tuple[np.ndarray, int]":
    if len(wav) < frame:
        return np.array([np.sqrt(np.mean(wav**2) + 1e-12)], dtype=np.float32), 1
    n = 1 + (len(wav) - frame) // hop
    idx = np.arange(frame)[None, :] + hop * np.arange(n)[:, None]
    frames = wav[idx]
    return np.sqrt(np.mean(frames**2, axis=1) + 1e-12).astype(np.float32), n


def trim_silence(wav: np.ndarray) -> np.ndarray:
    """Energy-gate out leading/trailing/inter-word silence.

    The threshold floats between the noise floor and the speech peak, so it
    adapts to a quiet room or a noisy one rather than assuming a fixed level.
    """
    frame, hop = int(0.025 * SAMPLE_RATE), int(0.010 * SAMPLE_RATE)
    energies, n = _frame_energy(wav, frame, hop)
    if n <= 1:
        return wav

    noise = float(np.percentile(energies, 10))
    peak = float(np.percentile(energies, 95))
    if peak <= noise * 1.5:          # no dynamic range: nothing that looks like speech
        return np.zeros(0, dtype=np.float32)
    thresh = max(noise * 2.0, peak * 0.10)

    voiced = energies > thresh
    # Bridge gaps up to ~120 ms so natural pauses don't chop words apart.
    gap = 12
    idx = np.flatnonzero(voiced)
    if idx.size == 0:
        return np.zeros(0, dtype=np.float32)
    filled = voiced.copy()
    for a, b in zip(idx[:-1], idx[1:]):
        if b - a <= gap:
            filled[a:b] = True

    keep = np.flatnonzero(filled)
    starts = keep * hop
    out = np.concatenate([wav[s : s + hop] for s in starts])
    return out.astype(np.float32)


def prepare(raw: bytes, *, label: str = "clip") -> "tuple[np.ndarray, np.ndarray, float]":
    """Full pipeline. Returns (trimmed_for_embedding, original_16k, speech_seconds).

    The original is returned too so callers can archive exactly what the mic
    heard, while the model only ever sees the trimmed version.
    """
    wav, sr = decode(raw)
    wav = to_target_rate(wav, sr)

    if len(wav) == 0:
        raise AudioError(f"The {label} contained no audio.")

    clipped = float(np.mean(np.abs(wav) >= 0.999))
    if clipped > MAX_CLIP_FRACTION:
        raise AudioError(
            f"Recording is distorted ({clipped:.0%} of samples clipped). "
            "Move further from the mic or lower the input gain."
        )

    rms = float(np.sqrt(np.mean(wav**2)))
    if rms < MIN_RMS:
        raise AudioError(
            "Recording is almost silent. Check the microphone is unmuted and speak up."
        )

    speech = trim_silence(wav)
    seconds = len(speech) / SAMPLE_RATE
    if seconds < MIN_SPEECH_SECONDS:
        raise AudioError(
            f"Only {seconds:.1f}s of speech detected (need {MIN_SPEECH_SECONDS:.1f}s). "
            "Speak a full sentence."
        )

    if seconds > MAX_CLIP_SECONDS:  # centre-crop; the middle is the cleanest part
        keep = int(MAX_CLIP_SECONDS * SAMPLE_RATE)
        start = (len(speech) - keep) // 2
        speech = speech[start : start + keep]
        seconds = MAX_CLIP_SECONDS

    peak = float(np.max(np.abs(speech)))
    if peak > 0:
        speech = (speech / peak * 0.95).astype(np.float32)

    return speech, wav, seconds


def write_wav(path, wav: np.ndarray, sr: int = SAMPLE_RATE) -> None:
    sf.write(str(path), wav, sr, subtype="PCM_16")


def read_wav(path) -> Optional[np.ndarray]:
    try:
        data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception:  # noqa: BLE001 - a missing archive file is not fatal
        return None
    return to_target_rate(data.mean(axis=1), int(sr))
