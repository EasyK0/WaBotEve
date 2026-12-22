import { $, $$ } from '/core/i18n.js';
import { el, keepFocus } from '/core/dom.js';
import { chat, roomAllowed } from '/tabs/chat/chat.js';
import { placeChat } from '/tabs/chat/chat-view.js';
import { UI, applyUi, map, pageZoom, saveUi } from '/tabs/map/map.js';
import { tabs } from '/core/tabs.js';
export { applyWidgets, closeMapMenus, initMapWindows, mwFloat, mwPhone, mwState, raise, renderShowMenu, showOutside, sizeMapToPage };

// Windows on the map (like Wanderer): they can float over the map, are dragged by their bar (and snap
// to the edges and to each other), resized from the corner or folded (double-click on the bar).
// Players, chat and notes share one window; it sits in a side panel until it is undocked. Each viewer's
// layout is kept in this browser.
// The System window opens with a click on a system and has its own ×, so it is not listed here.
const MW_NAMES = {main: 'Players, chat, notes', out: 'Outside Pochven'};
const mwOf = w => $(`#mapWrap .mw[data-w="${w}"]`);
const mwPhone = () => window.innerWidth <= 860;  // there the windows sit under the map
const mwFloat = () => !mwPhone() && UI.float === true;
const mwPlain = v => (v && typeof v === 'object' ? v : {});  // whatever this browser stored
function mwState(w) { UI.windows = mwPlain(UI.windows); return (UI.windows[w] = mwPlain(UI.windows[w])); }
const mwClamp = (low, v, high) => Math.round(Math.max(low, Math.min(v, high)));
// Pochven is a triangle: its upper corners and its middle are free, so the windows start there.
function mwDefault(w, W, H, top) {
  if (w === 'out') return {x: 14, y: top, w: mwClamp(250, W * 0.186, 330), max: Math.max(120, H * 0.56 - top)};
  const width = map.pane === 'chat' ? mwClamp(330, W * 0.23, 440) : mwClamp(270, W * 0.195, 360);
  const height = Math.max(300, H * (map.pane === 'chat' ? 0.52 : 0.565) - top);
  if (w === 'main') return {x: W - width - 14, y: top, w: width, h: height};
  // The System window. On a narrow map it would reach under the one above: it starts below it,
  // but never so low that nothing of it is left (an enlarged page).
  const mid = mwClamp(520, W * 0.39, 660), under = (W + mid) / 2 > W - width - 14 && !mwState('main').off && mwFloat() ? top + height + 8 : 0;
  return {x: (W - mid) / 2, y: Math.max(H * 0.475, Math.min(under, H - 236)), w: mid, h: mwClamp(230, H * 0.365, 460)};
}
const mwTop0 = () => { const t = $('#mapStage .maptools'); return t.offsetTop + t.offsetHeight + 10; };
function mwPlace(w) {
  const box = mwOf(w), st = mwState(w), W = $('#mapStage').clientWidth, H = $('#mapStage').clientHeight;
  if (!W || !H) return;
  const d = mwDefault(w, W, H, mwTop0()), width = Math.max(w === 'sys' ? 340 : 240, Math.min(st.w || d.w, W - 20));
  const x = Math.max(0, Math.min(st.x ?? d.x, W - 80)), y = Math.max(0, Math.min(st.y ?? d.y, H - 44));
  const height = st.h || d.h ? Math.round(Math.max(120, Math.min(st.h || d.h, H - y - 6))) : 0;
  Object.assign(box.style, {left: x + 'px', top: y + 'px', width: width + 'px', height: height ? height + 'px' : '', maxHeight: height ? '' : Math.min(d.max, H - y - 6) + 'px'});
  // What was placed here is not the person's choice: the size observer saves only a size they changed.
  box.dataset.placed = Math.round(width) + 'x' + height;
}
// The only place that decides about this window: two of them made the docked map jump.
function showOutside(any) {
  map.windows.outside = any;
  mwOf('out').classList.toggle('na', !any || !mwFloat());
}
function applyWidgets() {
  const float = mwFloat(), phone = mwPhone(), dock = !float && !phone, wrap = $('#mapWrap');
  const main = mwState('main');
  map.windows.placing = true;
  wrap.classList.toggle('float', float);
  wrap.classList.toggle('dock', dock);
  wrap.classList.toggle('noside', dock && !!main.off);
  wrap.classList.toggle('picked', !!map.sel);
  mwOf('sys').classList.toggle('na', !map.sel);
  showOutside(map.windows.outside);
  for (const box of $$('#mapWrap .mw')) {
    const st = mwState(box.dataset.w), loose = float || (dock && box.dataset.w === 'sys');
    box.classList.toggle('off', !phone && !!st.off && box.dataset.w !== 'sys');
    box.classList.toggle('min', loose && !!st.min);
    if (loose) mwPlace(box.dataset.w); else box.removeAttribute('style');
  }
  showPane(map.pane);
  clearTimeout(map.windows.placed); map.windows.placed = setTimeout(() => { map.windows.placing = false; }, 250);
}
// Players, Chat or Notes in the shared window; a role without the map chat or notes gets no tab.
function showPane(pane) {
  const may = {players: true, chat: roomAllowed('map'), notes: !map.hidden};
  if (!may[pane]) pane = 'players';
  for (const b of $$('#mapPanes [data-pane]')) {
    const on = b.dataset.pane === pane;
    b.classList.toggle('hidden', !may[b.dataset.pane]); b.classList.toggle('on', on); b.setAttribute('aria-selected', String(on));
  }
  $('#mapPlayers').classList.toggle('hidden', pane !== 'players');
  $('#mapChatSlot').classList.toggle('hidden', pane !== 'chat');
  $('#mapNotes').classList.toggle('hidden', pane !== 'notes');
}
function mwSnap(box, x, y) {
  const gap = 6, near = 12, w = box.offsetWidth, h = box.offsetHeight, stage = $('#mapStage');
  const xs = [0, stage.clientWidth - w], ys = [0, stage.clientHeight - h];
  for (const o of $$('#mapWrap .mw')) {
    if (o === box || !o.offsetParent) continue;
    const l = o.offsetLeft, t = o.offsetTop, r = l + o.offsetWidth, b = t + o.offsetHeight;
    xs.push(l, r + gap, l - w - gap, r - w); ys.push(t, b + gap, t - h - gap, b - h);
  }
  const pick = (v, list) => { let best = v, dist = near; for (const c of list) if (Math.abs(c - v) < dist) { dist = Math.abs(c - v); best = c; } return best; };
  return [pick(x, xs), pick(y, ys)];
}

