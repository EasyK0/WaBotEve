import { me, sysName, tab, tr } from '/core/i18n.js';
import { api, el, isStale, isk, notice, now, viewApi } from '/core/dom.js';
import { canSee, openTab } from '/core/roles.js';
import { statusIcon } from '/core/player-status.js';
import { groupText, killName, systemName } from '/tabs/intel/intel.js';
import { tabs } from '/core/tabs.js';
import { chat, roomAllowed } from '/tabs/chat/chat.js';
import { sounds } from '/tabs/chat/sounds.js';
import { bodyWithMentions } from '/tabs/chat/pings.js';
import { renderChat } from '/tabs/chat/chat-view.js';
import { UI, map, saveUi } from '/tabs/map/map.js';
import { renderShowMenu } from '/tabs/map/map-windows.js';
export { mkAllowed, mkBySystem, mkChatCard, mkMark, mkOptions, mkRefresh, mkSysCard, mkToggle };

// Kills on the Pochven map (1.29.0): the Killboard's zKillboard feed drawn on the systems, a
// card in the System window and "Share" into the map chat (and so to Discord). Off in the
// Show menu or with K; each browser keeps its own choice, like the chat sounds.
// A gang is 3+ kills within 10 minutes or 8+ pilots on one kill (panel_data.kill_share too).
const MK_GANG_KILLS = 3, MK_GANG_WINDOW = 10 * 60, MK_GANG_PILOTS = 8, MK_FADE = 15 * 60, MK_REFRESH = 30;
const MK_KEEP = [15, 30, 60];

function mkPrefs() {
  const p = UI.mapKills || {};
  return {on: p.on !== false, gangs: !!p.gangs, keep: MK_KEEP.includes(p.keep) ? p.keep : 60,
    pulse: p.pulse !== false, sound: !!p.sound, ours: !!p.ours};
}
function mkSet(change) {
  UI.mapKills = {...mkPrefs(), ...change}; saveUi();
  mkDraw(); renderShowMenu();
}
function mkAllowed() { return !!me && canSee('kills'); }
function mkToggle() { const on = !mkPrefs().on; mkSet({on}); if (on) mkRefresh(true).catch(() => {}); }

async function mkRefresh(force) {
  if (!mkAllowed() || !mkPrefs().on) { mkDraw(); return; }
  if (force || now() - map.kills.at >= MK_REFRESH) {
    map.kills.at = now();
    try { map.kills.data = await viewApi('/api/kills'); } catch (e) { if (!isStale(e)) map.kills.at = 0; return; }
  }
  mkDraw();  // a kill grows old between two loads
}

// The kills of each system in the chosen time, newest first.
function mkBySystem() {
  const p = mkPrefs(), out = {};
  if (!map.kills.data || !p.on || !mkAllowed()) return out;
  const names = map.kills.data.names || {};
  for (const kill of map.kills.data.kills) {
    if (!kill.time || now() - kill.time >= p.keep * 60 || (p.ours && kill.side)) continue;
    const name = systemName(kill, names);
    if (map.nodes[name]) (out[name] = out[name] || []).push(kill);
  }
  for (const [name, kills] of Object.entries(out)) {
    kills.sort((a, b) => b.time - a.time);
    const recent = kills.filter(k => kills[0].time - k.time < MK_GANG_WINDOW).length;
    const most = Math.max(...kills.map(k => k.attackers || 0));
    const s = {kills, last: kills[0].time, first: kills[kills.length - 1].time, most,
      gang: recent >= MK_GANG_KILLS || most >= MK_GANG_PILOTS, old: now() - kills[0].time >= MK_FADE};
    if (p.gangs && !s.gang) delete out[name]; else out[name] = s;
  }
  return out;
}
const mkAgo = ts => { const m = Math.floor((now() - ts) / 60); return m < 1 ? tr('now') : m + 'm'; };
const mkAge = ts => Math.max(1, Math.floor((now() - ts) / 60)) + 'm';  // before "ago"

function mkDraw() {
  if (!map.layout) return;
  const p = mkPrefs();
  let newGang = false;
  for (const [name, s] of Object.entries(mkBySystem())) {
    const key = name + ':' + s.kills[s.kills.length - 1].id;
    if (!s.gang || s.old || map.kills.pulsed.has(key)) continue;
    map.kills.pulsed.add(key);
    if (!map.kills.drawn) continue;  // only gangs that show up while the page is open
    newGang = true;
    if (p.pulse) { map.kills.pulsing.add(name); setTimeout(() => { map.kills.pulsing.delete(name); map.draw(); }, 5000); }
  }
  if (newGang && p.sound) sounds.beep(2);
  if (map.kills.data) map.kills.drawn = true;
  map.draw(); map.sideChanged('kills');
}
// The mark above a system's card.
function mkMark(s) {
  return el('span', {class: 'mark kill' + (s.gang ? ' gang' : '') + (s.old ? ' old' : '')}, statusIcon('kill', 17), String(s.kills.length));
}

