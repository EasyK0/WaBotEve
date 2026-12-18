import '/tabs/map/map-windows.js';  // runs before this file (load order, ADR 0004)
import { $, $$, me, sysName, tab, tr } from '/core/i18n.js';
import { api, el, isStale, isk, notice, now, viewApi } from '/core/dom.js';
import { canSee, openTab } from '/core/roles.js';
import { groupText, killName, setKillOpen, systemName } from '/tabs/kills/kills.js';
import { chatRoom, refreshChat, roomAllowed } from '/tabs/chat/chat.js';
import { beep } from '/tabs/chat/sounds.js';
import { bodyWithMentions } from '/tabs/chat/pings.js';
import { renderChat } from '/tabs/chat/chat-view.js';
import { UI, cutBox, map, renderMapSide, saveUi, selectSystem, svgEl } from '/tabs/map/map.js';
export { mkAllowed, mkChatCard, mkLegend, mkRefresh, mkSysCard, mkToggle };

// Kills on the Pochven map (1.29.0): the Killboard's zKillboard feed drawn on the systems, a
// card in the System window and "Share" into the map chat (and so to Discord). Off with the
// Kills button or K; each browser keeps its own choice, like the chat sounds.
// A gang is 3+ kills within 10 minutes or 8+ pilots on one kill (panel_data.kill_share too).
const MK_GANG_KILLS = 3, MK_GANG_WINDOW = 10 * 60, MK_GANG_PILOTS = 8, MK_FADE = 15 * 60, MK_REFRESH = 30;
const MK_KEEP = [15, 30, 60];
const mapKills = {data: null, at: 0, pulsed: new Set(), drawn: false, share: null};

function mkPrefs() {
  const p = UI.mapKills || {};
  return {on: p.on !== false, gangs: !!p.gangs, keep: MK_KEEP.includes(p.keep) ? p.keep : 60,
    pulse: p.pulse !== false, sound: !!p.sound, ours: !!p.ours};
}
function mkSet(change) {
  UI.mapKills = {...mkPrefs(), ...change}; saveUi();
  mkDraw(); mkMenu();
  if (map.sel) renderMapSide();
}
function mkAllowed() { return !!me && canSee('kills'); }
function mkToggle() { const on = !mkPrefs().on; mkSet({on}); if (on) mkRefresh(true).catch(() => {}); }

async function mkRefresh(force) {
  $('#mkWrap').classList.toggle('hidden', !mkAllowed());
  if (!mkAllowed() || !mkPrefs().on) { mkDraw(); return; }
  if (force || now() - mapKills.at >= MK_REFRESH) {
    mapKills.at = now();
    try { mapKills.data = await viewApi('/api/kills'); } catch (e) { if (!isStale(e)) mapKills.at = 0; return; }
    if (map.sel) renderMapSide();
  }
  mkDraw();  // the minutes on the marks move on between two loads
}