// The Show and More menus.
function menuCheck(text, checked, change, key) {
  const box = el('input', {type: 'checkbox'});
  box.checked = checked; box.onchange = () => change(box.checked);
  return el('label', {}, box, el('span', {text}), key ? el('kbd', {text: key, translate: 'no'}) : null);
}
function menuPick(items, value, change) {
  return el('div', {class: 'mkrow'}, ...items.map(([label, v]) => {
    const b = el('button', {type: 'button', class: v === value ? 'on' : '', 'aria-pressed': String(v === value), text: label});
    b.onclick = () => change(v);
    return b;
  }));
}
function renderShowMenu() { keepFocus($('#mapShowMenu'), fillShowMenu); }
function fillShowMenu() {
  const menu = $('#mapShowMenu');
  if (menu.classList.contains('hidden')) return;
  const parts = [el('h3', {text: 'Show'}),
    menuCheck('Players', UI.mapPlayers !== false, on => { UI.mapPlayers = on; saveUi(); map.draw(); map.sideChanged('pilots'); })];
  if (!map.hidden) parts.push(menuCheck('Notes on map', map.labels, on => { map.labels = on; map.savePrefs(); map.draw(); }));
  parts.push(...(tabs.mapKills.mkOptions?.(menuCheck, menuPick) || []));
  if (!mwPhone()) {
    parts.push(el('hr'), el('p', {class: 'mkh', text: 'Windows'}));
    for (const [w, name] of Object.entries(MW_NAMES)) {
      if (w === 'out' && !mwFloat()) continue;
      parts.push(menuCheck(name, !mwState(w).off, on => { Object.assign(mwState(w), {off: !on, min: false}); saveUi(); applyWidgets(); }));
    }
  }
  menu.replaceChildren(...parts);
}
function renderMoreMenu() {
  const item = (text, key, click) => {
    const b = el('button', {type: 'button'}, el('span', {text}), key ? el('kbd', {text: key, translate: 'no'}) : null);
    b.onclick = () => { closeMapMenus(); click(); };
    return b;
  };
  const full = $('#mapWrap').classList.contains('full');
  $('#mapMoreMenu').replaceChildren(el('h3', {text: 'More'}), ...(mwPhone() ? [] : [
    menuCheck('Dock windows in a side panel', !mwFloat(), on => { UI.float = !on; saveUi(); applyWidgets(); }),
    item('Open in a new window', '', () => window.open(location.origin + '/#map', 'pochvenMap', 'popup,width=1500,height=900'))]),
  item(full ? 'Exit full screen' : 'Full screen', 'F', () => map.toggleFull()),
  ...(mwPhone() ? [] : [item('Reset layout', '', () => { delete UI.windows; delete UI.float; delete UI.side; delete UI.inviteOff; applyUi(); applyWidgets(); saveUi(); tabs.mapPlayers.drawPlayers?.(); map.fit(true); })]),
  el('p', {class: 'mknote', text: 'Drag to move, scroll or pinch to zoom. Keys: + − zoom, 0 fit, Esc close. Right-click a system (or hold it on a phone) to ping it.'}));
}
const MAP_MENUS = [['#mapShow', '#mapShowMenu', renderShowMenu], ['#mapMore', '#mapMoreMenu', renderMoreMenu]];
function closeMapMenus() {
  for (const [button, menu] of MAP_MENUS) { $(menu).classList.add('hidden'); $(button).setAttribute('aria-expanded', 'false'); }
}
// The map takes the whole window under the menu: its height is the window's, in CSS pixels
// (the page size setting zooms everything), minus the menu bar.
function sizeMapToPage() {
  const zoom = parseFloat(document.documentElement.style.zoom) || 1, head = $('header');
  const headH = head ? head.offsetHeight : 0, dockH = $('#dock') ? $('#dock').offsetHeight : 0;
  // The preview bar of an admin's "View as" sits above the map: the map gets the rest.
  const bar = $('#previewBar'), barH = bar && bar.offsetParent ? bar.offsetHeight + (parseFloat(getComputedStyle(bar).marginBottom) || 0) : 0;
  document.documentElement.style.setProperty('--head-h', headH * zoom + 'px');
  document.documentElement.style.setProperty('--map-h', Math.max(360, Math.floor(innerHeight / zoom - headH - dockH - barH)) + 'px');
}

