import {
  $, $$, ROLE_CHOICES, ROLE_TABS, TAB_NAMES, THEME_KEY, applyTheme, me, previewRole, realAdmin,
  roles, setLive, setMe, setPreviewRole, setRoles, setTab, tab, tr
} from '/core/i18n.js';
import { api, clearNotice, el, notice, viewChanged } from '/core/dom.js';
import { refreshTab } from '/core/refresh.js';
import { tabs } from '/core/tabs.js';
import { statusIcon } from '/core/player-status.js';
import {
  CHAT_SEEN_KEY, avatarImg, chat, roomAllowed, roomKey, roomTab, storeGet
} from '/tabs/chat/chat.js';
import { disablePush } from '/tabs/chat/push.js';
import { placeChat } from '/tabs/chat/chat-view.js';
import { map } from '/tabs/map/map.js';
import { sizeMapToPage } from '/tabs/map/map-windows.js';
export { applyAccess, canSee, initRoles, loadRoles, openTab };

// Tabs and servers ----------------------------------------------------------

// Roles and the admin's "View as" preview -------------------------------------

// Also asked while the session ends and nobody is logged in any more: then nothing.
function canSee(name) { return !ROLE_CHOICES.includes(name) || !!me?.tabs.includes(name); }
function applyAccess() {
  $('#me').textContent = '';
  // The name stays as written; only " · admin" and " · viewing as" are page words (audit 5, 5C-4).
  $('#me').append(el('span', {class: 'avstatus'}, avatarImg(me.avatar), me.preview ? '' : statusIcon(me.status)), el('span', {class: 'hide-sm', text: me.username, translate: 'no'}),
    el('span', {class: 'hide-sm', text: me.preview ? ' · viewing as ' + me.preview : me.admin ? ' · admin' : (me.role !== 'trusted' ? ' · ' + me.role : '') + (me.sees_everyone ? ' · FC' : '')}));
  $('#appVersion').textContent = me.version ? 'v' + me.version : '';
  $('#homeHello').replaceChildren('Welcome back, ', el('em', {text: me.username, translate: 'no'}));
  $$('.admin-only').forEach(node => node.classList.toggle('hidden', !(me.admin || (me.moderator && node.classList.contains('mod-ok')))));
  $$('button[data-tab]').forEach(b => { if (ROLE_TABS.includes(b.dataset.tab)) b.classList.toggle('hidden', !canSee(b.dataset.tab)); });
  $$('.sees-all').forEach(node => node.classList.toggle('hidden', !me.sees_everyone));
  if (tab === 'activity' && !me.sees_everyone) { tabs.activity.resetActivity?.(); openTab('home'); }
  $$('[data-needs]').forEach(node => node.classList.toggle('hidden', !canSee(node.dataset.needs)));
  $$('[data-lacks]').forEach(node => node.classList.toggle('hidden', canSee(node.dataset.lacks)));
  $('#previewBar').classList.toggle('hidden', !me.preview);
  $('#previewText').textContent = me.preview ? 'Preview: you see the page as the role "' + me.preview + '" sees it. Nothing you could not do as that role works here.' : '';
  $('#viewAs').classList.toggle('hidden', !realAdmin);
}
async function setPreview(role) {
  setPreviewRole(role || null); viewChanged();
  try { setMe(await api('/api/me')); } catch (e) { setPreviewRole(null); viewChanged(); setMe(await api('/api/me')); notice(e.message, 'error'); }
  applyAccess();
  $('#viewAs').value = previewRole || '';
  setLive(null); tabs.live.setActionKey?.(null); chat.reset(); map.forget(); tabs.mapPlayers.resetPlayers?.();
  openTab(tab);
}
function renderViewAs() {
  const select = $('#viewAs'); select.textContent = '';
  select.append(el('option', {value: '', text: 'View as: admin (you)'}));
  for (const name of Object.keys(roles || {})) select.append(el('option', {value: name, text: 'View as: ' + name}));
  select.value = previewRole || '';
}

// Roles as the server has them: only these get "View as" (an unsaved role broke the preview).
let savedRoles = new Set();
// The server's rule for a role name (panel_routes_users.ROLE_NAME).
const ROLE_NAME = /^[a-z0-9][a-z0-9 ._+-]{0,23}$/;
async function loadRoles() {
  const saved = previewRole; setPreviewRole(null);
  try { setRoles((await api('/api/roles')).roles); savedRoles = new Set(Object.keys(roles)); } catch { setRoles(roles || {trusted: {tabs: ROLE_TABS}}); }
  setPreviewRole(saved);
  renderViewAs(); renderRoles();
}
function renderRoles() {
  const table = $('#roles'); if (!table || !roles) return; table.textContent = '';
  table.append(el('tr', {}, el('th', {text: 'Role'}), ...ROLE_CHOICES.map(t => el('th', {text: TAB_NAMES[t]})), el('th')));
  for (const [name, role] of Object.entries(roles)) {
    const fixed = name === 'trusted';
    const cells = ROLE_CHOICES.map(t => {
      const box = el('input', {type: 'checkbox', 'aria-label': name + ' sees ' + TAB_NAMES[t]});
      box.checked = role.tabs.includes(t); box.disabled = fixed;
      box.onchange = () => { role.tabs = ROLE_CHOICES.filter(x => x === t ? box.checked : role.tabs.includes(x)); };
      return el('td', {}, box);
    });
    const actions = el('td', {class: 'n'});
    if (me.admin && savedRoles.has(name)) {
      const look = el('button', {class: 'btn secondary', text: 'View as'});
      look.onclick = () => { window.scrollTo(0, 0); setPreview(name); };
      actions.append(look);
    }
    if (!fixed && !['user', 'user+', 'editor', 'trusted+'].includes(name)) {  // built in: their tabs can change, they stay
      const drop = el('button', {class: 'btn danger', text: 'Remove', style: 'margin-left:6px'});
      drop.onclick = () => { delete roles[name]; renderRoles(); notice('Press Save roles to keep it. Accounts with this role become trusted.'); };
      actions.append(drop);
    }
    table.append(el('tr', {}, el('td', {text: name + (fixed ? ' (default)' : '')}), ...cells, actions));
  }
}

