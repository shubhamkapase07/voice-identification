import { $, api, audioForm, form, fmtTime, markNav, showHealth, toast, wireRecorder } from './common.js';
import { Recorder } from './recorder.js';

markNav();
showHealth();

let session = null;

async function refresh() {
  const data = await api('/api/sessions');
  session = data.open_session;

  $('#close-session').hidden = !session;
  $('#mark-card').hidden = !session;
  $('#start-session').textContent = session ? 'Start another session' : 'Start new session';
  $('#session-info').textContent = session
    ? `Open: ${session.name} — started ${fmtTime(session.created_at)}`
    : 'No open session. Name one and start it to begin marking.';

  await refreshRoster();
}

async function refreshRoster() {
  const tbody = $('#roster tbody');
  const empty = $('#roster-empty');
  if (!session) {
    tbody.innerHTML = '';
    empty.hidden = false;
    $('#roster-count').textContent = '';
    return;
  }
  const data = await api(`/api/sessions/${session.id}/roster`);
  $('#roster-count').textContent = `${data.present} of ${data.total} present`;
  empty.hidden = data.roster.length > 0;
  if (!data.roster.length) empty.textContent = 'Nobody is enrolled yet — add voices on the Enroll page.';

  tbody.innerHTML = data.roster.map((p) => {
    const present = !!p.marked_at;
    const notReady = p.sample_count < 3;
    return `<tr>
      <td>${esc(p.name)}${notReady ? ' <span class="badge warn">needs enrollment</span>' : ''}</td>
      <td class="mono">${esc(p.external_id || '—')}</td>
      <td><span class="badge ${present ? 'ok' : 'no'}">${present ? 'present' : 'absent'}</span></td>
      <td class="mono">${present ? fmtTime(p.marked_at) : '—'}</td>
      <td class="mono">${present ? (p.score ? p.score.toFixed(3) : 'manual') : '—'}</td>
      <td style="text-align:right">
        ${present
          ? `<button class="small danger" data-undo="${p.id}">Undo</button>`
          : `<button class="small" data-manual="${p.id}">Mark manually</button>`}
      </td>
    </tr>`;
  }).join('');
}

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

// --- session controls -------------------------------------------------------

$('#start-session').addEventListener('click', async () => {
  const name = $('#session-name').value.trim()
    || new Date().toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  try {
    await api('/api/sessions', { method: 'POST', body: form({ name }) });
    $('#session-name').value = '';
    toast(`Session "${name}" started`);
    await refresh();
  } catch (e) { toast(e.message, true); }
});

$('#close-session').addEventListener('click', async () => {
  if (!session) return;
  await api(`/api/sessions/${session.id}/close`, { method: 'POST' });
  toast('Session closed');
  await refresh();
});

$('#export').addEventListener('click', () => {
  if (!session) return toast('No open session to export', true);
  location.href = `/api/sessions/${session.id}/export.csv`;
});

$('#roster tbody').addEventListener('click', async (ev) => {
  const undo = ev.target.dataset.undo;
  const manual = ev.target.dataset.manual;
  try {
    if (undo) {
      await api(`/api/sessions/${session.id}/attendance/${undo}`, { method: 'DELETE' });
      toast('Attendance removed');
    } else if (manual) {
      await api(`/api/sessions/${session.id}/manual`, { method: 'POST', body: form({ person_id: manual }) });
      toast('Marked manually');
    } else return;
    await refreshRoster();
  } catch (e) { toast(e.message, true); }
});

// --- recording --------------------------------------------------------------

const recorder = new Recorder();
wireRecorder(recorder, {
  button: $('#mic'), level: $('#level'), timer: $('#timer'), maxSeconds: 12,
  onStop: async (blob) => {
    if (!session) return toast('Start a session first', true);
    render({ status: 'pending' });
    try {
      const r = await api(`/api/sessions/${session.id}/mark`, { method: 'POST', body: audioForm(blob) });
      render(r);
      await refreshRoster();
    } catch (e) {
      render({ status: 'error', reason: e.message });
    } finally {
      $('#timer').textContent = 'click the mic to start';
    }
  },
});

function render(r) {
  const box = $('#result');
  if (r.status === 'pending') {
    box.innerHTML = `<div class="result"><div class="detail">Identifying…</div></div>`;
    return;
  }
  if (r.status === 'error') {
    box.innerHTML = `<div class="result error"><div class="big">Could not process</div>
      <div class="detail">${esc(r.reason)}</div></div>`;
    return;
  }

  const others = (r.candidates || []).slice(1, 4)
    .map((c) => `${esc(c.name)} ${c.score.toFixed(3)}`).join(' · ');
  const detail = `score ${r.score.toFixed(3)} · margin ${r.margin.toFixed(3)} · ${r.speech_seconds}s speech`
    + (others ? `<br>runners-up: ${others}` : '');

  if (r.status === 'matched') {
    const head = r.already_marked
      ? `${esc(r.best.name)} — already marked`
      : `✓ ${esc(r.best.name)} marked present`;
    box.innerHTML = `<div class="result matched"><div class="big">${head}</div>
      <div class="detail">${detail}</div></div>`;
    return;
  }

  const cls = r.status === 'uncertain' ? 'uncertain' : 'unknown';
  const title = r.status === 'uncertain' ? 'Not confident enough'
    : r.status === 'no_enrollments' ? 'Nobody enrolled' : 'Voice not recognised';
  const pick = (r.candidates || []).slice(0, 3).map((c) =>
    `<button class="small" data-manual="${c.person_id}">${esc(c.name)} (${c.score.toFixed(2)})</button>`
  ).join(' ');

  box.innerHTML = `<div class="result ${cls}">
    <div class="big">${title}</div>
    <div class="detail">${esc(r.reason)}<br>${detail}</div>
    ${pick ? `<div class="row" style="margin-top:12px"><span class="detail">Mark manually:</span> ${pick}</div>` : ''}
  </div>`;

  box.querySelectorAll('[data-manual]').forEach((b) => b.addEventListener('click', async () => {
    try {
      await api(`/api/sessions/${session.id}/manual`, {
        method: 'POST', body: form({ person_id: b.dataset.manual }),
      });
      toast('Marked manually');
      box.innerHTML = '';
      await refreshRoster();
    } catch (e) { toast(e.message, true); }
  }));
}

refresh().catch((e) => toast(e.message, true));
