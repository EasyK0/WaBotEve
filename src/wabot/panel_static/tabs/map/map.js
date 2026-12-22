import { $, $$, me, sysName, tab, tr, withSystemNames } from '/core/i18n.js';
import { api, el, keepFocus, notice, now, viewApi, when } from '/core/dom.js';
import { statusIcon } from '/core/player-status.js';
import { chat, roomAllowed } from '/tabs/chat/chat.js';
import {
  PINGS, SEV_COLOURS, clearPings, fillPingGates, fillPingSystems, openPingMenu, pingLine, pingsIn
} from '/tabs/chat/pings.js';
import { renderChat } from '/tabs/chat/chat-view.js';
import { duration } from '/tabs/intel/intel.js';
import { applyWidgets, mwPhone, mwState, raise, sizeMapToPage } from '/tabs/map/map-windows.js';
import { tabs } from '/core/tabs.js';
export { UI, applyUi, initUi, map, pageZoom, saveUi, svgEl };

// Pochven map -----------------------------------------------------------------
// 27 systems with their gates; people pin notes on systems ("what's happening where").
// The layout comes from the server once; notes refresh with the tab like the chat.
// Each system is a card (2.13.0): its name, one line about it, and above it a mark for
// everything there: players by status, kills, notes, a ping. Zoomed out, cards become dots.

const MAP_KINDS = {hostile: ['Hostiles', 'var(--danger)', '☠️'], caution: ['Caution', 'var(--amber)', '⚠️'],
  friendly: ['Friendly', 'var(--ok)', '🛡️'], info: ['Info', 'var(--kino)', 'ℹ️']};
