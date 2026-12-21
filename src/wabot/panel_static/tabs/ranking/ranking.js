import { $, $$, NAMES, SYSTEMS, guild, previewRole } from '/core/i18n.js';
import { el, isk, q, qp, viewApi, when } from '/core/dom.js';
import { tabFailed, tabOk } from '/core/tab-errors.js';
export { initRanking, refreshHistory, refreshRanking, renderRanking };

// Ranking, history, killfeed --------------------------------------------------

function renderRanking(root, rows) {
  root.textContent = '';
  if (!rows.length) { root.append(el('p', {class: 'empty', text: 'No finished sites in this period yet.'})); return; }
  // Fixed column widths: Live's today and this-week tables line up one under the other.
  const table = el('table', {class: 'ranktab'});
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
  const asked = period;
  const data = await viewApi('/api/ranking' + qp('period=' + period));
  if (asked !== period) return;  // a late answer for a period no longer picked
  renderRanking($('#ranking'), data.data);
}

// The History tab shows 30 sites and 30 more per Show more; Live shows the newest few.
const HISTORY_STEP = 30, HISTORY_MAX = 600;
// Another server or "View as" role starts again at 30, like Home's numbers follow the view.
let historyLimit = HISTORY_STEP, historyOf = '';
async function refreshHistory(selector, limit) {
  const full = limit > 5, of = guild + '|' + (previewRole || '');
  if (full && of !== historyOf) { historyLimit = HISTORY_STEP; historyOf = of; }
  const data = await viewApi('/api/history' + (full ? qp('limit=' + historyLimit) : q()));
  const root = $(selector); root.textContent = '';
  const rows = full ? data.data : data.data.slice(0, limit);
  if (!rows.length) { root.append(el('p', {class: 'empty', text: 'Nothing finished yet.'})); return; }
  const table = el('table');
  if (full) table.append(el('tr', {}, el('th', {text: 'System'}), el('th', {text: 'Pilot'}), el('th', {class: 'n', text: 'Paid'}), el('th', {class: 'n', text: 'Payout'}), el('th', {class: 'n', text: 'Respawn'})));
  for (const row of rows) {
    table.append(el('tr', {},
      el('td', {}, el('span', {class: 'tag ' + row.system, text: NAMES[row.system]})),
      el('td', {text: row.pilot}),
      el('td', {class: 'n muted', text: when(row.payout_at)}),
      // Separate text nodes: each part is translated on its own.
      full ? el('td', {class: 'n'}, isk(row.isk), el('span', {class: 'muted'}, ' · ', isk(row.lp) + ' LP')) : null,
      full ? el('td', {class: 'n muted', text: when(row.respawn_at)}) : null));
  }
  root.append(table);
  if (full && rows.length >= historyLimit && historyLimit < HISTORY_MAX) {
    const more = el('button', {class: 'btn secondary', text: 'Show more'});
    more.onclick = () => { historyLimit += HISTORY_STEP; refreshHistory(selector, limit).then(() => tabOk('history'), e => tabFailed(e, 'history')); };
    root.append(el('div', {class: 'row', style: 'margin-top:12px'}, more));
  }
}

function initRanking() {
  $$('#periods button').forEach(b => b.onclick = () => {
    period = b.dataset.period;
    $$('#periods button').forEach(x => x.classList.toggle('active', x === b));
    refreshRanking().then(() => tabOk('ranking'), e => tabFailed(e, 'ranking'));
  });
}
