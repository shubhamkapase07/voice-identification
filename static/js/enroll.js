import { $, api, audioForm, form, fmtTime, markNav, showHealth, toast, wireRecorder } from './common.js';
import { Recorder } from './recorder.js';

markNav();
let minSamples = 3;

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

showHealth().then((h) => {
  if (h) { minSamples = h.min_samples; $('#min-samples').textContent = h.min_samples; }
});

// --- people list ------------------------------------------------------------

async function loadPeople() {
  const data = await api('/api/people');
  minSamples = data.min_samples;

  const select = $('#person-select');
  const previous = select.value;
  select.innerHTML = '<option value="">— select a person —</option>' + data.people.map((p) =>
    `<option value="${p.id}">${esc(p.name)}${p.external_id ? ` (${esc(p.external_id)})` : ''} — ${p.sample_count} sample${p.sample_count === 1 ? '' : 's'}</option>`
  ).join('');
  if (previous && data.people.some((p) => String(p.id) === previous)) select.value = previous;
  onPersonChange();

  $('#people-empty').hidden = data.people.length > 0;
  $('#people tbody').innerHTML = data.people.map((p) => `<tr>
    <td>${esc(p.name)}</td>
    <td class="mono">${esc(p.external_id || '—')}</td>
    <td class="mono">${p.sample_count}</td>
    <td><span class="badge ${p.ready ? 'ok' : 'warn'}">${p.ready ? 'ready' : `needs ${minSamples - p.sample_count} more`}</span></td>
    <td style="text-align:right"><button class="small danger" data-del="${p.id}" data-name="${esc(p.name)}">Delete</button></td>
  </tr>`).join('');
}

$('#people tbody').addEventListener('click', async (ev) => {
  const id = ev.target.dataset.del;
  if (!id) return;
  if (!confirm(`Delete ${ev.target.dataset.name} and all their voice samples? This cannot be undone.`)) return;
  try {
    await api(`/api/people/${id}`, { method: 'DELETE' });
    toast('Person deleted');
    await loadPeople();
  } catch (e) { toast(e.message, true); }
});

$('#add-person').addEventListener('click', async () => {
  const name = $('#new-name').value.trim();
  if (!name) return toast('Enter a name', true);
  try {
    const p = await api('/api/people', {
      method: 'POST', body: form({ name, external_id: $('#new-id').value.trim() || null }),
    });
    $('#new-name').value = ''; $('#new-id').value = '';
    await loadPeople();
    $('#person-select').value = p.id;
    onPersonChange();
    toast(`${name} added — now record ${minSamples} voice samples`);
  } catch (e) { toast(e.message, true); }
});

$('#refresh-people').addEventListener('click', () => loadPeople().catch((e) => toast(e.message, true)));
$('#person-select').addEventListener('change', onPersonChange);

function onPersonChange() {
  const id = $('#person-select').value;
  $('#mic').disabled = !id;
  $('#timer').textContent = id ? 'click the mic to start' : 'select a person first';
  $('#enroll-result').innerHTML = '';
  if (id) loadSamples(id); else $('#sample-list').innerHTML = '';
}

async function loadSamples(personId) {
  const data = await api(`/api/people/${personId}/samples`);
  if (!data.samples.length) {
    $('#sample-list').innerHTML = '<div class="hint">No samples recorded yet.</div>';
    return;
  }
  $('#sample-list').innerHTML = `<table>
    <thead><tr><th>#</th><th>Length</th><th>Recorded</th><th></th></tr></thead>
    <tbody>${data.samples.map((s, i) => `<tr>
      <td class="mono">${i + 1}</td>
      <td class="mono">${s.duration}s</td>
      <td class="mono">${fmtTime(s.created_at)}</td>
      <td style="text-align:right">
        <audio controls preload="none" src="/api/samples/${s.id}/audio" style="height:30px;vertical-align:middle"></audio>
        <button class="small danger" data-delsample="${s.id}">Delete</button>
      </td></tr>`).join('')}</tbody></table>`;
}