const MAP_KIND_ORDER = ['hostile', 'caution', 'friendly', 'info'];
// A note kind this page does not know yet is drawn as Info (audit 6, 6B-4).
const mapKind = kind => MAP_KINDS[kind] || MAP_KINDS.info;
const KRAI_COLOURS = {perun: 'var(--krai-perun)', svarog: 'var(--krai-svarog)', veles: 'var(--krai-veles)'};
const MAP_SCALE = 2, SVGNS = 'http://www.w3.org/2000/svg';
function svgEl(tag, attrs={}, ...children) {
  const node = document.createElementNS(SVGNS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === 'text') node.textContent = value; else node.setAttribute(key, value);
  }
  node.append(...children.filter(c => c !== null && c !== undefined));
  return node;
}
// A system's card and the marks above it, in layout units (map.css has the same numbers).
const CARD_W = 146, CARD_H = 54, MARKS_H = 24;
// The newest ping on each system shows on the map for 20 minutes (pulsing for the first 5).
const PING_SHOW_SECONDS = 20 * 60, PING_PULSE_SECONDS = 5 * 60;
// Moving and zooming (in the stage's CSS pixels, so the page size setting does not matter)
const stageSize = () => ({width: $('#mapStage').clientWidth, height: $('#mapStage').clientHeight});
// 0.1: all of Pochven fits on a 320 px wide phone (iPhone SE) too (audit 3, H2).
const MAP_MIN_K = 0.1, MAP_MAX_K = 4;
const mapZoom = k => Math.min(MAP_MAX_K, Math.max(MAP_MIN_K, k));
const TINY_K = 0.55;  // below this zoom a card's text would be too small to read: dots
const NAMED_K = 0.36;  // from this zoom on there is room for the names beside the dots
// One PochvenMap, `map`: the map's state, also that of its windows (map-windows.js) and of the
// kills on it (kills.js), and what draws, moves and zooms it.
class PochvenMap {
  constructor() {
    this.layout = null; this.version = null; this.notes = []; this.canWrite = false; this.hidden = false;
    this.sel = null; this.sysPane = 'pilots';  // the selected system and what its window shows now
    this.nodes = {}; this.gates = []; this.gatePings = null;  // what is drawn: systems, gate lines, gate pings
    this.view = {k: 1, x: 0, y: 0}; this.moved = false;  // zoom and place; moved by hand
    this.kind = 'hostile'; this.labels = true; this.pane = 'players'; this.sysTab = 'pilots';  // kept in this browser
    // The windows (map-windows.js): top z-index, being placed, the map's last size, timers.
    this.windows = {z: 4, placing: false, placed: null, wrapW: 0, wrapH: 0, resize: null, outside: false};
    // The kills (kills.js): the feed and when it came, gangs already pulsed, the card being shared.
    this.kills = {data: null, at: 0, pulsed: new Set(), pulsing: new Set(), drawn: false, share: null};
  }
  init() {
    // Only these four are kept: a stored name never replaces a method.
    try {
      const {labels = this.labels, pane = this.pane, kind = this.kind, sysTab = this.sysTab} = JSON.parse(localStorage.getItem('wabotMap') || '{}') || {};
      Object.assign(this, {labels, pane, kind: MAP_KINDS[kind] ? kind : this.kind, sysTab});
    } catch { /* private window */ }
    this.initStage();
    $('#mapIn').onclick = () => this.zoomCentre(1.3);
    $('#mapOut').onclick = () => this.zoomCentre(1 / 1.3);
    $('#mapFit').onclick = () => this.fit(true);
    $('#mapLegendKills').prepend(statusIcon('kill'));
  }
  // Dragging, pinching, the wheel and long presses on the map.
  initStage() {
    const stage = $('#mapStage'), pointers = new Map();
    let start = null, pinch = null;
    const local = e => { const r = stage.getBoundingClientRect(), z = r.width / stage.clientWidth || 1; return [(e.clientX - r.left) / z, (e.clientY - r.top) / z]; };
    stage.addEventListener('pointerdown', e => {
      if (e.target.closest('.maptools, .mapinvite') || e.button > 0) return;
      stage.setPointerCapture(e.pointerId);
      pointers.set(e.pointerId, local(e));
      if (pointers.size === 1) {
        start = {p: local(e), view: {...this.view}, sys: e.target.closest('.sysg'), moved: false, target: e.target.closest('.sysg') || e.target, x: e.clientX, y: e.clientY};
        // A long press opens the ping or gate menu on every phone: iPhones never send the
        // right-click event for it (audit 2).
        if (e.pointerType !== 'mouse') {
          const held = start;
          held.timer = setTimeout(() => {
            if (start !== held || held.moved || pointers.size !== 1) return;
            held.menu = true;
            held.target.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: held.x, clientY: held.y}));
            if (navigator.vibrate) try { navigator.vibrate(15); } catch { /* not allowed */ }
          }, 500);
        }
      }
      if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        pinch = {d: Math.hypot(a[0] - b[0], a[1] - b[1]), view: {...this.view}, m: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]};
        if (start) start.moved = true;
      }
    });
    stage.addEventListener('pointermove', e => {
      if (!pointers.has(e.pointerId)) return;
      pointers.set(e.pointerId, local(e));
      if (pinch && pointers.size >= 2) {
        const [a, b] = [...pointers.values()];
        const d = Math.hypot(a[0] - b[0], a[1] - b[1]), m = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
        const k = mapZoom(pinch.view.k * d / pinch.d), f = k / pinch.view.k;
        this.setView(k, m[0] - (pinch.m[0] - pinch.view.x) * f, m[1] - (pinch.m[1] - pinch.view.y) * f);
        this.moved = true;
      } else if (start) {
        const [x, y] = local(e), dx = x - start.p[0], dy = y - start.p[1];
        if (!start.moved && Math.hypot(dx, dy) < 8) return;
        start.moved = true; clearTimeout(start.timer); stage.classList.add('drag');
        this.setView(start.view.k, start.view.x + dx, start.view.y + dy);
        this.moved = true;
      }
    });
    const end = e => {
      if (!pointers.has(e.pointerId)) return;
      pointers.delete(e.pointerId);
      if (pointers.size < 2) pinch = null;
      if (pointers.size === 0) {
        stage.classList.remove('drag');
        if (start) clearTimeout(start.timer);
        if (start && start.menu) {
          // The finger lifts over the menu that just opened: that lift is not a click on it.
          const eat = ev => { ev.preventDefault(); ev.stopPropagation(); };
          document.addEventListener('click', eat, {capture: true, once: true});
          setTimeout(() => document.removeEventListener('click', eat, true), 600);
        }
        const mark = start && start.target.closest && start.target.closest('.gateping');
        if (start && !start.moved && !start.menu && e.type === 'pointerup') {
          const near = !start.sys && !mark && e.pointerType !== 'mouse' ? this.nearSystem(start.p) : null;
          if (mark) openPingMenu(mark.dataset.sys, e.clientX, e.clientY, mark.dataset.gate);
          else if (near) this.selectSystem(near);
          else this.selectSystem(start.sys ? start.sys.dataset.sys : null);
        }
        start = null;
      } else if (pointers.size === 1) {
        const p = [...pointers.values()][0];
        start = {p, view: {...this.view}, sys: null, moved: true, target: stage};
      }
    };
    stage.addEventListener('pointerup', end); stage.addEventListener('pointercancel', end);
    // Android sends its own right-click after a long press: one menu is enough.
    stage.addEventListener('contextmenu', e => {
      if (!e.isTrusted || !start) return;
      if (start.menu) { e.preventDefault(); e.stopPropagation(); return; }
      start.menu = true; clearTimeout(start.timer);  // the browser's came first: ours stays off
    }, true);
    stage.addEventListener('wheel', e => {
      if (e.target.closest('.maptools, .mapinvite')) return;  // an open menu scrolls itself
      e.preventDefault();
      const [x, y] = local(e);
      this.zoomAt(Math.pow(1.0018, -e.deltaY * (e.deltaMode === 1 ? 30 : 1)), x, y);
    }, {passive: false});
    stage.addEventListener('dblclick', e => { if (!e.target.closest('.maptools, .mapinvite')) { const [x, y] = local(e); this.zoomAt(1.6, x, y); } });
    new ResizeObserver(() => { if (tab === 'map' && !this.moved) this.fit(false); }).observe(stage);
  }
  savePrefs() {
    try { localStorage.setItem('wabotMap', JSON.stringify({labels: this.labels, pane: this.pane, kind: this.kind, sysTab: this.sysTab})); } catch { /* private window */ }
  }
  system(name) { return this.layout && this.layout.systems.find(s => s.name === name); }
  neighbours(name) { return this.layout.gates.filter(g => g.includes(name)).map(g => g[0] === name ? g[1] : g[0]); }
  async refresh(force) {
    // The players come on their own: a slow or failed answer of theirs never holds the map up.
    tabs.mapPlayers.refreshPlayers?.().catch(() => {});
    const first = !this.layout;
    const data = await viewApi('/api/map?' + (first ? 'layout=1' : 'since=' + (force ? '' : this.version ?? '')));
    if (data.layout) { this.layout = data.layout; this.build(); }
    if (!data.same) {
      const was = this.hidden, could = this.canWrite;
      this.version = data.version; this.notes = data.notes; this.canWrite = data.can_write; this.hidden = !!data.notes_hidden;
      applyWidgets();
      if (!first && (was !== this.hidden || could !== this.canWrite)) this.renderSide();
    }
    this.notes = this.notes.filter(n => !n.until || n.until > now());
    this.drawNotes();
    if (first) requestAnimationFrame(() => this.fit(false));
    tabs.mapKills.mkRefresh?.().catch(() => {});
  }
  // Another account or role: nothing the last one saw stays on the map or in its windows.
  forget() {
    this.version = null; this.notes = [];
    Object.assign(this.kills, {data: null, at: 0, drawn: false, share: null});
    this.selectSystem(null); this.drawNotes();
  }
  // "Perun" on the cards: the word Krai is the same on all of them (in Russian it comes last).
  kraiName(key) { return sysName(this.layout.krai[key]).replace(/^Krai\s+|\s+Край$/, ''); }
  build() {
    const lines = $('#mapSvg'), cards = $('#mapCards');
    lines.textContent = ''; cards.textContent = '';
    this.gates = [];
    for (const [a, b] of this.layout.gates) {
      const A = this.system(a), B = this.system(b);
      const ends = {x1: A.x * MAP_SCALE, y1: A.y * MAP_SCALE, x2: B.x * MAP_SCALE, y2: B.y * MAP_SCALE};
      const line = svgEl('line', {class: 'gate' + (A.krai !== B.krai ? ' cross' : ''), ...ends});
      this.gates.push([a, b, line]);
      const hit = svgEl('line', {class: 'gatehit', ...ends});
      hit.append(svgEl('title', {text: tr('Right-click: gate camp on this gate')}));
      hit.addEventListener('contextmenu', e => {
        const d = name => { const r = this.nodes[name].g.getBoundingClientRect(); return Math.hypot(r.x + r.width / 2 - e.clientX, r.y + r.height / 2 - e.clientY); };
        const [here, there] = d(a) <= d(b) ? [a, b] : [b, a];
        if (openPingMenu(here, e.clientX, e.clientY, there)) e.preventDefault();
      });
      lines.append(line, hit);
    }
    this.gatePings = el('div');
    this.nodes = {};
    const low = Math.max(...this.layout.systems.map(s => s.y));  // the row at the bottom
    for (const s of this.layout.systems) {
      const marks = el('div', {class: 'marks'}), line = el('div', {class: 'line'}), dot = el('span', {class: 'dotn'});
      const g = el('div', {class: 'sysg' + (s.home ? ' home' : ''), 'data-sys': s.name, ...(s.y === low ? {'data-low': ''} : {}), tabindex: '0', role: 'button', translate: 'no',
        style: `left:${s.x * MAP_SCALE}px;top:${s.y * MAP_SCALE}px;--k:${KRAI_COLOURS[s.krai]}`}, marks, el('b', {text: sysName(s.name)}), line, dot);
      g.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); this.selectSystem(s.name, true); } });
      g.addEventListener('contextmenu', e => { if (openPingMenu(s.name, e.clientX, e.clientY)) e.preventDefault(); });
      this.nodes[s.name] = {g, marks, line, dot, krai: this.kraiName(s.krai)};
      cards.append(g);
    }
    cards.append(this.gatePings);
    this.fillNames();
    if (this.sel) this.selectSystem(this.sel, false);
  }
  // The find box offers the systems and the players on the map.
  fillNames() {
    if (!this.layout) return;
    const names = [...new Set([...this.layout.systems.map(s => sysName(s.name)), ...(tabs.mapPlayers.playerNames?.() || [])])];
    $('#mapNames').replaceChildren(...names.sort((a, b) => a.localeCompare(b)).map(value => el('option', {value})));
  }
  // The system names came after the map was drawn (a slow line, the map's own window): the
  // map, the ping list and the chat are drawn again in the page language. The hook was called
  // when systems.json arrived but never defined (audit 6, 6B-3).
  onSystemNames() {
    if (this.layout) { this.build(); this.drawNotes(); }
    const select = $('#pingSystem');
    if (select.options.length) { const was = select.value; select.textContent = ''; fillPingSystems(); select.value = was; fillPingGates(); }
    if (me && chat.data) renderChat(chat.data);
    tabs.mapPlayers.drawPlayers?.();
  }
  notesOf(name) { return this.notes.filter(n => n.system === name).sort((a, b) => b.at - a.at); }
  // The newest ping of each system and of each gate, while they show on the map.
  pingsNow() {
    const data = chat.rooms.map.data, systems = {}, gates = {};
    if (data && roomAllowed('map')) for (const m of data.messages) {
      if (!m.ping || !m.ping.system || now() - m.at >= PING_SHOW_SECONDS) continue;
      if (m.ping.gate) gates[m.ping.system + '>' + m.ping.gate] = m; else systems[m.ping.system] = m;
    }
    return {systems, gates};
  }
  draw() {
    if (!this.layout) return;
    const pings = this.pingsNow(), kills = tabs.mapKills.mkBySystem?.() || {};
    for (const [name, node] of Object.entries(this.nodes)) {
      const notes = this.labels ? this.notesOf(name) : [], here = tabs.mapPlayers.systemPlayers?.(name), ping = pings.systems[name];
      const worst = MAP_KIND_ORDER.find(k => notes.some(n => n.kind === k)) || 'info';
      const pingSign = ping && (PINGS[ping.ping.kind] || {e: '📡'}).e;
      node.marks.replaceChildren(...(here ? here.marks : []),
        kills[name] ? tabs.mapKills.mkMark(kills[name]) : '',
        notes.length ? el('span', {class: 'mark pin ' + worst, text: '📌 ' + notes.length}) : '',
        ping ? el('span', {class: 'mark ping', text: pingSign}) : '');
      node.g.className = 'sysg' + (this.system(name).home ? ' home' : '') + (name === this.sel ? ' sel' : '') + (here ? ' ' + here.look : '') +
        (notes.length && worst === 'hostile' ? ' host' : '') + (ping && now() - ping.at < PING_PULSE_SECONDS || this.kills.pulsing.has(name) ? ' pulse' : '');
      const useNote = notes.length && !(here && here.count > 1);
      node.line.textContent = useNote ? notes[0].text : here ? here.line : node.krai;
      node.line.classList.toggle('nt', !!useNote);
      node.dot.replaceChildren(here ? here.count : ping ? pingSign : kills[name] ? statusIcon('kill') : notes.length ? '📌' : '',
        kills[name] && (here || ping) ? el('i', {class: 'dkill'}, statusIcon('kill')) : '');
      node.dot.className = 'dotn' + (here ? '' : ping ? ' ping' : kills[name] ? ' kill' : notes.length ? ' pin' : ' none');
      node.g.title = [sysName(name), ...notes.map(n => mapKind(n.kind)[2] + ' ' + tr(mapKind(n.kind)[0]) + ': ' + n.text), ...(ping ? [pingLine(ping.ping) + ' · ' + ping.name] : [])].join('\n');
      node.g.setAttribute('aria-label', sysName(name) + ': ' + node.line.textContent);
    }
    this.drawGatePings(pings.gates);
  }
  drawNotes() {
    if (!this.layout) return;
    this.draw();
    $('#mapCount').textContent = this.notes.length || '';
    this.renderNoteList($('#mapNotes'), [...this.notes].sort((a, b) => b.at - a.at), true);
    if ($('#mapSysNotes')) this.renderNoteList($('#mapSysNotes'), this.notesOf(this.sel), false);
    this.drawSysBar();
  }
  drawPings() { this.draw(); this.drawSysBar(); }
  drawGatePings(atGate) {
    if (!this.gatePings) return;
    this.gatePings.textContent = '';
    for (const [, , line] of this.gates) line.classList.remove('camp');
    for (const m of Object.values(atGate)) {
      const {system, gate} = m.ping, A = this.system(system), B = this.system(gate);
      const entry = this.gates.find(([a, b]) => (a === system && b === gate) || (a === gate && b === system));
      if (!A || !B || !entry) continue;
      entry[2].classList.add('camp');
      const ax = A.x * MAP_SCALE, ay = A.y * MAP_SCALE, bx = B.x * MAP_SCALE, by = B.y * MAP_SCALE;
      const t = 0.45, def = PINGS[m.ping.kind] || {e: '📡', sev: 'red'};
      const g = el('span', {class: 'gateping' + (now() - m.at < PING_PULSE_SECONDS ? ' pulse' : ''), 'data-sys': system, 'data-gate': gate, title: pingLine(m.ping) + ' · ' + m.name,
        style: `left:${ax + (bx - ax) * t}px;top:${ay + (by - ay) * t}px;--k:${SEV_COLOURS[def.sev]}`, text: def.e});
      // Right-click, a tap or a long press on the marker: the gate's menu, with "Clear"
      // (2026-12-01; tap for iPhones, audit 2).
      g.addEventListener('contextmenu', e => { if (openPingMenu(system, e.clientX, e.clientY, gate)) e.preventDefault(); });
      this.gatePings.append(g);
    }
  }
  renderNoteList(box, notes, withSystem) {
    const rows = notes.length ? [] : [el('p', {class: 'empty', text: withSystem ? 'Nothing pinned. Click a system on the map to add a note.' : 'No notes here.'})];
    for (const n of notes) {
      const left = n.until ? duration(n.until - now()) + ' left' : 'stays until removed';
      const tx = el('div', {class: 'tx'});
      if (withSystem) { const b = el('b', {text: sysName(n.system), title: tr('Show on the map'), translate: 'no'}); b.onclick = () => this.selectSystem(n.system, true, 'notes'); tx.append(b); }
      tx.append(...withSystemNames(n.text));
      tx.setAttribute('translate', 'no');
      const kind = mapKind(n.kind);
      const item = el('div', {class: 'note', style: '--k:' + kind[1]}, el('span', {class: 'kd', title: kind[0], text: kind[2], 'aria-hidden': 'true'}), tx);
      if (n.can_delete && this.canWrite) {
        const x = el('button', {class: 'x', type: 'button', 'data-key': 'note:' + n.id, title: 'Remove this note', 'aria-label': 'Remove this note', text: '✕'});
        x.onclick = async () => {
          try { const d = await api('/api/map/notes/' + n.id, {method: 'DELETE'}); this.version = d.version; this.notes = d.notes; this.drawNotes(); }
          catch (e) { notice(e.message, 'error'); }
        };
        item.append(x);
      } else item.append(el('span'));
      item.append(el('div', {class: 'by'}, el('span', {text: kind[0]}), el('span', {text: ' · '}), el('span', {text: n.name, translate: 'no'}), el('span', {text: ' · ' + when(n.at) + ' · '}), el('span', {text: left})));
      rows.push(item);
    }
    // Asked for every 5 s, drawn only when something changed: marked text stays marked.
    const html = rows.map(r => r.outerHTML).join('');
    if (box.drawn === html && box.firstChild) return;
    box.drawn = html;
    keepFocus(box, () => box.replaceChildren(...rows));
  }
  // The kills (every 30 s), pings and notes draw the System window again: a note being typed
  // keeps its text, cursor and focus, so the next keys never reach the map's shortcuts (F, 0, +).
  renderSide() {
    const sel = this.sel, focused = document.activeElement;
    const typed = [...$('#mapSys').querySelectorAll('input[id],select[id]')].map(f =>
      ({id: f.id, value: f.value, focus: f === focused, at: f.type === 'text' ? [f.selectionStart, f.selectionEnd] : null}));
    const same = sel === this.sideSel;
    this.sideSel = sel;
    this.drawSide();
    if (!same) return;  // another system starts empty
    for (const t of typed) {
      const f = document.getElementById(t.id);
      if (!f || !$('#mapSys').contains(f)) continue;
      f.value = t.value;
      if (t.focus) { f.focus({preventScroll: true}); if (t.at) f.setSelectionRange(t.at[0], t.at[1]); }
    }
  }
  // New players or kills: the System window is drawn again only when it shows them, so a note
  // being written (its open list of hours too) is left alone.
  sideChanged(pane) { if (this.sel) { if (this.sysPane === pane) this.renderSide(); else this.drawSysBar(); } }
  sysPanes(name) {
    return [['pilots', 'Pilots', (tabs.mapPlayers.playersIn?.(name) || []).length],
      ...(this.hidden ? [] : [['notes', 'Notes', this.notesOf(name).length]]),
      ...(tabs.mapKills.mkAllowed?.() ? [['kills', 'Kills', ((tabs.mapKills.mkBySystem()[name] || {}).kills || []).length]] : [])];
  }
  // The System window's bar: the name, what there is in it, Ping and Close.
  drawSysBar() { keepFocus($('#mapSysBar'), () => this.fillSysBar()); }
  fillSysBar() {
    const bar = $('#mapSysBar'), s = this.sel && this.system(this.sel);
    if (!s) { bar.replaceChildren(); return; }
    const tabsHere = this.sysPanes(s.name).map(([key, word, n]) => {
      const b = el('button', {type: 'button', role: 'tab', class: 'mwtab' + (key === this.sysPane ? ' on' : ''), 'aria-selected': String(key === this.sysPane)}, el('span', {text: word}), ' ' + n);
      b.onclick = () => { this.sysPane = this.sysTab = key; this.savePrefs(); this.renderSide(); };
      return b;
    });
    const canPing = roomAllowed('map') && !this.hidden && !me.preview, here = canPing ? pingsIn(s.name) : 0;
    const ping = canPing ? el('button', {class: 'mapbtn small', type: 'button', 'data-ic': '📡', text: 'Ping', title: 'Send an intel ping about this system'}) : '';
    if (ping) ping.onclick = () => { const r = ping.getBoundingClientRect(); openPingMenu(s.name, r.left, r.bottom); };
    const clear = here ? el('button', {class: 'mapbtn small', type: 'button', text: '🧹 ' + here, title: 'Clear the pings here'}) : '';
    if (clear) clear.onclick = () => clearPings(s.name);
    const close = el('button', {class: 'mwx', type: 'button', text: '×', title: 'Close', 'aria-label': 'Close'});
    close.onclick = () => this.selectSystem(null);
    bar.replaceChildren(el('b', {class: 'sn', text: sysName(s.name), title: s.name, translate: 'no'}), ...tabsHere, el('span', {class: 'gap'}), clear, ping, close);
  }
  drawSide() { keepFocus($('#mapSys'), () => this.fillSide()); }
  fillSide() {
    const box = $('#mapSys'), s = this.sel && this.system(this.sel); box.textContent = '';
    // The role may have lost the tab that is open.
    if (s && !this.sysPanes(s.name).some(p => p[0] === this.sysPane)) this.sysPane = 'pilots';
    this.drawSysBar();
    if (!s) return;
    if (this.sysPane === 'kills') {
      box.append(tabs.mapKills.mkSysCard?.(s.name) || el('p', {class: 'empty', text: 'No kills here lately.'}));
      return;
    }
    const gates = el('div', {class: 'gates'}, el('span', {text: sysName(this.layout.krai[s.krai]), translate: 'no'}), s.home ? ' · ' : '', el('span', {text: s.home ? 'home system' : ''}), ' · ', el('span', {text: 'Gates to'}), ' ');
    this.neighbours(s.name).forEach((n, i) => {
      if (i) gates.append(' · ');
      const b = el('button', {type: 'button', text: sysName(n), translate: 'no'}); b.onclick = () => this.selectSystem(n, true); gates.append(b);
    });
    box.append(gates);
    if (this.sysPane === 'pilots') {
      const here = tabs.mapPlayers.playersIn?.(s.name) || [];
      box.append(...(here.length ? here.map(p => tabs.mapPlayers.playerRow(p, true)) : [el('p', {class: 'empty', text: 'No players to show here.'})]));
      return;
    }
    if (this.canWrite) box.append(this.noteForm(s));
    else box.append(el('p', {class: 'muted', text: 'Preview: this role could pin notes here.'}));
    box.append(el('div', {class: 'notes', id: 'mapSysNotes'}));
    this.renderNoteList($('#mapSysNotes'), this.notesOf(s.name), false);
  }
  noteForm(s) {
    const kinds = el('div', {class: 'kinds', role: 'radiogroup', 'aria-label': 'Note type'});
    for (const k of MAP_KIND_ORDER) {
      const b = el('button', {type: 'button', class: k === this.kind ? 'on' : '', style: '--k:' + MAP_KINDS[k][1], role: 'radio', 'aria-checked': String(k === this.kind), text: MAP_KINDS[k][0], 'data-ic': MAP_KINDS[k][2]});
      b.onclick = () => { this.kind = k; this.savePrefs(); $$('button', kinds).forEach(x => { x.classList.toggle('on', x === b); x.setAttribute('aria-checked', String(x === b)); }); };
      kinds.append(b);
    }
    const text = el('input', {type: 'text', id: 'mapNoteText', maxlength: String(this.layout.max_text), placeholder: tr('What is happening in {0}?').replace('{0}', sysName(s.name)), autocomplete: 'off', 'aria-label': 'Note'});
    const hours = el('select', {id: 'mapNoteHours', 'aria-label': 'How long the note stays'});
    for (const h of this.layout.hours) hours.append(el('option', {value: h, text: h ? 'Stays ' + h + ' h' : 'Until removed'}));
    hours.value = this.layout.default_hours;
    const add = el('button', {class: 'btn', text: 'Pin note'});
    const form = el('form', {class: 'noteform'}, kinds, el('div', {class: 'row'}, text, hours, add));
    form.onsubmit = async e => {
      e.preventDefault();
      if (!text.value.trim()) { text.focus(); return; }
      add.disabled = true;
      try {
        const d = await api('/api/map/notes', {method: 'POST', body: {system: s.name, kind: this.kind, text: text.value, hours: Number(hours.value)}});
        this.version = d.version; this.notes = d.notes;
        // The window may have been drawn again while the note was being sent.
        if (this.sel === s.name && $('#mapNoteText')) $('#mapNoteText').value = '';
        this.drawNotes();
      } catch (err) { notice(err.message, 'error'); }
      add.disabled = false;
    };
    return form;
  }
  // `pane`: what its window shows this time; without it the tab the person used last.
  // `centre`: true moves the map only to a system out of sight, 'aim' always.
  selectSystem(name, centre, pane) {
    const was = this.sel;
    this.sel = name && this.system(name) ? name : null;
    if (this.sel && (pane || this.sel !== was)) {
      const panes = this.sysPanes(this.sel), has = key => panes.some(p => p[0] === key);
      this.sysPane = [pane, this.sysTab].find(has) || 'pilots';
    }
    for (const [n, node] of Object.entries(this.nodes)) node.g.classList.toggle('sel', n === this.sel);
    for (const [a, b, line] of this.gates) line.classList.toggle('lit', !!this.sel && (a === this.sel || b === this.sel));
    this.renderSide();
    applyWidgets();
    if (this.sel !== was) raise();
    tabs.mapPlayers.drawPlayers?.();  // the invitation makes room for the System window
    if (this.sel && centre) {
      if (mwPhone()) $('#mapWrap').scrollIntoView({block: 'nearest'});
      // It lands above the System window, which on a phone is under the map.
      const s = this.system(this.sel), r = stageSize(), aim = centre === 'aim', {x, y} = this.view;
      const k = aim ? Math.max(1, this.view.k) : this.view.k;
      const at = [s.x * MAP_SCALE * k + x, s.y * MAP_SCALE * k + y];
      if (aim || at[0] < 40 || at[0] > r.width - 40 || at[1] < 50 || at[1] > r.height - 40) {
        this.setView(k, r.width / 2 - s.x * MAP_SCALE * k, r.height * (mwPhone() ? 0.55 : 0.3) - s.y * MAP_SCALE * k, true);
        this.moved = true;
      }
    }
    if (this.sel && !$('#chatPings').classList.contains('hidden')) { $('#pingSystem').value = this.sel; fillPingGates(); }
  }
  setView(k, x, y, animate) {
    this.view = {k: mapZoom(k), x, y};
    const view = $('#mapView');
    view.style.transition = animate ? 'transform .35s ease' : '';
    view.style.transform = `translate(${this.view.x}px,${this.view.y}px) scale(${this.view.k})`;
    // The cards' text stays at least 14 px on the screen while it still fits in the card.
    view.style.setProperty('--fs', Math.min(20.5, Math.max(16, 14.3 / this.view.k)).toFixed(2) + 'px');
    view.style.setProperty('--px', (1 / this.view.k).toFixed(3) + 'px');  // one pixel of the screen
    $('#mapStage').classList.toggle('tiny', this.view.k < TINY_K);
    $('#mapStage').classList.toggle('named', this.view.k >= NAMED_K);
  }
  fit(animate) {
    if (!this.layout) return;
    const r = stageSize();
    if (!r.width || !r.height) return;
    const xs = this.layout.systems.map(s => s.x * MAP_SCALE), ys = this.layout.systems.map(s => s.y * MAP_SCALE);
    // The top system sits between the find box and the buttons; on a narrow map it goes below
    // them. The windows float in the corners and the middle, which Pochven's triangle leaves free.
    const tools = $('#mapStage .maptools'), legend = $('#mapLegend').offsetHeight;
    const top = r.width < 760 ? tools.offsetTop + tools.offsetHeight + 4 : tools.offsetTop + 2, bottom = legend ? legend + (mwPhone() ? 30 : 16) : 10;  // on a phone two names stand below the dots
    const pad = CARD_W / 2 + 12;
    const x0 = Math.min(...xs) - pad, x1 = Math.max(...xs) + pad, y0 = Math.min(...ys) - CARD_H / 2 - MARKS_H, y1 = Math.max(...ys) + CARD_H / 2 + 4;
    const k = Math.min(r.width / (x1 - x0), (r.height - top - bottom) / (y1 - y0));
    this.setView(k, (r.width - (x1 - x0) * k) / 2 - x0 * k, top + (r.height - top - bottom - (y1 - y0) * k) / 2 - y0 * k, animate);
    this.moved = false;
  }
  zoomAt(factor, px, py) {
    const k = mapZoom(this.view.k * factor), f = k / this.view.k;
    this.setView(k, px - (px - this.view.x) * f, py - (py - this.view.y) * f);
    this.moved = true;
  }
  // The system within 24 screen pixels of a tap (a finger is wider than a zoomed-out card).
  nearSystem(p) {
    if (!this.layout) return null;
    const {k, x, y} = this.view, mx = (p[0] - x) / k, my = (p[1] - y) / k, tiny = k < TINY_K;
    let best = null, bestD = 24;
    for (const s of this.layout.systems) {
      const dx = Math.max(0, Math.abs(mx - s.x * MAP_SCALE) - (tiny ? 0 : CARD_W / 2)) * k;
      const dy = Math.max(0, Math.abs(my - s.y * MAP_SCALE) - (tiny ? 0 : CARD_H / 2)) * k;
      const d = Math.hypot(dx, dy);
      if (d <= bestD) { best = s.name; bestD = d; }
    }
    return best;
  }
  zoomCentre(factor) { const r = stageSize(); this.zoomAt(factor, r.width / 2, r.height / 2); }
  toggleFull() {
    if (this.leaveFull()) return;
    // The whole page goes full screen with the map over it: the ping menu, a photo and the
    // notices sit outside the map and would not show in a full screen of the map alone.
    $('#mapWrap').classList.add('full');
    // Left again before the browser was done: it goes back too.
    document.documentElement.requestFullscreen?.()
      .then(() => { if (!$('#mapWrap').classList.contains('full')) return document.exitFullscreen(); }).catch(() => {});
  }
  leaveFull() {
    const was = $('#mapWrap').classList.contains('full');
    $('#mapWrap').classList.remove('full');
    if (was && document.fullscreenElement) document.exitFullscreen().catch(() => {});
    return was;
  }
}
const map = new PochvenMap();

