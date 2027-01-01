import { $, $$, NAMES, SYSTEMS } from '/core/i18n.js';
import { dateLang, el, isk, now, pad, qp, viewApi, viewChanged } from '/core/dom.js';
import { bars, duration, kpi, perDay } from '/core/figures.js';
import { tabFailed, tabOk } from '/core/tab-errors.js';
export { initIntel, refreshIntel };

// Months follow EVE time (UTC) on the server's clock, not the browser's: the first month is
// picked when the tab first draws, after the page has learned the server's clock.
const eveMonth = () => new Date(now() * 1000).toISOString().slice(0, 7);
let intelPeriod = 'month', intelMonth = '';
async function refreshIntel() {
  intelMonth ||= eveMonth();
  const {data} = await viewApi('/api/intel' + qp('period=' + (intelPeriod === 'month' ? intelMonth : intelPeriod)));
  $('#intelMonthNav').classList.toggle('hidden', intelPeriod !== 'month');
  // The header and the arrows follow the answer: ‹ stops at the first month with a record.
  const shown = /^\d{4}-\d{2}$/.test(data.period) ? data.period : intelMonth;
  $('#intelMonthName').textContent = new Date(shown + '-01T00:00:00Z').toLocaleDateString(dateLang(), {month: 'long', year: 'numeric', timeZone: 'UTC'});
  $('#intelPrev').disabled = shown <= (data.first || eveMonth());
  $('#intelNext').disabled = shown >= eveMonth();
  $('#dailyTitle').textContent = intelPeriod === 'all' ? 'Sites done per day · last 30 days' : 'Sites done per day';
  const all = data.systems.all;
  // A period without sites has no ISK or LP: '–', not 0.00 (the server sends 0).
  const money = (s, v) => s.done ? isk(v) : '–';
  const k = $('#kpis'); k.textContent = '';
  k.append(
    kpi('Avg run time', duration(all.avg_run), 'median ' + duration(all.median_run)),
    kpi('Sites done / day', perDay(all.done_per_day), all.done + ' in total'),
    kpi('Sites reported / day', perDay(all.reported_per_day), all.reported + ' reported'),
    kpi('ISK / day', money(all, all.isk_per_day), money(all, all.isk_total) + ' in total (fixed payout per site)'),
    kpi('LP / day', money(all, all.lp_per_day), money(all, all.lp_total) + ' LP in total'),
    kpi('Respawn pickup', duration(all.avg_pickup), 'respawn → next report'));

  const rows = [
    ['Sites done', s => String(s.done)], ['Done per day', s => perDay(s.done_per_day)],
    ['Reported per day', s => perDay(s.reported_per_day)], ['Avg run time', s => duration(s.avg_run)],
    ['Median run time', s => duration(s.median_run)], ['Fastest run', s => duration(s.fastest_run)],
    ['Respawn pickup', s => duration(s.avg_pickup)],
    ['ISK per site', s => s.isk_per_site === null ? '–' : isk(s.isk_per_site)], ['ISK total', s => money(s, s.isk_total)],
    ['ISK per day', s => money(s, s.isk_per_day)],
    ['LP per site', s => s.lp_per_site === null ? '–' : isk(s.lp_per_site)], ['LP total', s => money(s, s.lp_total)],
    ['LP per day', s => money(s, s.lp_per_day)]];
  const table = el('table');
  table.append(el('tr', {}, el('th'), ...SYSTEMS.map(n => el('th', {class: 'n'}, el('span', {class: 'tag ' + n, text: NAMES[n]}))), el('th', {class: 'n', text: 'All'})));
  for (const [label, value] of rows) {
    table.append(el('tr', {}, el('td', {class: 'muted', text: label}),
      ...SYSTEMS.map(n => el('td', {class: 'n', text: value(data.systems[n])})), el('td', {class: 'n total', text: value(all)})));
  }
  $('#intelSystems').textContent = ''; $('#intelSystems').append(table);

  $('#daily').textContent = '';
  $('#daily').append(bars(data.daily.map(d => d.done), data.daily.map(d => d.day.slice(8)), 'sites'));
  $('#hours').textContent = '';
  $('#hours').append(bars(data.hours, data.hours.map((_, h) => pad(h)), 'sites'));

  const pilots = el('table');
  pilots.append(el('tr', {}, el('th', {text: 'Pilot'}), el('th', {class: 'n', text: 'Done'}), el('th', {class: 'n', text: 'Reported'}),
    el('th', {class: 'n', text: 'Per day'}), el('th', {class: 'n', text: 'Avg run'}), el('th', {class: 'n', text: '% of sites'}), el('th', {class: 'n', text: 'ISK'}), el('th', {class: 'n', text: 'LP'})));
  for (const p of data.pilots) {
    pilots.append(el('tr', {}, el('td', {text: p.pilot}), el('td', {class: 'n', text: String(p.done)}), el('td', {class: 'n', text: String(p.reported)}),
      el('td', {class: 'n', text: perDay(p.per_day)}), el('td', {class: 'n', text: duration(p.avg_run)}), el('td', {class: 'n', text: p.done ? perDay(100 * p.done / all.done) + '%' : '–'}),
      // A pilot who only reported sites earned nothing: '–' like the other empty cells.
      el('td', {class: 'n total', text: p.isk ? isk(p.isk) : '–'}), el('td', {class: 'n', text: p.lp ? isk(p.lp) : '–'})));
  }
  $('#intelPilots').textContent = '';
  $('#intelPilots').append(data.pilots.length ? pilots : el('p', {class: 'empty', text: 'No sites in this period yet.'}));
}

function initIntel() {
  $$('#intelPeriods button').forEach(b => b.onclick = () => {
    intelPeriod = b.dataset.intel; viewChanged();
    $$('#intelPeriods button').forEach(x => x.classList.toggle('active', x === b));
    refreshIntel().then(() => tabOk('intel'), e => tabFailed(e, 'intel'));
  });
  for (const [id, step] of [['#intelPrev', -1], ['#intelNext', 1]]) $(id).onclick = () => {
    const d = new Date(intelMonth + '-01T00:00:00Z');
    d.setUTCMonth(d.getUTCMonth() + step);
    intelMonth = d.toISOString().slice(0, 7); viewChanged();
    refreshIntel().then(() => tabOk('intel'), e => tabFailed(e, 'intel'));
  };
}
