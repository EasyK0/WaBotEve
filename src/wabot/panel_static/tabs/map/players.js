import { $, me, sysName, tr } from '/core/i18n.js';
import { el, isStale, keepFocus, notice, now, viewApi, when } from '/core/dom.js';
import { applyAccess, canSee, openTab } from '/core/roles.js';
import { STATUS_ORDER, STATUS_WORDS, statusIcon } from '/core/player-status.js';
import { UI, map, saveUi } from '/tabs/map/map.js';
import { showOutside } from '/tabs/map/map-windows.js';
export {
  drawPlayers, findPlayer, initMapPlayers, playerNames, playersIn, playerRow, refreshPlayers, resetPlayers,
  systemPlayers
};

// Players on the map (2.13.0). The server decides who is in the answer; this file only draws
// it. An answer that takes a right away also takes the players off an open map at once.
const PLAYERS_EMPTY = {you: null, full: false, outage: null, players: []};
let shown = PLAYERS_EMPTY, version = '', filter = 'all';
// Rounds in a row without an answer, and when the last answer came.
const FAILS_SHOWN = 3;
let failed = 0, loaded = 0;

const inGame = p => p.status !== 'offline' && p.status !== 'nodata';
const byStatus = (a, b) => STATUS_ORDER.indexOf(a.status) - STATUS_ORDER.indexOf(b.status) || a.character.localeCompare(b.character);
const playersOn = () => (UI.mapPlayers === false ? [] : shown.players);
const playersIn = system => playersOn().filter(p => p.pochven && p.system === system).sort(byStatus);

function resetPlayers() { shown = PLAYERS_EMPTY; version = ''; filter = 'all'; failed = loaded = 0; map.draw(); drawPlayers(); if (map.sel) map.renderSide(); }
async function refreshPlayers() {
  let data;
  try { data = await viewApi('/api/players?since=' + version); }
  catch (e) {
    if (!isStale(e)) { if (e.status === 403) resetPlayers(); else if (++failed >= FAILS_SHOWN) drawPlayers(); }
    throw e;
  }
  const back = failed >= FAILS_SHOWN;
  failed = 0; loaded = now();
  if (data.same) { if (back) drawPlayers(); return; }
  shown = data; version = data.version;
  // FC was given or taken while this page is open: the Activity page comes or goes too.
  if (!me.preview && me.sees_everyone !== data.full) { me.sees_everyone = data.full; applyAccess(); }
  map.draw(); drawPlayers(); map.sideChanged('pilots');
}

// What a system's card shows about its players: a mark per status, a look and the second line.
function systemPlayers(system) {
  const here = playersIn(system);
  if (!here.length) return null;
  const marks = STATUS_ORDER.map(s => [s, here.filter(p => p.status === s).length]).filter(([, n]) => n);
  const live = marks.some(([s]) => ['online', 'idle', 'dnd'].includes(s));
  return {marks: marks.map(([s, n]) => el('span', {class: 'mark ' + s}, statusIcon(s, 13), String(n))),
    look: live ? 'live' : marks.some(([s]) => s === 'invisible') ? 'unseen' : 'away', count: here.length,
    line: here.length === 1 ? here[0].character : tr('{0} pilots').replace('{0}', here.length)};
}

// One line of a list. In a system's own window the system is left out and the status written.
function playerRow(p, inSystem) {
  const name = el('div', {}, el('b', {text: p.character, translate: 'no'}),
    p.player && p.player !== p.character ? el('span', {class: 'who2', text: ' (' + p.player + ')', translate: 'no'}) : null,
    el('small', {}, el('span', {text: p.ship || '–', translate: 'no'}), p.approved === false ? el('span', {class: 'todo', text: 'no Fleet map role'}) : null));
  const word = el('span', {class: 'ps-' + p.status, text: STATUS_WORDS[p.status]});
  const at = el('small', {text: when(p.at), title: 'Time of the last update'});
  const side = el('div', {class: 'r'}, inSystem ? word : el('span', {text: sysName(p.system) || '–', translate: 'no'}), at);
  if (!inSystem && !(p.status === 'online')) at.prepend(el('span', {class: 'ps-' + p.status, text: STATUS_WORDS[p.status]}), ' ');
  const row = el('div', {class: 'prow', 'data-key': p.id}, statusIcon(p.status), name, side);
  if (!inSystem && p.pochven) {
    row.classList.add('go'); row.tabIndex = 0; row.setAttribute('role', 'button');
    row.onclick = () => map.selectSystem(p.system, 'aim');
    row.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); row.onclick(); } };
  }
  return row;
}

