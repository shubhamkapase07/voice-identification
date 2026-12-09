"""Enrollment and identification logic on top of the encoder and database."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np

from . import audio, db, encoder
from .config import ENROLL_DIR, MARKS_DIR, MIN_ENROLL_SAMPLES


@dataclass
class Candidate:
    person_id: int
    name: str
    score: float
    sample_count: int


@dataclass
class Identification:
    status: str                      # matched | uncertain | unknown | no_enrollments
    candidates: "list[Candidate]" = field(default_factory=list)
    score: float = 0.0
    margin: float = 0.0
    speech_seconds: float = 0.0
    audio_path: Optional[str] = None
    reason: str = ""

    @property
    def best(self) -> Optional[Candidate]:
        return self.candidates[0] if self.candidates else None


def _person_score(query: np.ndarray, samples: np.ndarray) -> float:
    """Blend the centroid similarity with the best individual sample.

    The centroid captures what the voice usually sounds like; the best sample
    rescues a person whose enrollments span very different conditions (a cold,
    a different room). Taking both guards each one's failure mode.
    """
    sims = samples @ query                       # both sides are L2-normalised
    centroid = samples.mean(axis=0)
    n = float(np.linalg.norm(centroid))
    centroid_sim = float(centroid @ query / n) if n > 1e-9 else float(sims.max())
    top = np.sort(sims)[::-1]
    best_k = float(top[: min(2, len(top))].mean())
    return 0.5 * centroid_sim + 0.5 * best_k


def identify(raw: bytes, *, archive: bool = True) -> Identification:
    """Score a clip against every enrolled voice and apply the decision rules."""
    speech, original, seconds = audio.prepare(raw, label="recording")

    enrolled = db.all_enrolled()
    if not enrolled:
        return Identification(
            status="no_enrollments",
            speech_seconds=seconds,
            reason="Nobody is enrolled yet. Add voices on the Enroll page first.",
        )

    query = encoder.pooled_embedding(speech)

    scored = [
        Candidate(pid, name, _person_score(query, samples), len(samples))
        for pid, name, samples in enrolled
    ]
    scored.sort(key=lambda c: c.score, reverse=True)

    best = scored[0]
    runner_up = scored[1].score if len(scored) > 1 else 0.0
    margin = best.score - runner_up

    accept, min_margin = db.thresholds()

    path = None
    if archive:
        path = str(MARKS_DIR / f"{uuid.uuid4().hex}.wav")
        audio.write_wav(path, original)

    result = Identification(
        candidates=scored[:5],
        score=best.score,
        margin=margin,
        speech_seconds=seconds,
        audio_path=path,
        status="matched",
    )

    if best.score < accept:
        result.status = "unknown"
        result.reason = (
            f"Closest match {best.name} scored {best.score:.2f}, below the "
            f"{accept:.2f} accept threshold. Voice not recognised."
        )
    elif len(scored) > 1 and margin < min_margin:
        result.status = "uncertain"
        result.reason = (
            f"{best.name} ({best.score:.2f}) and {scored[1].name} ({scored[1].score:.2f}) "
            f"are too close (margin {margin:.2f} < {min_margin:.2f}). Confirm manually."
        )
    return result


def enroll_sample(person_id: int, raw: bytes) -> dict:
    """Add one enrollment sample. Returns a summary including a consistency check."""
    person = db.get_person(person_id)
    if person is None:
        raise ValueError("No such person.")

    speech, original, seconds = audio.prepare(raw, label="enrollment sample")
    emb = encoder.pooled_embedding(speech)

    # Warn when a new sample disagrees with the existing ones - usually it means
    # the wrong person recorded it, or the room/mic changed drastically.
    existing = db.person_voiceprints(person_id)
    consistency = None
    if existing:
        prev = np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in existing])
        consistency = float((prev @ emb).mean())

    folder = ENROLL_DIR / f"{person_id:04d}"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}.wav"
    audio.write_wav(path, original)

    vp_id = db.add_voiceprint(person_id, emb, encoder.model_name(), str(path), seconds)
    total = len(existing) + 1

    return {
        "voiceprint_id": vp_id,
        "sample_count": total,
        "speech_seconds": round(seconds, 2),
        "consistency": None if consistency is None else round(consistency, 3),
        "ready": total >= MIN_ENROLL_SAMPLES,
        "needed": max(0, MIN_ENROLL_SAMPLES - total),
        "warning": (
            "This sample sounds quite different from the earlier ones - check the "
            "right person recorded it."
            if consistency is not None and consistency < 0.45
            else None
        ),
    }


def reembed_all() -> dict:
    """Recompute every stored embedding from its archived WAV.

    Needed after changing the encoder model, and useful if an upgrade changes
    the audio pipeline - otherwise old and new embeddings aren't comparable.
    """
    conn = db.get_conn()
    rows = conn.execute("SELECT id, audio_path FROM voiceprints ORDER BY id").fetchall()
    updated = skipped = 0
    conn.execute("BEGIN")   # one transaction, so a half-finished rebuild can't apply
    try:
        for row in rows:
            p = row["audio_path"]
            wav = audio.read_wav(p) if p and Path(p).exists() else None
            if wav is None:
                skipped += 1
                continue
            try:
                speech = audio.trim_silence(wav)
                if len(speech) < 0.5 * 16_000:
                    speech = wav
                emb = encoder.pooled_embedding(speech)
            except Exception:  # noqa: BLE001 - one bad archive shouldn't abort the rebuild
                skipped += 1
                continue
            conn.execute(
                "UPDATE voiceprints SET embedding = ?, model = ? WHERE id = ?",
                (emb.astype(np.float32).tobytes(), encoder.model_name(), row["id"]),
            )
            updated += 1
        conn.commit()
    except BaseException:
        db.rollback(conn)
        raise
    return {"updated": updated, "skipped": skipped, "model": encoder.model_name()}


def evaluate() -> dict:
    """Leave-one-out check over enrolled samples: how separable are these voices?

    Reports the genuine/impostor score distributions and the threshold that
    would minimise errors, so the operator can calibrate on their own data
    instead of trusting a default that was picked for a different room.
    """
    enrolled = db.all_enrolled()
    usable = [(pid, name, s) for pid, name, s in enrolled if len(s) >= 2]
    if len(usable) < 2:
        return {
            "ok": False,
            "reason": "Need at least 2 people with 2+ samples each to evaluate.",
        }

    genuine: "list[float]" = []
    impostor: "list[float]" = []
    correct = total = 0

    for pid, _name, samples in usable:
        for i in range(len(samples)):
            query = samples[i]
            rest = np.delete(samples, i, axis=0)
            own = _person_score(query, rest)
            genuine.append(own)

            best_other, best_other_score = None, -1.0
            for other_pid, _n, other_samples in usable:
                if other_pid == pid:
                    continue
                s = _person_score(query, other_samples)
                impostor.append(s)
                if s > best_other_score:
                    best_other_score, best_other = s, other_pid
            total += 1
            if own > best_other_score:
                correct += 1

    g, im = np.array(genuine), np.array(impostor)
    # Sweep candidate thresholds and keep the one with the fewest total errors.
    grid = np.linspace(0.1, 0.95, 171)
    fr = np.array([(g < t).mean() for t in grid])       # false rejects
    fa = np.array([(im >= t).mean() for t in grid])     # false accepts
    best_i = int(np.argmin(fr + fa))
    eer_i = int(np.argmin(np.abs(fr - fa)))

    return {
        "ok": True,
        "people": len(usable),
        "samples": int(total),
        "rank1_accuracy": round(correct / total, 4) if total else 0.0,
        "genuine": {"mean": round(float(g.mean()), 3), "min": round(float(g.min()), 3),
                    "p5": round(float(np.percentile(g, 5)), 3)},
        "impostor": {"mean": round(float(im.mean()), 3), "max": round(float(im.max()), 3),
                     "p95": round(float(np.percentile(im, 95)), 3)},
        "suggested_threshold": round(float(grid[best_i]), 3),
        "eer_threshold": round(float(grid[eer_i]), 3),
        "eer": round(float((fr[eer_i] + fa[eer_i]) / 2), 4),
        "at_suggested": {"false_reject": round(float(fr[best_i]), 4),
                         "false_accept": round(float(fa[best_i]), 4)},
    }
