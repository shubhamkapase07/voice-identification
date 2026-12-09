import { $, api, fmtTime, markNav, showHealth, toast } from './common.js';

markNav();
showHealth();

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

let current = null;

async function load() {
  const data = await api('/api/sessions');
  $('#sessions-empty').hidden = data.sessions.length > 0;
  $('#sessions tbody').innerHTML = data.sessions.map((s) => `<tr>
    <td>${esc(s.name)}</td>
    <td class="mono">${fmtTime(s.created_at)}</td>
    <td class="mono">${s.present_count}</td>
    <td><span class="badge ${s.closed_at ? 'no' : 'ok'}">${s.closed_at ? 'closed' : 'open'}</span></td>
    <td style="text-align:right">
      <button class="small" data-view="${s.id}">View</button>
      ${s.closed_at ? '' : `<button class="small" data-close="${s.id}">Close</button>`}
    </td></tr>`).join('');
}

$('#sessions tbody').addEventListener('click', async (ev) => {
  const view = ev.target.dataset.view;
  const close = ev.target.dataset.close;
  try {
    if (view) await showDetail(view);
    else if (close) {
      await api(`/api/sessions/${close}/close`, { method: 'POST' });
      toast('Session closed');
      await load();
    }
  } catch (e) { toast(e.message, true); }
});

async function showDetail(id) {
  const data = await api(`/api/sessions/${id}/roster`);
  current = id;
  $('#detail-card').hidden = false;
  $('#detail-title').textContent = data.session.name;

  const rate = data.total ? Math.round((data.present / data.total) * 100) : 0;
  $('#detail-stats').innerHTML = `
    <div class="stat"><div class="v">${data.present}</div><div class="k">Present</div></div>
    <div class="stat"><div class="v">${data.total - data.present}</div><div class="k">Absent</div></div>
    <div class="stat"><div class="v">${rate}%</div><div class="k">Attendance</div></div>
    <div class="stat"><div class="v" style="font-size:15px">${fmtTime(data.session.created_at)}</div><div class="k">Started</div></div>`;

  $('#detail-roster tbody').innerHTML = data.roster.map((p) => `<tr>
    <td>${esc(p.name)}</td>
    <td class="mono">${esc(p.external_id || '—')}</td>
    <td><span class="badge ${p.marked_at ? 'ok' : 'no'}">${p.marked_at ? 'present' : 'absent'}</span></td>
    <td class="mono">${p.marked_at ? fmtTime(p.marked_at) : '—'}</td>
    <td class="mono">${p.marked_at ? (p.score ? p.score.toFixed(3) : 'manual') : '—'}</td>
  </tr>`).join('');

  $('#detail-card').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

$('#detail-export').addEventListener('click', () => {
  if (current) location.href = `/api/sessions/${current}/export.csv`;
});
$('#detail-close').addEventListener('click', () => { $('#detail-card').hidden = true; current = null; });

load().catch((e) => toast(e.message, true));