$('#sample-list').addEventListener('click', async (ev) => {
  const id = ev.target.dataset.delsample;
  if (!id) return;
  try {
    await api(`/api/samples/${id}`, { method: 'DELETE' });
    await loadSamples($('#person-select').value);
    await loadPeople();
    toast('Sample deleted');
  } catch (e) { toast(e.message, true); }
});

// --- enrollment recording ---------------------------------------------------

async function submitSample(blob, filename = 'sample.wav') {
  const personId = $('#person-select').value;
  if (!personId) return toast('Select a person first', true);
  const box = $('#enroll-result');
  box.innerHTML = '<div class="result"><div class="detail">Processing…</div></div>';
  try {
    const r = await api(`/api/people/${personId}/samples`, {
      method: 'POST', body: audioForm(blob, filename),
    });
    const done = r.ready
      ? '<span class="badge ok">enrolled</span>'
      : `<span class="badge warn">${r.needed} more needed</span>`;
    box.innerHTML = `<div class="result ${r.warning ? 'uncertain' : 'matched'}">
      <div class="big">Sample ${r.sample_count} saved ${done}</div>
      <div class="detail">${r.speech_seconds}s of speech${
        r.consistency !== null ? ` · similarity to earlier samples ${r.consistency}` : ''}
        ${r.warning ? `<br><b>${esc(r.warning)}</b>` : ''}</div></div>`;
    await loadSamples(personId);
    await loadPeople();
    $('#person-select').value = personId;
  } catch (e) {
    box.innerHTML = `<div class="result error"><div class="big">Sample rejected</div>
      <div class="detail">${esc(e.message)}</div></div>`;
  }
}

wireRecorder(new Recorder(), {
  button: $('#mic'), level: $('#level'), timer: $('#timer'), maxSeconds: 12,
  onStop: async (blob) => {
    await submitSample(blob);
    $('#timer').textContent = 'click the mic to start';
  },
});

$('#file-input').addEventListener('change', async (ev) => {
  const files = [...ev.target.files];
  for (const f of files) await submitSample(f, f.name);
  ev.target.value = '';
});

// --- test a voice -----------------------------------------------------------

$('#test-voice-toggle').addEventListener('click', () => {
  const panel = $('#test-panel');
  panel.hidden = !panel.hidden;
  $('#test-voice-toggle').textContent = panel.hidden ? 'Test a voice' : 'Hide test panel';
});

wireRecorder(new Recorder(), {
  button: $('#test-mic'), level: $('#test-level'), timer: $('#test-timer'), maxSeconds: 12,
  onStop: async (blob) => {
    const box = $('#test-result');
    box.innerHTML = '<div class="result"><div class="detail">Identifying…</div></div>';
    try {
      const r = await api('/api/identify', { method: 'POST', body: audioForm(blob) });
      const rows = r.candidates.map((c) =>
        `<tr><td>${esc(c.name)}</td><td class="mono">${c.score.toFixed(3)}</td><td class="mono">${c.sample_count}</td></tr>`
      ).join('');
      const cls = r.status === 'matched' ? 'matched' : r.status === 'uncertain' ? 'uncertain' : 'unknown';
      box.innerHTML = `<div class="result ${cls}">
        <div class="big">${r.best ? esc(r.best.name) : 'No match'} — ${r.status}</div>
        <div class="detail">${esc(r.reason) || `score ${r.score.toFixed(3)}, margin ${r.margin.toFixed(3)}`}</div>
        ${rows ? `<table style="margin-top:10px"><thead><tr><th>Candidate</th><th>Score</th><th>Samples</th></tr></thead><tbody>${rows}</tbody></table>` : ''}
      </div>`;
    } catch (e) {
      box.innerHTML = `<div class="result error"><div class="detail">${esc(e.message)}</div></div>`;
    }
    $('#test-timer').textContent = 'click the mic to start';
  },
});

loadPeople().catch((e) => toast(e.message, true));
