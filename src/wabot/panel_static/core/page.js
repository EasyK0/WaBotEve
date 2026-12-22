import { $, $$, SYSNAMES, me, sysName, tab, tr } from '/core/i18n.js';
import { el, notice } from '/core/dom.js';
import { refreshTab } from '/core/refresh.js';
import { refreshStatus } from '/core/status.js';
import { map } from '/tabs/map/map.js';
import { applyWidgets } from '/tabs/map/map-windows.js';
import { tabs } from '/core/tabs.js';
export { initPage };

function initPage() {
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
  document.addEventListener('fullscreenchange', () => { if (!document.fullscreenElement) map.leaveFull(); setTimeout(applyWidgets, 60); });
  $('#mapFind').addEventListener('change', () => {
    const name = $('#mapFind').value.trim().toLowerCase();
    const en = SYSNAMES.alias.get(name) || name;
    const all = map.layout ? map.layout.systems : [];
    const s = all.find(x => x.name.toLowerCase() === en.toLowerCase())
      || all.find(x => x.name.toLowerCase().startsWith(name) || sysName(x.name).toLowerCase().startsWith(name));
    if (!name) return;
    if (s) map.selectSystem(s.name, true);
    else if (!tabs.mapPlayers.findPlayer?.(name)) { notice(tr('No system or player called {0}.').replace('{0}', () => $('#mapFind').value.trim())); return; }
    $('#mapFind').value = ''; $('#mapFind').blur();
  });
  document.addEventListener('keydown', e => {
    if (e.defaultPrevented || tab !== 'map' || e.ctrlKey || e.metaKey || e.altKey || e.target.closest('input,textarea,select,[contenteditable]') || e.target.isContentEditable) return;
    if (e.key === '+' || e.key === '=') map.zoomCentre(1.3);
    else if (e.key === '-' || e.key === '_') map.zoomCentre(1 / 1.3);
    else if (e.key === '0') map.fit(true);
    else if (e.key === 'f' || e.key === 'F') map.toggleFull();
    else if ((e.key === 'k' || e.key === 'K') && tabs.mapKills.mkAllowed?.()) tabs.mapKills.mkToggle();
    else if (e.key === 'Escape') { if (!map.leaveFull()) map.selectSystem(null); }
    else return;
    e.preventDefault();
  });
  // Back from the background: the tables are fresh at once, not after the next 5 s step.
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && me) { refreshStatus(); refreshTab(); }
  });
}