// The kills of each system in the chosen time, newest first.
function mkBySystem() {
  const p = mkPrefs(), out = {};
  if (!mapKills.data || !p.on || !mkAllowed()) return out;
  const names = mapKills.data.names || {};
  for (const kill of mapKills.data.kills) {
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

function mkDraw() {
  if (!map.layout) return;
  const p = mkPrefs(), all = mkBySystem();
  $('#mkBtn').classList.toggle('on', p.on);
  $$('#mapLegend .mkl').forEach(n => n.classList.toggle('hidden', !p.on || !mkAllowed()));
  let newGang = false;
  for (const [name, node] of Object.entries(map.nodes)) {
    node.killG.textContent = '';
    const s = all[name];
    node.g.classList.toggle('haskill', !!s);
    if (!s) continue;
    if (!s.old) node.killG.append(svgEl('polygon', {class: 'kheat', points: cutBox(node.w + 6, node.h + 6)}));
    const key = name + ':' + s.kills[s.kills.length - 1].id;
    if (s.gang && !s.old && !mapKills.pulsed.has(key)) {
      mapKills.pulsed.add(key);
      if (mapKills.drawn) {  // only gangs that show up while the page is open
        newGang = true;
        if (p.pulse) node.killG.append(svgEl('polygon', {class: 'kring', points: cutBox(node.w + 14, node.h + 14)}));
      }
    }
    const text = (s.gang ? '⚔ ' : '☠ ') + s.kills.length + (s.gang && s.most ? ' · ' + tr('{0} pilots').replace('{0}', s.most) : '') + ' · ' + mkAgo(s.last);
    const w = text.length * 6.1 + 14;
    node.killG.append(svgEl('g', {class: 'kpill' + (s.old ? ' old' : s.gang ? ' gang' : ''), transform: `translate(${node.w / 2 - w / 2 + 6},${node.h / 2 + 2})`},
      svgEl('rect', {x: -w / 2, y: -9, width: w, height: 18, rx: 9}), svgEl('text', {x: 0, y: 0.5, text})));
  }
  if (newGang && p.sound) beep(2);
  if (mapKills.data) mapKills.drawn = true;
}
function mkLegend(legend) {
  legend.append(el('span', {class: 'nk mkl'}, el('i', {class: 'kz'}), 'Kill · zKill'), el('span', {class: 'nk mkl'}, el('i', {class: 'kg'}), 'Gang'));
}

// The Kills menu, made like the Windows menu next to it.
function mkMenu() {
  const menu = $('#mkMenu'), p = mkPrefs();
  if (menu.classList.contains('hidden')) return;
  menu.textContent = '';
  const check = (text, key) => {
    const box = el('input', {type: 'checkbox'}); box.checked = p[key];
    box.onchange = () => { mkSet({[key]: box.checked}); if (key === 'on' && box.checked) mkRefresh(true).catch(() => {}); };
    return el('label', {}, box, el('span', {text}));
  };
  const pick = (items, value, key) => el('div', {class: 'mkrow'}, ...items.map(([label, v]) => {
    const b = el('button', {type: 'button', class: v === value ? 'on' : '', text: label});
    b.onclick = () => mkSet({[key]: v});
    return b;
  }));
  menu.append(check('Show kills on the map', 'on'),
    el('p', {class: 'mkh', text: 'What to show'}), pick([['All kills', false], ['Only gangs', true]], p.gangs, 'gangs'),
    el('p', {class: 'mkh', text: 'Keep on the map for'}), pick(MK_KEEP.map(m => [m + ' min', m]), p.keep, 'keep'),
    el('hr'), check('Short pulse when a gang shows up', 'pulse'), check('Sound for a gang (beep)', 'sound'),
    check('Hide kills of our alliances and 7.62 pilots', 'ours'), el('hr'),
    el('p', {class: 'mknote', text: 'Gang = 3+ kills in 10 min or 8+ pilots on one kill. From zKillboard, about a minute late. Saved for you on this browser. Key K turns it on or off.'}));
}
$('#mkBtn').onclick = e => {
  e.stopPropagation();
  const menu = $('#mkMenu'), open = menu.classList.contains('hidden');
  menu.classList.toggle('hidden', !open);
  $('#mkBtn').setAttribute('aria-expanded', String(open));
  mkMenu();
};
document.addEventListener('click', e => {
  if (!e.target.closest('#mkWrap') && !$('#mkMenu').classList.contains('hidden')) {
    $('#mkMenu').classList.add('hidden'); $('#mkBtn').setAttribute('aria-expanded', 'false');
  }
});

// The card in the System window: numbers, a time line from the first kill to now, what the
// attackers fly and the kills themselves. A click on a kill opens it on the Killboard.
function mkSysCard(name) {
  const s = mkBySystem()[name];
  if (!s) return null;
  const names = mapKills.data.names || {}, keep = mkPrefs().keep;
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
  const card = el('div', {class: 'mkc' + (s.gang ? ' gang' : ''), style: '--k:' + (s.gang ? 'var(--amber)' : 'var(--danger)')});
  const head = el('div', {class: 'mkhd'}, el('span', {class: 't', text: s.gang ? '⚔ Gang' : '☠ Kills'}),
    el('span', {class: 'ago', text: (s.gang ? tr('active {0} ago') : tr('last kill {0} ago')).replace('{0}', mkAgo(s.last))}));
  if (roomAllowed('map') && !me.preview) {
    const share = el('button', {type: 'button', class: 'sh' + (mapKills.share === name ? ' on' : ''), title: 'Share in the map chat', 'data-ic': '📡'}, 'Share');
    share.onclick = () => { mapKills.share = mapKills.share === name ? null : name; renderMapSide(); };
    head.append(share);
  }
  card.append(head);
  if (mapKills.share === name) card.append(mkShareBox(name, s, ships, groups, names, pilots, value));
  const fight = Math.max(1, Math.round((s.last - s.first) / 60));
  const kpis = [[s.kills.length, s.kills.length === 1 ? 'kill' : 'kills'], [isk(value), 'ISK lost'], [(s.kills.length > 1 ? '~' : '') + pilots, 'pilots'],
    s.kills.length > 1 ? [fight + ' min', 'fight'] : [mkAgo(s.last), 'ago']];
  card.append(el('div', {class: 'mkk'}, ...kpis.map(([b, t]) => el('div', {}, el('b', {text: String(b)}), el('span', {text: t})))));
  const span = Math.max(60, now() - s.first), line = el('div', {class: 'mktl'});
  for (const kill of s.kills)
    line.append(el('i', {class: biggest && kill === biggest ? 'mkbig' : '', style: 'left:' + ((kill.time - s.first) / span * 100).toFixed(1) + '%',
      title: killName(names, (kill.victim || {}).ship, 'Kill') + ' · ' + mkAgo(kill.time)}));
  line.append(el('em', {class: 'l', text: s.kills.length > 1 ? tr('first kill · {0} ago').replace('{0}', mkAgo(s.first)) : mkAgo(s.first)}), el('em', {class: 'r', text: 'now'}));
  card.append(line);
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
      el('span', {class: 's'}),
      el('div', {}, el('b', {translate: 'no', text: v.ship ? killName(names, v.ship) : 'Ship'}), v.character ? ' · ' : '', el('span', {translate: 'no', text: v.character ? killName(names, v.character) : ''}),
        el('div', {class: 'g', translate: 'no', text: groupText(names, v) || ' '})),
      el('div', {class: 'r'}, el('div', {text: isk(kill.value)}), el('div', {class: 'g', text: mkAgo(kill.time)})),
      el('span', {class: 'ch', text: '›'}));
    row.onclick = row.onkeydown = e => { if (e.type === 'keydown' && e.key !== 'Enter') return; setKillOpen(kill.id); openTab('kills'); };
    card.append(row);
  }
  const all = el('button', {type: 'button', text: 'Open on the Killboard →'});
  all.onclick = () => openTab('kills');
  card.append(el('div', {class: 'mkft'}, el('span', {text: s.kills.length > 5 ? tr('+ {0} more').replace('{0}', s.kills.length - 5) : tr('last {0} min').replace('{0}', keep)}), all));
  return card;
}