function openTab(name) {
  if (!$('[data-panel="' + name + '"]') || (!me.admin && (name === 'bot' || name === 'settings')) || (name === 'activity' && !me.sees_everyone)) name = 'home';
  const seenBefore = {live: storeGet(CHAT_SEEN_KEY), map: storeGet(roomKey(CHAT_SEEN_KEY, 'map'))};
  if (!canSee(name)) name = ROLE_TABS.find(t => me.tabs.includes(t)) || 'account';
  // Another tab starts at its top, not where the last one was scrolled to (2.9.3).
  if (name !== tab) window.scrollTo(0, 0);
  setTab(name); clearNotice();
  $('#tabError').classList.toggle('hidden', true);
  if (!/invite=/.test(location.hash) && location.hash !== '#' + name) history.replaceState(null, '', name === 'home' ? location.pathname : '#' + name);
  $$('[data-panel]').forEach(p => p.classList.toggle('hidden', p.dataset.panel !== name));
  $$('#topnav button, #dock button').forEach(b => b.classList.toggle('on', b.dataset.tab === name));
  const current = $('#topnav button.on'); if (current) current.scrollIntoView({block: 'nearest'});
  if (name === 'bot') { tabs.log.resetLog?.(); $('#log').textContent = ''; }
  if (name === 'settings') tabs.settings.loadSettings?.();
  if (name === 'account' && canSee('live')) tabs.discord.loadDiscord?.().catch(e => notice(e.message, 'error'));
  if (name === 'account' && me.admin) { tabs.accounts.loadUsers?.(); tabs.accounts.loadAudit?.(); }
  else if (name === 'account' && me.moderator) tabs.accounts.loadUsers?.();
  if (name === 'market') tabs.watchlist.loadWatch?.().catch(e => notice(e.message, 'error'));
  if (name === 'apps') tabs.apps.loadApps?.();
  document.body.classList.toggle('widemain', name === 'map');
  if (name === 'map') sizeMapToPage(); else map.leaveFull();
  if (name === 'map') requestAnimationFrame(() => { if (!map.moved) map.fit(false); });
  if (name === 'map' && roomAllowed('map')) chat.setRoom('map');
  if (name === 'live') chat.setRoom('live');
  if (name === roomTab(chat.room)) { placeChat(seenBefore[chat.room]); chat.updateUnread(); }
  refreshTab();
}

function initRoles() {
  // A fresh page keeps nothing of the account (audit 4, C-2), but only once the server ended the
  // session (audit 5, 5C-3): after a 502 the cookie still works, so the page says so and stays.
  $('#logout').onclick = async () => { await disablePush(); chat.pushChecked = false; try { await api('/api/logout', {method: 'POST'}); } catch (e) { notice(tr('Could not log out: {0} Try again.').replace('{0}', tr(e.message)), 'error'); return; } location.reload(); };
  $('#viewAs').onchange = () => setPreview($('#viewAs').value);
  $('#previewExit').onclick = () => setPreview(null);
  $('#addRole').onclick = () => {
    const name = $('#newRole').value.trim().toLowerCase();
    if (!name) return;
    if (!ROLE_NAME.test(name)) { notice('A role name has 1-24 characters: small letters, digits, space, . - _ +', 'error'); return; }
    if (roles[name]) { notice('That role already exists.', 'error'); return; }
    roles[name] = {tabs: ['live']}; $('#newRole').value = '';
    renderRoles(); notice('Tick what "' + name + '" sees, then press Save roles.');
  };
  $('#saveRoles').onclick = async () => {
    try {
      const custom = Object.fromEntries(Object.entries(roles).filter(([n]) => n !== 'trusted'));
      setRoles((await api('/api/roles', {method: 'PUT', body: {roles: custom}})).roles);
      savedRoles = new Set(Object.keys(roles));
      renderRoles(); renderViewAs(); tabs.accounts.loadUsers?.(); tabs.accounts.loadAudit?.();
      notice('Roles saved. They apply at once.');
    } catch (e) {
      // Not saved: the table shows the server's roles again (tester report 2026-12-21).
      notice(e.message, 'error');
      try { setRoles((await api('/api/roles')).roles); savedRoles = new Set(Object.keys(roles)); renderRoles(); renderViewAs(); } catch { /* the table stays */ }
    }
  };
  $$('button[data-tab]').forEach(b => b.onclick = () => openTab(b.dataset.tab));
  $('#themeBtn').onclick = () => { try { localStorage.setItem(THEME_KEY, document.documentElement.classList.contains('light') ? 'dark' : 'light'); } catch { /* private mode */ } applyTheme(); };
  $('#homeLogo').onclick = ev => { ev.preventDefault(); openTab('home'); };
}
