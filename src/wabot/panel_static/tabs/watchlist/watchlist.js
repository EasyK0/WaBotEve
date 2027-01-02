import { $ } from '/core/i18n.js';
import { api, el, isk, keepFocus, notice, svgEl } from '/core/dom.js';
import { percentChange, units } from '/core/figures.js';
import { tabs } from '/core/tabs.js';
export { FAILED_MS, LIVE_MS, drawRows, initWatchlist, loadWatch, lookup, refreshWatch, saveWatch, unfollow };

// Watchlist -------------------------------------------------------------------

let watch = null, searchTimer = null, searchGen = 0, saving = Promise.resolve();
let openedId = null;  // the item on the right (phones: on its own page)
const quotes = new Map();  // type ID -> {at, data, error}: the last answer, kept between redraws
const removing = new Set();  // items taken away whose save has not come back yet
const ids = w => w.items.map(i => i.type_id);

// Loads and saves run one after another, each from the list the one before left: a
// quick second add or remove must not send the old list and undo the first change.
function queued(job) {
  const run = saving.then(job);
  saving = run.catch(() => {});
  return run;
}

async function reload() { watch = await api('/api/watchlist'); renderWatch(); }
function loadWatch() { return queued(reload); }

// change(list) gives the list to save, or null when nothing changes.
function saveWatch(change) {
  return queued(async () => {
    const body = change(watch);
    if (!body) return;
    try { watch = await api('/api/watchlist', {method: 'PUT', body}); renderWatch(); }
    catch (e) { notice(e.message, 'error'); await reload().catch(() => {}); }
  });
}

function spark(days) {
  const values = days.map(d => d.average), lo = Math.min(...values), hi = Math.max(...values);
  const points = values.map((v, i) => (i / (values.length - 1) * 100).toFixed(2) + ',' + (hi === lo ? 13 : 24 - (v - lo) / (hi - lo) * 22).toFixed(2)).join(' ');
  return svgEl('svg', {viewBox: '0 0 100 26', preserveAspectRatio: 'none', class: 'spark ' + (values.at(-1) < values[0] ? 'down' : 'up'), 'aria-hidden': 'true'},
    svgEl('polyline', {points, fill: 'none', stroke: 'currentColor', 'stroke-width': '1.5', 'vector-effect': 'non-scaling-stroke'}));
}

function renderWatch() {
  const items = watch.items.filter(i => !removing.has(i.type_id));
  const rows = items.length ? items.map(row) : [el('p', {class: 'empty', text: 'Search above and add the items you want to follow.'})];
  keepFocus($('#watch'), () => $('#watch').replaceChildren(...rows));
  $('#terminal').classList.toggle('none', !items.length);
  const opened = items.find(i => i.type_id === openedId);
  if (!opened) $('#terminal').classList.remove('open');
  openItem(opened || items[0]);
}

// One row: 30 days as a line, units a day, the best sell price and the change since yesterday.
function row(item) {
  const button = el('button', {class: 'rowitem', 'data-key': 'watch' + item.type_id, 'data-type': item.type_id});
  button.onclick = () => { openItem(item); $('#terminal').classList.add('open'); if (!$('#watch').offsetParent) window.scrollTo(0, 0); };
  fillRow(button, item);
  freshen(item);
  return button;
}
// Filled in place: a click on a row whose price arrives at that moment still counts.
function fillRow(button, item) {
  const {data, error} = quotes.get(item.type_id) || {}, a = data && data.analysis;
  const second = a ? units(a.volume) + ' / day' : data ? 'Not enough history' : error || 'Loading…';
  const bell = tabs.marketAlerts.hasAlert?.(item.type_id) ? '🔔 ' : '';
  button.replaceChildren(
    el('span', {}, el('b', {text: bell + item.name, title: item.name}), el('span', {class: 'muted small', text: second})),
    a ? spark(a.days) : el('span'),
    el('span', {class: 'n small'}, el('b', {text: data ? isk(data.best_sell) : ''}), data ? percentChange(data.changes['1']) : null));
}
function drawRows() {
  for (const button of $('#watch').querySelectorAll('.rowitem')) fillRow(button, watch.items.find(i => String(i.type_id) === button.dataset.type));
}

const LIVE_MS = 3 * 60000;  // the server itself asks EVE every 5 minutes
const FAILED_MS = 60000;  // ...and after a failure once a minute
function freshen(item) {
  const known = quotes.get(item.type_id), id = item.type_id;
  if (known && Date.now() - known.at < LIVE_MS) return;
  quotes.set(id, {...known, at: Date.now()});
  const wanted = () => ids(watch).includes(id);
  lookup('/api/watch/' + id, wanted)
    .then(data => quotes.set(id, {at: Date.now(), data}), e => quotes.set(id, {...quotes.get(id), at: Date.now() - LIVE_MS + FAILED_MS, error: e.message}))
    .then(() => { const button = $('#watch [data-type="' + id + '"]'); if (button) fillRow(button, item); });
}
function refreshWatch() { if (watch) watch.items.forEach(freshen); }

// An item the server asked to slow down for is asked for again, while it is still wanted.
const RETRY_MS = 10000, RETRIES = 6;
async function lookup(path, wanted) {
  for (let tries = 0; ; tries++) {
    try { return await api(path); }
    catch (e) { if (e.status !== 429 || tries === RETRIES || !wanted()) throw e; }
    await new Promise(done => setTimeout(done, RETRY_MS));
  }
}

function openItem(item) {
  openedId = item ? item.type_id : null;
  for (const button of $('#watch').querySelectorAll('.rowitem')) {
    const on = button.dataset.type === String(openedId);
    button.classList.toggle('on', on); button.setAttribute('aria-pressed', on);
  }
  if (item) tabs.market.showItem?.(item, watch); else $('#pricesFrom').textContent = '';
}
function follow(item) {
  return saveWatch(w => (ids(w).includes(item.type_id) ? null : {items: [...ids(w), item.type_id], window: w.window}))
    .then(() => { if (ids(watch).includes(item.type_id)) { openItem(item); $('#terminal').classList.add('open'); } });
}
function unfollow(id) {
  removing.add(id); renderWatch();
  return saveWatch(w => ({items: ids(w).filter(i => i !== id), window: w.window}))
    .finally(() => { removing.delete(id); renderWatch(); });
}

function initWatchlist() {
  $('#itemSearch').addEventListener('input', () => {
    clearTimeout(searchTimer);
    const asked = ++searchGen;
    searchTimer = setTimeout(async () => {
      const q = $('#itemSearch').value.trim(), box = $('#itemResults');
      if (q.length < 2) { box.classList.add('hidden'); return; }
      const {items} = await api('/api/items?q=' + encodeURIComponent(q)).catch(() => ({items: []}));
      // A slower answer for what was typed before must not replace the newer list.
      if (asked !== searchGen) return;
      box.textContent = '';
      for (const item of items) {
        const b = el('button', {text: item.name});
        b.onclick = () => {
          box.classList.add('hidden'); $('#itemSearch').value = '';
          follow(item);
        };
        box.append(b);
      }
      if (!items.length) box.append(el('div', {class: 'empty', style: 'padding:8px 10px', text: 'No market item found.'}));
      box.classList.remove('hidden');
    }, 250);
  });
  $('#allItems').onclick = () => $('#terminal').classList.remove('open');
  document.addEventListener('click', e => { if (!e.target.closest('#itemResults') && e.target.id !== 'itemSearch') $('#itemResults').classList.add('hidden'); });
}