// "Share in the map chat": the card as it will look, a short note and Send. The server
// counts the kills itself, so the card matches the Killboard.
function mkShareBox(name, s, ships, groups, names, pilots, value) {
  const list = Object.entries(ships).sort((a, b) => b[1] - a[1]).slice(0, 4).map(([id, n]) => n + '× ' + killName(names, Number(id))).join(' · ');
  const who = Object.entries(groups).sort((a, b) => b[1] - a[1]).slice(0, 2).map(([id]) => killName(names, Number(id))).join(', ');
  const note = el('input', {type: 'text', maxlength: '200', placeholder: 'Add a note (optional)…', 'aria-label': 'Note'});
  const send = el('button', {class: 'btn', type: 'button', 'data-ic': '📡', text: 'Send to map chat'});
  const cancel = el('button', {class: 'btn secondary', type: 'button', text: 'Cancel'});
  cancel.onclick = () => { mapKills.share = null; renderMapSide(); };
  send.onclick = async () => {
    send.disabled = true;
    try {
      const data = await api('/api/map-chat', {method: 'POST', body: {text: note.value.trim(), kill: {system: name, minutes: mkPrefs().keep}}});
      mapKills.share = null; renderMapSide();
      if (chatRoom === 'map') renderChat(data); else refreshChat(true).catch(() => {});
    } catch (err) { notice(err.message, 'error'); send.disabled = false; }
  };
  note.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); send.click(); } };
  return el('div', {class: 'mkshare'}, el('p', {text: 'Share in the map chat'}),
    el('div', {class: 'mkpv', translate: 'no'}, el('b', {text: (s.gang ? '⚔ GANG · ' : '☠ KILLS · ') + sysName(name).toUpperCase()}),
      ' · ' + s.kills.length + ' · ~' + pilots + ' · ' + isk(value), list ? el('div', {text: list + (who ? ' (' + who + ')' : '')}) : null),
    note, el('div', {class: 'row'}, send, cancel));
}

// The shared card in the map chat; the quick answers under it come from the ping view.
function mkChatCard(card, note) {
  const ago = Math.floor((now() - card.last) / 60), fight = Math.max(1, Math.round((card.last - card.first) / 60));
  const sys = el('button', {type: 'button', class: 'sys', translate: 'no', text: sysName(card.system), title: tr('Show on the map')});
  sys.onclick = ev => { ev.stopPropagation(); if (tab !== 'map') openTab('map'); selectSystem(card.system, true); };
  return el('div', {class: 'mkcard'},
    el('div', {class: 'mkt'}, el('span', {text: card.gang ? '⚔' : '☠'}), el('span', {class: 'pl', text: card.gang ? 'Gang' : 'Kills'}), sys),
    el('div', {class: 'st', text: [tr(card.kills === 1 ? '{0} kill' : '{0} kills').replace('{0}', card.kills), '~' + tr('{0} pilots').replace('{0}', card.pilots),
      tr('{0} ISK lost').replace('{0}', isk(card.value)), ago < 1 ? tr('now') : tr('{0} min ago').replace('{0}', ago)].concat(card.kills > 1 ? [tr('fight {0} min').replace('{0}', fight)] : []).join(' · ')}),
    card.ships.length ? el('div', {class: 'ships', translate: 'no'}, ...card.ships.slice(0, 6).map(([ship, n]) => el('span', {}, el('b', {text: n + '×'}), ' ' + ship))) : null,
    card.groups.length ? el('div', {class: 'st', translate: 'no', text: card.groups.map(([g, n]) => g + ' (' + n + ')').join(' · ')}) : null,
    note ? bodyWithMentions(note) : null);
}
