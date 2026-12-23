import { $, $$, NAMES, SYSTEMS, me, tr } from '/core/i18n.js';
import { api, dateLang, dateOnly, el, hm, isStale, isk, notice, now, pad, qp, stamp, viewApi, viewChanged } from '/core/dom.js';
import { canSee } from '/core/roles.js';
import { tabFailed, tabOk } from '/core/tab-errors.js';
import { bars, duration, img, kpi, perDay } from '/tabs/intel/intel.js';
export { initList762, refreshIntel, refreshList };

// 7.62 list: every pilot of the multibox forum, searchable.
const list = {pilots: [], at: 0, status: '', sort: 'owner', desc: false, shown: 200, posts: [], ids: {}, post: null};
const LIST_COLUMNS = [['name', 'Pilot'], ['status', 'Status'], ['peak', 'TZ (EVE)'], ['last_seen', 'Last seen'], ['owner', 'Owner / pack'], ['corp', 'Corporation'], ['ship', 'Ship']];
// EVE days (UTC calendar days), on the server's clock: seen at 23:50 is "1 day ago" ten minutes later.
function agoText(ts) {
  if (!ts) return '–';
  const d = Math.floor(now() / 86400) - Math.floor(ts / 86400);
  return d <= 0 ? 'today' : d === 1 ? '1 day ago' : d + ' days ago';
}
// "20–23 · 72%": the peak hours and the share of the killmails in them; the forum's peak has no share.
function peakText(peak, share) {
  return peak ? peak + (share !== null && share !== undefined ? ' · ' + share + '%' : '') : '';
}
async function refreshList() {
  if (Date.now() - list.at < 5 * 60000 && list.pilots.length) return;
  const data = await viewApi('/api/list762');
  list.pilots = data.pilots; list.at = Date.now(); list.hidden = data.hidden_packs || [];
  list.posts = (data.posts || []).map(post => {
    const m = post.title.match(/\((\d+) accounts?\)\s*$/);
    const head = post.text.split('**Pack list')[0];
    return {...post, owner: post.title.replace(/\s*\(\d+ accounts?\)\s*$/, ''), accounts: m ? +m[1] : null,
      status: !m ? '' : /^🚫/m.test(head) ? 'banned' : /^💤/m.test(head) ? 'inactive' : ''};
  }).sort((a, b) => (a.accounts !== null) - (b.accounts !== null) || (b.accounts || 0) - (a.accounts || 0) || a.title.localeCompare(b.title));
  // Keyed by pilot names: no prototype, so a pilot called "Constructor" is not Object's (audit 7, 7B-2).
  list.ids = Object.create(null);
  list.now = Object.create(null);
  for (const p of list.pilots) {
    if (p.id) list.ids[p.name.toLowerCase()] = p.id;
    if (p.now) list.now[p.name.toLowerCase()] = p.now;
  }
  // Owners' account numbers count the pilots added or moved on the site too.
  const perOwner = Object.create(null); for (const p of list.pilots) perOwner[p.owner] = (perOwner[p.owner] || 0) + 1;
  for (const post of list.posts) if (post.accounts !== null && perOwner[post.owner]) post.accounts = perOwner[post.owner];
  // Every pack of the owner banned (also when marked on the site): the post shows 🚫.
  for (const post of list.posts) {
    const own = list.pilots.filter(p => p.owner === post.owner);
    if (own.length && own.every(p => p.status === 'banned')) post.status = 'banned';
  }
  renderPosts();
  const owners = [...new Set(list.pilots.map(p => p.owner))].sort((a, b) => a.localeCompare(b));
  const select = $('#listOwner'), keep = select.value;
  select.textContent = '';
  select.append(el('option', {value: '', text: 'Every owner'}), ...owners.map(o => el('option', {value: o, text: o})));
  select.value = owners.includes(keep) ? keep : '';
  const past = data.history && data.history.done < data.history.corps ? data.history : null;
  $('#listSource').replaceChildren((data.fetched_at ? 'From the Discord forum, read ' + stamp(data.fetched_at) + ' EVE. The bot reads it again every 15 minutes.' : 'The bot has not read the forum yet. An admin sets it under Settings.')
    + (data.checked_at ? ' Killmails checked ' + stamp(data.checked_at) + ' EVE (every day).' : ''),
  ...(past ? [el('br'), el('span', {text: 'Peak history: ' + past.done + ' of ' + past.corps + ' corporations read (last 90 days) · ' + past.kills + ' killmails'})] : []));
  renderChanges(data.changes || []);
  renderList();
  showListView(list.view || 'list');
  if (me && canSee('roster')) refreshRosterNew().catch(() => {});
}
function renderChanges(changes) {
  const root = $('#listChangeRows'); root.textContent = '';
  $('#listViews button[data-view=changes]').textContent = 'Changes' + (changes.length ? ' · ' + changes.length : '');
  if (!changes.length) root.append(el('p', {class: 'muted small', text: 'No changes in the last 7 days.'}));
  for (const c of changes.slice(0, 50)) {
    root.append(el('div', {class: 'chg'}, el('span', {class: 't', text: dateOnly(c.at)}), el('span', {text: c.text || c.kind})));
  }
}
let rosterData = null;
// One 7.62 list change at a time (audit 7, 7B-3): a double click on Add, Undo or Ignore sent
// the second request after the first had already taken the character off the check list.
let rosterBusy = false;
async function rosterPost(body) {
  if (rosterBusy) return;
  rosterBusy = true;
  try {
    await refreshRosterNew(await api('/api/roster-new', {method: 'POST', body}));
    if (body.action !== 'check' && body.action !== 'auto') { list.at = 0; refreshList().catch(() => {}); }
  } catch (e) { notice(e.message, 'error'); } finally { rosterBusy = false; }
}
function rosterRow(c, packs) {
  // Packs of the character's corporation first; nothing is picked by guesswork.
  const value = pk => pk.owner + '|' + pk.pack, label = pk => pk.owner + ' · ' + pk.pack;
  const same = packs.filter(pk => pk.corp_id && pk.corp_id === c.corp_id);
  const rest = packs.filter(pk => !same.includes(pk));
  const select = el('select', {class: 'pick'});
  select.append(el('option', {value: '', text: 'Pick a pack…'}));
  if (same.length) select.append(el('optgroup', {label: c.corp || 'Same corporation'}, ...same.map(pk => el('option', {value: value(pk), text: label(pk)}))));
  select.append(el('optgroup', {label: same.length ? 'Other packs' : 'All packs'}, ...rest.map(pk => el('option', {value: value(pk), text: label(pk)}))));
  // An owner's next pack is not on the forum yet: "New pack…" names it (2026-12-04).
  select.append(el('option', {value: NEW_PACK, text: 'New pack…'}));
  const guess = packs.find(pk => pk.pack + ' (' + pk.owner + ')' === c.guess);
  // A possible new pack gets no suggestion: its guess is the owner's old pack.
  select.value = guess && !c.new_pack ? value(guess) : '';
  const owner = el('input', {list: 'rosterOwners', maxlength: '60', placeholder: 'Owner', value: guess ? guess.owner : ''});
  const name = el('input', {maxlength: '60', placeholder: 'New pack name'});
  const fresh = el('div', {class: 'newpack hidden'}, owner, name);
  const add = el('button', {class: 'btn', text: 'Add'});
  const ready = () => select.value === NEW_PACK ? !!(owner.value.trim() && name.value.trim()) : !!select.value;
  add.disabled = !ready();
  select.onchange = () => { fresh.classList.toggle('hidden', select.value !== NEW_PACK); add.disabled = !ready(); };
  owner.oninput = name.oninput = () => { add.disabled = !ready(); };
  add.onclick = () => {
    if (select.value === NEW_PACK) { rosterPost({action: 'new_pack', ids: [c.id], owner: owner.value.trim(), pack: name.value.trim()}); return; }
    const [who, ...tail] = select.value.split('|'); rosterPost({action: 'add', id: c.id, owner: who, pack: tail.join('|')});
  };
  const ignore = el('button', {class: 'btn secondary', text: 'Ignore'}); ignore.onclick = () => rosterPost({action: 'ignore', id: c.id});
  const marks = [];
  if (c.new_pack) marks.push(el('span', {class: 'tag', title: 'Attacks with other characters that are not on the list, not as an alt of a listed pack', text: 'New pack?'}));
  if (c.returned) marks.push(el('span', {class: 'tag', title: 'Taken back out of a pack on the site', text: 'Undone'}));
  return el('tr', {},
    el('td', {}, el('div', {class: 'who2'}, img('char', c.id, 64, 22), el('a', {href: 'https://zkillboard.com/character/' + encodeURIComponent(c.id) + '/', target: '_blank', rel: 'noopener noreferrer', text: c.name || c.id}), ...marks)),
    el('td', {text: c.corp || '–'}),
    el('td', {title: c.analysed ? 'From its last ' + c.analysed + ' killmails' + (c.also && c.also.length ? ' · also ' + c.also.join(', ') : '') : 'Not analysed yet'},
      el('div', {text: c.ship ? c.ship + (c.also && c.also.length ? ' +' + c.also.length : '') : '–'}),
      c.peak ? el('div', {class: 'sub' + (c.peak_fits ? '' : ' bad'), text: 'TZ ' + peakText(c.peak, c.peak_share) + (c.pack_peak ? (c.peak_fits ? ' · fits pack ' : ' · pack plays ') + peakText(c.pack_peak, c.pack_peak_share) : '')}) : ''),
    el('td', {class: 'nw', title: 'Killmails with the pack in its ship / with the pack / all'}, el('b', {text: String(c.same || 0)}), el('span', {class: 'sub', text: ' / ' + (c.together || 0) + ' / ' + (c.kills || 0)})),
    el('td', {class: 'nw', text: agoText(c.last_seen)}),
    el('td', {}, select, fresh), el('td', {}, el('div', {class: 'row', style: 'gap:6px;flex-wrap:nowrap'}, add, ignore)));
}
const NEW_PACK = 'new-pack';  // every pack's value is "owner|pack": this one has no "|"
// Possible new packs: the characters that attack together, one box per group (2026-12-04).
function renderNewPacks(fresh, packs, owners) {
  const lists = $('#rosterOwners'); lists.textContent = '';
  lists.append(...owners.map(o => el('option', {value: o})));
  const groups = new Map();
  for (const c of fresh) { const key = c.group || c.id; if (!groups.has(key)) groups.set(key, []); groups.get(key).push(c); }
  $('#rosterPacksCard').classList.toggle('hidden', !groups.size);
  // Separate text nodes: groups and characters are translated on their own.
  $('#rosterPacksLabel').replaceChildren('Possible new packs · ' + groups.size, ' · ', fresh.length === 1 ? '1 character' : fresh.length + ' characters');
  const root = $('#rosterPacks'); root.textContent = '';
  for (const members of groups.values()) {
    const corps = [...new Set(members.map(c => c.corp).filter(Boolean))].join(', ');
    const guess = packs.find(pk => members.some(c => pk.pack + ' (' + pk.owner + ')' === c.guess));
    const owner = el('input', {list: 'rosterOwners', maxlength: '60', placeholder: 'Owner', value: guess ? guess.owner : ''});
    const name = el('input', {maxlength: '60', placeholder: 'New pack name'});
    const add = el('button', {class: 'btn', text: 'Add as new pack'});
    const ready = () => { add.disabled = !(owner.value.trim() && name.value.trim()); };
    owner.oninput = name.oninput = ready; ready();
    add.onclick = () => rosterPost({action: 'new_pack', ids: members.map(c => c.id), owner: owner.value.trim(), pack: name.value.trim()});
    const ignore = el('button', {class: 'btn secondary', text: 'Ignore all'});
    ignore.onclick = () => rosterPost({action: 'ignore_many', ids: members.map(c => c.id)});
    const table = el('table', {class: 'plist'}, el('tr', {}, ...['Character', 'Corporation', 'Flies · TZ', 'With pack', 'Last seen', 'Pack', ''].map(t => el('th', {text: t}))));
    members.forEach(c => table.append(rosterRow(c, packs)));
    root.append(el('div', {class: 'npack'},
      el('div', {}, el('b', {text: members.length === 1 ? '1 character' : members.length + ' characters'}),
        // Separate text nodes: each part is translated on its own.
        el('span', {class: 'muted small'}, corps ? ' · ' + corps : null, guess ? ' · ' : null, guess ? 'sometimes with ' + guess.owner + ' · ' + guess.pack : null)),
      el('div', {class: 'row', style: 'margin:8px 0;gap:8px;flex-wrap:wrap'}, owner, name, add, ignore),
      el('div', {style: 'overflow-x:auto'}, table)));
  }
}
async function refreshRosterNew(data) {
  data = rosterData = data || await api('/api/roster-new');
  const state = data.running_since ? 'Checking now, started ' + hm(data.running_since) + ' EVE (a full check can take 10-20 minutes)'
    : data.error ? 'Last check failed: ' + data.error
    : data.checked_at ? 'Last check ' + stamp(data.checked_at) + ' EVE' : 'Not checked yet. The first check runs after 12:00 UTC.';
  const asked = !data.running_since && data.requested_at && data.requested_at > (data.checked_at || 0);
  const run = data.last_run || {};
  const analysed = run.profiles || run.profiles_waiting ? ' · ' + (run.profiles || 0) + " characters' killmails read this check" + (run.profiles_waiting ? ', ' + run.profiles_waiting + ' wait for the next check' : '') : '';
  // Separate text nodes: each part is translated on its own (audit 4, F-3).
  $('#rosterState').replaceChildren(...[asked ? 'Check asked, the bot starts it within 5 minutes. Before that: ' : '', state, analysed].filter(Boolean));
  $('#rosterIntro').textContent = 'Every day the bot reads the killmails of the packs\' corporations and counts how often a character that is not on the list attacks together with a pack, in the same ship as the pack. '
    + (data.auto_kills || 5) + ' or more such killmails: added to that pack automatically. ' + (data.likely_kills || 2) + ' or more: a likely alt for you to confirm. For those characters and the ones already added it then reads their own last 100 killmails: the ships they fly and the hours they play. Nothing is written to the forum.';
  $('#rosterAuto').checked = data.auto_on !== false;
  const all = data.new || [], fresh = all.filter(c => c.new_pack), likely = all.filter(c => c.likely && !c.new_pack), other = all.filter(c => !c.likely && !c.new_pack), auto = data.auto || [], packs = data.packs || [];
  renderNewPacks(fresh, packs, data.owners || []);
  const waiting = likely.length + fresh.length;  // characters, not groups: the tab says "characters"
  $('#listViews button[data-view=new]').textContent = 'New characters' + (waiting ? ' · ' + waiting : '');
  const head = () => el('tr', {}, ...['Character', 'Corporation', 'Flies · TZ', 'With pack', 'Last seen', 'Pack', ''].map(t => el('th', {text: t})));
  $('#rosterLikelyLabel').textContent = 'Likely alts · ' + likely.length;
  const table = $('#rosterNew'); table.textContent = ''; table.append(head());
  likely.forEach(c => table.append(rosterRow(c, packs)));
  if (!likely.length) table.append(el('tr', {}, el('td', {colspan: 7, class: 'muted', text: 'Nobody waiting.'})));
  $('#rosterAddAll').disabled = $('#rosterIgnoreLikely').disabled = !likely.length;
  $('#rosterAutoLabel').textContent = 'Added automatically · ' + auto.length;
  const autoTable = $('#rosterAutoRows'); autoTable.textContent = '';
  autoTable.append(el('tr', {}, ...['Character', 'Corporation', 'Pack', 'Killmails together', 'Added', ''].map(t => el('th', {text: t}))));
  for (const c of auto) {
    const remove = el('button', {class: 'btn secondary', text: 'Remove'}); remove.onclick = () => rosterPost({action: 'ignore', id: c.id});
    const undo = el('button', {class: 'btn secondary', text: 'Undo'}); undo.onclick = () => rosterPost({action: 'undo', id: c.id});
    autoTable.append(el('tr', {},
      el('td', {}, el('div', {class: 'who2'}, img('char', c.id, 64, 22), el('a', {href: 'https://zkillboard.com/character/' + encodeURIComponent(c.id) + '/', target: '_blank', rel: 'noopener noreferrer', text: c.name || c.id}))),
      el('td', {text: c.corp || '–'}), el('td', {text: c.owner + ' · ' + c.pack}), el('td', {text: String(c.kills || 0)}),
      el('td', {class: 'nw', text: dateOnly(c.at)}), el('td', {}, el('div', {class: 'row', style: 'gap:6px;flex-wrap:nowrap'}, undo, remove))));
  }
  if (!auto.length) autoTable.append(el('tr', {}, el('td', {colspan: 6, class: 'muted', text: 'Nobody yet.'})));
  // Added by hand: a wrong pack is taken back with Undo (2026-12-04).
  const added = data.added || [];
  $('#rosterAddedLabel').textContent = 'Added on the site · ' + (data.added_total || added.length);
  const addedTable = $('#rosterAddedRows'); addedTable.textContent = '';
  addedTable.append(el('tr', {}, ...['Character', 'Corporation', 'Pack', 'Added', ''].map(t => el('th', {text: t}))));
  for (const c of added) {
    const undo = el('button', {class: 'btn secondary', text: 'Undo'}); undo.onclick = () => rosterPost({action: 'undo', id: c.id});
    addedTable.append(el('tr', {},
      el('td', {}, el('div', {class: 'who2'}, img('char', c.id, 64, 22), el('a', {href: 'https://zkillboard.com/character/' + encodeURIComponent(c.id) + '/', target: '_blank', rel: 'noopener noreferrer', text: c.name || c.id}))),
      el('td', {text: c.corp || '–'}), el('td', {text: c.owner + ' · ' + c.pack}),
      el('td', {class: 'nw', text: dateOnly(c.at)}), el('td', {}, undo)));
  }
  if (!added.length) addedTable.append(el('tr', {}, el('td', {colspan: 5, class: 'muted', text: 'Nobody yet.'})));
  renderCorpPacks(data.corps || [], data.owners || []);
  $('#rosterOtherLabel').textContent = 'Others in the same corporations · ' + other.length + (data.total > all.length ? ' of ' + (data.total - likely.length) : '');
  const otherTable = $('#rosterOther'); otherTable.textContent = ''; otherTable.append(head());
  other.forEach(c => otherTable.append(rosterRow(c, packs)));
  $('#rosterShowOther').disabled = $('#rosterIgnoreOther').disabled = !other.length;
}
// Whole corporations added as an owner's pack: the bot puts every character of it there.
function renderCorpPacks(corps, owners) {
  const select = $('#rosterCorpOwner'), keep = select.value;
  select.replaceChildren(el('option', {value: '', text: 'Owner'}), ...owners.map(o => el('option', {value: o, text: o})));
  select.value = owners.includes(keep) ? keep : '';
  const table = $('#rosterCorpRows'); table.textContent = '';
  table.append(el('tr', {}, ...['Pack', 'Owner', 'Corporation', ''].map(t => el('th', {text: t}))));
  for (const c of corps) {
    const remove = el('button', {class: 'btn secondary', text: 'Remove'}); remove.onclick = () => rosterPost({action: 'remove_corp', corp_id: String(c.corp_id)});
    table.append(el('tr', {}, el('td', {text: c.pack}), el('td', {text: c.owner}),
      el('td', {}, el('div', {class: 'who2'}, img('corp', c.corp_id, 64, 22), el('a', {href: 'https://zkillboard.com/corporation/' + encodeURIComponent(c.corp_id) + '/', target: '_blank', rel: 'noopener noreferrer', text: c.corp || String(c.corp_id)}))),
      el('td', {}, remove)));
  }
  if (!corps.length) table.append(el('tr', {}, el('td', {colspan: 4, class: 'muted', text: 'No corporations yet.'})));
}
function listMatches() {
  const words = $('#listSearch').value.toLowerCase().split(/\s+/).filter(Boolean);
  const owner = $('#listOwner').value;
  return list.pilots.filter(p => {
    if (list.status && p.status !== list.status) return false;
    if (owner && p.owner !== owner) return false;
    const hay = [p.name, p.now || '', p.owner, p.pack, p.corp, p.corp_now, p.ship, p.last_ship, ...(p.also || [])].join(' ').toLowerCase();
    return words.every(w => hay.includes(w));
  });
}
function renderList() {
  const rows = listMatches();
  const key = list.sort, dir = list.desc ? -1 : 1;
  rows.sort((a, b) => (key === 'last_seen' ? dir * ((a.last_seen || 0) - (b.last_seen || 0))
    : dir * String(a[key] || '').localeCompare(String(b[key] || ''))) || a.name.localeCompare(b.name));
  // Names ESI does not know are listed here but left out of the Killboard's and Settings' count.
  const unknown = list.pilots.filter(p => !p.id).length;
  $('#listCount').textContent = rows.length + ' of ' + list.pilots.length + ' pilots' + (unknown ? ' · ' + unknown + ' not found in EVE' : '');
  const table = $('#listTable'); table.textContent = '';
  const head = el('tr');
  for (const [k, label] of LIST_COLUMNS) {
    const th = el('th', {class: k === key ? 'on' : '', text: label + (k === key ? (list.desc ? ' ↓' : ' ↑') : '')});
    th.onclick = () => { list.desc = list.sort === k ? !list.desc : false; list.sort = k; renderList(); };
    // Sortable from the keyboard too: Tab to a column, Enter or Space sorts by it.
    th.tabIndex = 0;
    th.dataset.sort = k;
    if (k === key) th.setAttribute('aria-sort', list.desc ? 'descending' : 'ascending');
    th.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); th.onclick(); $(`#listTable th[data-sort="${k}"]`).focus(); } };
    head.append(th);
  }
  table.append(head);
  const ext = (href, text) => el('a', {href, target: '_blank', rel: 'noopener noreferrer', text, title: text});
  for (const p of rows.slice(0, list.shown)) {
    const also = p.also && p.also.length ? p.also : null;
    const own = ownerCell(p);
    // Class per column: phones lay each row out as a card (c-pilot, c-st, ...).
    table.append(el('tr', {},
      el('td', {class: 'c-pilot'}, el('div', {class: 'who2'}, img('char', p.id, 64, 26),
        p.id ? ext('https://zkillboard.com/character/' + encodeURIComponent(p.id) + '/', p.now || p.name) : el('span', {text: p.name, title: 'Not found in EVE'})),
        p.now ? el('div', {class: 'sub', text: 'was ' + p.name}) : null),
      el('td', {class: 'c-st nw st-' + p.status, text: STATUS_TEXT[p.status] || p.status}),
      el('td', {class: 'c-tz nw', text: peakText(p.peak, p.peak_share) || '–', title: p.peak ? (p.peak_from === 'pack' ? "From the pack's " + p.peak_kills + ' killmails' : p.peak_kills ? 'From ' + p.peak_kills + ' killmails' : 'From the forum') + (p.pack_peak && p.pack_peak !== p.peak ? ' · the pack: ' + peakText(p.pack_peak, p.pack_peak_share) : '') : ''}),
      el('td', {class: 'c-seen nw'}, p.kill ? el('a', {href: 'https://zkillboard.com/kill/' + encodeURIComponent(p.kill) + '/', target: '_blank', rel: 'noopener noreferrer', text: agoText(p.last_seen), title: p.last_ship || ''}) : el('span', {text: agoText(p.last_seen)})),
      own,
      el('td', {class: 'c-corp'}, el('div', {class: 'who2'}, img('corp', p.corp_id, 64, 22),
        p.corp_id ? ext('https://zkillboard.com/corporation/' + encodeURIComponent(p.corp_id) + '/', p.corp) : el('span', {text: p.corp})),
        p.left ? el('div', {class: 'sub'}, el('span', {text: 'now: ' + (p.corp_now || '?'), title: p.corp_now || ''}), el('span', {class: 'left', text: 'moved', title: 'Not in the corporation the forum names any more'})) : ''),
      el('td', {class: 'c-ship', title: also ? 'Also: ' + also.join(', ') : ''}, el('span', {text: p.ship || p.last_ship || '–'}), also ? el('span', {class: 'sub', text: ' +' + also.length}) : '')));
  }
  if (!rows.length) table.append(el('tr', {}, el('td', {colspan: LIST_COLUMNS.length, class: 'muted', text: list.pilots.length ? 'Nobody matches.' : 'No pilots yet.'})));
  $('#listMore').classList.toggle('hidden', rows.length <= list.shown);
}
function ownerCell(p) {
  // Two lines at most: owner, then pack and hunting area (three stacked lines made every row tall).
  const td = el('td', {class: 'c-own', style: 'cursor:pointer', title: (p.note ? p.note + ' · ' : '') + tr('Open the forum post')}, el('span', {class: 'own', text: p.owner}));
  if (p.pack || p.hunt_area) td.append(el('div', {class: 'sub opk'}, p.pack ? el('span', {class: 'pk', text: p.pack, title: p.pack}) : null,
    p.hunt_area ? el('span', {text: huntText(p, false), title: huntText(p, true)}) : null));
  td.onclick = () => openPost(list.posts.find(x => x.owner === p.owner), p.name);
  return td;
}
function renderPosts() {
  const q = $('#postSearch').value.trim().toLowerCase();
  const root = $('#postList'); root.textContent = '';
  const all = el('button', {class: list.post ? '' : 'active'}, el('span', {text: 'All pilots (table)'}), el('span', {class: 'cnt', text: String(list.pilots.length)}));
  all.onclick = () => openPost(null);
  root.append(all, el('div', {class: 'sep'}));
  let info = true;
  for (const post of list.posts || []) {
    if (q && !post.title.toLowerCase().includes(q) && !post.text.toLowerCase().includes(q)) continue;
    if (info && post.accounts !== null) { info = false; root.append(el('div', {class: 'sep'})); }
    const mark = post.status === 'banned' ? '🚫 ' : post.status === 'inactive' ? '💤 ' : '';
    const b = el('button', {class: list.post === post.id ? 'active' : ''},
      el('span', {text: mark + post.owner}), el('span', {class: 'cnt', text: post.accounts === null ? '' : String(post.accounts)}));
    b.onclick = () => openPost(post, q);
    root.append(b);
  }
}
const PACK_GROUP = /^(\s*[-•*]\s*\*\*[^*]+\*\*\s*\(\d+\)[^:]*):\s*(.+)$/;
function inlineMd(text) {
  const out = []; let last = 0;
  const re = /\*\*([^*]+)\*\*|<(https?:\/\/[^>\s]+)>|<#(\d+)>|(https?:\/\/[^\s<>]+)/g;
  let m;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(document.createTextNode(text.slice(last, m.index)));
    if (m[1] !== undefined) out.push(el('b', {text: m[1]}));
    else if (m[2] || m[4]) {
      const url = m[2] || m[4];
      out.push(el('a', {href: url, target: '_blank', rel: 'noopener noreferrer', text: url.includes('zkillboard.com') ? 'zKillboard ↗' : url}));
    } else {
      const post = (list.posts || []).find(p => p.id === m[3]);
      const span = el('span', {class: 'mention', text: '#' + (post ? post.owner : 'post')});
      if (post) span.onclick = () => openPost(post);
      out.push(span);
    }
    last = re.lastIndex;
  }
  if (last < text.length) out.push(document.createTextNode(text.slice(last)));
  return out;
}
// The forum's account states, as page words (audit 5, 5C-4); the class keeps the raw state.
const STATUS_TEXT = {active: 'Active', inactive: 'Inactive', banned: 'Banned'};
// Where a pack usually kills: its part of Pochven first, then the system (less important).
function huntText(p, long) {
  if (!p || !p.hunt_area) return '';
  const pct = n => p.hunt_kills ? Math.round(100 * n / p.hunt_kills) + '%' : '';
  if (!long) return '📍 ' + p.hunt_area + (p.hunt_system ? ' · ' + p.hunt_system : '');
  return 'Usually in ' + p.hunt_area + ' (' + pct(p.hunt_area_kills) + ' of ' + p.hunt_kills + ' killmails with the pack)'
    + (p.hunt_system ? ' · most kills in ' + p.hunt_system + ' (' + pct(p.hunt_system_kills) + ')' : '');
}

