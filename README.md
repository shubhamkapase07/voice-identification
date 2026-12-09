# Voice Identification Attendance

A local, browser-based attendance app powered by speaker recognition. Enroll
each person with a few voice samples; later, they speak naturally for a few
seconds and the app identifies them and records attendance.

Recognition is **text-independent** — people can say anything, they don't have to
repeat a fixed passphrase.

Everything runs locally. No audio leaves the machine, and there is no external
API to pay for.

> **Just want to run it?** Clone the repository and follow the quick start
> below, or see **[SETUP.md](SETUP.md)** for step-by-step instructions,
> including Windows and running from the downloadable ZIP.

## How it works

```
browser mic ──► 16 kHz mono WAV ──► quality gate ──► ECAPA-TDNN ──► cosine match ──► SQLite
 (Web Audio)      (encoded in JS)    (silence/clip)   (192-d embedding)  (vs enrolled)
```

- **Encoder** — SpeechBrain `spkrec-ecapa-voxceleb`, a speaker-verification model
  trained on VoxCeleb. It maps any utterance to a 192-dimensional embedding where
  the same person's recordings land close together regardless of what they said.
  Downloaded automatically (~80 MB) on first use, then cached in `data/models/`.
- **Enrollment** — each sample is split into overlapping 3-second windows,
  embedded, and averaged. Averaging across windows is far more stable than one
  embedding over a whole clip.
- **Matching** — a person's score blends their *centroid* similarity with their
  *best individual sample*. The centroid captures the typical voice; the best
  sample rescues someone whose enrollments span different conditions.
- **Decision** — auto-marked only when the top score clears the accept threshold
  **and** beats the runner-up by a margin. Otherwise the operator gets an
  "uncertain"/"unknown" result with one-click manual override.

## Running it

Requires Python 3.9 or newer. To get the project from GitHub:

```bash
git clone https://github.com/shubhamkapase07/voice-identification.git
cd voice-identification
```

Start the app on macOS/Linux with:

```bash
./run.sh
```

On Windows, run `run.bat`. On first launch the script creates a virtual
environment and installs the Python dependencies. Then open
**http://127.0.0.1:8000**. The speaker model downloads automatically the first
time it is needed.

Set a different port on macOS/Linux with `PORT=9000 ./run.sh`.

## Using it

**1. Enroll** (`/enroll.html`) — add each person, then record **at least 3
samples**, 4–6 seconds each. Say a *different sentence* each time and speak
normally. Enroll on the same microphone and in the same room you'll use for
attendance; that matters more than sample count.

**2. Mark** (`/`) — start a session, then each person clicks the mic, speaks for
3–5 seconds, and clicks to stop. Matches are recorded immediately; duplicates
within a session are detected and reported rather than double-counted.

**3. Review** (`/sessions.html`) — per-session present/absent rosters and CSV
export.

**4. Calibrate** (`/settings.html`) — run the evaluation once you have a few
people enrolled. It holds out each sample in turn, scores it against everyone,
and reports the same-speaker vs different-speaker score distributions plus a
suggested threshold measured **on your own voices and your own microphone**.
Prefer that number over the shipped default.

## Tuning recognition

| Symptom | Fix |
|---|---|
| Genuine people rejected as "unknown" | Lower the accept threshold, or add 2–3 more enrollment samples for them |
| Wrong person matched | Raise the accept threshold and the margin |
| Frequent "uncertain" between two people | Raise the margin; add more samples for both |
| Everything scores low | Check mic levels — the header shows whether the model loaded |

Defaults are accept `0.55`, margin `0.06`. On the synthetic-voice smoke test,
same-speaker scores average `0.88` and different-speaker `0.19`; real human
voices recorded on the same mic sit closer together, which is exactly why the
calibration page exists.

## API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health` | Model state, counts, thresholds |
| `GET` `POST` `DELETE` | `/api/people[/{id}]` | Manage people |
| `GET` `POST` | `/api/people/{id}/samples` | List / add enrollment samples |
| `DELETE` | `/api/samples/{id}` | Remove one sample |
| `POST` | `/api/identify` | Identify without marking (testing) |
| `GET` `POST` | `/api/sessions` | List / start sessions |
| `POST` | `/api/sessions/{id}/mark` | **Identify and mark attendance** |
| `POST` | `/api/sessions/{id}/manual` | Manual override |
| `GET` | `/api/sessions/{id}/roster` | Present/absent list |
| `GET` | `/api/sessions/{id}/export.csv` | CSV export |
| `GET` | `/api/evaluate` | Leave-one-out calibration report |
| `POST` | `/api/reembed` | Rebuild all voiceprints |

Interactive docs at `/docs`.

## Testing

```bash
./run.sh &
.venv/bin/python tests/smoke_test.py
```

Synthesises three distinct speakers with the macOS `say` command and drives the
entire API — enrollment, quality gates, identification on unseen sentences,
attendance, duplicate detection, manual override, calibration, CSV export and
deletion. 39 assertions, no volunteers required.

## Data layout

```
data/
├── attendance.db          people, voiceprints, sessions, attendance, settings
├── enrollments/0001/*.wav archived enrollment audio (source of truth)
├── marks/*.wav            audio for each attendance mark, for auditing disputes
└── models/                cached encoder weights
```

Enrollment audio is kept deliberately: embeddings are model-specific, so if you
ever switch encoders, **Rebuild all voiceprints** in Settings recomputes
everything from these files. Without them you'd have to re-enroll everyone.

`data/` is gitignored — it holds biometric data.

## Things worth knowing before deploying this

- **Microphone access needs a secure context.** Browsers only grant mic
  permission on `localhost`/`127.0.0.1` or over HTTPS. Opening the app from
  another device at `http://192.168.x.x:8000` will silently fail to record. Put
  it behind a TLS reverse proxy for multi-device use.
- **This is not anti-spoofing.** A recording of someone's voice played back to
  the mic will match. Speaker recognition establishes *who it sounds like*, not
  *who is physically present*. For unsupervised use add liveness — a randomly
  prompted phrase with speech-to-text verification is the usual approach. Every
  marked clip is archived under `data/marks/` so disputes can be reviewed.
- **Accuracy depends on enrollment quality far more than on group size.** Three
  samples in the actual room beats ten recorded elsewhere.
- **Voice recordings are biometric data** and regulated as such in many
  jurisdictions (GDPR Art. 9, BIPA, India's DPDP Act). Get explicit consent,
  state the retention period, and provide a deletion path — deleting a person in
  the UI removes their samples and audio.
- **Similar-sounding voices** (relatives, some same-gender pairs) are the main
  real-world failure mode. The margin check is what catches these; keep it
  non-zero and watch for repeated "uncertain" results between the same two
  people.

## Layout

```
app/
├── config.py       paths, audio contract, thresholds
├── db.py           SQLite schema and queries
├── audio.py        decode, resample, VAD, quality gates
├── encoder.py      ECAPA-TDNN embedding extraction
├── recognizer.py   enroll / identify / calibrate
└── main.py         FastAPI routes
static/             browser UI (vanilla ES modules, no build step)
tests/smoke_test.py end-to-end API test
```
