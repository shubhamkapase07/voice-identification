"""FastAPI application: enrollment, attendance marking, reporting."""
from __future__ import annotations

import csv
import io
import shutil
import threading
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import audio, db, encoder, recognizer
from .config import (
    ENROLL_DIR,
    MIN_ENROLL_SAMPLES,
    STATIC_DIR,
    TARGET_ENROLL_SAMPLES,
)

app = FastAPI(title="Voice Attendance", version="1.0")


@app.on_event("startup")
def _startup() -> None:
    db.init_db()
    threading.Thread(target=encoder.warmup, daemon=True).start()


@app.exception_handler(audio.AudioError)
def _audio_error(_request, exc: audio.AudioError):
    return JSONResponse(status_code=400, content={"detail": str(exc), "kind": "audio"})


async def _read_upload(f: UploadFile) -> bytes:
    raw = await f.read()
    if not raw:
        raise HTTPException(400, "Empty upload.")
    if len(raw) > 25 * 1024 * 1024:
        raise HTTPException(400, "Recording too large (max 25 MB).")
    return raw


# --- health -----------------------------------------------------------------

@app.get("/api/health")
def health() -> dict:
    accept, margin = db.thresholds()
    people = db.list_people()
    return {
        "status": "ok",
        "encoder": encoder.model_name(),
        "encoder_loaded": encoder.is_loaded(),
        "encoder_error": encoder.load_error(),
        "people": len(people),
        "enrolled": sum(1 for p in people if p["sample_count"] >= MIN_ENROLL_SAMPLES),
        "accept_threshold": accept,
        "margin_threshold": margin,
        "min_samples": MIN_ENROLL_SAMPLES,
        "target_samples": TARGET_ENROLL_SAMPLES,
    }


# --- people & enrollment ----------------------------------------------------

@app.get("/api/people")
def get_people() -> dict:
    people = db.list_people()
    for p in people:
        p["ready"] = p["sample_count"] >= MIN_ENROLL_SAMPLES
    return {"people": people, "min_samples": MIN_ENROLL_SAMPLES}


@app.post("/api/people")
def add_person(name: str = Form(...), external_id: Optional[str] = Form(None)) -> dict:
    if not name.strip():
        raise HTTPException(400, "Name is required.")
    try:
        pid = db.create_person(name, external_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"id": pid, "name": name.strip(), "external_id": external_id}


@app.delete("/api/people/{person_id}")
def remove_person(person_id: int) -> dict:
    if db.get_person(person_id) is None:
        raise HTTPException(404, "No such person.")
    db.delete_person(person_id)
    shutil.rmtree(ENROLL_DIR / f"{person_id:04d}", ignore_errors=True)
    return {"deleted": person_id}


@app.get("/api/people/{person_id}/samples")
def get_samples(person_id: int) -> dict:
    if db.get_person(person_id) is None:
        raise HTTPException(404, "No such person.")
    rows = db.person_voiceprints(person_id)
    return {
        "samples": [
            {
                "id": r["id"],
                "duration": round(r["duration"] or 0, 2),
                "created_at": r["created_at"],
                "model": r["model"],
            }
            for r in rows
        ],
        "count": len(rows),
        "min_samples": MIN_ENROLL_SAMPLES,
    }


@app.post("/api/people/{person_id}/samples")
async def add_sample(person_id: int, audio_file: UploadFile = File(...)) -> dict:
    raw = await _read_upload(audio_file)
    try:
        return recognizer.enroll_sample(person_id, raw)
    except audio.AudioError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.delete("/api/samples/{sample_id}")
def remove_sample(sample_id: int) -> dict:
    path = db.delete_voiceprint(sample_id)
    if path:
        Path(path).unlink(missing_ok=True)
    return {"deleted": sample_id}


@app.get("/api/samples/{sample_id}/audio")
def sample_audio(sample_id: int):
    row = db.get_conn().execute(
        "SELECT audio_path FROM voiceprints WHERE id = ?", (sample_id,)
    ).fetchone()
    if not row or not row["audio_path"] or not Path(row["audio_path"]).exists():
        raise HTTPException(404, "Audio not available.")
    return FileResponse(row["audio_path"], media_type="audio/wav")


# --- sessions ---------------------------------------------------------------

@app.get("/api/sessions")
def get_sessions() -> dict:
    current = db.open_session()
    return {
        "sessions": db.list_sessions(),
        "open_session": dict(current) if current else None,
    }


@app.post("/api/sessions")
def new_session(name: str = Form(...)) -> dict:
    if not name.strip():
        raise HTTPException(400, "Session name is required.")
    current = db.open_session()
    if current:
        db.close_session(current["id"])   # only one session collects marks at a time
    sid = db.create_session(name)
    return {"id": sid, "name": name.strip()}


