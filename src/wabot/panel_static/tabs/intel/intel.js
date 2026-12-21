import { el, pad } from '/core/dom.js';
export { bars, duration, groupText, img, killName, kpi, perDay, systemName };

// Intel -----------------------------------------------------------------------

function duration(seconds) {
  if (seconds === null || seconds === undefined) return '–';
  seconds = Math.round(seconds);
  if (seconds >= 3600) return Math.floor(seconds / 3600) + 'h ' + pad(Math.floor(seconds % 3600 / 60)) + 'm';
  return Math.floor(seconds / 60) + 'm ' + pad(seconds % 60) + 's';
}
const perDay = v => (v === null || v === undefined) ? '–' : v.toFixed(v < 10 ? 1 : 0);

function kpi(label, value, hint) {
  return el('div', {class: 'kpi'}, el('div', {class: 'k', text: label}), el('div', {class: 'v', text: value}), hint ? el('div', {class: 'h', text: hint}) : null);
}

function bars(values, labels, title) {
  const max = Math.max(1, ...values);
  const wrap = el('div');
  const chart = el('div', {class: 'bars'});
  values.forEach((v, i) => chart.append(el('div', {style: 'height:' + (v / max * 100) + '%', title: labels[i] + ': ' + v + ' ' + (v === 1 ? title.replace(/s$/, '') : title)})));
  const axis = el('div', {class: 'axis'});
  labels.forEach((l, i) => axis.append(el('span', {text: values.length > 12 && i % Math.ceil(values.length / 8) ? '' : l})));
  wrap.append(chart, axis);
  return wrap;
}

// Pictures and names of the killboard, also used by the 7.62 list and the kills on the map.
const IMG = 'https://images.evetech.net/';
function img(kind, id, size, px) {
  if (!id) return el('span', {style: 'display:inline-block;width:' + px + 'px;height:' + px + 'px'});
  const path = kind === 'char' ? 'characters/' + id + '/portrait' : kind === 'corp' ? 'corporations/' + id + '/logo' :
    kind === 'alli' ? 'alliances/' + id + '/logo' : kind === 'render' ? 'types/' + id + '/render' : 'types/' + id + '/icon';
  return el('img', {src: IMG + path + '?size=' + size, width: px, height: px, alt: '', loading: 'lazy'});
}
function killName(names, id, fallback) { return id ? (names[id] || '#' + id) : (fallback || '–'); }
function groupText(names, p) {
  return [p.corporation ? killName(names, p.corporation) : null, p.alliance ? killName(names, p.alliance) : null].filter(Boolean).join(' / ');
}
function systemName(kill, names) { return kill.system || killName(names, kill.system_id, '?'); }
