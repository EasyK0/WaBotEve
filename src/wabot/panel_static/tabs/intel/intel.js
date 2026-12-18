import '/tabs/account/discord.js';  // runs before this file (load order, ADR 0004)
import { el, pad } from '/core/dom.js';
export { bars, duration, kpi, perDay };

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
  values.forEach((v, i) => chart.append(el('div', {style: 'height:' + (v / max * 100) + '%', title: labels[i] + ': ' + v + ' ' + title})));
  const axis = el('div', {class: 'axis'});
  labels.forEach((l, i) => axis.append(el('span', {text: values.length > 12 && i % Math.ceil(values.length / 8) ? '' : l})));
  wrap.append(chart, axis);
  return wrap;
}