// Page size, side panel width and chat height: each viewer sets them for this browser.
const UI_KEY = 'wabotUi';
const UI = {};  // filled by initUi
let uiSaved = {};  // each setting as this window last read or wrote it
function readUi() { try { return JSON.parse(localStorage.getItem(UI_KEY)) || {}; } catch { return {}; } }
function saveUi() {
  // Only what changed in this window: another one may have saved something else meanwhile.
  const all = readUi();
  for (const key of new Set([...Object.keys(UI), ...Object.keys(uiSaved)])) {
    const now = JSON.stringify(UI[key]);
    if (now === uiSaved[key]) continue;
    all[key] = UI[key]; uiSaved[key] = now;
  }
  try { localStorage.setItem(UI_KEY, JSON.stringify(all)); } catch { /* private window */ }
}
function applyUi() {
  const scale = Math.min(1.6, Math.max(0.7, UI.scale || 1));
  document.documentElement.style.zoom = scale === 1 ? '' : String(scale);
  document.documentElement.style.setProperty('--zoom', scale);
  $('#uiReset').textContent = Math.round(scale * 100) + '%';
  $('#mapWrap').style.setProperty('--side', UI.side ? UI.side + 'px' : '');
  if (UI.chat) document.documentElement.style.setProperty('--chat-h', UI.chat + 'px');
}
function uiScale(step) { UI.scale = step ? Math.round(Math.min(1.6, Math.max(0.7, (UI.scale || 1) + step)) * 10) / 10 : 1; saveUi(); applyUi(); sizeMapToPage(); }
// Drag handles. Sizes are CSS pixels: the screen distance is divided by the page zoom, measured
// from an element's on-screen and CSS width (works however the browser reports zoomed boxes).
const pageZoom = elm => (elm.getBoundingClientRect().width / elm.offsetWidth) || 1;
function dragHandle(handle, onMove) {
  handle.addEventListener('pointerdown', e => {
    e.preventDefault(); handle.setPointerCapture(e.pointerId); handle.classList.add('on');
    const move = ev => onMove(ev.clientX, ev.clientY);
    const up = () => { handle.classList.remove('on'); handle.removeEventListener('pointermove', move); handle.removeEventListener('pointerup', up); handle.removeEventListener('pointercancel', up); saveUi(); };
    handle.addEventListener('pointermove', move); handle.addEventListener('pointerup', up); handle.addEventListener('pointercancel', up);
  });
}