// The kills' part of the Show menu (map-windows.js).
function mkOptions(check, pick) {
  if (!mkAllowed()) return [];
  const p = mkPrefs(), box = (text, key) => check(text, p[key], on => mkSet({[key]: on}));
  return [check('Kills on the map', p.on, on => { mkSet({on}); if (on) mkRefresh(true).catch(() => {}); }, 'K'),
    el('p', {class: 'mkh', text: 'Which kills'}), pick([['All kills', false], ['Only gangs', true]], p.gangs, gangs => mkSet({gangs})),
    el('p', {class: 'mkh', text: 'Keep on the map for'}), pick(MK_KEEP.map(m => [m + ' min', m]), p.keep, keep => mkSet({keep})),
    el('hr'), box('Short pulse when a gang shows up', 'pulse'), box('Sound for a gang', 'sound'), box('Hide our kills', 'ours'),
    el('p', {class: 'mknote', text: 'Gang: 3+ kills in 10 min or 8+ pilots on one kill. From zKillboard, about a minute late.'})];
}

// The card in the System window: numbers, a time line from the first kill to now, what the
// attackers fly and the kills themselves. A click on a kill opens it on the Killboard.
function mkSysCard(name) {
  const s = mkBySystem()[name];
  if (!s) return null;
  const names = map.kills.data.names || {}, keep = mkPrefs().keep;
  const seen = new Set(), ships = {}, groups = {};
  for (const kill of s.kills) (kill.party || []).forEach((a, i) => {
    const who = a.character || kill.id + ':' + i;
    if (seen.has(who)) return;
    seen.add(who);
    if (a.ship) ships[a.ship] = (ships[a.ship] || 0) + 1;
    const g = a.alliance || a.corporation;
    if (g) groups[g] = (groups[g] || 0) + 1;
  });
  const top = (counts, n) => Object.entries(counts).sort((a, b) => b[1] - a[1]).slice(0, n);
  const pilots = Math.max(seen.size, s.most), value = s.kills.reduce((sum, k) => sum + (k.value || 0), 0);
  const biggest = s.kills.length > 1 ? s.kills.reduce((a, b) => ((b.value || 0) > (a.value || 0) ? b : a)) : null;
  const card = el('div', {class: 'mkc', style: '--k:var(--kill)'});
  const head = el('div', {class: 'mkhd'}, statusIcon('kill', 20), el('span', {class: 't', text: s.gang ? 'Gang' : 'Kills'}),
    el('span', {class: 'ago', text: (s.gang ? tr('active {0} ago') : tr('last kill {0} ago')).replace('{0}', mkAge(s.last))}));
  if (roomAllowed('map') && !me.preview) {
    const share = el('button', {type: 'button', class: 'mapbtn small', 'aria-expanded': String(map.kills.share === name), title: 'Share in the map chat', 'data-ic': '📡'}, 'Share');
    share.onclick = () => { map.kills.share = map.kills.share === name ? null : name; map.renderSide(); };
    head.append(share);
  }
  card.append(head);
  if (map.kills.share === name) card.append(mkShareBox(name, s, ships, groups, names, pilots, value));
  const fight = Math.max(1, Math.round((s.last - s.first) / 60));
  const kpis = [[s.kills.length, s.kills.length === 1 ? 'kill' : 'kills'], [isk(value), 'ISK lost'], [(s.kills.length > 1 ? '~' : '') + pilots, 'pilots'],
    s.kills.length > 1 ? [fight + ' min', 'fight'] : [mkAge(s.last), 'ago']];
  card.append(el('div', {class: 'mkk'}, ...kpis.map(([b, t]) => el('div', {}, el('b', {text: String(b)}), el('span', {text: t})))));
  const span = Math.max(60, now() - s.first), line = el('div', {class: 'ln'});
  for (const kill of s.kills)
    line.append(el('i', {class: biggest && kill === biggest ? 'mkbig' : '', style: 'left:' + ((kill.time - s.first) / span * 100).toFixed(1) + '%',
      title: killName(names, (kill.victim || {}).ship, 'Kill') + ' · ' + mkAgo(kill.time)}));
  card.append(el('div', {class: 'mktl'}, el('span', {text: tr('{0} ago').replace('{0}', mkAge(s.first))}), line, el('span', {text: 'now'})));
  const shipList = top(ships, 6);
  if (shipList.length) {
    const most = shipList[0][1];
    card.append(el('div', {class: 'mks'}, el('p', {text: 'What they fly'}),
      ...shipList.map(([id, n]) => el('div', {class: 'mkbar'}, el('span', {class: 'n', translate: 'no', text: killName(names, Number(id))}),
        el('span', {class: 'b'}, el('i', {style: 'width:' + (n / most * 100) + '%'})), el('span', {class: 'c', text: String(n)}))),
      el('div', {class: 'mkwho'}, ...top(groups, 3).map(([id, n]) => el('span', {translate: 'no'}, killName(names, Number(id)), el('b', {text: String(n)}))))));
  }
  card.append(el('div', {class: 'mks mkrows'}, el('p', {text: 'Kills'})));
  for (const kill of s.kills.slice(0, 5)) {
    const v = kill.victim || {};
    const row = el('div', {class: 'mkrow' + (biggest && kill === biggest ? ' mktop' : ''), role: 'button', tabindex: '0'},
      el('div', {}, el('b', {translate: 'no', text: v.ship ? killName(names, v.ship) : 'Ship'}), v.character ? ' · ' : '', el('span', {translate: 'no', text: v.character ? killName(names, v.character) : ''}),
        el('div', {class: 'g', translate: 'no', text: groupText(names, v) || ' '})),
      el('div', {class: 'r'}, el('div', {text: isk(kill.value)}), el('div', {class: 'g', text: mkAgo(kill.time)})));
    row.onclick = row.onkeydown = e => { if (e.type === 'keydown') { if (e.key !== 'Enter' && e.key !== ' ') return; e.preventDefault(); } tabs.kills.setKillOpen?.(kill.id); openTab('kills'); };
    card.append(row);
  }
  const all = el('button', {type: 'button', class: 'mapbtn small', text: 'Open on the Killboard'});
  all.onclick = () => openTab('kills');
  card.append(el('div', {class: 'mkft'}, el('span', {text: s.kills.length > 5 ? tr('+ {0} more').replace('{0}', s.kills.length - 5) : tr('last {0} min').replace('{0}', keep)}), all));
  return card;
}

