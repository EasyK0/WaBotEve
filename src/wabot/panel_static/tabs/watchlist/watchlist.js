import { $ } from '/core/i18n.js';
import { api, el, isk, notice, when } from '/core/dom.js';
export { initWatchlist, loadWatch };

// Watchlist -------------------------------------------------------------------

let watch = null, searchTimer = null, searchGen = 0, saving = Promise.resolve(), cards = new Map();
const removing = new Set();  // cards taken away whose save has not come back yet
const VERDICT_COLOURS = {good: 'var(--ok)', neutral: 'var(--amber)', weak: 'var(--danger)'};
const RETRY_MS = 10000, RETRIES = 6;  // a card the server asked to slow down tries again
const ids = w => w.items.map(i => i.type_id);

// Loads and saves run one after another, each from the list the one before left (2.9.3
// report: a quick second add or remove sent the old list and undid the first change).
function queued(job) {
  const run = saving.then(job);
  saving = run.catch(() => {});
  return run;
}

async function reload() { watch = await api('/api/watchlist'); drawWindows(); renderWatch(); }
function loadWatch() { return queued(reload); }

function drawWindows() {
  const chips = $('#windows'); chips.textContent = '';
  for (const days of watch.windows) {
    const b = el('button', {class: days === watch.window ? 'active' : '', text: days + ' days'});
    b.onclick = () => saveWatch(w => ({items: ids(w), window: days}));
    chips.append(b);
  }
}

// change(list) gives the list to save, or null when nothing changes.
function saveWatch(change) {
  return queued(async () => {
    const before = watch.window, body = change(watch);
    if (!body) return;
    try { watch = await api('/api/watchlist', {method: 'PUT', body}); }
    catch (e) { notice(e.message, 'error'); await reload().catch(() => {}); return; }
    if (watch.window !== before || !watch.items.length) { drawWindows(); renderWatch(); return; }
    // Only new cards are added and removed ones hidden; the other cards stay where they are
    // and keep their prices.
    const root = $('#watch');
    root.querySelector(':scope > .empty')?.remove();
    for (const item of watch.items) if (!cards.has(item.type_id) && !removing.has(item.type_id)) root.append(card(item));
    for (const [id, box] of cards) if (!ids(watch).includes(id)) { box.classList.add('gone'); cards.delete(id); }
  });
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
  const root = $('#watch'); root.textContent = ''; cards = new Map();
  if (!watch.items.length) { root.append(el('p', {class: 'empty', text: 'Search above and add the items you want to follow.'})); return; }
  for (const item of watch.items) root.append(card(item));
}

function card(item) {
  const status = el('div', {class: 'muted small', text: 'Loading…'});
  const box = el('div', {class: 'witem'}, el('h3', {text: item.name}), status);
  const remove = el('button', {class: 'x', title: 'Stop following', text: '×'});
  // The card keeps its place, only hidden, until the pointer leaves the list, so the next
  // card does not slide under the cursor and get removed by a second click (2.9.3 report).
  remove.onclick = () => {
    box.classList.add('gone'); cards.delete(item.type_id); removing.add(item.type_id);
    saveWatch(w => ({items: ids(w).filter(id => id !== item.type_id), window: w.window}))
      .finally(() => removing.delete(item.type_id));
  };
  box.append(remove); cards.set(item.type_id, box);
  fetchCard(box, status, remove, '/api/watch/' + item.type_id + '?window=' + watch.window, 0);
  return box;
}

function fetchCard(box, status, remove, path, tries) {
  api(path).then(data => fillWatch(box, data, remove)).catch(e => {
    if (/^Slow down/.test(e.message) && tries < RETRIES) {
      setTimeout(() => { if (box.isConnected) fetchCard(box, status, remove, path, tries + 1); }, RETRY_MS);
      return;
    }
    status.textContent = e.message;
  });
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
    add('Avg ' + data.window + 'd', isk(a.average)); add('Avg ' + (a.recent_days || 7) + 'd', isk(a.avg7));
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
          saveWatch(w => (ids(w).includes(item.type_id) ? null : {items: [...ids(w), item.type_id], window: w.window}));
        };
        box.append(b);
      }
      if (!items.length) box.append(el('div', {class: 'empty', style: 'padding:8px 10px', text: 'No market item found.'}));
      box.classList.remove('hidden');
    }, 250);
  });
  $('#watch').addEventListener('pointerleave', () => { for (const box of $('#watch').querySelectorAll(':scope > .gone')) box.remove(); });
  document.addEventListener('click', e => { if (!e.target.closest('#itemResults') && e.target.id !== 'itemSearch') $('#itemResults').classList.add('hidden'); });
}
