import { $, api, form, markNav, showHealth, toast } from './common.js';

markNav();

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

async function loadHealth() {
  await showHealth();
  const h = await api('/api/health');
  $('#accept').value = h.accept_threshold;
  $('#margin').value = h.margin_threshold;
  $('#health').textContent = JSON.stringify(h, null, 2);
}

$('#save').addEventListener('click', async () => {
  try {
    const r = await api('/api/settings', {
      method: 'POST',
      body: form({ accept_threshold: $('#accept').value, margin_threshold: $('#margin').value }),
    });
    toast(`Saved — accept ${r.accept_threshold}, margin ${r.margin_threshold}`);
    await loadHealth();
  } catch (e) { toast(e.message, true); }
});

$('#run-eval').addEventListener('click', async () => {
  const box = $('#eval-result');
  box.innerHTML = '<div class="hint">Evaluating…</div>';
  try {
    const r = await api('/api/evaluate');
    if (!r.ok) {
      box.innerHTML = `<div class="result uncertain"><div class="detail">${esc(r.reason)}</div></div>`;
      return;
    }
    const acc = Math.round(r.rank1_accuracy * 100);
    box.innerHTML = `
      <div class="stat-row" style="margin:16px 0">
        <div class="stat"><div class="v">${acc}%</div><div class="k">Rank-1 accuracy</div></div>
        <div class="stat"><div class="v">${r.people}</div><div class="k">People</div></div>
        <div class="stat"><div class="v">${r.samples}</div><div class="k">Samples</div></div>
        <div class="stat"><div class="v">${(r.eer * 100).toFixed(1)}%</div><div class="k">Equal error rate</div></div>
      </div>
      <table>
        <tbody>
          <tr><td>Same-speaker scores</td><td class="mono">mean ${r.genuine.mean} · 5th pct ${r.genuine.p5} · min ${r.genuine.min}</td></tr>
          <tr><td>Different-speaker scores</td><td class="mono">mean ${r.impostor.mean} · 95th pct ${r.impostor.p95} · max ${r.impostor.max}</td></tr>
          <tr><td>Suggested accept threshold</td><td class="mono"><b>${r.suggested_threshold}</b>
            — false reject ${(r.at_suggested.false_reject * 100).toFixed(1)}%,
            false accept ${(r.at_suggested.false_accept * 100).toFixed(1)}%</td></tr>
          <tr><td>Equal-error threshold</td><td class="mono">${r.eer_threshold}</td></tr>
        </tbody>
      </table>
      <div class="row" style="margin-top:14px">
        <button class="primary small" id="apply-suggested">Apply ${r.suggested_threshold} as accept threshold</button>
      </div>
      <p class="hint" style="margin-top:12px">
        A good setup shows same-speaker scores well above different-speaker scores. If they
        overlap, add more enrollment samples per person or record in quieter conditions.
      </p>`;
    $('#apply-suggested').addEventListener('click', async () => {
      $('#accept').value = r.suggested_threshold;
      $('#save').click();
    });
  } catch (e) {
    box.innerHTML = `<div class="result error"><div class="detail">${esc(e.message)}</div></div>`;
  }
});

$('#reembed').addEventListener('click', async () => {
  const box = $('#reembed-result');
  box.innerHTML = '<div class="hint">Rebuilding…</div>';
  try {
    const r = await api('/api/reembed', { method: 'POST' });
    box.innerHTML = `<div class="result matched"><div class="detail">
      Rebuilt ${r.updated} voiceprints with ${esc(r.model)}${r.skipped ? `, skipped ${r.skipped} (audio missing or unreadable)` : ''}.
    </div></div>`;
  } catch (e) {
    box.innerHTML = `<div class="result error"><div class="detail">${esc(e.message)}</div></div>`;
  }
});

loadHealth().catch((e) => toast(e.message, true));