@app.post("/api/sessions/{session_id}/close")
def end_session(session_id: int) -> dict:
    if db.get_session(session_id) is None:
        raise HTTPException(404, "No such session.")
    db.close_session(session_id)
    return {"closed": session_id}


@app.get("/api/sessions/{session_id}/roster")
def roster(session_id: int) -> dict:
    session = db.get_session(session_id)
    if session is None:
        raise HTTPException(404, "No such session.")
    people = db.session_roster(session_id)
    return {
        "session": dict(session),
        "roster": people,
        "present": sum(1 for p in people if p["marked_at"]),
        "total": len(people),
    }


@app.post("/api/sessions/{session_id}/manual")
def manual_mark(session_id: int, person_id: int = Form(...)) -> dict:
    """Operator override for the uncertain/unknown cases."""
    if db.get_session(session_id) is None:
        raise HTTPException(404, "No such session.")
    if db.get_person(person_id) is None:
        raise HTTPException(404, "No such person.")
    created = db.mark_attendance(session_id, person_id, score=0.0, margin=0.0, audio_path=None)
    return {"marked": created, "already": not created, "manual": True}


@app.delete("/api/sessions/{session_id}/attendance/{person_id}")
def undo_mark(session_id: int, person_id: int) -> dict:
    db.unmark_attendance(session_id, person_id)
    return {"unmarked": person_id}


# --- the main event: identify and mark --------------------------------------

@app.post("/api/identify")
async def identify_only(audio_file: UploadFile = File(...)) -> dict:
    """Score a clip without recording attendance - used for testing a voice."""
    raw = await _read_upload(audio_file)
    try:
        result = recognizer.identify(raw, archive=False)
    except audio.AudioError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    return _identification_payload(result)


@app.post("/api/sessions/{session_id}/mark")
async def mark(session_id: int, audio_file: UploadFile = File(...)) -> dict:
    session = db.get_session(session_id)
    if session is None:
        raise HTTPException(404, "No such session.")
    if session["closed_at"]:
        raise HTTPException(400, "This session is closed. Start a new one to keep marking.")

    raw = await _read_upload(audio_file)
    try:
        result = recognizer.identify(raw)
    except audio.AudioError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc

    payload = _identification_payload(result)
    payload["marked"] = False
    payload["already_marked"] = False

    if result.status == "matched" and result.best is not None:
        created = db.mark_attendance(
            session_id, result.best.person_id, result.score, result.margin, result.audio_path
        )
        payload["marked"] = created
        payload["already_marked"] = not created

    return payload


def _identification_payload(r: recognizer.Identification) -> dict:
    return {
        "status": r.status,
        "reason": r.reason,
        "score": round(r.score, 4),
        "margin": round(r.margin, 4),
        "speech_seconds": round(r.speech_seconds, 2),
        "best": None
        if r.best is None
        else {"person_id": r.best.person_id, "name": r.best.name, "score": round(r.best.score, 4)},
        "candidates": [
            {"person_id": c.person_id, "name": c.name, "score": round(c.score, 4),
             "sample_count": c.sample_count}
            for c in r.candidates
        ],
    }


# --- settings, calibration, maintenance -------------------------------------

@app.post("/api/settings")
def update_settings(
    accept_threshold: Optional[float] = Form(None),
    margin_threshold: Optional[float] = Form(None),
) -> dict:
    if accept_threshold is not None:
        if not 0.0 <= accept_threshold <= 1.0:
            raise HTTPException(400, "accept_threshold must be between 0 and 1.")
        db.set_setting("accept_threshold", accept_threshold)
    if margin_threshold is not None:
        if not 0.0 <= margin_threshold <= 1.0:
            raise HTTPException(400, "margin_threshold must be between 0 and 1.")
        db.set_setting("margin_threshold", margin_threshold)
    accept, margin = db.thresholds()
    return {"accept_threshold": accept, "margin_threshold": margin}


@app.get("/api/evaluate")
def evaluate() -> dict:
    return recognizer.evaluate()


@app.post("/api/reembed")
def reembed() -> dict:
    try:
        return recognizer.reembed_all()
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


# --- export -----------------------------------------------------------------

@app.get("/api/sessions/{session_id}/export.csv")
def export_session(session_id: int):
    session = db.get_session(session_id)
    if session is None:
        raise HTTPException(404, "No such session.")
    rows = db.session_roster(session_id)

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["session", "name", "id", "status", "marked_at_utc", "score", "margin"])
    for r in rows:
        w.writerow([
            session["name"], r["name"], r["external_id"] or "",
            "present" if r["marked_at"] else "absent",
            r["marked_at"] or "", "" if r["score"] is None else round(r["score"], 4),
            "" if r["margin"] is None else round(r["margin"], 4),
        ])
    buf.seek(0)
    safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in session["name"]).strip() or "session"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="attendance_{safe}.csv"'},
    )


app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
