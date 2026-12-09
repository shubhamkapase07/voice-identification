#!/usr/bin/env python3
"""End-to-end test of the whole HTTP API.

Synthesises distinct "speakers" with the macOS `say` command so the full path -
upload, quality gate, embedding, matching, attendance - is exercised against a
running server without needing volunteers.

    ./run.sh &                       # start the server first
    .venv/bin/python tests/smoke_test.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path

BASE = "http://127.0.0.1:8000"

# Voices standing in for people. Enrollment and test sentences differ, so a
# match proves the system is text-independent rather than matching phrasing.
SPEAKERS = {
    "Alice Kumar": "Samantha",
    "Ben Fernandes": "Daniel",
    "Chitra Rao": "Karen",
}
ENROLL_LINES = [
    "The quick brown fox jumps over the lazy dog near the river bank today.",
    "Attendance for the morning lecture will be recorded before the class begins.",
    "Please remember to bring your notebook and calculator to the laboratory session.",
]
TEST_LINE = "This is a completely different sentence for verifying the attendance system."

failures: "list[str]" = []
passes = 0


def check(name: str, ok: bool, detail: str = "") -> bool:
    global passes
    if ok:
        passes += 1
        print(f"  ok   {name}")
    else:
        failures.append(f"{name}: {detail}")
        print(f"  FAIL {name} — {detail}")
    return ok


def request(method: str, path: str, fields=None, files=None):
    url = BASE + path
    body, headers = None, {}
    if files or fields:
        boundary = uuid.uuid4().hex
        parts = []
        for k, v in (fields or {}).items():
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
            )
        for k, (fname, data) in (files or {}).items():
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"; "
                f"filename=\"{fname}\"\r\nContent-Type: audio/wav\r\n\r\n".encode()
                + data + b"\r\n"
            )
        parts.append(f"--{boundary}--\r\n".encode())
        body = b"".join(parts)
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"

    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            import json
            return r.status, json.loads(r.read().decode() or "null")
    except urllib.error.HTTPError as e:
        import json
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"detail": raw}


def synth(voice: str, text: str, out: Path) -> bytes:
    subprocess.run(
        ["say", "-v", voice, "--data-format=LEI16@22050", "-o", str(out), text],
        check=True, capture_output=True,
    )
    return out.read_bytes()


def main() -> int:
    if not shutil.which("say"):
        print("This smoke test needs the macOS `say` command.")
        return 2

    print("\n1. Server health")
    status, health = request("GET", "/api/health")
    if not check("server reachable", status == 200, f"status {status}"):
        print("\nStart the server first:  ./run.sh")
        return 1
    print(f"     encoder: {health['encoder']}  loaded={health['encoder_loaded']}")

    tmp = Path(tempfile.mkdtemp(prefix="va-smoke-"))
    people = {}

    print("\n2. Create people")
    for name in SPEAKERS:
        status, data = request("POST", "/api/people",
                               fields={"name": name, "external_id": f"T{len(people)+1:03d}"})
        if check(f"created {name}", status == 200, str(data)):
            people[name] = data["id"]

    print("\n3. Enroll voice samples (downloads the model on first run — be patient)")
    for name, voice in SPEAKERS.items():
        pid = people.get(name)
        if pid is None:
            continue
        for i, line in enumerate(ENROLL_LINES):
            wav = synth(voice, line, tmp / f"{voice}_{i}.wav")
            status, data = request("POST", f"/api/people/{pid}/samples",
                                   files={"audio_file": (f"s{i}.wav", wav)})
            ok = status == 200
            check(f"{name} sample {i+1}", ok, str(data))
            if ok and i == len(ENROLL_LINES) - 1:
                check(f"{name} marked ready", data.get("ready") is True, str(data))

    print("\n4. Quality gates reject bad audio")
    silence = synth("Samantha", " ", tmp / "sil.wav")
    status, data = request("POST", "/api/identify", files={"audio_file": ("sil.wav", silence)})
    check("silent clip rejected", status == 400, f"status {status}: {data}")

    status, data = request("POST", "/api/identify", files={"audio_file": ("x.wav", b"not audio")})
    check("garbage upload rejected", status == 400, f"status {status}: {data}")

    print("\n5. Identify on unseen sentences")
    for name, voice in SPEAKERS.items():
        wav = synth(voice, TEST_LINE, tmp / f"{voice}_test.wav")
        status, data = request("POST", "/api/identify", files={"audio_file": ("t.wav", wav)})
        if not check(f"identify {name} returned 200", status == 200, str(data)):
            continue
        best = (data.get("best") or {}).get("name")
        check(f"identify {name} → correct speaker", best == name,
              f"got {best!r} (status={data['status']}, score={data['score']})")
        print(f"     status={data['status']} score={data['score']} margin={data['margin']}")

    print("\n6. Attendance session")
    status, session = request("POST", "/api/sessions", fields={"name": "Smoke Test Session"})
    check("session created", status == 200, str(session))
    sid = session.get("id")

    name0, voice0 = next(iter(SPEAKERS.items()))
    wav = synth(voice0, TEST_LINE, tmp / "mark.wav")
    status, data = request("POST", f"/api/sessions/{sid}/mark", files={"audio_file": ("m.wav", wav)})
    check("mark recorded attendance", status == 200 and data.get("marked") is True, str(data))

    status, data = request("POST", f"/api/sessions/{sid}/mark", files={"audio_file": ("m.wav", wav)})
    check("duplicate mark detected", data.get("already_marked") is True, str(data))

    status, data = request("GET", f"/api/sessions/{sid}/roster")
    check("roster shows 1 present", data.get("present") == 1, str(data.get("present")))
    check("roster lists everyone", data.get("total") == len(SPEAKERS), str(data.get("total")))

    others = [p for p in data["roster"] if not p["marked_at"]]
    if others:
        status, d = request("POST", f"/api/sessions/{sid}/manual",
                            fields={"person_id": others[0]["id"]})
        check("manual mark works", d.get("marked") is True, str(d))
        status, d = request("GET", f"/api/sessions/{sid}/roster")
        check("roster now shows 2 present", d.get("present") == 2, str(d.get("present")))

    print("\n7. Calibration + export")
    status, ev = request("GET", "/api/evaluate")
    if check("evaluation ran", status == 200 and ev.get("ok"), str(ev)):
        print(f"     rank-1 accuracy {ev['rank1_accuracy']:.0%}, "
              f"genuine mean {ev['genuine']['mean']}, impostor mean {ev['impostor']['mean']}, "
              f"suggested threshold {ev['suggested_threshold']}")
        check("genuine scores exceed impostor scores",
              ev["genuine"]["mean"] > ev["impostor"]["mean"] + 0.1,
              f"{ev['genuine']['mean']} vs {ev['impostor']['mean']}")
        check("rank-1 accuracy is perfect on synthetic voices",
              ev["rank1_accuracy"] >= 0.99, str(ev["rank1_accuracy"]))

    req = urllib.request.Request(f"{BASE}/api/sessions/{sid}/export.csv")
    with urllib.request.urlopen(req, timeout=30) as r:
        csv_text = r.read().decode()
    check("CSV export has a row per person",
          len(csv_text.strip().splitlines()) == len(SPEAKERS) + 1, csv_text[:200])

    status, _ = request("POST", f"/api/sessions/{sid}/close")
    check("session closes", status == 200)

    print("\n8. Cleanup")
    for name, pid in people.items():
        status, _ = request("DELETE", f"/api/people/{pid}")
        check(f"deleted {name}", status == 200)
    shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{'=' * 58}")
    print(f"{passes} passed, {len(failures)} failed")
    for f in failures:
        print(f"  ✗ {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
