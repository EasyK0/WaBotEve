import { $, me, sysName, tr } from '/core/i18n.js';
import { dateOnly, el, keepFocus, now, viewApi, when } from '/core/dom.js';
import { learnMine, statusIcon } from '/core/player-status.js';
export { initActivity, refreshActivity, resetActivity };

// Activity (2.13.0): who plays, who only looks. For admins and FCs; the server refuses others.
let data = null, asked = 0, onlyCheck = false, sortBy = 'reasons', down = true;
const DAY = 86400;

function resetActivity() {
  data = null; asked = 0; onlyCheck = false; $('#activityFind').value = '';
  for (const id of ['#activityTable', '#activityCounts', '#activityFilter']) $(id).textContent = '';
}
async function refreshActivity() {
  if (data && now() - asked < 30) return;
  try { data = await viewApi('/api/activity'); asked = now(); }
  catch (e) {
    // FC was just taken: the page closes and everybody leaves the map here too.
    if (e.status !== 403) throw e;
    learnMine({status: me.status, sees_everyone: false}, me.status);
    return;
  }
  renderActivity();
}

const ago = ts => {
  const days = Math.floor((now() - ts) / DAY);
  if (days < 61) return tr(days === 1 ? '{0} day' : '{0} days').replace('{0}', days);
  return days < 730 ? tr('{0} months').replace('{0}', Math.floor(days / 30.4)) : tr('{0} years').replace('{0}', Math.floor(days / 365));
};
const hours = seconds => tr('{0} h').replace('{0}', seconds < 36000 ? Math.round(seconds / 360) / 10 : Math.round(seconds / 3600));
const REASONS = {
  watching: r => tr('Opens the map but does not play ({0} of the last 7 days)').replace('{0}', r.n),
  no_login: r => r.n ? tr('No login to EVE for {0} days').replace('{0}', r.n) : tr('No login to EVE seen yet'),
  same_system: r => tr('{2} never left {0} since connecting ({1})').replace('{0}', () => sysName(r.system)).replace('{1}', tr('{0} days, {1} h in game').replace('{0}', r.n).replace('{1}', r.h)).replace('{2}', () => r.who),
  young: r => tr('{0} is only {1} days old').replace('{0}', () => r.who).replace('{1}', r.n),
  changed: r => tr('Added a character after getting the Fleet map: {0}').replace('{0}', () => r.who),
  foreign: r => tr('{0} is not in our corporations or alliances').replace('{0}', () => r.who),
};
const COLUMNS = [
  ['character', 'Player', r => r.character.toLowerCase()], ['reasons', 'To check', r => r.reasons.length],
  ['last_login', 'Last login', r => r.last_login || 0], ['online7', 'In game, 7 days', r => r.online7],
  ['system', 'Last place', r => r.system], ['opens', 'Opened the map', r => r.opens], ['born', 'Character age', r => r.born ? -r.born : -Infinity],
];

