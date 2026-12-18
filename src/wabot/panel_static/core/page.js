import '/tabs/map/kills.js';  // runs before this file (load order, ADR 0004)
import { $, $$, SYSNAMES, me, sysName, tab } from '/core/i18n.js';
import { el } from '/core/dom.js';
import { refreshTab } from '/core/refresh.js';
import { refreshStatus } from '/core/status.js';
import { fitMap, map, selectSystem, toggleMapFull, updateFullButton, zoomCentre } from '/tabs/map/map.js';
import { applyWidgets } from '/tabs/map/map-windows.js';
import { mkAllowed, mkToggle } from '/tabs/map/kills.js';

// An eye on every password box shows what was typed (2026-12-01).
for (const input of $$('input[type=password]')) {
  const eye = el('button', {type: 'button', class: 'pweye', title: 'Show password', 'aria-label': 'Show password', 'aria-pressed': 'false', text: '👁'});
  const wrap = el('span', {class: 'pwwrap'});
  input.replaceWith(wrap); wrap.append(input, eye);
  const hide = () => { input.type = 'password'; eye.classList.remove('on'); eye.setAttribute('aria-pressed', 'false'); eye.title = 'Show password'; eye.setAttribute('aria-label', eye.title); };
  eye.onclick = () => {
    if (input.type !== 'password') { hide(); input.focus(); return; }
    input.type = 'text'; eye.classList.add('on'); eye.setAttribute('aria-pressed', 'true');
    eye.title = 'Hide password'; eye.setAttribute('aria-label', eye.title);
    input.focus();
  };
  if (input.form) input.form.addEventListener('submit', hide);
}
document.addEventListener('fullscreenchange', () => { updateFullButton(); setTimeout(applyWidgets, 60); });
$('#mapFind').addEventListener('change', () => {
  const name = $('#mapFind').value.trim().toLowerCase();
  const en = SYSNAMES.alias.get(name) || name;
  const all = map.layout ? map.layout.systems : [];
  const s = all.find(x => x.name.toLowerCase() === en.toLowerCase())
    || all.find(x => x.name.toLowerCase().startsWith(name) || sysName(x.name).toLowerCase().startsWith(name));
  if (name && s) { selectSystem(s.name, true); $('#mapFind').value = ''; $('#mapFind').blur(); }
});
document.addEventListener('keydown', e => {
  if (tab !== 'map' || e.ctrlKey || e.metaKey || e.altKey || e.target.closest('input,textarea,select')) return;
  if (e.key === '+' || e.key === '=') zoomCentre(1.3);
  else if (e.key === '-' || e.key === '_') zoomCentre(1 / 1.3);
  else if (e.key === '0') fitMap(true);
  else if (e.key === 'f' || e.key === 'F') toggleMapFull();
  else if ((e.key === 'k' || e.key === 'K') && mkAllowed()) mkToggle();
  else if (e.key === 'Escape') { if ($('#mapWrap').classList.contains('full')) { $('#mapWrap').classList.remove('full'); updateFullButton(); } else selectSystem(null); }
  else return;
  e.preventDefault();
});

// Back from the background: the tables are fresh at once, not after the next 5 s step.
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && me) { refreshStatus(); refreshTab(); }
});
