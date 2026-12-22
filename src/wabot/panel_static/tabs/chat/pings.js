import { $, me, sysName, tab, tr, withSystemNames } from '/core/i18n.js';
import { api, el, notice } from '/core/dom.js';
import { openTab } from '/core/roles.js';
import { chat, roomAllowed } from '/tabs/chat/chat.js';
import { sounds } from '/tabs/chat/sounds.js';
import { enablePush } from '/tabs/chat/push.js';
import { chatCall, clearSent, renderChat, setChatMode } from '/tabs/chat/chat-view.js';
import { UI, map, saveUi } from '/tabs/map/map.js';
export {
  PINGS, SEV_COLOURS, answersView, bodyWithMentions, clearPings, closePingMenu, fillPingGates, fillPingSystems,
  initPings, noticeAnswers, openPingMenu, openPings, pingLine, pingView, pingsIn, renderBell
};

// Intel pings: a fixed list, so each reader gets the words in their page language.
const SEV_COLOURS = {red: 'var(--danger)', amber: 'var(--amber)', ok: 'var(--ok)', info: 'var(--kino)'};
const PINGS = {
  fight: {e: '⚔️', label: 'Fight', sev: 'red'},
  hostiles: {e: '🔴', label: 'Hostiles', sev: 'red'},
  gatecamp: {e: '🚧', label: 'Gate camp', sev: 'red'},
  bubbles: {e: '🫧', label: 'Bubbles on the gate', sev: 'red'},
  tackled: {e: '🎯', label: "I'm tackled", sev: 'red'},
  help: {e: '🆘', label: 'Need help', sev: 'red'},
  reinforce: {e: '➕', label: 'Reinforcements needed', sev: 'red'},
  scout: {e: '👁️', label: 'Need a scout', sev: 'amber'},
  fleet: {e: '🛡️', label: 'Our fleet', sev: 'info'},
  comehere: {e: '📢', label: 'Come here', sev: 'amber'},
  retreat: {e: '🏃', label: 'Get out', sev: 'amber'},
  dockup: {e: '🏠', label: 'Dock up', sev: 'amber'},
  clear: {e: '✅', label: 'Clear', sev: 'ok'},
  left: {e: '👋', label: 'Hostiles left', sev: 'ok'},
  kill: {e: '🏆', label: 'Kill', sev: 'ok'},
  site: {e: '📍', label: 'Site here', sev: 'info'},
  sitetaken: {e: '🏴‍☠️', label: 'Site taken by hostiles', sev: 'red'},
  forming: {e: '🚩', label: 'Fleet forming', sev: 'amber', general: true},
  undock: {e: '🚀', label: 'Undock now', sev: 'amber', general: true},
  comms: {e: '🎧', label: 'Get on comms', sev: 'amber', general: true},
  reship: {e: '🔧', label: 'Reship', sev: 'amber', general: true},
  standdown: {e: '🛑', label: 'Stand down', sev: 'ok', general: true},
  pingfc: {e: '⭐', label: 'FC ping', sev: 'amber', general: true},
  zkill: {e: '💀', label: 'Kills', sev: 'amber', shared: true},  // a card from Share on the map (1.29.0)
};
// Quick answers under a ping (2026-12-02): one per person, the same again takes it back.
// The server says which answers fit each ping (Sending scout under Need a scout…).
// Everyone can answer, the one who pinged too.
const PING_ANSWERS = {omw: ['🚀', 'On my way'], checking: ['👀', 'Checking'], cant: ['❌', "Can't come"], tackle: ['🎯', 'Sending tackle'],
  taking: ['🏴', 'Taking the site'], helping: ['🛡️', 'Coming to help'], scouting: ['🔭', 'Sending scout'], avoiding: ['↩️', 'Avoiding it'],
  joining: ['➕', 'Joining'], oncomms: ['🎧', 'On comms'], reshipping: ['🔧', 'Reshipping'], ok: ['👍', 'Got it']};