function inviteText() {
  const button = text => { const b = el('button', {type: 'button', class: 'btn', text}); b.onclick = () => openTab('esi'); return b; };
  if (shown.you === 'login') return [el('h3', {text: 'Your EVE login has ended'}), el('p', {text: 'Log in with EVE again to be on the map and to see the other players.'}), button('Log in again')];
  if (shown.you === 'waiting') return [el('h3', {text: 'Waiting for the Fleet map role'}), el('p', {text: 'Your character is connected. When an admin or a moderator gives you the Fleet map role, you will see the other players here. Until then only you see yourself.'})];
  return [el('h3', {text: 'See who is on the map'}), el('p', {text: 'Connect an EVE character and share where you are. Players with the Fleet map role then see each other here.'}),
    button('Connect a character'), ...(canSee('kills') && canSee('mapnotes') ? [el('p', {class: 'muted', text: 'Kills, pings and notes work without it.'})] : [])];
}

function drawPlayers() {
  const all = [...shown.players].sort(byStatus), live = all.filter(inGame), off = all.filter(p => p.status === 'offline');
  const invite = shown.you && shown.you !== 'ok' && !shown.full;
  const list = $('#mapPlayers'), at = list.scrollTop, parts = [];
  const center = $('#mapInvite'), big = invite && !map.sel && UI.inviteOff !== shown.you;
  // A phone has no room for the invitation on the map: there it is always in the list.
  if (invite) parts.push(el('div', {class: 'invite' + (big ? ' onphone' : '')}, ...inviteText()));
  if (big && !all.length) parts.push(el('p', {class: 'empty offphone', text: 'No players to show yet.'}));
  let rows = all;
  if (shown.full || shown.you === 'ok') {
    // Without the full view the offline ones are only the viewer's own: no list of them.
    const lists = [['all', 'All {0}', all], ['live', 'In game {0}', live], ...(shown.full ? [['off', 'Offline {0}', off]] : []), ['mine', 'My characters {0}', all.filter(p => p.you)]];
    const open = lists.find(([key]) => key === filter) || lists[0];
    rows = open[2];
    parts.push(el('div', {class: 'chips'}, ...lists.map(list => {
      const b = el('button', {type: 'button', class: list === open ? 'active' : '', 'aria-pressed': String(list === open), text: tr(list[1]).replace('{0}', list[2].length)});
      b.onclick = () => { filter = list[0]; drawPlayers(); };
      return b;
    })));
  }
  parts.push(...rows.map(p => playerRow(p)));
  if (shown.you && !rows.length && !invite) parts.push(el('p', {class: 'empty', text: 'Nobody here.'}));
  keepFocus(list, () => list.replaceChildren(...parts)); list.scrollTop = at;

  const out = all.filter(p => !p.pochven && p.system);
  keepFocus($('#mapOutside'), () => $('#mapOutside').replaceChildren(...out.map(p => playerRow(p))));
  $('#mapOutCount').textContent = out.length;
  showOutside(out.length > 0);

  center.classList.toggle('hidden', !big);
  if (invite) {
    const close = el('button', {type: 'button', class: 'mwx', 'aria-label': 'Close', title: 'Close', text: '×'});
    close.onclick = () => { UI.inviteOff = shown.you; saveUi(); drawPlayers(); };
    keepFocus(center, () => center.replaceChildren(close, ...inviteText()));
  }
  const outage = $('#mapOutage');
  outage.classList.toggle('hidden', !shown.outage && failed < FAILS_SHOWN);
  if (failed >= FAILS_SHOWN) outage.replaceChildren(el('b', {text: 'The players cannot be loaded right now.'}), ' ',
    loaded ? el('span', {text: tr('You see the state from {0}.').replace('{0}', when(loaded))}) : '');
  else if (shown.outage) outage.replaceChildren(el('b', {text: 'EVE is not sending data.'}), ' ',
    el('span', {text: tr('You see the state from {0}. Nobody was marked offline because of this.').replace('{0}', when(shown.outage))}));
  const legend = STATUS_ORDER.map(s => [s, all.filter(p => p.status === s).length]).filter(([, n], i) => n || i < (shown.full ? 5 : 3));
  $('#mapLegendPlayers').replaceChildren(...(shown.players.length ? legend.map(([s, n]) => el('span', {}, statusIcon(s), el('span', {text: STATUS_WORDS[s]}), ' ' + n)) : []));
  map.fillNames();
}

const playerNames = () => shown.players.flatMap(p => (p.player && p.player !== p.character ? [p.character, p.player] : [p.character]));
// The find box: true when it was a player's name.
function findPlayer(text) {
  const name = text.toLowerCase(), has = test => shown.players.find(p => test(p.character.toLowerCase()) || test((p.player || '').toLowerCase()));
  const p = has(n => n === name) || has(n => n.startsWith(name));
  if (!p) return false;
  if (p.pochven) map.selectSystem(p.system, 'aim');
  else notice(tr('{0} is outside Pochven: {1}').replace('{0}', () => p.character).replace('{1}', () => sysName(p.system) || '–'));
  return true;
}

function initMapPlayers() { drawPlayers(); }
