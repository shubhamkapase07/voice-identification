# How to run this

A voice-based attendance system. People enroll their voice once, then speak for a
few seconds to be recognised and marked present.

Everything runs on your own machine. No account, no API key, no cloud service.

---

## What you need

- **Python 3.9 or newer** — check with `python3 --version` (macOS/Linux) or
  `python --version` (Windows). If it's missing, get it from
  [python.org/downloads](https://www.python.org/downloads/). On Windows, tick
  **"Add Python to PATH"** during install.
- **Internet, for the first run only.** About 700 MB of Python packages plus an
  85 MB voice model download. After that it works completely offline.
- **A microphone**, and about **1.5 GB of free disk space**.
- **Chrome, Edge, Firefox or Safari** — any current version.

---

## Step 1 — Unzip

Unzip `voice-attendance.zip` anywhere, e.g. your Desktop. You'll get a folder
called `voice-attendance`.

Avoid paths with unusual characters if you hit trouble later.

## Step 2 — Start it

### macOS / Linux

Open Terminal, then:

```bash
cd ~/Desktop/voice-attendance
./run.sh
```

If you get `permission denied`, run `chmod +x run.sh` once, then try again.

### Windows

Double-click **`run.bat`**.

If Windows SmartScreen warns you, choose *More info → Run anyway* — it's a plain
text script and you can open it in Notepad to check.

---

**The first launch takes 3–10 minutes** while it downloads and installs
dependencies. It's not frozen. You're done when you see:

```
Voice Attendance running at http://127.0.0.1:8000
```

Later launches start in a couple of seconds.

## Step 3 — Open it

Go to **http://127.0.0.1:8000** in your browser.

The top-right corner shows `model ready` once the voice model has loaded. On the
very first enrollment it says `model loading…` for a minute or two while the
85 MB model downloads — that's normal and happens only once.

**To stop the server:** press `Ctrl+C` in the terminal, or close the window.

---

## Step 4 — Enroll people

Go to **Enroll**.

1. Type a name (and optionally a roll number / employee ID) and click **Add**.
2. Pick that person in the dropdown.
3. Click the mic, have them speak for **4–6 seconds**, click again to stop.
4. Repeat until they have **at least 3 samples**. The badge turns green at that
   point.

**This step decides how well the whole thing works.** What actually matters:

- **Say something different each time.** "What I had for breakfast", "the plan
  for the weekend" — anything. Reading the same sentence three times teaches it
  less than three different ones.
- **Normal speaking voice.** Not louder, not slower, not "clearer" than usual.
  You want it to learn how they actually sound.
- **Use the same mic and the same room** you'll use for attendance. This matters
  more than the number of samples — three samples recorded at the attendance desk
  beat ten recorded on a different laptop.
- Rejected samples are normal. It refuses clips that are silent, too short, or
  distorted, and tells you which. Just re-record.

Browsers will ask for microphone permission the first time. Click **Allow**.

## Step 5 — Take attendance

Go to **Mark**.

1. Name the session (e.g. "CS101 — Monday 9am") and click **Start new session**.
2. Each person clicks the mic, speaks for **3–5 seconds**, and clicks to stop.
3. They can say anything — it recognises the voice, not the words.

Results appear immediately:

| Result | Meaning |
|---|---|
| ✓ **green** | Recognised and marked present |
| **orange** — not confident enough | Two people scored too close. Click their name to confirm manually. |
| **red** — not recognised | No good match. Either they aren't enrolled, or the audio was poor. |

The roster below updates live. Anyone can be marked manually or undone at any
time. Marking the same person twice in a session is detected, not double-counted.

Click **Export CSV** for the attendance record.

## Step 6 — Tune it (recommended, takes a minute)

Once about 3+ people are enrolled, go to **Settings → Run evaluation**.

It tests every enrolled sample against everyone else and reports how well the
voices actually separate on *your* microphone in *your* room. If it suggests a
threshold, click the button to apply it. This is worth doing once — the default
was chosen blind, and this number is measured on your real data.

Reading the result:

- **Rank-1 accuracy near 100%** and same-speaker scores well above
  different-speaker scores → you're in good shape.
- **Scores overlapping** → add 2–3 more enrollment samples per person, or record
  somewhere quieter.

---

## If something goes wrong

**"python: command not found" / "python3: command not found"**
Python isn't installed or isn't on your PATH. Reinstall from python.org and tick
*Add Python to PATH* on Windows. On macOS try `python3` instead of `python`.

**Install fails on Linux with a `libsndfile` error**
```bash
sudo apt install libsndfile1        # Debian/Ubuntu
```
Then delete the `.venv` folder and run `./run.sh` again.

**The mic button does nothing / no permission prompt**
The page must be open at `http://127.0.0.1:8000` or `http://localhost:8000`.
Browsers block microphone access on any other address — see the note below about
sharing over a network. Also check the site isn't muted in your browser's site
settings.

**"model failed to load" in the corner**
The model download needs internet on first run. Check your connection, then
restart the server. Corporate networks and VPNs sometimes block it.

**Everyone comes up "not recognised"**
Almost always an enrollment problem, not a threshold problem. Check the mic is
the one you enrolled with, then run **Settings → Run evaluation** to see the real
numbers.

**Port 8000 already in use**
```bash
PORT=8080 ./run.sh          # macOS/Linux
set PORT=8080 && run.bat    # Windows
```
Then open http://127.0.0.1:8080.

**Start completely over**
Delete the `data` folder and restart. This erases all people, voice samples and
attendance records — it cannot be undone.

---

## Two important limitations

**It only works on this computer's browser.** Opening it from a phone or another
laptop at `http://192.168.x.x:8000` will load the page but the microphone will
not work — browsers only allow mic access on `localhost` or over HTTPS. Running
it as a shared kiosk needs an HTTPS reverse proxy.

**A recording of someone's voice will fool it.** The system recognises *who it
sounds like*, not *who is physically present*, so it isn't suitable for
unsupervised attendance where people have a reason to cheat. It's designed for
supervised use with someone present. Every clip is saved under `data/marks/` so
any disputed mark can be listened back to.

Also worth saying plainly: **voice recordings are biometric data.** Tell people
what's being stored and get their agreement before enrolling them. Deleting a
person in the app removes their recordings too.

---

## Where things are kept

Everything lives in the `data` folder next to the app — nothing is uploaded
anywhere.

```
data/
├── attendance.db      people, voiceprints, sessions, attendance records
├── enrollments/       the enrollment recordings
├── marks/             audio for each attendance mark, for checking disputes
└── models/            the downloaded voice model
```

To back up or move the system to another computer, copy the whole `data` folder.

`README.md` has the technical details — how recognition works, the API reference,
and how to run the automated tests.
