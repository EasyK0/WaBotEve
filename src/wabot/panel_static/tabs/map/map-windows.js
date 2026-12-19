import { $, $$ } from '/core/i18n.js';
import { el } from '/core/dom.js';
import { roomAllowed } from '/tabs/chat/chat.js';
import { UI, applyUi, map, pageZoom, saveUi } from '/tabs/map/map.js';
export { applyWidgets, initMapWindows, mwFloat, mwState, sizeMapToPage };

// Windows on the map (like Wanderer): they float over the map, are dragged by their bar (and snap
// to the edges and to each other), resized from the corner, folded or hidden; or they sit docked in
// the side panel as before. Each viewer's layout is kept in this browser.
const MW_NAMES = {sys: 'System', chat: 'Map chat', notes: "What's happening"};
// The System window is tall enough for the note form (kind, text, how long, Pin note) at once.
const MW_DEFAULT = {sys: {x: 10, w: 360, h: 480}, notes: {x: 10, below: 'sys', w: 360, h: 260}, chat: {r: 10, w: 390, h: 560}};
const mwOf = w => $(`#mapWrap .mw[data-w="${w}"]`);
// Floating windows cover the map on a narrow screen: there they are the person's own choice.
const mwFloat = () => window.innerWidth > 860 && (UI.float === true || (UI.float !== false && window.innerWidth > 1300));
function mwState(w) { UI.widgets = UI.widgets || {}; return (UI.widgets[w] = UI.widgets[w] || {}); }
function mwAvailable(w) { return w === 'chat' ? roomAllowed('map') : w === 'notes' ? !map.hidden : true; }
const mwTop0 = () => { const t = $('#mapStage .maptools'); return t.offsetTop + t.offsetHeight + 8; };
function mwPlace(w) {
  const box = mwOf(w), st = mwState(w), d = MW_DEFAULT[w], wrap = $('#mapWrap');
  const W = wrap.clientWidth, H = wrap.clientHeight;
  if (!W || !H) return;
  const width = Math.max(300, Math.min(st.w || d.w, W - 20));
  let y = st.y;
  if (y == null) y = d.below && mwOf(d.below).offsetParent ? mwOf(d.below).offsetTop + mwOf(d.below).offsetHeight + 6 : mwTop0();
  let x = st.x ?? (d.r != null ? W - width - d.r : d.x);
  x = Math.max(0, Math.min(x, W - 80)); y = Math.max(0, Math.min(y, H - 34));
  // "What's happening" saved before the System window grew may sit on it: then it goes just below.
  const sys = mwOf('sys');
  if (w === 'notes' && st.y != null && sys.offsetParent && x < sys.offsetLeft + sys.offsetWidth && x + width > sys.offsetLeft
    && y < sys.offsetTop + sys.offsetHeight && y + (st.h || d.h) > sys.offsetTop) y = Math.min(sys.offsetTop + sys.offsetHeight + 6, H - 34);
  // The System window grows for the note form only where "What's happening" still fits under it
  // above the bottom row of systems; without map notes it shows gates and help, so it stays short.
  const fallback = w !== 'sys' ? d.h : map.hidden ? 330 : Math.max(330, Math.min(d.h, H - y - MW_DEFAULT.notes.h - 130));
  const height = Math.max(120, Math.min(st.h || fallback, H - y - 6));
  Object.assign(box.style, {left: x + 'px', top: y + 'px', width: width + 'px', height: height + 'px'});
  // What was placed here is not the person's choice: the size observer saves only a size they changed.
  box.dataset.placed = Math.round(width) + 'x' + Math.round(height);
}
function applyWidgets() {
  const float = mwFloat(), wrap = $('#mapWrap');
  map.windows.placing = true;
  wrap.classList.toggle('float', float);
  $('#mapSideBtn').classList.toggle('hidden', float);
  for (const box of $$('#mapWrap .mw')) {
    const w = box.dataset.w, st = mwState(w);
    box.classList.toggle('na', !mwAvailable(w));
    box.classList.toggle('off', float && !!st.off);
    box.classList.toggle('min', float && !!st.min);
    box.querySelector('.mwmin').textContent = st.min ? '▢' : '–';
    box.querySelector('.mwmin').title = st.min ? 'Unfold' : 'Fold';
  }
  // A System window saved shorter than the note form needs (before 2.7.0, or an automatic height
  // saved by mistake when the map tab came back) takes the default size once more.
  const sys = mwState('sys');
  if (sys.tall !== 2) { if (sys.h < MW_DEFAULT.sys.h) delete sys.h; sys.tall = 2; saveUi(); }
  // Placed in order, so a window that sits below another by default finds it already placed.
  if (float) for (const w of ['sys', 'chat', 'notes']) mwPlace(w);
  else for (const box of $$('#mapWrap .mw')) box.removeAttribute('style');
  if (float) wrap.classList.remove('noside'); else map.applySide();
  clearTimeout(map.windows.placed); map.windows.placed = setTimeout(() => { map.windows.placing = false; }, 250);
}
function mwSnap(box, x, y) {
  const gap = 6, near = 12, w = box.offsetWidth, h = box.offsetHeight, wrap = $('#mapWrap');
  const xs = [0, wrap.clientWidth - w], ys = [0, wrap.clientHeight - h];
  for (const o of $$('#mapWrap .mw')) {
    if (o === box || !o.offsetParent) continue;
    const l = o.offsetLeft, t = o.offsetTop, r = l + o.offsetWidth, b = t + o.offsetHeight;
    xs.push(l, r + gap, l - w - gap, r - w); ys.push(t, b + gap, t - h - gap, b - h);
  }
  const pick = (v, list) => { let best = v, dist = near; for (const c of list) if (Math.abs(c - v) < dist) { dist = Math.abs(c - v); best = c; } return best; };
  return [pick(x, xs), pick(y, ys)];
}
function renderWidgetsMenu() {
  const menu = $('#mapWidgetsMenu'), float = mwFloat();
  menu.textContent = '';
  if (window.innerWidth <= 860) menu.append(el('p', {class: 'small muted', style: 'margin:4px 8px', text: 'On a small screen the windows sit under the map.'}));
  for (const w of Object.keys(MW_NAMES)) {
    if (!mwAvailable(w)) continue;
    const box = el('input', {type: 'checkbox'});
    box.checked = !mwState(w).off; box.disabled = !float;
    box.onchange = () => { Object.assign(mwState(w), {off: !box.checked, min: false}); saveUi(); applyWidgets(); };
    menu.append(el('label', {'data-ic': {sys: '🛰️', chat: '💬', notes: '📌'}[w]}, box, el('span', {text: MW_NAMES[w]})));
  }
  const fl = el('input', {type: 'checkbox'});
  fl.checked = mwFloat(); fl.disabled = window.innerWidth <= 860;
  fl.onchange = () => { UI.float = fl.checked; saveUi(); applyWidgets(); renderWidgetsMenu(); };
  const reset = el('button', {type: 'button', 'data-ic': '↺', text: 'Reset layout'});
  reset.onclick = () => { delete UI.widgets; UI.float = undefined; saveUi(); applyWidgets(); renderWidgetsMenu(); };
  menu.append(el('hr'), el('label', {}, fl, el('span', {text: 'Floating windows over the map'})), reset);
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

function initMapWindows() {
  for (const box of $$('#mapWrap .mw')) {
    const w = box.dataset.w, bar = box.querySelector('.mwbar');
    const fold = el('button', {type: 'button', class: 'mwmin', title: 'Fold', text: '–'});
    const hide = el('button', {type: 'button', class: 'mwx', title: 'Hide (show it again under Windows)', text: '×'});
    bar.textContent = '';
    bar.append(el('span', {class: 't'}, el('span', {text: MW_NAMES[w]}), w === 'notes' ? el('span', {class: 'n', id: 'mapCountBar'}) : ''), fold, hide);
    fold.onclick = () => { const st = mwState(w); st.min = !st.min; saveUi(); applyWidgets(); };
    hide.onclick = () => { mwState(w).off = true; saveUi(); applyWidgets(); };
    bar.addEventListener('dblclick', e => { if (!e.target.closest('button')) fold.onclick(); });
    box.addEventListener('pointerdown', () => { if (mwFloat()) box.style.zIndex = String(++map.windows.z); }, true);
    bar.addEventListener('pointerdown', e => {
      if (e.button !== 0 || e.target.closest('button') || !mwFloat()) return;
      e.preventDefault(); bar.setPointerCapture(e.pointerId); box.classList.add('moving');
      const wrap = $('#mapWrap'), zoom = pageZoom(box), sx = e.clientX, sy = e.clientY, ox = box.offsetLeft, oy = box.offsetTop;
      const move = ev => {
        let x = Math.max(0, Math.min(ox + (ev.clientX - sx) / zoom, wrap.clientWidth - 80));
        let y = Math.max(0, Math.min(oy + (ev.clientY - sy) / zoom, wrap.clientHeight - 34));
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
      if (map.windows.placing || !mwFloat() || box.classList.contains('min') || !box.offsetWidth || !box.offsetHeight || !box.style.width) return;
      const size = {w: Math.round(parseFloat(box.style.width)), h: Math.round(parseFloat(box.style.height))};
      if (box.dataset.placed === size.w + 'x' + size.h) return;
      box.dataset.placed = size.w + 'x' + size.h;
      Object.assign(mwState(w), size);
      clearTimeout(saveSoon); saveSoon = setTimeout(saveUi, 300);
    }).observe(box);
  }
  $('#mapWidgetsBtn').onclick = e => {
    e.stopPropagation();
    const menu = $('#mapWidgetsMenu'), open = menu.classList.contains('hidden');
    if (open) renderWidgetsMenu();
    menu.classList.toggle('hidden', !open);
    $('#mapWidgetsBtn').setAttribute('aria-expanded', String(open));
    $('#mapWidgetsBtn').classList.toggle('on', open);
  };
  document.addEventListener('pointerdown', e => {
    if (!e.target.closest('.mwmenuwrap') && !$('#mapWidgetsMenu').classList.contains('hidden')) {
      $('#mapWidgetsMenu').classList.add('hidden'); $('#mapWidgetsBtn').setAttribute('aria-expanded', 'false'); $('#mapWidgetsBtn').classList.remove('on');
    }
  });
  // The map's own size changes when its tab opens, in full screen and when the window is resized.
  new ResizeObserver(() => {
    const wrap = $('#mapWrap'), st = map.windows;
    if (wrap.clientWidth === st.wrapW && wrap.clientHeight === st.wrapH) return;
    st.wrapW = wrap.clientWidth; st.wrapH = wrap.clientHeight;
    clearTimeout(st.resize); st.resize = setTimeout(applyWidgets, 60);
  }).observe($('#mapWrap'));
  window.addEventListener('resize', () => { clearTimeout(map.windows.resize); map.windows.resize = setTimeout(applyWidgets, 150); });
  if ($('header')) new ResizeObserver(sizeMapToPage).observe($('header'));
  window.addEventListener('resize', sizeMapToPage);
  applyUi();
  sizeMapToPage();
  applyWidgets();
}