function answersView(m, muted) {
  const given = Object.fromEntries((m.answers || []).map(a => [a.key, a]));
  if (muted || me.preview) {
    if (!m.answers || !m.answers.length) return null;
    // An answer this page does not know yet (the server was updated, the page waits to reload)
    // is left out instead of stopping the whole chat (audit 6, 6B-4).
    return el('div', {class: 'answered', translate: 'no'}, ...m.answers.filter(a => PING_ANSWERS[a.key]).map((a, i) =>
      el('span', {}, document.createTextNode((i ? ' · ' : '') + PING_ANSWERS[a.key][0] + ' '), el('span', {translate: 'yes', text: PING_ANSWERS[a.key][1]}), document.createTextNode(': ' + a.names.join(', ')))));
  }
  const box = el('div', {class: 'answers'});
  for (const key of m.answer_keys || []) {
    if (!PING_ANSWERS[key]) continue;
    const [e, label] = PING_ANSWERS[key], a = given[key];
    const b = el('button', {type: 'button', class: a && a.mine ? 'mine' : '', title: a ? a.names.join(', ') : label},
      document.createTextNode(e + ' '), el('span', {text: label}), a ? el('b', {text: String(a.count || a.names.length), translate: 'no'}) : null);
    b.onclick = ev => { ev.stopPropagation(); chatCall('/api/map-chat/' + m.id + '/answer', 'POST', {answer: a && a.mine ? '' : key}); };
    box.append(b);
  }
  return box;
}
// Someone answered my ping: a chime and a short line at the top (the push covers a hidden page).
function noticeAnswers(data) {
  const now = new Set(), fresh = [];
  for (const m of data.messages) for (const a of (m.mine && m.ping && m.answers) || []) for (const n of PING_ANSWERS[a.key] ? a.names : []) {
    if (a.mine && (n === chat.myName || n === me.username)) continue;  // my own answer to my own ping
    const sig = m.id + ':' + a.key + ':' + n; now.add(sig);
    if (chat.answersSeen && !chat.answersSeen.has(sig)) fresh.push(PING_ANSWERS[a.key][0] + ' ' + n + ': ' + tr(PING_ANSWERS[a.key][1]) + ' (' + pingLine(m.ping) + ')');
  }
  chat.answersSeen = now;
  if (!fresh.length) return;
  if (sounds.settings().at) sounds.chime();
  notice(fresh.slice(-3).join(' · '));
}
function pingLine(ping) {
  const def = PINGS[ping.kind] || {e: '📡', label: ping.kind};
  return def.e + ' ' + tr(def.label) + (ping.system ? ' · ' + sysName(ping.system) : '') + (ping.gate ? ' → ' + sysName(ping.gate) : '') + (ping.count ? ' ×' + ping.count : '');
}
function pingView(ping) {
  const def = PINGS[ping.kind] || {e: '📡', label: ping.kind, sev: 'amber'};
  const box = el('div', {class: 'ping', style: '--k:' + SEV_COLOURS[def.sev]},
    el('span', {class: 'e', text: def.e}), el('span', {class: 'pl', text: def.label}));
  if (ping.system) {
    const b = el('button', {type: 'button', text: sysName(ping.system) + (ping.gate ? ' → ' + sysName(ping.gate) : ''), title: ping.gate ? tr('In {0}, gate to {1}').replace('{0}', sysName(ping.system)).replace('{1}', sysName(ping.gate)) : tr('Show on the map'), translate: 'no'});
    b.onclick = ev => { ev.stopPropagation(); if (tab !== 'map') openTab('map'); map.selectSystem(ping.system, true); };
    box.append(b);
  }
  if (ping.count) box.append(el('span', {class: 'cnt', text: '×' + ping.count, translate: 'no'}));
  return box;
}
function buildPings() {
  for (const [kind, def] of Object.entries(PINGS)) {
    if (def.shared) continue;
    const b = el('button', {type: 'button', style: '--k:' + SEV_COLOURS[def.sev], 'data-ping': kind},
      el('span', {class: 'e', text: def.e}), el('span', {text: def.label}));
    b.onclick = () => sendPing(kind);
    (def.general ? $('#pingGeneral') : $('#pingGrid')).append(b);
  }
}
function fillPingSystems() {
  const select = $('#pingSystem');
  if (select.options.length || !map.layout) return;
  select.append(el('option', {value: '', text: 'Whole map'}),
    ...[...map.layout.systems].sort((a, b) => a.name.localeCompare(b.name)).map(x => el('option', {value: x.name, text: sysName(x.name) === x.name ? x.name : sysName(x.name) + ' · ' + x.name, translate: 'no'})));
}
// Gate camp and bubbles can sit on one gate of the system (2026-12-01).
const GATE_PINGS = new Set(['gatecamp', 'bubbles']);
function fillPingGates() {
  const select = $('#pingGate'), system = $('#pingSystem').value, was = select.value;
  select.textContent = '';
  select.classList.toggle('hidden', !system || !map.layout);
  if (!system || !map.layout) return;
  select.append(el('option', {value: '', text: 'Whole system'}),
    ...map.neighbours(system).map(n => el('option', {value: n, text: tr('Gate to {0}').replace('{0}', sysName(n)), translate: 'no'})));
  select.value = map.neighbours(system).includes(was) ? was : '';
}
function openPings(system) {
  fillPingSystems();
  if (system !== undefined) $('#pingSystem').value = system || '';
  fillPingGates();
  $('#chatPings').classList.remove('hidden'); $('#chatPingOpen').classList.add('on');
  $('#chatEmoji').classList.add('hidden'); $('#chatEmojiOpen').classList.remove('on');
}
// `quick` = from the right-click menu on the map: {system, count}, no chat text.
async function sendPing(kind, quick) {
  // A ping from the map does not wait for a photo that is still on its way.
  if ((chat.sending && !quick) || !roomAllowed('map')) return;
  if (!quick && chat.room !== 'map') return;
  const def = PINGS[kind], count = quick ? quick.count : parseInt($('#pingCount').value, 10);
  const ping = {kind};
  const system = quick ? quick.system : $('#pingSystem').value;
  if (!def.general && system) ping.system = system;
  const gate = quick ? quick.gate : $('#pingGate').value;
  if (GATE_PINGS.has(kind) && ping.system && gate) ping.gate = gate;
  if (!def.general && count > 0 && count < 1000) ping.count = count;
  const editing = !quick && chat.mode && chat.mode.kind === 'edit';
  const sent = $('#chatText').value, body = {text: editing || quick ? '' : sent.trim(), ping};
  if (!quick && chat.mode && chat.mode.kind === 'reply') body.reply_to = chat.mode.message.id;
  if (!quick) chat.sending = true;
  try {
    const data = await api('/api/map-chat', {method: 'POST', body});
    if (chat.room === 'map') renderChat(data); else chat.refresh(true).catch(() => {});
    if (!quick) {
      if (!editing) clearSent(sent);
      $('#pingCount').value = ''; $('#pingGate').value = ''; setChatMode(null);
      $('#chatPings').classList.add('hidden'); $('#chatPingOpen').classList.remove('on');
    }
  } catch (e) { notice(e.message, 'error'); }
  if (!quick) chat.sending = false;
}
// Right-click (or long-press) on a system: a small menu to ping it at once.
const PING_GROUPS = {red: 'Danger', amber: 'Calls', info: 'Calls', ok: 'All good'};
function closePingMenu() { const m = $('#pingMenu'); if (m) m.remove(); return !!m; }
// `gate`: opened from a gate line, so only the gate pings, on that gate.
function openPingMenu(system, clientX, clientY, gate) {
  closePingMenu();
  if (!roomAllowed('map') || me.preview) return false;
  const count = el('input', {type: 'text', inputmode: 'numeric', maxlength: '3', placeholder: 'How many?', 'aria-label': 'How many'});
  const grid = el('div');
  const groups = {};
  const send = (kind, at) => { sendPing(kind, {system, gate: at, count: parseInt(count.value, 10)}); closePingMenu(); };
  for (const [kind, def] of Object.entries(PINGS)) {
    if (def.general || def.shared || (gate && !GATE_PINGS.has(kind))) continue;
    const group = PING_GROUPS[def.sev];
    if (!groups[group]) { groups[group] = el('div', {class: 'pinggrid'}); grid.append(el('p', {class: 'pinghead', text: group}), groups[group]); }
    const b = el('button', {type: 'button', style: '--k:' + SEV_COLOURS[def.sev]}, el('span', {class: 'e', text: def.e}), el('span', {text: def.label}));
    b.onclick = () => {
      if (gate || !GATE_PINGS.has(kind)) { send(kind, gate); return; }
      // Which gate? Each one by name, or the whole system.
      const pick = el('div', {class: 'pmgates'});
      for (const n of map.neighbours(system)) {
        const g = el('button', {type: 'button', text: tr('Gate to {0}').replace('{0}', sysName(n)), translate: 'no'});
        g.onclick = () => send(kind, n);
        pick.append(g);
      }
      const whole = el('button', {type: 'button', text: 'Whole system'});
      whole.onclick = () => send(kind, '');
      pick.append(whole);
      grid.replaceWith(el('div', {}, el('p', {class: 'pinghead', 'data-ic': def.e, text: 'Which gate?'}), pick));
    };
    groups[group].append(b);
  }
  const note = el('button', {type: 'button', class: 'chatbell', text: 'Pin a note', 'data-ic': '📌'});
  note.onclick = () => { closePingMenu(); map.selectSystem(system, true, 'notes'); setTimeout(() => { const t = $('#mapNoteText'); if (t) t.focus(); }, 400); };
  const title = gate ? tr('In {0}, gate to {1}').replace('{0}', sysName(system)).replace('{1}', sysName(gate)) : sysName(system);
  const menu = el('div', {id: 'pingMenu', class: 'pingmenu', role: 'menu'},
    el('div', {class: 'pmhead'}, el('b', {text: title, translate: 'no'}), count, gate ? null : note), grid);
  const here = pingsIn(system, gate);
  if (here) {
    const clear = el('button', {type: 'button', class: 'pmclear', 'data-ic': '🧹', text: (gate ? 'Clear the pings on this gate ({0})' : 'Clear the pings here ({0})').replace('{0}', here)});
    clear.onclick = () => { closePingMenu(); clearPings(system, gate); };
    menu.append(clear);
  }
  menu.opener = document.activeElement;
  document.body.append(menu);
  // Place it next to the pointer, inside the window (CSS pixels: the page size setting is taken out).
  const zoom = parseFloat(document.documentElement.style.zoom) || 1;
  const vw = innerWidth / zoom, vh = innerHeight / zoom, w = menu.offsetWidth, h = menu.offsetHeight;
  menu.style.left = Math.max(6, Math.min(clientX / zoom + 4, vw - w - 6)) + 'px';
  menu.style.top = Math.max(6, Math.min(clientY / zoom + 4, vh - h - 6)) + 'px';
  if (matchMedia('(pointer: fine)').matches) count.focus();  // a phone would open its keyboard
  return true;
}
// Clearing every ping about one system at once, e.g. after the fight; anyone on the map can.
function pingsIn(system, gate) {
  const data = chat.rooms.map.data;
  const at = m => gate ? (m.ping.system === system && m.ping.gate === gate) || (m.ping.system === gate && m.ping.gate === system) : m.ping.system === system && !m.ping.gate;  // gate camps have their own Clear
  return data ? data.messages.filter(m => m.ping && at(m)).length : 0;
}
async function clearPings(system, gate) {
  try {
    const data = await api('/api/map-chat/clear', {method: 'POST', body: gate ? {system, gate} : {system}});
    if (chat.room === 'map') renderChat(data); else { chat.rooms.map.data = data; chat.rooms.map.version = data.version; }
    map.drawPings();
    if (map.sel) map.renderSide();
    notice('Pings cleared in {0}: {1}'.replace('{0}', sysName(system)).replace('{1}', data.cleared));
  } catch (e) { notice(e.message, 'error'); }
}
function renderSound() {
  const S = sounds.settings();
  $('#sndAt').checked = S.at; $('#sndAlarm').checked = S.alarm; $('#sndRed').checked = S.red; $('#sndAll').checked = S.all; $('#sndVol').value = S.vol;
  const perm = window.Notification ? Notification.permission : 'none';
  $('#sndNoteState').textContent = tr(perm === 'granted' ? 'Notifications are on in this browser.'
    : perm === 'denied' ? 'Notifications are blocked for this site. Allow them in the browser (the lock icon next to the address), then reload.'
    : perm === 'none' ? 'This browser cannot show notifications.' : 'Notifications are off.');
  $('#sndNoteOn').classList.toggle('hidden', perm !== 'default');
  $('#sndNoteTest').classList.toggle('hidden', perm !== 'granted');
}
function renderBell() {
  const on = window.Notification && Notification.permission === 'granted';
  $('#chatBell').textContent = on ? '🔔 Sounds · notifications on' : '🔔 Sounds';
  if (on && !chat.pushChecked && me) { chat.pushChecked = true; enablePush(false); }  // keeps this browser on the list
}
function bodyWithMentions(text) {
  // Highlight @Name of people in the chat (plain text nodes only, never HTML).
  const names = [...new Set(chat.data.messages.map(m => m.name))].sort((a, b) => b.length - a.length);
  const span = el('div', {class: 'body', translate: 'no'});
  if (!names.length || !text.includes('@')) { span.append(...withSystemNames(text)); return span; }
  const pattern = new RegExp('@(' + names.map(n => n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')(?![\\w])', 'gi');
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    span.append(...withSystemNames(text.slice(last, match.index)), el('span', {class: 'at', text: match[0]}));
    last = match.index + match[0].length;
  }
  span.append(...withSystemNames(text.slice(last)));
  return span;
}

