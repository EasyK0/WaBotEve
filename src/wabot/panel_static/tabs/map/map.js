import { $, $$, me, sysName, tab, tr, withSystemNames } from '/core/i18n.js';
import { api, el, notice, now, viewApi, when } from '/core/dom.js';
import { chat, roomAllowed } from '/tabs/chat/chat.js';
import {
  PINGS, SEV_COLOURS, clearPings, fillPingGates, fillPingSystems, openPingMenu, openPings, pingLine,
  pingsIn
} from '/tabs/chat/pings.js';
import { renderChat } from '/tabs/chat/chat-view.js';
import { duration } from '/tabs/intel/intel.js';
import { applyWidgets, mwFloat, mwState, sizeMapToPage } from '/tabs/map/map-windows.js';
import { tabs } from '/core/tabs.js';
export { UI, applyUi, cutBox, initUi, map, pageZoom, saveUi, svgEl };

// Pochven map -----------------------------------------------------------------
// 27 systems with their gates; people pin notes on systems ("what's happening where").
// The layout comes from the server once; notes refresh with the tab like the chat.

const MAP_KINDS = {hostile: ['Hostiles', 'var(--danger)', '☠️'], caution: ['Caution', 'var(--amber)', '⚠️'],
  friendly: ['Friendly', 'var(--ok)', '🛡️'], info: ['Info', 'var(--silver)', 'ℹ️']};
