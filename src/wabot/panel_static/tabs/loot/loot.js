import { $ } from '/core/i18n.js';
import { api, el, isStale, isk, notice, viewApi, when } from '/core/dom.js';
export { initLoot, refreshLoot };

// Loot on Live ---------------------------------------------------------------------
// A pilot pastes the cargo hold from before and after the site; what grew is the loot.
// Saved runs belong to the account and nobody else sees them.

const MAX_PASTE = 25000;
const whole = n => Math.round(n).toLocaleString('en-US');
const fullIsk = n => whole(n) + ' ISK';
const icon = id => el('img', {class: 'looticon', src: 'https://images.evetech.net/types/' + id + '/icon?size=32', alt: '', loading: 'lazy', width: '24', height: '24'});
const itemCell = row => el('td', {translate: 'no'}, icon(row.type_id), document.createTextNode(row.name));

let mine = null;     // the last answer of /api/loot
let counted = null;  // {body, result} of the last count, what Save sends again
let openRun = null;  // the run whose items are shown
let askRemove = null;

function figure(label, value, hint) {
  return el('div', {class: 'kpi'}, el('div', {class: 'k', text: label}),
    el('div', {class: 'v', text: value === null ? '–' : isk(value), title: value === null ? '' : fullIsk(value)}),
    el('div', {class: 'h', text: hint || ''}));
}

function renderFigures() {
  const root = $('#lootFigures'), s = mine.summary;
  root.textContent = '';
  if (!s.runs) { root.append(el('p', {class: 'empty', text: 'No runs yet. Add your loot after a site to see what it is worth.'})); return; }
  root.append(
    figure('Typical loot', s.median, s.runs === 1 ? 'from 1 run' : 'median of ' + s.runs + ' runs'),
    figure('Best run', s.best.total, when(s.best.at)),
    figure('Last run', s.last.total, when(s.last.at)));
}

function renderMine() {
  const root = $('#lootMine'), s = mine.summary;
  root.textContent = '';
  if (!s.runs) return;
  root.append(el('p', {class: 'lootline', text: 'All runs together: ' + fullIsk(s.total) + ' · average ' + fullIsk(s.average)}));
  const runs = el('table', {class: 'loottab'}, el('tr', {}, el('th', {text: 'When'}), el('th', {class: 'n', text: 'Items'}), el('th', {class: 'n', text: 'Loot'}), el('th')));
  for (const run of mine.runs) {
    const remove = el('button', {type: 'button', class: 'btn secondary small', text: askRemove === run.id ? 'Yes, remove' : 'Remove', 'data-key': 'rm' + run.id});
    remove.onclick = ev => { ev.stopPropagation(); removeRun(run.id); };
    const row = el('tr', {class: 'run' + (openRun === run.id ? ' open' : ''), tabindex: '0', 'data-key': 'run' + run.id},
      el('td', {text: when(run.at)}), el('td', {class: 'n', text: String(run.items.length)}),
      el('td', {class: 'n isk', text: isk(run.total), title: fullIsk(run.total)}), el('td', {class: 'n'}, remove));
    const toggle = () => { openRun = openRun === run.id ? null : run.id; askRemove = null; renderMine(); };
    row.onclick = toggle;
    row.onkeydown = ev => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); toggle(); } };
    runs.append(row);
    if (openRun === run.id) {
      runs.append(el('tr', {class: 'rundetail'}, el('td', {colspan: '4'}, itemTable(run.items))));
    }
  }
  root.append(el('p', {class: 'label small', text: 'My runs'}), el('div', {class: 'lootscroll'}, runs));
  if (s.runs > mine.runs.length) root.append(el('p', {class: 'muted small', text: 'The newest ' + mine.runs.length + ' runs are listed. The figures count all ' + s.runs + '.'}));
  const drops = el('table', {class: 'loottab'}, el('tr', {}, el('th', {text: 'Item'}), el('th', {class: 'n', text: 'In runs'}), el('th', {class: 'n', text: 'Amount'}), el('th', {class: 'n', text: 'Value'})));
  for (const item of s.items) {
    drops.append(el('tr', {}, itemCell(item), el('td', {class: 'n', text: item.runs + ' / ' + s.runs}),
      el('td', {class: 'n', text: whole(item.amount)}), el('td', {class: 'n isk', text: isk(item.value), title: fullIsk(item.value)})));
  }
  root.append(el('p', {class: 'label small', text: 'What dropped'}), el('div', {class: 'lootscroll'}, drops));
}

function itemTable(items, prices) {
  const table = el('table', {class: 'loottab'}, el('tr', {}, el('th', {text: 'Item'}), el('th', {class: 'n', text: 'Amount'}),
    prices ? el('th', {class: 'n', text: 'Jita sell, each'}) : null, el('th', {class: 'n', text: 'Value'})));
  for (const item of items) {
    const name = itemCell(item);
    if (item.salvage) name.append(el('span', {class: 'loottag', text: 'salvage'}));
    const each = item.sell || item.buy;
    const price = el('td', {class: 'n', text: each ? whole(each) : 'no price'});
    if (item.priced) price.append(el('span', {class: 'loottag', text: item.priced === 'forge' ? 'The Forge sell' : 'buy price'}));
    table.append(el('tr', {}, name, el('td', {class: 'n', text: whole(item.amount)}),
      prices ? price : null,
      el('td', {class: 'n isk', text: isk(item.value), title: fullIsk(item.value)})));
  }
  return table;
}

const listed = rows => rows.map(r => r.name + ' ×' + whole(r.amount)).join(', ');