function initPings() {
  buildPings();
  $('#pingSystem').addEventListener('change', fillPingGates);
  $('#chatPingOpen').onclick = () => {
    if (!$('#chatPings').classList.contains('hidden')) { $('#chatPings').classList.add('hidden'); $('#chatPingOpen').classList.remove('on'); return; }
    openPings(map.sel || $('#pingSystem').value);
  };
  document.addEventListener('pointerdown', e => { if ($('#pingMenu') && !e.target.closest('#pingMenu')) closePingMenu(); }, true);
  document.addEventListener('keydown', e => {
    const opener = $('#pingMenu')?.opener;
    if (e.key === 'Escape' && closePingMenu()) { opener.focus(); e.preventDefault(); }
  });
  // The 🔔 in the chat title, and one next to the input (the map's chat window hides the title).
  $('#chatBell').onclick = $('#chatSoundOpen').onclick = () => {
    sounds.unlock();  // lets this page play sounds from now on
    const box = $('#chatSound'), open = box.classList.toggle('hidden') === false;
    $('#chatBell').classList.toggle('on', open); $('#chatSoundOpen').classList.toggle('on', open);
    if (open) renderSound();
  };
  for (const [id, field] of [['#sndAt', 'at'], ['#sndAlarm', 'alarm'], ['#sndRed', 'red'], ['#sndAll', 'all']]) {
    $(id).onchange = () => { UI.sound = {...(UI.sound || {}), [field]: $(id).checked}; saveUi(); };
  }
  $('#sndVol').oninput = () => { UI.sound = {...(UI.sound || {}), vol: Number($('#sndVol').value)}; saveUi(); };
  $('#sndVol').onchange = () => sounds.chime();
  $('#sndTest').onclick = () => { sounds.chime(); setTimeout(() => sounds.alarm(), 900); };
  $('#sndNoteTest').onclick = async () => {
    try {
      if (!await enablePush(true)) return;
      await api('/api/push/test', {method: 'POST'});
      notice('Test sent. Minimize this window: in a few seconds a notification should show up.');
    } catch (e) { notice(e.message, 'error'); }
  };
  $('#sndNoteOn').onclick = async () => {
    sounds.chime();
    if (!window.Notification) { notice('This browser cannot show notifications. You still hear a sound on this page.'); return; }
    const answer = await Notification.requestPermission();
    renderBell(); renderSound();
    if (answer !== 'granted') { notice('Notifications are blocked in this browser. You still hear a sound while the page is open.', 'error'); return; }
    const closed = await enablePush(true);
    if (closed !== null) notice(tr(closed ? 'Done. When someone writes @{0} or pings Fight or Need help, you get a sound and a notification, also when the page is minimized or closed.'
      : 'Done. When someone writes @{0}, you hear a sound and get a notification.').replace('{0}', chat.myName || me.username));
  };
}