// "Share in the map chat": the card as it will look, a short note and Send. The server
// counts the kills itself, so the card matches the Killboard.
function mkShareBox(name, s, ships, groups, names, pilots, value) {
  const list = Object.entries(ships).sort((a, b) => b[1] - a[1]).slice(0, 4).map(([id, n]) => n + '× ' + killName(names, Number(id))).join(' · ');
  const who = Object.entries(groups).sort((a, b) => b[1] - a[1]).slice(0, 2).map(([id]) => killName(names, Number(id))).join(', ');
  const note = el('input', {type: 'text', id: 'mkShareNote', maxlength: '200', placeholder: 'Add a note (optional)…', 'aria-label': 'Note'});
  const send = el('button', {class: 'btn', type: 'button', 'data-ic': '📡', text: 'Send to map chat'});
  const cancel = el('button', {class: 'btn secondary', type: 'button', text: 'Cancel'});
  cancel.onclick = () => { map.kills.share = null; map.renderSide(); };
  send.onclick = async () => {
    send.disabled = true;
    try {
      const data = await api('/api/map-chat', {method: 'POST', body: {text: note.value.trim(), kill: {system: name, minutes: mkPrefs().keep}}});
      map.kills.share = null; map.renderSide();
      if (chat.room === 'map') renderChat(data); else chat.refresh(true).catch(() => {});
    } catch (err) { notice(err.message, 'error'); send.disabled = false; }
  };
  note.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); send.click(); } };
  return el('div', {class: 'mkshare'}, el('p', {text: 'Share in the map chat'}),
    el('div', {class: 'mkpv', translate: 'no'}, statusIcon('kill'), el('b', {text: (s.gang ? ' GANG · ' : ' KILLS · ') + sysName(name).toUpperCase()}),
      ' · ' + s.kills.length + ' · ~' + pilots + ' · ' + isk(value), list ? el('div', {text: list + (who ? ' (' + who + ')' : '')}) : null),
    note, el('div', {class: 'row'}, send, cancel));
}

// The shared card in the map chat; the quick answers under it come from the ping view.
function mkChatCard(card, note) {
  const ago = Math.floor((now() - card.last) / 60), fight = Math.max(1, Math.round((card.last - card.first) / 60));
  const sys = el('button', {type: 'button', class: 'sys', translate: 'no', text: sysName(card.system), title: tr('Show on the map')});
  sys.onclick = ev => { ev.stopPropagation(); if (tab !== 'map') openTab('map'); map.selectSystem(card.system, true); };
  return el('div', {class: 'mkcard'},
    el('div', {class: 'mkt'}, statusIcon('kill', 20), el('span', {class: 'pl', text: card.gang ? 'Gang' : 'Kills'}), sys),
    el('div', {class: 'st', text: [tr(card.kills === 1 ? '{0} kill' : '{0} kills').replace('{0}', card.kills), '~' + tr('{0} pilots').replace('{0}', card.pilots),
      tr('{0} ISK lost').replace('{0}', isk(card.value)), ago < 1 ? tr('now') : tr('{0} min ago').replace('{0}', ago)].concat(card.kills > 1 ? [tr('fight {0} min').replace('{0}', fight)] : []).join(' · ')}),
    card.ships.length ? el('div', {class: 'ships', translate: 'no'}, ...card.ships.slice(0, 6).map(([ship, n]) => el('span', {}, el('b', {text: n + '×'}), ' ' + ship))) : null,
    card.groups.length ? el('div', {class: 'st', translate: 'no', text: card.groups.map(([g, n]) => g + ' (' + n + ')').join(' · ')}) : null,
    note ? bodyWithMentions(note) : null);
}
