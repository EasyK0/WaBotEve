import '/tabs/live/live.js';  // runs before this file (load order, ADR 0004)
import { $, $$, NAMES, SYSTEMS } from '/core/i18n.js';
import { el, q, qp, viewApi, when } from '/core/dom.js';
import { tabFailed, tabOk } from '/core/tab-errors.js';
export { refreshHistory, refreshRanking, renderRanking };

// Ranking, history, killfeed --------------------------------------------------

function renderRanking(root, rows) {
  root.textContent = '';
  if (!rows.length) { root.append(el('p', {class: 'empty', text: 'No finished sites in this period yet.'})); return; }
  const table = el('table');
  table.append(el('tr', {}, el('th'), el('th', {text: 'Pilot'}), ...SYSTEMS.map(s => el('th', {class: 'n', text: NAMES[s]})), el('th', {class: 'n', text: 'Total'})));
  for (const row of rows) {
    table.append(el('tr', {},
      el('td', {}, el('span', {class: 'rk' + (row.place <= 3 ? ' p' + row.place : ''), text: String(row.place)})),
      el('td', {text: row.pilot}),
      ...SYSTEMS.map(s => el('td', {class: 'n', text: String(row[s])})),
      el('td', {class: 'n total', text: String(row.total)})));
  }
  root.append(table);
}

let period = 'week';
async function refreshRanking() {
  const data = await viewApi('/api/ranking' + qp('period=' + period));
  renderRanking($('#ranking'), data.data);
}
$$('#periods button').forEach(b => b.onclick = () => {
  period = b.dataset.period;
  $$('#periods button').forEach(x => x.classList.toggle('active', x === b));
  refreshRanking().then(() => tabOk('ranking'), e => tabFailed(e, 'ranking'));
});

async function refreshHistory(selector, limit) {
  const data = await viewApi('/api/history' + q());
  const root = $(selector); root.textContent = '';
  const rows = data.data.slice(0, limit);
  if (!rows.length) { root.append(el('p', {class: 'empty', text: 'Nothing finished yet.'})); return; }
  const table = el('table');
  if (limit > 5) table.append(el('tr', {}, el('th', {text: 'System'}), el('th', {text: 'Pilot'}), el('th', {class: 'n', text: 'Payout'}), el('th', {class: 'n', text: 'Respawn'})));
  for (const row of rows) {
    table.append(el('tr', {},
      el('td', {}, el('span', {class: 'tag ' + row.system, text: NAMES[row.system]})),
      el('td', {text: row.pilot}),
      el('td', {class: 'n muted', text: when(row.payout_at)}),
      limit > 5 ? el('td', {class: 'n muted', text: when(row.respawn_at)}) : null));
  }
  root.append(table);
}