function activityRow(r, most) {
  const cell = (label, ...kids) => el('td', {'data-label': tr(label)}, el('div', {}, ...kids));
  const small = (...kids) => el('small', {}, ...kids);
  const groups = [r.corporation, r.alliance].filter(Boolean).join(', ');
  const why = r.reasons.length ? el('ul', {class: 'why'}, ...r.reasons.map(x => el('li', {class: x.key === 'watching' ? 'hot' : '', text: (REASONS[x.key] || (() => x.key))(x)}))) : null;
  const gap = r.known ? null : small(statusIcon('warn', 14), ' ', el('span', {text: tr(r.needs_login ? 'No data since {0}, needs a new login' : 'No data since {0}').replace('{0}', when(r.data_at))}));
  return el('tr', {},
    cell('Player', el('b', {text: r.character, translate: 'no'}), r.approved ? '' : el('span', {class: 'todo', text: 'no Fleet map role'}),
      small(el('span', {text: r.player + (groups ? '. ' + groups : ''), translate: 'no'})),
      r.others.length ? small(el('span', {text: 'Also'}), ' ', el('span', {text: r.others.join(', '), translate: 'no'})) : null),
    cell('To check', why || (gap ? '' : el('span', {class: 'muted', text: '–'})), gap),
    cell('Last login', el('span', {text: r.playing ? 'In game now' : r.last_login ? when(r.last_login) : 'No data'})),
    cell('In game, 7 days', r.known || r.online7 ? hours(r.online7) : el('span', {text: 'No data'}), el('span', {class: 'hbar'}, el('i', {style: 'width:' + (r.online7 / most * 100).toFixed(0) + '%'})), small(tr('{0} in 30 days').replace('{0}', hours(r.online30)))),
    cell('Last place', el('span', {text: sysName(r.system) || '–', translate: 'no'}), small(el('span', {text: r.ship || '–', translate: 'no'}))),
    cell('Opened the map', tr(r.opens === 1 ? '{0} time' : '{0} times').replace('{0}', r.opens), r.opened ? small(tr('last {0}').replace('{0}', when(r.opened))) : null),
    cell('Character age', r.born ? ago(r.born) : '–', small(tr('connected {0}').replace('{0}', dateOnly(r.connected)))));
}
function renderActivity() {
  if (!data) return;
  const words = {connected: 'connected', playing: 'in game now', active: 'active in 7 days', quiet: 'inactive over 7 days', waiting: 'no Fleet map role'};
  $('#activityCounts').replaceChildren(...Object.entries(words).map(([key, word]) => el('div', {}, el('b', {text: data.counts[key]}), el('span', {text: word}))));
  const suspects = data.rows.filter(r => r.reasons.length).length;
  keepFocus($('#activityFilter'), () => $('#activityFilter').replaceChildren(...[[false, 'Everyone'], [true, tr('To check {0}').replace('{0}', suspects)]].map(([value, text]) => {
    const b = el('button', {type: 'button', class: onlyCheck === value ? 'active' : '', 'aria-pressed': String(onlyCheck === value), text});
    b.onclick = () => { onlyCheck = value; renderActivity(); };
    return b;
  })));
  $('#activityOutage').classList.toggle('hidden', !data.outage);
  if (data.outage) $('#activityOutage').textContent = tr('EVE is not sending data since {0}. Missing hours do not count as inactivity.').replace('{0}', when(data.outage));
  const wanted = $('#activityFind').value.trim().toLowerCase(), value = COLUMNS.find(c => c[0] === sortBy)[2];
  const rows = data.rows.filter(r => (!onlyCheck || r.reasons.length) && (!wanted || [r.character, r.player, r.account, r.corporation, r.alliance, ...r.others].join('\n').toLowerCase().includes(wanted)));
  rows.sort((a, b) => { const x = value(a), y = value(b); return (x < y ? -1 : x > y ? 1 : 0) * (down ? -1 : 1) || a.character.localeCompare(b.character); });
  const most = Math.max(1, ...data.rows.map(r => r.online7));
  const head = el('tr', {}, ...COLUMNS.map(([key, text]) => {
    const b = el('button', {type: 'button', class: 'sort' + (key === sortBy ? ' on' : ''), text});
    b.onclick = () => { if (sortBy === key) down = !down; else { sortBy = key; down = key !== 'character' && key !== 'system'; } renderActivity(); };
    return el('th', {'aria-sort': key !== sortBy ? 'none' : down ? 'descending' : 'ascending'}, b, key === sortBy ? el('span', {text: down ? ' ↓' : ' ↑', 'aria-hidden': 'true'}) : null);
  }));
  keepFocus($('#activityTable'), () => $('#activityTable').replaceChildren(head, ...rows.map(r => activityRow(r, most)), ...(rows.length ? [] : [el('tr', {}, el('td', {colspan: '7', class: 'empty', text: data.rows.length ? 'Nobody matches.' : 'Nobody has connected a character yet.'}))])));
}
function initActivity() { $('#activityFind').oninput = renderActivity; }
