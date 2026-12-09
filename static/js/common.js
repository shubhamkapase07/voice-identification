export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

export function toast(msg, isError = false) {
  let el = $('#toast');
  if (!el) {
    el = document.createElement('div');
    el.id = 'toast';
    document.body.appendChild(el);
  }
  el.textContent = msg;
  el.classList.toggle('err', isError);
  el.classList.add('show');
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove('show'), isError ? 5200 : 2800);
}

/** fetch + JSON, turning FastAPI's {detail} errors into thrown Errors. */
export async function api(url, options = {}) {
  const res = await fetch(url, options);
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch (e) { data = { detail: text }; }
  if (!res.ok) {
    throw new Error((data && data.detail) || `Request failed (${res.status})`);
  }
  return data;
}

export function form(obj) {
  const fd = new FormData();
  for (const [k, v] of Object.entries(obj)) {
    if (v !== null && v !== undefined) fd.append(k, v);
  }
  return fd;
}

export function audioForm(blob, name = 'recording.wav') {
  const fd = new FormData();
  fd.append('audio_file', blob, name);
  return fd;
}

export function fmtTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
  });
}

export function markNav() {
  const here = location.pathname.replace(/\/$/, '') || '/index.html';
  $$('nav a').forEach((a) => {
    const href = a.getAttribute('href');
    if (href === here || (here === '/index.html' && href === '/') ||
        (here === '' && href === '/')) a.classList.add('active');
  });
}

export async function showHealth() {
  const el = $('#model-status');
  if (!el) return null;
  try {
    const h = await api('/api/health');
    el.innerHTML = h.encoder_loaded
      ? `model <b>ready</b> · ${h.enrolled}/${h.people} enrolled`
      : `model loading… · ${h.enrolled}/${h.people} enrolled`;
    if (!h.encoder_loaded && !h.encoder_error) {
      setTimeout(showHealth, 4000);   // first run downloads the model
    } else if (h.encoder_error) {
      el.innerHTML = `<span style="color:var(--err)">model failed to load</span>`;
      el.title = h.encoder_error;
    }
    return h;
  } catch (e) {
    el.textContent = 'server unreachable';
    return null;
  }
}

/** Wires a mic button + level meter + timer to a Recorder. */
export function wireRecorder(recorder, { button, level, timer, maxSeconds = 12, onStop }) {
  let t0 = 0, tick = null;

  recorder.onLevel = (peak) => {
    if (level) level.style.width = `${Math.min(100, peak * 140)}%`;
  };

  async function begin() {
    try {
      await recorder.start();
    } catch (e) {
      toast(`Microphone unavailable: ${e.message}. Grant mic permission and reload.`, true);
      return;
    }
    button.classList.add('recording');
    button.textContent = '⏹';
    t0 = Date.now();
    tick = setInterval(() => {
      const s = (Date.now() - t0) / 1000;
      if (timer) timer.textContent = `${s.toFixed(1)}s — click to stop`;
      if (s >= maxSeconds) end();
    }, 100);
  }

  async function end() {
    clearInterval(tick);
    button.classList.remove('recording');
    button.textContent = '🎙';
    if (timer) timer.textContent = 'processing…';
    const blob = await recorder.stop();
    if (level) level.style.width = '0%';
    if (!blob) { if (timer) timer.textContent = 'nothing recorded'; return; }
    await onStop(blob);
  }

  button.addEventListener('click', () => (recorder.recording ? end() : begin()));
  return { begin, end };
}