const MAP_KIND_ORDER = ['hostile', 'caution', 'friendly', 'info'];
// A note kind this page does not know yet is drawn as Info (audit 6, 6B-4).
const mapKind = kind => MAP_KINDS[kind] || MAP_KINDS.info;
const KRAI_COLOURS = {perun: 'var(--kino)', svarog: 'var(--niarja)', veles: 'var(--archee)'};
// Empty spots inside each Krai's loop, for its name (layout units).
const KRAI_LABELS = {perun: [431, 190], svarog: [628, 392], veles: [234, 392]};
const MAP_SCALE = 2, SVGNS = 'http://www.w3.org/2000/svg';
function svgEl(tag, attrs={}, ...children) {
  const node = document.createElementNS(SVGNS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === 'text') node.textContent = value; else node.setAttribute(key, value);
  }
  node.append(...children.filter(c => c !== null && c !== undefined));
  return node;
}
const cutBox = (w, h, c=9) => `${-w/2},${-h/2} ${w/2-c},${-h/2} ${w/2},${-h/2+c} ${w/2},${h/2} ${-w/2+c},${h/2} ${-w/2},${h/2-c}`;
const sysBox = s => s.home ? [140, 44] : [126, 36];
// The newest ping on each system shows on the map for 20 minutes (pulsing for the first 5).
const PING_SHOW_SECONDS = 20 * 60, PING_PULSE_SECONDS = 5 * 60;
// Moving and zooming (in the stage's CSS pixels, so the page size setting does not matter)
const stageSize = () => ({width: $('#mapStage').clientWidth, height: $('#mapStage').clientHeight});
// 0.1: all of Pochven fits on a 320 px wide phone (iPhone SE) too (audit 3, H2).
const MAP_MIN_K = 0.1, MAP_MAX_K = 4;
const mapZoom = k => Math.min(MAP_MAX_K, Math.max(MAP_MIN_K, k));
// One PochvenMap, `map`: the map's state, also that of its windows (map-windows.js) and of the
// kills on it (kills.js), and what draws, moves and zooms it.
class PochvenMap {
  constructor() {
    this.layout = null; this.version = null; this.notes = []; this.canWrite = false; this.hidden = false;
    this.sel = null;  // the selected system
    this.nodes = {}; this.gates = []; this.gatePings = null;  // what is drawn: systems, gate lines, gate pings
    this.view = {k: 1, x: 0, y: 0}; this.moved = false;  // zoom and place; moved by hand
    this.kind = 'hostile'; this.labels = true; this.side = true;  // kept in this browser
    // The windows (map-windows.js): top z-index, being placed, the map's last size, timers.
    this.windows = {z: 4, placing: false, placed: null, wrapW: 0, wrapH: 0, resize: null};
    // The kills (kills.js): the feed and when it came, gangs already pulsed, the card being shared.
    this.kills = {data: null, at: 0, pulsed: new Set(), drawn: false, share: null};
  }
  init() {
    // Only these three are kept: a stored name never replaces a method.
    try {
      const {labels = this.labels, side = this.side, kind = this.kind} = JSON.parse(localStorage.getItem('wabotMap') || '{}') || {};
      Object.assign(this, {labels, side, kind});
    } catch { /* private window */ }
    this.initStage();
    $('#mapIn').onclick = () => this.zoomCentre(1.3);
    $('#mapOut').onclick = () => this.zoomCentre(1 / 1.3);
    $('#mapFit').onclick = () => this.fit(true);
    $('#mapLabels').onclick = () => { this.labels = !this.labels; this.savePrefs(); $('#mapLabels').classList.toggle('on', this.labels); this.drawNotes(); };
    $('#mapLabels').classList.toggle('on', this.labels);
    $('#mapSideBtn').onclick = () => { this.side = !this.side; this.savePrefs(); this.applySide(); };
    this.applySide(false);  // the map windows (map-windows.js) are set up after this
    $('#mapWindow').onclick = () => window.open(location.origin + '/#map', 'pochvenMap', 'popup,width=1500,height=900');
    $('#mapFull').onclick = () => this.toggleFull();
  }
  // Dragging, pinching, the wheel and long presses on the map.
  initStage() {
    const stage = $('#mapStage'), pointers = new Map();
    let start = null, pinch = null;
    const local = e => { const r = stage.getBoundingClientRect(), z = r.width / stage.clientWidth || 1; return [(e.clientX - r.left) / z, (e.clientY - r.top) / z]; };
    stage.addEventListener('pointerdown', e => {
      if (e.target.closest('.maptools') || e.button > 0) return;
      stage.setPointerCapture(e.pointerId);
      pointers.set(e.pointerId, local(e));
      if (pointers.size === 1) {
        start = {p: local(e), view: {...this.view}, sys: e.target.closest('.sysg'), moved: false, target: e.target, x: e.clientX, y: e.clientY};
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
          else if (near) this.selectSystem(near, window.innerWidth <= 860);
          else this.selectSystem(start.sys ? start.sys.dataset.sys : null, !!start.sys && window.innerWidth <= 860);
        }
        start = null;
      } else if (pointers.size === 1) {
        const p = [...pointers.values()][0];
        start = {p, view: {...this.view}, sys: null, moved: true};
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
      e.preventDefault();
      const [x, y] = local(e);
      this.zoomAt(Math.pow(1.0018, -e.deltaY * (e.deltaMode === 1 ? 30 : 1)), x, y);
    }, {passive: false});
    stage.addEventListener('dblclick', e => { if (!e.target.closest('.maptools')) { const [x, y] = local(e); this.zoomAt(1.6, x, y); } });
    new ResizeObserver(() => { if (tab === 'map' && !this.moved) this.fit(false); }).observe(stage);
  }
  savePrefs() {
    try { localStorage.setItem('wabotMap', JSON.stringify({labels: this.labels, side: this.side, kind: this.kind})); } catch { /* private window */ }
  }
  system(name) { return this.layout && this.layout.systems.find(s => s.name === name); }
  neighbours(name) { return this.layout.gates.filter(g => g.includes(name)).map(g => g[0] === name ? g[1] : g[0]); }
  async refresh(force) {
    const first = !this.layout;
    const data = await viewApi('/api/map?' + (first ? 'layout=1' : 'since=' + (force ? '' : this.version ?? '')));
    if (data.layout) { this.layout = data.layout; this.build(); }
    if (!data.same) { this.version = data.version; this.notes = data.notes; this.canWrite = data.can_write; const was = this.hidden; this.hidden = !!data.notes_hidden; this.applyNotesAccess(); if (!first && was !== this.hidden) this.renderSide(); }
    this.notes = this.notes.filter(n => !n.until || n.until > now());
    this.drawNotes();
    if (first) { this.renderSide(); requestAnimationFrame(() => this.fit(false)); }
    tabs.mapKills.mkRefresh?.().catch(() => {});
  }
  build() {
    const view = $('#mapView'); view.textContent = '';
    const P = s => [s.x * MAP_SCALE, s.y * MAP_SCALE];
    const gates = svgEl('g'), krai = svgEl('g'), systems = svgEl('g');
    for (const [key, [x, y]] of Object.entries(KRAI_LABELS))
      krai.append(svgEl('text', {class: 'krai', x: x * MAP_SCALE, y: y * MAP_SCALE, fill: KRAI_COLOURS[key], text: sysName(this.layout.krai[key])}));
    this.gates = [];
    for (const [a, b] of this.layout.gates) {
      const A = this.system(a), B = this.system(b);
      const line = svgEl('line', {class: 'gate' + (A.krai !== B.krai ? ' cross' : ''), x1: P(A)[0], y1: P(A)[1], x2: P(B)[0], y2: P(B)[1]});
      this.gates.push([a, b, line]); gates.append(line);
      const hit = svgEl('line', {class: 'gatehit', x1: P(A)[0], y1: P(A)[1], x2: P(B)[0], y2: P(B)[1]});
      hit.append(svgEl('title', {text: tr('Right-click: gate camp on this gate')}));
      hit.addEventListener('contextmenu', e => {
        const d = name => { const r = this.nodes[name].g.getBoundingClientRect(); return Math.hypot(r.x + r.width / 2 - e.clientX, r.y + r.height / 2 - e.clientY); };
        const [here, there] = d(a) <= d(b) ? [a, b] : [b, a];
        if (openPingMenu(here, e.clientX, e.clientY, there)) e.preventDefault();
      });
      gates.append(hit);
    }
    this.gatePings = svgEl('g');
    this.nodes = {};
    for (const s of this.layout.systems) {
      const [w, h] = sysBox(s), [x, y] = P(s);
      const g = svgEl('g', {class: 'sysg' + (s.home ? ' home' : ''), transform: `translate(${x},${y})`, 'data-sys': s.name, tabindex: '0', role: 'button', 'aria-label': sysName(s.name), translate: 'no'});
      const title = svgEl('title', {text: sysName(s.name)});
      g.append(title, svgEl('polygon', {class: 'box', points: cutBox(w, h)}),
        svgEl('rect', {class: 'stripe', x: -w/2, y: -h/2, width: w - 9, height: 3, fill: KRAI_COLOURS[s.krai]}));
      if (s.home) g.append(svgEl('polygon', {class: 'homemark', points: `${-w/2+14},${-6} ${-w/2+21},${7} ${-w/2+7},${7}`}));
      g.append(svgEl('text', {class: 'nm', x: s.home ? 6 : 0, y: 1, text: sysName(s.name)}));
      const killG = svgEl('g'), dyn = svgEl('g'), pingG = svgEl('g');
      g.append(killG, dyn, pingG);
      g.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); this.selectSystem(s.name, true); } });
      g.addEventListener('contextmenu', e => { if (openPingMenu(s.name, e.clientX, e.clientY)) e.preventDefault(); });
      this.nodes[s.name] = {g, dyn, pingG, killG, title, w, h};
      systems.append(g);
    }
    view.append(krai, gates, systems, this.gatePings);
    $('#mapNames').replaceChildren(...this.layout.systems.map(s => el('option', {value: sysName(s.name)})).sort((a, b) => a.value.localeCompare(b.value)));
    const legend = $('#mapLegend'); legend.textContent = '';
    for (const [key, label] of Object.entries(this.layout.krai))
      legend.append(el('span', {translate: 'no'}, el('i', {class: 'k', style: 'background:' + KRAI_COLOURS[key]}), sysName(label)));
    for (const kind of MAP_KIND_ORDER)
      legend.append(el('span', {class: 'nk'}, el('i', {class: 'n', style: 'background:' + MAP_KINDS[kind][1]}), MAP_KINDS[kind][0]));
    tabs.mapKills.mkLegend?.(legend);
    if (this.sel) this.selectSystem(this.sel, false);
  }
  // The system names came after the map was drawn (a slow line, the map's own window): the
  // map, the ping list and the chat are drawn again in the page language. The hook was called
  // when systems.json arrived but never defined (audit 6, 6B-3).
  onSystemNames() {
    if (this.layout) { this.build(); this.drawNotes(); }
    const select = $('#pingSystem');
    if (select.options.length) { const was = select.value; select.textContent = ''; fillPingSystems(); select.value = was; fillPingGates(); }
    if (me && chat.data) renderChat(chat.data);
  }
  notesOf(name) { return this.notes.filter(n => n.system === name).sort((a, b) => b.at - a.at); }
  drawNotes() {
    if (!this.layout) return;
    for (const [name, node] of Object.entries(this.nodes)) {
      const notes = this.notesOf(name);
      node.dyn.textContent = '';
      node.title.textContent = sysName(name) + (notes.length ? '\n' + notes.map(n => mapKind(n.kind)[2] + ' ' + tr(mapKind(n.kind)[0]) + ': ' + n.text).join('\n') : '');
      if (!notes.length) continue;
      const worst = MAP_KIND_ORDER.find(k => notes.some(n => n.kind === k));
      const colour = mapKind(worst)[1];
      if (worst === 'hostile') node.dyn.append(svgEl('polygon', {class: 'ring', points: cutBox(node.w, node.h), stroke: colour}));
      node.dyn.append(svgEl('g', {class: 'badge'}, svgEl('circle', {cx: node.w/2 - 2, cy: -node.h/2, r: 11, fill: colour}),
        svgEl('text', {x: node.w/2 - 2, y: -node.h/2 + 1, text: notes.length > 9 ? '9+' : notes.length})));
      if (this.labels) {
        const text = notes[0].text.length > 24 ? notes[0].text.slice(0, 23) + '…' : notes[0].text;
        node.dyn.append(svgEl('text', {class: 'lbl', x: 0, y: node.h/2 + 15, text}));
      }
    }
    this.drawPings();
    $('#mapCount').textContent = this.notes.length;
    if ($('#mapCountBar')) $('#mapCountBar').textContent = this.notes.length || '';
    this.renderNoteList($('#mapNotes'), [...this.notes].sort((a, b) => b.at - a.at), true);
    if ($('#mapSysNotes')) this.renderNoteList($('#mapSysNotes'), this.notesOf(this.sel), false);
  }
  drawPings() {
    if (!this.layout) return;
    const data = chat.rooms.map.data, latest = {};
    const atGate = {};
    if (data && roomAllowed('map')) for (const m of data.messages) {
      if (!m.ping || !m.ping.system || now() - m.at >= PING_SHOW_SECONDS) continue;
      if (m.ping.gate) atGate[m.ping.system + '>' + m.ping.gate] = m; else latest[m.ping.system] = m;
    }
    this.drawGatePings(atGate);
    for (const [name, node] of Object.entries(this.nodes)) {
      node.pingG.textContent = '';
      const m = latest[name];
      if (!m) continue;
      const def = PINGS[m.ping.kind] || {e: '📡', sev: 'amber'}, colour = SEV_COLOURS[def.sev];
      if (now() - m.at < PING_PULSE_SECONDS) node.pingG.append(svgEl('polygon', {class: 'pingring', points: cutBox(node.w + 12, node.h + 12), stroke: colour}));
      node.pingG.append(svgEl('text', {class: 'pingmark', x: -node.w / 2 + 4, y: -node.h / 2 - 6, text: def.e}));
    }
  }
  drawGatePings(atGate) {
    if (!this.gatePings) return;
    this.gatePings.textContent = '';
    for (const [, , line] of this.gates) line.classList.remove('camp');
    for (const m of Object.values(atGate)) {
      const {system, gate} = m.ping, A = this.system(system), B = this.system(gate);
      const entry = this.gates.find(([a, b]) => (a === system && b === gate) || (a === gate && b === system));
      if (!A || !B || !entry) continue;
      entry[2].classList.add('camp');
      const ax = A.x * MAP_SCALE, ay = A.y * MAP_SCALE, bx = B.x * MAP_SCALE, by = B.y * MAP_SCALE, len = Math.hypot(bx - ax, by - ay) || 1;
      const node = this.nodes[system], t = Math.min(0.45, Math.max(0.28, (Math.max(node.w, node.h) / 2 + 20) / len));
      const x = ax + (bx - ax) * t, y = ay + (by - ay) * t, def = PINGS[m.ping.kind] || {e: '📡', sev: 'red'};
      const g = svgEl('g', {class: 'gateping', transform: `translate(${x},${y})`, 'data-sys': system, 'data-gate': gate});
      // Right-click, a tap or a long press on the marker: the gate's menu, with "Clear"
      // (2026-12-01; tap for iPhones, audit 2).
      g.addEventListener('contextmenu', e => { if (openPingMenu(system, e.clientX, e.clientY, gate)) e.preventDefault(); });
      g.append(svgEl('circle', {class: 'gatepad', r: 30}));
      g.append(svgEl('title', {text: pingLine(m.ping) + ' · ' + m.name}));
      g.append(svgEl('circle', {r: 15, fill: 'var(--card)', stroke: SEV_COLOURS[def.sev], 'stroke-width': 2}));
      if (now() - m.at < PING_PULSE_SECONDS) g.append(svgEl('circle', {class: 'gatering', r: 19, stroke: SEV_COLOURS[def.sev]}));
      g.append(svgEl('text', {class: 'gatemark', y: 1, text: def.e}));
      this.gatePings.append(g);
    }
  }
  renderNoteList(box, notes, withSystem) {
    box.textContent = '';
    if (!notes.length) { box.append(el('p', {class: 'empty', text: withSystem ? 'Nothing pinned. Click a system on the map to add a note.' : 'No notes here.'})); return; }
    for (const n of notes) {
      const left = n.until ? duration(n.until - now()) + ' left' : 'stays until removed';
      const tx = el('div', {class: 'tx'});
      if (withSystem) { const b = el('b', {text: sysName(n.system), title: tr('Show on the map'), translate: 'no'}); b.onclick = () => this.selectSystem(n.system, true); tx.append(b); }
      tx.append(...withSystemNames(n.text));
      tx.setAttribute('translate', 'no');
      const kind = mapKind(n.kind);
      const item = el('div', {class: 'note', style: '--k:' + kind[1]}, el('span', {class: 'kd', title: kind[0], text: kind[2], 'aria-hidden': 'true'}), tx);
      if (n.can_delete && this.canWrite) {
        const x = el('button', {class: 'x', type: 'button', title: 'Remove this note', 'aria-label': 'Remove this note', text: '✕'});
        x.onclick = async () => {
          try { const d = await api('/api/map/notes/' + n.id, {method: 'DELETE'}); this.version = d.version; this.notes = d.notes; this.drawNotes(); }
          catch (e) { notice(e.message, 'error'); }
        };
        item.append(x);
      } else item.append(el('span'));
      item.append(el('div', {class: 'by'}, el('span', {text: n.name, translate: 'no'}), el('span', {text: ' · ' + when(n.at) + ' · '}), el('span', {text: left})));
      box.append(item);
    }
  }
  applyNotesAccess() {
    $('#mapNotesCard').classList.toggle('hidden', this.hidden);
    $('#mapLabels').classList.toggle('hidden', this.hidden);
    $$('#mapLegend .nk').forEach(n => n.classList.toggle('hidden', this.hidden));
    applyWidgets();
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
  drawSide() {
    const box = $('#mapSys'); box.textContent = '';
    const s = this.sel && this.system(this.sel);
    if (!s) {
      box.style.removeProperty('--c');
      box.append(el('p', {class: 'label', text: 'Pochven map'}),
        el('p', {class: 'small muted', style: 'margin:0 0 8px', text: this.hidden ? 'Click a system to see its gates. Notes about what is happening where are for higher roles.' : 'Click a system to see its gates and pin a note (hostiles, a camp, our fleet). Everyone who has the map notes sees them at once.'}),
        ...(this.hidden ? [] : [el('p', {class: 'small muted', style: 'margin:0 0 8px', text: 'Right-click a system (or hold it on a phone) to ping it at once.', 'data-ic': '📡'})]),
        el('p', {class: 'small muted', style: 'margin:0', text: 'Drag to move, scroll or pinch to zoom. Keys: + − zoom, 0 fit, F full screen, Esc close.'}));
      return;
    }
    box.style.setProperty('--c', KRAI_COLOURS[s.krai]);
    const gates = el('div', {class: 'gates'}, 'Gates to ');
    this.neighbours(s.name).forEach((n, i) => {
      if (i) gates.append(' · ');
      const b = el('button', {type: 'button', text: sysName(n), translate: 'no'}); b.onclick = () => this.selectSystem(n, true); gates.append(b);
    });
    const close = el('button', {class: 'chatbell', type: 'button', text: '✕ Close', style: 'margin-left:auto'});
    close.onclick = () => this.selectSystem(null);
    const pingHere = roomAllowed('map') && !this.hidden ? el('button', {class: 'chatbell', type: 'button', text: '📡 Ping', title: 'Send an intel ping about this system'}) : null;
    if (pingHere) pingHere.onclick = () => { openPings(s.name); $('#chatCard').scrollIntoView({block: 'nearest', behavior: 'smooth'}); };
    const here = pingHere && !me.preview ? pingsIn(s.name) : 0;
    const clearHere = here ? el('button', {class: 'chatbell', type: 'button', text: '🧹 ' + here, title: 'Clear the pings here'}) : null;
    if (clearHere) clearHere.onclick = () => clearPings(s.name);
    box.append(el('h3', {}, el('span', {text: sysName(s.name), title: s.name, translate: 'no'}), pingHere, clearHere, close), el('p', {class: 'sub', text: sysName(this.layout.krai[s.krai]) + (s.home ? ' · home system' : '')}), gates, tabs.mapKills.mkSysCard?.(s.name) || '',
      ...(this.hidden ? [] : [el('div', {class: 'notes', id: 'mapSysNotes'})]));
    if (this.hidden) return;
    if (this.canWrite) {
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
      const form = el('form', {class: 'noteform'}, el('p', {class: 'label', style: 'margin:12px 0 0', text: 'Pin a note'}), kinds, text, el('div', {class: 'row'}, hours, add));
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
      box.append(form);
    } else box.append(el('p', {class: 'small muted', style: 'margin:10px 0 0', text: 'Preview: this role could pin notes here.'}));
    this.renderNoteList($('#mapSysNotes'), this.notesOf(s.name), false);
  }
  selectSystem(name, centre) {
    this.sel = name && this.system(name) ? name : null;
    for (const [n, node] of Object.entries(this.nodes)) node.g.classList.toggle('sel', n === this.sel);
    for (const [a, b, line] of this.gates) line.classList.toggle('lit', !!this.sel && (a === this.sel || b === this.sel));
    this.renderSide();
    if (this.sel && centre) {
      const s = this.system(this.sel), r = stageSize();
      const k = Math.max(this.view.k, 0.9);
      this.setView(k, r.width / 2 - s.x * MAP_SCALE * k, r.height / 2 - s.y * MAP_SCALE * k, true);
    }
    if (this.sel && mwFloat()) { const st = mwState('sys'); if (st.off || st.min) { st.off = st.min = false; saveUi(); applyWidgets(); } }
    else if (this.sel && !this.side && window.innerWidth > 860) { this.side = true; this.applySide(); }
    if (this.sel && !$('#chatPings').classList.contains('hidden')) { $('#pingSystem').value = this.sel; fillPingGates(); }
  }
  setView(k, x, y, animate) {
    this.view = {k: mapZoom(k), x, y};
    const view = $('#mapView');
    view.classList.toggle('anim', !!animate);
    view.style.transition = animate ? 'transform .35s ease' : '';
    view.style.transform = `translate(${this.view.x}px,${this.view.y}px) scale(${this.view.k})`;
  }
  fit(animate) {
    if (!this.layout) return;
    const r = stageSize();
    if (!r.width || !r.height) return;
    const xs = this.layout.systems.map(s => s.x * MAP_SCALE), ys = this.layout.systems.map(s => s.y * MAP_SCALE);
    // Leave the toolbar's height free at the top, so it never covers a system (audit 2).
    const tools = $('#mapStage .maptools');
    const pad = 90, top = Math.max(50, tools ? tools.offsetTop + tools.offsetHeight + 6 : 0);
    const x0 = Math.min(...xs) - pad, x1 = Math.max(...xs) + pad, y0 = Math.min(...ys) - pad, y1 = Math.max(...ys) + pad;
    // Floating windows at the sides (map-windows.js): the systems fit between them while at
    // least half the map stays (2.9.3: Archee sat under the System window after Fit).
    let left = 0, right = r.width;
    if (mwFloat()) for (const box of $$('#mapWrap .mw')) {
      if (!box.offsetParent || box.classList.contains('min')) continue;
      const l = box.offsetLeft, w = box.offsetWidth;
      if (l + w / 2 < r.width / 2) left = Math.max(left, l + w + 6); else right = Math.min(right, l - 6);
    }
    if (right - left < r.width / 2) { left = 0; right = r.width; }
    const k = Math.min((right - left) / (x1 - x0), (r.height - top) / (y1 - y0));
    this.setView(k, left + (right - left - (x1 - x0) * k) / 2 - x0 * k, top + (r.height - top - (y1 - y0) * k) / 2 - y0 * k, animate);
    this.moved = false;
  }
  zoomAt(factor, px, py) {
    const k = mapZoom(this.view.k * factor), f = k / this.view.k;
    this.setView(k, px - (px - this.view.x) * f, py - (py - this.view.y) * f);
    this.moved = true;
  }
  // The system within 24 screen pixels of a tap (a finger is wider than a zoomed-out box).
  nearSystem(p) {
    if (!this.layout || !this.nodes) return null;
    const {k, x, y} = this.view, mx = (p[0] - x) / k, my = (p[1] - y) / k;
    let best = null, bestD = 24;
    for (const s of this.layout.systems) {
      const node = this.nodes[s.name];
      if (!node) continue;
      const dx = Math.max(0, Math.abs(mx - s.x * MAP_SCALE) - node.w / 2) * k;
      const dy = Math.max(0, Math.abs(my - s.y * MAP_SCALE) - node.h / 2) * k;
      const d = Math.hypot(dx, dy);
      if (d <= bestD) { best = s.name; bestD = d; }
    }
    return best;
  }
  zoomCentre(factor) { const r = stageSize(); this.zoomAt(factor, r.width / 2, r.height / 2); }
  applySide(float = mwFloat()) { $('#mapWrap').classList.toggle('noside', !this.side && !float); $('#mapSideBtn').classList.toggle('on', this.side); }
  toggleFull() {
    const wrap = $('#mapWrap');
    if (document.fullscreenElement) { document.exitFullscreen(); return; }
    if (wrap.classList.contains('full')) { wrap.classList.remove('full'); }
    else if (wrap.requestFullscreen) wrap.requestFullscreen().catch(() => wrap.classList.add('full'));
    else wrap.classList.add('full');
    setTimeout(() => this.updateFullButton(), 50);
  }
  updateFullButton() {
    const on = !!document.fullscreenElement || $('#mapWrap').classList.contains('full');
    $('#mapFull').textContent = on ? 'Exit full screen' : 'Full screen';
    $('#mapFull').classList.toggle('on', on);
  }
}
const map = new PochvenMap();

// Page size, side panel width and chat height: each viewer sets them for this browser.
const UI_KEY = 'wabotUi';
const UI = {};  // filled by initUi
function saveUi() { try { localStorage.setItem(UI_KEY, JSON.stringify(UI)); } catch { /* private window */ } }
function applyUi() {
  const scale = Math.min(1.6, Math.max(0.7, UI.scale || 1));
  document.documentElement.style.zoom = scale === 1 ? '' : String(scale);
  $('#uiReset').textContent = Math.round(scale * 100) + '%';
  if (UI.side) $('#mapWrap').style.setProperty('--side', UI.side + 'px');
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
  try { Object.assign(UI, JSON.parse(localStorage.getItem(UI_KEY)) || {}); } catch { /* private window */ }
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
