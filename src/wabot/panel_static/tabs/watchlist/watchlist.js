import { $ } from '/core/i18n.js';
import { api, el, isk, notice, when } from '/core/dom.js';
export { initWatchlist, loadWatch };

// Watchlist -------------------------------------------------------------------

let watch = null, searchTimer = null, searchGen = 0;
const VERDICT_COLOURS = {good: 'var(--ok)', neutral: 'var(--amber)', weak: 'var(--danger)'};

async function loadWatch() {
  watch = await api('/api/watchlist');
  const chips = $('#windows'); chips.textContent = '';
  for (const days of watch.windows) {
    const b = el('button', {class: days === watch.window ? 'active' : '', text: days + ' days'});
    b.onclick = async () => { await saveWatch(watch.items.map(i => i.type_id), days); };
    chips.append(b);
  }
  renderWatch();
}

async function saveWatch(items, window) {
  try { watch = await api('/api/watchlist', {method: 'PUT', body: {items, window}}); }
  catch (e) { notice(e.message, 'error'); return; }
  await loadWatch();
}

function spark(days) {
  if (days.length < 2) return null;
  const values = days.map(d => d.average), lo = Math.min(...values), hi = Math.max(...values);
  const points = values.map((v, i) => (i / (values.length - 1) * 100).toFixed(2) + ',' + (hi === lo ? 20 : 38 - (v - lo) / (hi - lo) * 36).toFixed(2)).join(' ');
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 100 40'); svg.setAttribute('preserveAspectRatio', 'none'); svg.setAttribute('class', 'spark');
  const line = document.createElementNS('http://www.w3.org/2000/svg', 'polyline');
  line.setAttribute('points', points); line.setAttribute('fill', 'none'); line.setAttribute('stroke', 'currentColor');
  line.setAttribute('stroke-width', '1.5'); line.setAttribute('vector-effect', 'non-scaling-stroke');
  svg.style.color = 'var(--amber)'; svg.append(line);
  return svg;
}

function renderWatch() {
  const root = $('#watch'); root.textContent = '';
  if (!watch.items.length) { root.append(el('p', {class: 'empty', text: 'Search above and add the items you want to follow.'})); return; }
  for (const item of watch.items) {
    const box = el('div', {class: 'witem'}, el('h3', {text: item.name}), el('div', {class: 'muted small', text: 'Loading…'}));
    const remove = el('button', {class: 'x', title: 'Stop following', text: '×'});
    remove.onclick = () => saveWatch(watch.items.filter(i => i.type_id !== item.type_id).map(i => i.type_id), watch.window);
    box.append(remove); root.append(box);
    api('/api/watch/' + item.type_id + '?window=' + watch.window).then(data => fillWatch(box, data, remove)).catch(e => {
      box.lastChild.previousSibling.textContent = e.message;
    });
  }
}

function fillWatch(box, data, remove) {
  box.textContent = '';
  const a = data.analysis;
  box.style.setProperty('--v', a ? VERDICT_COLOURS[a.verdict] : 'var(--dim)');
  box.append(el('h3', {text: data.name}), remove,
    el('div', {class: 'verdict', text: a ? a.label : 'Not enough history'}));
  const dl = el('dl');
  const add = (k, v) => dl.append(el('dt', {text: k}), el('dd', {text: v}));
  add('Best buy', isk(data.best_buy)); add('Best sell', isk(data.best_sell));
  if (a) {
    add('Avg ' + data.window + 'd', isk(a.average)); add('Avg 7d', isk(a.avg7));
    add('Low', isk(a.low)); add('High', isk(a.high));
    add('Position', a.position.toFixed(0) + ' %'); add('Trend', (a.trend >= 0 ? '+' : '') + a.trend.toFixed(1) + ' %');
    add('Volume / day', a.volume < 100 ? a.volume.toFixed(1) : Math.round(a.volume).toLocaleString('en-US'));
    add('Best day', a.best_weekday || '–');
    add('Instant sell', isk(a.instant_net)); add('Listing', isk(a.listing_net));
  }
  box.append(dl);
  if (a) {
    const bar = el('div', {class: 'posbar', title: 'Where today\'s price sits between the low and the high of the period'}, el('i', {style: 'left:calc(' + a.position + '% - 1px)'}));
    box.append(bar);
    const chart = spark(a.days); if (chart) box.append(chart);
    if (a.notes.length) box.append(el('div', {class: 'muted small', text: a.notes.join(' · ')}));
  }
  box.append(el('div', {class: 'muted small', style: 'margin-top:6px', text: 'Net per unit after tax and fees · prices ' + when(data.fetched_at)}));
}

function initWatchlist() {
  $('#itemSearch').addEventListener('input', () => {
    clearTimeout(searchTimer);
    const asked = ++searchGen;
    searchTimer = setTimeout(async () => {
      const q = $('#itemSearch').value.trim(), box = $('#itemResults');
      if (q.length < 2) { box.classList.add('hidden'); return; }
      const {items} = await api('/api/items?q=' + encodeURIComponent(q)).catch(() => ({items: []}));
      // A slower answer for what was typed before must not replace the newer list (audit 6, 6B-7).
      if (asked !== searchGen) return;
      box.textContent = '';
      for (const item of items) {
        const b = el('button', {text: item.name});
        b.onclick = () => {
          box.classList.add('hidden'); $('#itemSearch').value = '';
          if (!watch.items.some(i => i.type_id === item.type_id)) saveWatch([...watch.items.map(i => i.type_id), item.type_id], watch.window);
        };
        box.append(b);
      }
      if (!items.length) box.append(el('div', {class: 'empty', style: 'padding:8px 10px', text: 'No market item found.'}));
      box.classList.remove('hidden');
    }, 250);
  });
  document.addEventListener('click', e => { if (!e.target.closest('#itemResults') && e.target.id !== 'itemSearch') $('#itemResults').classList.add('hidden'); });
}