function initUi() {
  Object.assign(UI, readUi());
  for (const w of ['main', 'sys', 'out']) mwState(w);  // the empty places are no change of this window
  uiSaved = Object.fromEntries(Object.entries(UI).map(([key, value]) => [key, JSON.stringify(value)]));
  $('#uiSmaller').onclick = () => uiScale(-0.1);
  $('#uiBigger').onclick = () => uiScale(0.1);
  $('#uiReset').onclick = () => uiScale(0);
  dragHandle($('#mapSplit'), x => {
    const wrap = $('#mapWrap'), box = wrap.getBoundingClientRect(), zoom = pageZoom(wrap);
    UI.side = Math.round(Math.min(Math.max(240, (box.right - x) / zoom - 4), wrap.offsetWidth * 0.6));
    $('#mapWrap').style.setProperty('--side', UI.side + 'px');
  });
  dragHandle($('#chatGrip'), (x, y) => {
    const list = $('#chatList');
    UI.chat = Math.round(Math.min(Math.max(120, (y - list.getBoundingClientRect().top) / pageZoom(list)), 1400));
    document.documentElement.style.setProperty('--chat-h', UI.chat + 'px');
  });
  $('#chatGrip').addEventListener('dblclick', () => { delete UI.chat; document.documentElement.style.removeProperty('--chat-h'); saveUi(); });
  $('#mapSplit').addEventListener('dblclick', () => { delete UI.side; $('#mapWrap').style.removeProperty('--side'); saveUi(); });
}