function pilotChip(name, hit, drag, mark) {
  const id = list.ids[name.toLowerCase()], now = (list.now || {})[name.toLowerCase()];
  const attrs = {class: 'pilot' + (hit ? ' hit' : '') + (drag ? ' drag' : '') + (mark ? ' site' : ''),
    // Each part translated on its own: glued together they matched no entry (audit 6, 6B-6).
    title: [mark, now ? 'Listed as ' + name : '', id ? 'Open on zKillboard' : 'Not found in EVE', drag ? 'drag to another pack' : ''].filter(Boolean).map(tr).join(' · ')};
  const chip = id
    ? el('a', {...attrs, href: 'https://zkillboard.com/character/' + encodeURIComponent(id) + '/', target: '_blank', rel: 'noopener noreferrer'}, img('char', id, 32, 20), el('span', {text: now || name}))
    : el('span', attrs, img('char', null, 32, 20), el('span', {text: name}));
  if (drag) {
    chip.draggable = true;
    chip.addEventListener('dragstart', e => { e.dataTransfer.setData('text/plain', name); e.dataTransfer.effectAllowed = 'move'; $('#postView').classList.add('dragging'); });
    chip.addEventListener('dragend', () => { $('#postView').classList.remove('dragging'); $$('.packbox.over').forEach(b => b.classList.remove('over')); });
  }
  return chip;
}
const PACK_HEAD = /^##\s*Pack\s+(.+?)\s*\(\d+ accounts?\)/;
async function movePilot(post, name, pack) {
  if (rosterBusy) return;
  rosterBusy = true;
  try {
    await api('/api/roster-new', {method: 'POST', body: {action: 'move', name, pack}});
    list.at = 0; await refreshList();
    openPost(list.posts.find(x => x.title === post.title) || null, name);
    notice(name + ' is now in pack ' + pack + '. The forum post stays as it is.', 'info');
  } catch (e) { if (!isStale(e)) notice(e.message, 'error'); } finally { rosterBusy = false; }
}
async function packView(post, body) {
  if (rosterBusy) return;
  rosterBusy = true;
  try {
    await api('/api/roster-new', {method: 'POST', body});
    list.at = 0; await refreshList();
    openPost(list.posts.find(x => x.title === post.title) || null);
  } catch (e) { if (!isStale(e)) notice(e.message, 'error'); } finally { rosterBusy = false; }
}
function openPost(post, highlight) {
  list.post = post ? post.id : null;
  $('#postView').classList.toggle('hidden', !post);
  $('#listCard').classList.toggle('hidden', !!post);
  $('#viewList').classList.remove('haspost');
  renderPosts();
  if (!post) return;
  const q = (highlight || '').toLowerCase();
  const view = $('#postView'); view.textContent = '';
  const back = el('button', {class: 'btn', text: tr('← All pilots')}); back.onclick = () => openPost(null);
  const body = el('div', {class: 'pv'});
  // Where every pilot of this owner is now (the forum, moved by hand, or added by the check).
  // The post is drawn like on the forum, with those pilots in their pack's ship group and
  // the account numbers counted again.
  const mine = list.pilots.filter(p => p.owner === post.owner);
  const byName = Object.create(null); mine.forEach(p => { byName[p.name.toLowerCase()] = p; });
  const perPack = Object.create(null); mine.forEach(p => { perPack[p.pack] = (perPack[p.pack] || 0) + 1; });
  const packNames = Object.keys(perPack);
  const canMove = !!me && canSee('roster') && packNames.length > 1;
  // Admins and editors (the 7.62 list right) remove empty packs from the site (2026-12-04).
  const canEdit = !!me && canSee('roster');
  const hidden = new Set((list.hidden || []).filter(k => k.startsWith(post.owner + '|')).map(k => k.slice(post.owner.length + 1)));
  const headings = new Set();
  const ownerBanned = mine.some(p => p.owner_banned);
  // What the pilots on the site say about a pack now (moved, added, banned, last seen),
  // so the post's descriptions follow the list instead of the forum text (2026-12-04).
  const most = values => {
    const count = {}; let best = '';
    for (const v of values) if (v) { count[v] = (count[v] || 0) + 1; if (!best || count[v] > count[best]) best = v; }
    return best;
  };
  const packFacts = name => {
    const rows = mine.filter(p => p.pack === name);
    const corp = most(rows.map(p => p.corp)), now = most(rows.map(p => p.corp_now));
    const seen = Math.max(0, ...rows.map(p => p.last_seen || 0));
    const status = rows.length && rows.every(p => p.status === 'banned') ? '🚫 banned' : rows.length && rows.every(p => p.status === 'inactive') ? '💤 inactive' : '';
    return {count: rows.length, corp, now: now && now !== corp ? now : '', peak: most(rows.map(p => peakText(p.pack_peak, p.pack_peak_share))), seen, status};
  };
  const packLine = name => {
    const f = packFacts(name);
    return [name + ': ' + f.count + ' accounts', f.corp, f.now ? 'now mostly in ' + f.now : '', f.peak ? 'peak ' + f.peak + ' EVE time' : '',
      f.seen ? 'last seen ' + agoText(f.seen) : '', f.status].filter(Boolean).join(', ');
  };
  const listed = new Set();
  let listEnd = null;
  const addSiteOnlyToList = () => {
    if (!listEnd) return;
    for (const name of packNames.filter(n => n && !listed.has(n) && !headings.has(n) && !(hidden.has(n) && !perPack[n]))) {
      listed.add(name);
      const line = el('div', {class: 'li'}, el('span', {text: packLine(name)}), el('span', {class: 'muted small', text: tr(' · only on the site')}));
      listEnd.after(line); listEnd = line;
    }
    listEnd = null;
  };
  const dropZone = (zone, target) => {
    if (!canMove) return;
    zone.addEventListener('dragover', e => { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; zone.classList.add('over'); });
    zone.addEventListener('dragleave', e => { if (!zone.contains(e.relatedTarget)) zone.classList.remove('over'); });
    zone.addEventListener('drop', e => {
      e.preventDefault(); zone.classList.remove('over');
      const name = e.dataTransfer.getData('text/plain'), p = byName[(name || '').toLowerCase()];
      if (p && p.pack !== target) movePilot(post, p.name, target);
    });
  };
  let first = null, box = body, pack = null, groups = [], headEl = null, headText = '', changed = 0;
  const chipFor = n => {
    const p = byName[n.toLowerCase()], hit = q && (n + ' ' + ((list.now || {})[n.toLowerCase()] || '')).toLowerCase().includes(q);
    const mark = !p ? '' : p.added === 'auto' ? 'Added automatically' : p.added ? 'Added from the daily check' : p.moved_from ? 'Moved here from ' + p.moved_from : '';
    if (mark) changed++;
    const c = pilotChip(n, hit, canMove && !!p, mark); if (hit && !first) first = c; return c;
  };
  const closePack = () => {
    if (pack === null) return;
    // Pilots that are in this pack on the site but not in the forum text under it:
    // into the group of their ship, or a new group like the forum would have.
    const shown = new Set(groups.flatMap(g => g.names.map(n => n.toLowerCase())));
    for (const p of mine.filter(x => x.pack === pack && !shown.has(x.name.toLowerCase()))) {
      const ship = p.ship || p.last_ship || '';
      let g = groups.find(x => x.ship.toLowerCase() === ship.toLowerCase() && (ship || x.made));
      if (!g) {
        g = {ship, made: true, header: '**' + (ship || 'Ship not seen yet') + '** (0)', names: [], label: el('span'), chips: el('div', {class: 'names'})};
        g.node = el('div', {}, el('div', {class: 'li'}, g.label), g.chips);
        box.append(g.node); groups.push(g);
      }
      g.names.push(p.name);
    }
    let total = 0;
    for (const g of groups) {
      total += g.names.length;
      g.node.classList.toggle('hidden', !g.names.length);
      g.label.textContent = '';
      g.label.append(...inlineMd(g.header.replace(/\(\d+\)/, '(' + g.names.length + ')')));
      g.chips.textContent = ''; g.chips.append(...g.names.map(chipFor));
    }
    headEl.textContent = '';
    headEl.append(...inlineMd(headText.replace(/\(\d+ accounts?\)/, '(' + total + ' accounts)')));
    const rows = mine.filter(x => x.pack === pack);
    if (total && canEdit) {
      // Admins and editors mark a pack banned on the site (2026-12-04); the forum stays.
      const here = rows.some(x => x.banned_here), target = pack;
      if (here) headEl.append(el('span', {class: 'tag', title: tr('Marked banned on the site'), text: tr('🚫 Banned')}));
      // A banned player's packs are switched with the player's button at the top.
      if (!ownerBanned && (here || !rows.every(x => x.status === 'banned'))) {
        const ban = el('button', {class: 'btn secondary rm', text: tr(here ? 'Not banned' : 'Mark banned'), title: tr('Only on the site. The forum post stays as it is.')});
        ban.onclick = () => packView(post, {action: here ? 'unban_pack' : 'ban_pack', owner: post.owner, pack: target});
        headEl.append(ban);
      }
    }
    if (!total && canEdit) {
      const target = pack, rm = el('button', {class: 'btn secondary rm', text: tr('Remove empty pack'), title: tr('Hides it on the site. The forum post stays as it is.')});
      rm.onclick = () => packView(post, {action: 'hide_pack', owner: post.owner, pack: target});
      headEl.append(rm);
    }
  };
  for (const raw of post.text.split('\n')) {
    let line = raw.trimEnd();
    const group = line.match(PACK_GROUP);
    const head = line.match(PACK_HEAD);
    if (head) {
      addSiteOnlyToList();
      closePack();
      pack = head[1].trim(); groups = []; headings.add(pack);
      box = el('div', {class: 'packbox'});
      dropZone(box, pack);
      // A removed empty pack is drawn off the page (its lines still go into the box).
      if (!(hidden.has(pack) && !perPack[pack])) body.append(box);
      headText = line.replace(/^##+\s+/, ''); headEl = el('h4');
      box.append(headEl);
      const where = huntText(mine.find(x => x.pack === pack && x.hunt_area), true);
      if (where) box.append(el('div', {class: 'muted small', text: '📍 ' + tr(where)}));
    } else if (group) {
      let names = group[2].split(',').map(x => x.trim()).filter(Boolean);
      if (pack === null) {
        box.append(el('div', {}, el('div', {class: 'li'}, el('span', {}, ...inlineMd(group[1].replace(/^\s*[-•*]\s*/, '')))), el('div', {class: 'names'}, ...names.map(chipFor))));
        continue;
      }
      // A pilot moved to another pack leaves this group.
      names = names.filter(n => !byName[n.toLowerCase()] || byName[n.toLowerCase()].pack === pack);
      const ship = (group[1].match(/\*\*([^*]+)\*\*/) || [])[1] || '';
      const g = {ship: ship.trim(), header: group[1].replace(/^\s*[-•*]\s*/, ''), names, label: el('span'), chips: el('div', {class: 'names'})};
      g.node = el('div', {}, el('div', {class: 'li'}, g.label), g.chips);
      box.append(g.node); groups.push(g);
    } else if (/^#\s/.test(line)) box.append(el('h3', {}, ...inlineMd(line.replace(/^#\s+/, ''))));
    else if (/^##+\s/.test(line)) { closePack(); pack = null; box = body; box.append(el('h4', {}, ...inlineMd(line.replace(/^##+\s+/, '')))); }
    else if (/^\s*[-•*]\s/.test(line)) {
      // "Pack list" lines above the packs: "- Name: 20 accounts, corporation, peak ..."
      const item = pack === null && mine.length ? line.match(/^(\s*[-•*]\s+)(.+?):\s*\d+ accounts?/) : null;
      if (item && hidden.has(item[2].trim()) && !perPack[item[2].trim()]) continue;
      if (item) listed.add(item[2].trim());
      // A pack with pilots on the site: its line is written from them.
      if (item && perPack[item[2].trim()]) line = item[1] + packLine(item[2].trim());
      const li = el('div', {class: 'li'}, el('span', {}, ...inlineMd(line.replace(/^\s*[-•*]\s+/, ''))));
      box.append(li);
      if (item) listEnd = li;
    }
    else if (!line.trim()) box.append(el('div', {class: 'gap'}));
    else if (/^[^#*\-•].*\(\d+ accounts?\)$/.test(line.trim())) continue;  // old thread renames
    else {
      if (pack === null && mine.length) line = line.replace(/Accounts:\s*\d+/, 'Accounts: ' + mine.length).replace(/Packs:\s*\d+/, 'Packs: ' + packNames.filter(Boolean).length);
      if (pack === null && mine.length && /^Favorite ships:/.test(line.trim())) {
        const ships = {};
        for (const p of mine) { const ship = p.ship || p.last_ship; if (ship) ships[ship] = (ships[ship] || 0) + 1; }
        const top = Object.entries(ships).sort((a, b) => b[1] - a[1]).slice(0, 8);
        if (top.length) line = 'Favorite ships: ' + top.map(([ship, n]) => n + '× ' + ship).join(', ');
      }
      box.append(el('p', {}, ...inlineMd(line)));
    }
  }
  addSiteOnlyToList();
  closePack();
  // Packs made on the site (an owner's next pack) are not on the forum yet: drawn after it.
  // A post with pack headings: every other pack is one made on the site, also when forum
  // pilots were dragged into it later (it vanished then, 2026-12-04). A post without them
  // lists its pilots already, so only packs of site-added pilots are drawn.
  const siteOnly = packNames.filter(n => n && !headings.has(n) && (headings.size || mine.every(p => p.pack !== n || p.added)));
  for (const name of siteOnly) {
    pack = name; groups = []; headings.add(name);
    box = el('div', {class: 'packbox'}); body.append(box); dropZone(box, name);
    headText = 'Pack ' + name + ' (' + perPack[name] + ' accounts)'; headEl = el('h4');
    const facts = packFacts(name), where = huntText(mine.find(x => x.pack === name && x.hunt_area), true);
    box.append(headEl, el('div', {class: 'muted small', text: tr('Only on the site: not in the forum post yet')}));
    if (where) box.append(el('div', {class: 'muted small', text: '📍 ' + tr(where)}));
    const about = [facts.corp, facts.now ? 'now mostly in ' + facts.now : '', facts.peak ? 'peak ' + facts.peak + ' EVE time' : '', facts.status].filter(Boolean);
    if (about.length) box.append(el('p', {text: about.join(' | ')}));
    closePack();
  }
  const gone = [...hidden].filter(n => !perPack[n]);
  if (gone.length && canEdit) {
    const show = el('button', {class: 'btn secondary', text: tr('Show removed packs · ' + gone.length)});
    show.onclick = () => packView(post, {action: 'show_pack', owner: post.owner});
    body.append(el('div', {class: 'row', style: 'margin-top:10px'}, show));
  }
  const source = 'From the Discord forum' + (changed ? ' · ' + changed + ' added or moved on the site (dotted)' : '') + (canMove ? ' · drag a pilot onto another pack to move it' : '');
  // The whole player banned on the site, every pack (2026-12-04).
  let banOwner = null;
  if (canEdit && mine.length) {
    banOwner = el('button', {class: 'btn secondary', text: tr(ownerBanned ? 'Player not banned' : 'Mark player banned'), title: tr('All packs of this player, only on the site. The forum post stays as it is.')});
    banOwner.onclick = () => packView(post, {action: ownerBanned ? 'unban_owner' : 'ban_owner', owner: post.owner});
  }
  // The owner on top, then one table per pack (2026-12-11); the forum post stays below, folded.
  let hitRow = null;
  const ownerStatus = ownerBanned || post.status === 'banned' ? 'banned' : post.status === 'inactive' ? 'inactive' : 'active';
  const lastSeen = Math.max(0, ...mine.map(p => p.last_seen || 0));
  const where = huntText(mine.find(x => x.hunt_area), false);
  const kpiBox = (value, label, cls) => el('div', {}, el('b', {class: cls || '', text: value}), el('span', {text: tr(label)}));
  const banner = el('div', {class: 'oban st-' + ownerStatus},
    el('div', {}, el('h2', {text: post.owner}),
      el('div', {class: 'muted small'}, el('span', {class: 'st-' + ownerStatus, text: tr(STATUS_TEXT[ownerStatus])}),
        el('span', {text: ' · ' + packNames.filter(Boolean).length + ' ' + tr('packs') + (where ? ' · ' + where : '')}))),
    el('div', {class: 'okpi'}, kpiBox(String(mine.length), 'pilots'),
      kpiBox(lastSeen ? agoText(lastSeen) : '–', 'last seen', lastSeen && Date.now() / 1000 - lastSeen < 7 * 86400 ? 'ok' : ''),
      kpiBox(most(mine.map(p => peakText(p.pack_peak, p.pack_peak_share))) || '–', 'peak EVE')));
  const packTables = el('div');
  for (const name of packNames.filter(Boolean)) {
    const rows = mine.filter(p => p.pack === name).sort((a, b) => (b.last_seen || 0) - (a.last_seen || 0));
    const f = packFacts(name), ship = most(rows.map(p => p.ship || p.last_ship));
    const table = el('table', {class: 'plist ptab'}, el('tr', {},
      ...['Pilot', 'Corporation', 'Ship', 'Peak', 'Last seen'].map((h, i) => el('th', {class: i === 1 || i === 2 ? 'hide-sm' : '', text: tr(h)}))));
    for (const p of rows) {
      const hit = q && (p.name + ' ' + (p.now || '')).toLowerCase().includes(q);
      const mark = p.added === 'auto' ? 'Added automatically' : p.added ? 'Added from the daily check' : p.moved_from ? 'Moved here from ' + p.moved_from : '';
      const tr2 = el('tr', {class: hit ? 'hit' : ''},
        el('td', {}, el('div', {class: 'who2'}, img('char', p.id, 64, 24),
          p.id ? el('a', {href: 'https://zkillboard.com/character/' + encodeURIComponent(p.id) + '/', target: '_blank', rel: 'noopener noreferrer', text: p.now || p.name}) : el('span', {text: p.name}),
          mark ? el('span', {class: 'tag', title: tr(mark), text: tr('site')}) : ''),
          p.now ? el('div', {class: 'sub', text: 'was ' + p.name}) : null),
        el('td', {class: 'hide-sm'}, el('span', {text: p.corp || '–'}), p.left ? el('span', {class: 'left', text: 'moved', title: 'now: ' + (p.corp_now || '?')}) : ''),
        el('td', {class: 'hide-sm', text: p.ship || p.last_ship || '–'}),
        el('td', {class: 'nw mono', text: peakText(p.peak, p.peak_share) || '–'}),
        el('td', {class: 'nw st-' + p.status}, p.kill ? el('a', {href: 'https://zkillboard.com/kill/' + encodeURIComponent(p.kill) + '/', target: '_blank', rel: 'noopener noreferrer', text: agoText(p.last_seen)}) : el('span', {text: agoText(p.last_seen)})));
      if (canMove) {
        tr2.draggable = true; tr2.classList.add('drag'); tr2.title = tr('drag to another pack');
        tr2.addEventListener('dragstart', e => { e.dataTransfer.setData('text/plain', p.name); e.dataTransfer.effectAllowed = 'move'; $('#postView').classList.add('dragging'); });
        tr2.addEventListener('dragend', () => { $('#postView').classList.remove('dragging'); $$('.packbox.over').forEach(b => b.classList.remove('over')); });
      }
      if (hit && !hitRow) hitRow = tr2;
      table.append(tr2);
    }
    const box = el('div', {class: 'packbox ppack'},
      el('div', {class: 'phead'}, ship && ship.toLowerCase() !== name.toLowerCase() ? el('span', {class: 'shiptag', text: ship}) : '', el('b', {text: name}),
        el('span', {class: 'muted small', text: [rows.length + ' ' + tr('accounts'), f.corp, f.status].filter(Boolean).join(' · ')})),
      el('div', {style: 'overflow-x:auto'}, table));
    dropZone(box, name);
    packTables.append(box);
  }
  const forum = el('details', {class: 'fpost'}, el('summary', {text: tr('Forum post') + (canEdit ? ' · ' + tr('pack buttons') : '')}), body);
  // A post with no pilots and no packs (a summary or the inactive list): no empty owner card,
  // and the post itself shown open.
  const empty = !mine.length && !packNames.some(Boolean);
  forum.open = empty;
  view.append(el('div', {class: 'row', style: 'justify-content:space-between;margin-bottom:12px;gap:12px;flex-wrap:wrap'}, back, banOwner, el('span', {class: 'muted small', text: tr(source)})),
    ...(empty ? [] : [banner]), packTables, forum);
  $('#viewList').classList.add('haspost');
  if (hitRow) hitRow.scrollIntoView({block: 'center'}); else view.scrollIntoView({block: 'start'});
}
function showListView(view) {
  if (view === 'new' && !(me && canSee('roster'))) view = 'list';
  list.view = view;
  $('#viewList').classList.toggle('hidden', view !== 'list');
  $('#viewChanges').classList.toggle('hidden', view !== 'changes');
  $('#viewNew').classList.toggle('hidden', view !== 'new');
  $$('#listViews button').forEach(b => b.classList.toggle('active', b.dataset.view === view));
}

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

function initList762() {
  $('#rosterCheck').onclick = () => rosterPost({action: 'check'});
  $('#rosterAuto').onchange = () => rosterPost({action: 'auto', on: $('#rosterAuto').checked});
  $('#rosterAddAll').onclick = () => rosterPost({action: 'add_many', ids: (rosterData.new || []).filter(c => c.likely).map(c => c.id)});
  $('#rosterIgnoreLikely').onclick = () => rosterPost({action: 'ignore_many', ids: (rosterData.new || []).filter(c => c.likely).map(c => c.id)});
  $('#rosterIgnoreOther').onclick = () => rosterPost({action: 'ignore_many', ids: (rosterData.new || []).filter(c => !c.likely).map(c => c.id)});
  $('#rosterShowOther').onclick = () => {
    const hidden = $('#rosterOther').classList.toggle('hidden');
    $('#rosterShowOther').textContent = hidden ? 'Show' : 'Hide';
  };
  $('#rosterCorpAdd').onclick = () => rosterPost({action: 'add_corp', owner: $('#rosterCorpOwner').value, pack: $('#rosterCorpPack').value.trim(), corp_id: $('#rosterCorpId').value.trim()});
  $('#postSearch').oninput = () => renderPosts();
  $$('#listViews button').forEach(b => b.onclick = () => showListView(b.dataset.view));
  $('#listSearch').oninput = () => { list.shown = 200; renderList(); };
  $('#listOwner').onchange = () => { list.shown = 200; renderList(); };
  $('#listMore').onclick = () => { list.shown += 300; renderList(); };
  $$('#listStatus button').forEach(b => b.onclick = () => {
    list.status = b.dataset.status; list.shown = 200;
    $$('#listStatus button').forEach(x => x.classList.toggle('active', x === b));
    renderList();
  });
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