function renderResult() {
  const root = $('#lootResult');
  root.textContent = '';
  if (!counted) return;
  const r = counted.result;
  if (r.problems.length) {
    const box = el('div', {class: 'lootproblems'}, el('p', {text: r.ready ? 'These lines were left out:' : 'These lines could not be read:'}));
    for (const p of r.problems) {
      box.append(el('p', {class: 'small'}, el('b', {text: (p.side === 'before' ? 'Before' : 'After') + ', line ' + p.line + ': '}),
        el('code', {text: p.text, translate: 'no'}), document.createTextNode(' '), el('span', {text: p.why})));
    }
    if (!r.ready) {
      const skip = el('button', {type: 'button', class: 'btn secondary', text: 'Count without these lines'});
      skip.onclick = () => count(true);
      box.append(el('p', {class: 'small', text: 'Fix them in the boxes above and count again, or:'}), skip);
    } else box.append(el('p', {class: 'small', text: 'If one of them is an item you had before the site, the loot shows too much.'}));
    root.append(box);
  }
  if (!r.ready) return;
  if (!r.items.length) root.append(el('p', {class: 'empty', text: 'No loot found: nothing new is in the cargo after the site.'}));
  else root.append(el('div', {class: 'lootscroll'}, itemTable(r.items, true)));
  if (r.used.length) root.append(el('p', {class: 'muted small'}, el('span', {text: 'Left the cargo, not taken off the loot:'}), document.createTextNode(' ' + listed(r.used))));
  if (r.blueprints.length) root.append(el('p', {class: 'muted small'}, el('span', {text: 'Blueprints are not counted:'}), document.createTextNode(' ' + listed(r.blueprints))));
  if (r.unpriced.length) root.append(el('p', {class: 'muted small'}, el('span', {text: 'No price found, counted as 0 ISK:'}), document.createTextNode(' ' + r.unpriced.join(', '))));
  const other = r.items.filter(item => item.priced);
  if (other.length) root.append(el('p', {class: 'muted small'}, el('span', {text: 'No sell order in Jita, another price is used:'}), document.createTextNode(' ' + other.map(item => item.name).join(', '))));
  if (!r.items.length) return;
  root.append(el('div', {class: 'loottotal'}, el('span', {class: 'muted', text: other.length ? 'Loot' : 'Loot · Jita sell'}), el('b', {text: fullIsk(r.total_sell)}),
    el('span', {class: 'muted small', text: 'Jita buy: ' + fullIsk(r.total_buy)})));
  const save = el('button', {type: 'button', class: 'btn', id: 'lootSave', text: 'Save run'});
  save.onclick = saveRun;
  root.append(el('div', {class: 'lootacts'}, save, el('span', {class: 'muted small', text: 'Saved to your account. Only you see it.'})));
}

function pasted() {
  const body = {before: $('#lootBefore').value, after: $('#lootAfter').value};
  if (!body.after.trim()) { notice('Paste your cargo from after the site.', 'error'); return null; }
  if (Math.max(body.before.length, body.after.length) > MAX_PASTE) { notice('The pasted cargo is too long.', 'error'); return null; }
  return body;
}

let busy = false;
async function count(skip) {
  const body = pasted();
  if (!body || busy) return;
  if (skip) body.skip = true;
  busy = true; $('#lootCount').disabled = true;
  try {
    const result = await api('/api/loot/count', {method: 'POST', body});
    // The boxes changed while the count ran: its answer belongs to other cargo, so it is not shown.
    if (body.before !== $('#lootBefore').value || body.after !== $('#lootAfter').value) return;
    counted = {body, result}; renderResult();
  }
  catch (e) { notice(e.message, 'error'); }
  finally { busy = false; $('#lootCount').disabled = false; }
}

async function saveRun() {
  if (!counted || busy) return;
  busy = true; $('#lootSave').disabled = true;
  try {
    await api('/api/loot', {method: 'POST', body: counted.body});
    clearForm();
    notice('Run saved.');
    await refreshLoot();
  } catch (e) { notice(e.message, 'error'); if ($('#lootSave')) $('#lootSave').disabled = false; }
  finally { busy = false; }
}

async function removeRun(id) {
  if (askRemove !== id) { askRemove = id; renderMine(); return; }
  askRemove = null;
  try { await api('/api/loot/' + id, {method: 'DELETE'}); notice('Run removed.'); }
  catch (e) { notice(e.message, 'error'); }
  await refreshLoot();
}

function clearForm() {
  $('#lootBefore').value = ''; $('#lootAfter').value = '';
  counted = null; renderResult();
}

async function refreshLoot() {
  try { mine = await viewApi('/api/loot'); }
  catch (e) {
    if (isStale(e)) return;
    $('#lootFigures').textContent = ''; $('#lootMine').textContent = '';
    $('#lootFigures').append(el('p', {class: 'empty', text: e.message}));
    return;
  }
  renderFigures(); renderMine();
}

function toggle(button, box) {
  const show = $(box).classList.contains('hidden');
  $(box).classList.toggle('hidden', !show);
  $(button).setAttribute('aria-expanded', String(show));
}

function initLoot() {
  $('#lootAdd').onclick = () => { toggle('#lootAdd', '#lootForm'); if (!$('#lootForm').classList.contains('hidden')) $('#lootBefore').focus(); };
  $('#lootShow').onclick = () => toggle('#lootShow', '#lootMine');
  $('#lootCount').onclick = () => count(false);
  $('#lootClear').onclick = clearForm;
  // Another paste makes the shown count out of date: it goes, so Save never sends other cargo than was counted.
  for (const box of ['#lootBefore', '#lootAfter']) $(box).oninput = () => { if (counted) { counted = null; renderResult(); } };
}
