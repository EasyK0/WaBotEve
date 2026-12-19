import { $, NAMES, SYSTEMS, guild, previewRole } from '/core/i18n.js';
import { el, isk, qp, viewApi } from '/core/dom.js';
import { canSee } from '/core/roles.js';
import { kpi, perDay } from '/tabs/intel/intel.js';
export { homeKpis };

// Home: the numbers above the tiles. The last 7 days (a rolling 7 x 24 h, not the Monday week
// of Ranking) are read once a minute.
const homeWeek = {at: 0, data: null, of: ''};
function kpiSpark(values) {
  const max = Math.max(1, ...values), svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  const line = document.createElementNS(svg.namespaceURI, 'path');
  line.setAttribute('d', values.map((v, i) => (i ? 'L' : 'M') + (i / Math.max(1, values.length - 1) * 100) + ' ' + (30 - v / max * 27)).join(' '));
  svg.setAttribute('viewBox', '0 0 100 30'); svg.setAttribute('preserveAspectRatio', 'none'); svg.setAttribute('class', 'kspark');
  svg.append(line);
  return svg;
}
function homeKpi(icon, label, value, hint, chart) {
  const card = kpi(label, value, hint);
  card.querySelector('.k').prepend(el('i', {text: icon}));
  if (chart) card.querySelector('.v').append(chart);
  return card;
}
async function homeKpis(overview) {
  const cards = [homeKpi('📡', 'Sites done today', String(overview.site.today), SYSTEMS.map(s => NAMES[s] + ' ' + overview.systems[s].today).join(' · '))];
  if (canSee('intel')) {
    const of = guild + '|' + (previewRole || '');  // another server or role: its own numbers
    if (Date.now() - homeWeek.at > 60000 || homeWeek.of !== of) { homeWeek.data = (await viewApi('/api/intel' + qp('period=7d'))).data; homeWeek.at = Date.now(); homeWeek.of = of; }
    const week = homeWeek.data, all = week.systems.all, busiest = week.hours.indexOf(Math.max(...week.hours));
    const hours = el('span', {class: 'kbars'}, ...week.hours.map(v => el('i', {style: 'height:' + Math.max(8, v / Math.max(1, ...week.hours) * 100) + '%'})));
    cards.push(
      homeKpi('📈', 'Sites · last 7 days', String(all.done), perDay(all.done_per_day) + ' per day', kpiSpark(week.daily.map(d => d.done))),
      // No sites in the 7 days: '–' like the busiest hour, not 0.00.
      homeKpi('💰', 'ISK · last 7 days', all.done ? isk(all.isk_total) : '–', (all.done ? isk(all.isk_per_day) : '–') + ' per day'),
      homeKpi('🕐', 'Busiest hour (EVE)', all.done ? String(busiest).padStart(2, '0') + ':00' : '–', 'sites done by hour, last 7 days', hours));
  }
  $('#homeKpis').replaceChildren(...cards);
}