// The clicked window comes to the front, below the map's buttons and menus (z-index 900).
function raise(box = mwOf('sys')) {
  if (!box.style.left || Number(box.style.zIndex) === map.windows.z) return;
  if (map.windows.z > 800) { for (const other of $$('#mapWrap .mw')) other.style.zIndex = ''; map.windows.z = 4; }
  box.style.zIndex = String(++map.windows.z);
}
function initMapWindows() {
  for (const box of $$('#mapWrap .mw')) {
    const w = box.dataset.w, bar = box.querySelector('.mwbar');
    bar.title = 'Drag to move, double-click to fold';
    bar.addEventListener('dblclick', e => { if (e.target.closest('button') || !box.style.left) return; const st = mwState(w); st.min = !st.min; saveUi(); applyWidgets(); });
    box.addEventListener('pointerdown', () => raise(box), true);
    bar.addEventListener('pointerdown', e => {
      if (e.button !== 0 || e.target.closest('button') || !box.style.left) return;
      e.preventDefault(); bar.setPointerCapture(e.pointerId); box.classList.add('moving');
      const stage = $('#mapStage'), zoom = pageZoom(box), sx = e.clientX, sy = e.clientY, ox = box.offsetLeft, oy = box.offsetTop;
      const move = ev => {
        let x = Math.max(0, Math.min(ox + (ev.clientX - sx) / zoom, stage.clientWidth - 80));
        let y = Math.max(0, Math.min(oy + (ev.clientY - sy) / zoom, stage.clientHeight - 44));
        [x, y] = mwSnap(box, Math.round(x), Math.round(y));
        box.style.left = x + 'px'; box.style.top = y + 'px';
        Object.assign(mwState(w), {x, y});
      };
      const up = () => { box.classList.remove('moving'); bar.removeEventListener('pointermove', move); bar.removeEventListener('pointerup', up); bar.removeEventListener('pointercancel', up); saveUi(); };
      bar.addEventListener('pointermove', move); bar.addEventListener('pointerup', up); bar.addEventListener('pointercancel', up);
    });
    // The corner handle (CSS resize) changes the size; keep it.
    let saveSoon = null;
    new ResizeObserver(() => {
      if (map.windows.placing || box.classList.contains('min') || !box.offsetHeight || !box.style.width || !box.style.height) return;
      const size = {w: Math.round(parseFloat(box.style.width)), h: Math.round(parseFloat(box.style.height))};
      if (box.dataset.placed === size.w + 'x' + size.h) return;
      box.dataset.placed = size.w + 'x' + size.h;
      box.style.maxHeight = '';
      Object.assign(mwState(w), size);
      clearTimeout(saveSoon); saveSoon = setTimeout(saveUi, 300);
    }).observe(box);
  }
  for (const b of $$('#mapPanes [data-pane]')) b.onclick = () => {
    map.pane = b.dataset.pane; map.savePrefs(); applyWidgets();
    if (map.pane === 'chat') { placeChat(chat.seenId('map')); chat.updateUnread(); }
  };
  for (const [button, menu, render] of MAP_MENUS) $(button).onclick = () => {
    const open = $(menu).classList.contains('hidden');
    closeMapMenus();
    if (!open) return;
    $(menu).classList.remove('hidden'); $(button).setAttribute('aria-expanded', 'true');
    render();
  };
  document.addEventListener('pointerdown', e => { if (!e.target.closest('.mwmenuwrap')) closeMapMenus(); });
  document.addEventListener('keydown', e => {
    const open = e.key === 'Escape' && !e.defaultPrevented && MAP_MENUS.find(([, menu]) => !$(menu).classList.contains('hidden'));
    if (open) { closeMapMenus(); $(open[0]).focus(); e.preventDefault(); }
  });
  // The map's own size changes when its tab opens, in full screen and when the window is resized.
  new ResizeObserver(() => {
    const stage = $('#mapStage'), st = map.windows;
    if (stage.clientWidth === st.wrapW && stage.clientHeight === st.wrapH) return;
    st.wrapW = stage.clientWidth; st.wrapH = stage.clientHeight;
    clearTimeout(st.resize); st.resize = setTimeout(applyWidgets, 60);
  }).observe($('#mapStage'));
  // The message about missing EVE data takes a line above the buttons: the rest moves down.
  // The legend grows when the players come.
  const room = new ResizeObserver(() => { applyWidgets(); if (!map.moved) map.fit(); });
  room.observe($('#mapStage .maptools')); room.observe($('#mapLegend'));
  window.addEventListener('resize', () => { clearTimeout(map.windows.resize); map.windows.resize = setTimeout(applyWidgets, 150); });
  if ($('header')) new ResizeObserver(sizeMapToPage).observe($('header'));
  window.addEventListener('resize', sizeMapToPage);
  applyUi();
  sizeMapToPage();
  applyWidgets();
}
