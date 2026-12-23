import { $, me, previewRole } from '/core/i18n.js';
import { api, el, notice } from '/core/dom.js';
import { applyAccess, openTab } from '/core/roles.js';
import { refreshTab } from '/core/refresh.js';
import { reloadPage } from '/core/status.js';
import { tabs } from '/core/tabs.js';
import { svgEl } from '/tabs/map/map.js';
export { STATUS_ORDER, STATUS_WORDS, closeStatusMenu, initStatusMenu, learnMine, statusIcon };

// Statuses (2.13.0), like Discord's: each one is a shape, a colour and a word, so nobody has
// to tell them apart by colour alone. The menu opens from the own picture, top right.
const STATUS_WORDS = {online: 'Online', idle: 'Idle (AFK)', dnd: 'Do Not Disturb', invisible: 'Invisible',
  offline: 'Offline', nodata: 'No data', warn: 'Needs a new login'};
const STATUS_ORDER = ['online', 'idle', 'dnd', 'invisible', 'offline', 'nodata'];
const STATUS_MENU = [['online', 'You are on the map.'], ['idle', 'On the map, marked as away.'],
  ['dnd', 'On the map. This page sends you no notifications.'],
  ['invisible', 'You look offline to other players. Writing in chat still shows you are here.']];
const STATUS_SHAPES = {
  online: {d: 'M8 1.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13Z', fill: 'currentColor'},
  idle: {d: 'M9.5 1.6A6.6 6.6 0 1 0 14.6 10.4 5.6 5.6 0 0 1 9.5 1.6Z', fill: 'currentColor'},
  dnd: {d: 'M8 1.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13ZM4.4 6.9h7.2v2.2H4.4Z', fill: 'currentColor', 'fill-rule': 'evenodd'},
  invisible: {d: 'M8 2.4a5.6 5.6 0 1 0 0 11.2A5.6 5.6 0 0 0 8 2.4Z', fill: 'none', stroke: 'currentColor', 'stroke-width': 2.4, 'stroke-dasharray': '3.2 2.7'},
  offline: {d: 'M8 2.6a5.4 5.4 0 1 0 0 10.8A5.4 5.4 0 0 0 8 2.6Z', fill: 'none', stroke: 'currentColor', 'stroke-width': 2.6},
  nodata: {d: 'M3 6.9h10v2.2H3Z', fill: 'currentColor'},
  // The skull of the kills on the map.
  kill: {d: 'M8 1C4.1 1 1.3 3.7 1.3 7.2c0 2.1 1 3.8 2.7 4.8v2a1 1 0 0 0 1 1h6a1 1 0 0 0 1-1v-2c1.7-1 2.7-2.7 2.7-4.8C14.7 3.7 11.9 1 8 1ZM5.3 6a1.8 1.8 0 1 1 0 3.6A1.8 1.8 0 0 1 5.3 6Zm5.4 0a1.8 1.8 0 1 1 0 3.6A1.8 1.8 0 0 1 10.7 6ZM8 9.5l1 2H7Z', fill: 'currentColor', 'fill-rule': 'evenodd'},
  warn: {d: 'M8 1 15.5 14.5H.5ZM7.1 6v4.2h1.8V6ZM7.1 11.4v1.7h1.8v-1.7Z', fill: 'currentColor', 'fill-rule': 'evenodd'},
};
function statusIcon(status, size = 16) {
  const icon = svgEl('svg', {class: 'psi ' + status, width: size, height: size, viewBox: '0 0 16 16', 'aria-hidden': 'true'});
  icon.append(svgEl('path', STATUS_SHAPES[status] || STATUS_SHAPES.nodata));
  return icon;
}

function closeStatusMenu() {
  const menu = $('#statusMenu');
  if (menu) menu.remove();
  $('#me').setAttribute('aria-expanded', 'false');
}
// The own name, status and rights as the server has them: the status may be changed in another
// window, and FC given or taken, while this page is open. `was`: the status when the question
// was sent; an answer from before a change made here does not undo it.
function learnMine(mine, was) {
  if (!me || me.preview || previewRole || !mine) return;
  // Other pages are open to them now: the page starts again with what is allowed. The two
  // rights about other players change the map as it is.
  const pages = tabs => String(tabs.filter(tab => tab !== 'approved' && tab !== 'fc'));
  if (mine.tabs && pages(mine.tabs) !== pages(me.tabs)) reloadPage();
  const status = me.status === was ? mine.status : me.status, lost = me.sees_everyone && !mine.sees_everyone;
  const {name = me.name, tabs: open = me.tabs, roles: held = me.roles} = mine;
  if (status === me.status && mine.sees_everyone === me.sees_everyone && JSON.stringify([name, open, held]) === JSON.stringify([me.name, me.tabs, me.roles])) return;
  Object.assign(me, {name, status, sees_everyone: mine.sees_everyone, tabs: open, roles: held});
  if (lost) tabs.mapPlayers.resetPlayers?.();
  applyAccess();
}
async function saveStatus(status) {
  closeStatusMenu(); $('#me').focus();
  try {
    me.status = (await api('/api/me/status', {method: 'PUT', body: {status}})).status;
    applyAccess(); refreshTab();
  } catch (e) { notice(e.message, 'error'); }
}
function openStatusMenu() {
  const menu = el('div', {id: 'statusMenu', class: 'statusmenu', role: 'menu'});
  // "View as" shows a role, not a person: no status to change there.
  if (!me.preview) {
    for (const [status, text] of STATUS_MENU) {
      const b = el('button', {type: 'button', role: 'menuitemradio', 'aria-checked': String(me.status === status), class: me.status === status ? 'on' : ''},
        statusIcon(status, 18), el('b', {text: STATUS_WORDS[status]}), el('span', {class: 'tick', text: me.status === status ? '✓' : ''}), el('span', {class: 'd', text}));
      b.onclick = () => saveStatus(status);
      menu.append(b);
    }
    menu.append(el('hr'));
  }
  const account = el('button', {type: 'button', role: 'menuitem'}, el('span'), el('b', {text: 'Account'}));
  account.onclick = () => { closeStatusMenu(); openTab('account'); };
  menu.append(account);
  $('#me').after(menu);
  $('#me').setAttribute('aria-expanded', 'true');
  (menu.querySelector('.on') || menu.querySelector('button')).focus();
}
function initStatusMenu() {
  $('#me').onclick = () => { if ($('#statusMenu')) closeStatusMenu(); else openStatusMenu(); };
  document.addEventListener('pointerdown', e => { if ($('#statusMenu') && !e.target.closest('#statusMenu, #me')) closeStatusMenu(); });
  document.addEventListener('keydown', e => {
    const menu = $('#statusMenu');
    if (!menu) return;
    if (e.key === 'Escape') { closeStatusMenu(); $('#me').focus(); e.preventDefault(); return; }
    const step = {ArrowDown: 1, ArrowUp: -1}[e.key];
    if (!step) return;
    const all = [...menu.querySelectorAll('button')], at = all.indexOf(document.activeElement);
    all[(at + step + all.length) % all.length].focus();
    e.preventDefault();
  });
}
