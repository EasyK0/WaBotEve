import {
  $, $$, ROLE_CHOICES, ROLE_TABS, THEME_KEY, applyTheme, me, previewRole, realAdmin,
  roles, setLive, setMe, setPreviewRole, setRoles, setTab, tab, tr
} from '/core/i18n.js';
import { api, clearNotice, el, notice, viewChanged } from '/core/dom.js';
import { refreshTab } from '/core/refresh.js';
import { tabs } from '/core/tabs.js';
import { statusIcon } from '/core/player-status.js';
import {
  CHAT_SEEN_KEY, avatarImg, chat, roomAllowed, roomKey, roomTab, storeGet
} from '/tabs/chat/chat.js';
import { renderMyRoles } from '/tabs/account/role-parts.js';
import { disablePush } from '/tabs/chat/push.js';
import { placeChat } from '/tabs/chat/chat-view.js';
import { map } from '/tabs/map/map.js';
import { sizeMapToPage } from '/tabs/map/map-windows.js';
export { applyAccess, canSee, initRoles, loadRoles, openTab, setPreview, takeRoles };

// Tabs and servers ----------------------------------------------------------

// Roles and the admin's "View as" preview -------------------------------------

// Also asked while the session ends and nobody is logged in any more: then nothing.
function canSee(name) { return !ROLE_CHOICES.includes(name) || !!me?.tabs.includes(name); }
function applyAccess() {
  // The previewed role: the admin's own names stay as written.
  const viewing = me.preview && (me.roles.some(role => !role.built_in) ? me.preview : tr(me.preview));
  $('#me').textContent = '';
  // The name stays as written; only " · admin" and " · viewing as" are page words (audit 5, 5C-4).
  $('#me').append(el('span', {class: 'avstatus'}, avatarImg(me.avatar), me.preview ? '' : statusIcon(me.status)), el('span', {class: 'hide-sm', text: me.username, translate: 'no'}),
    me.preview ? el('span', {class: 'hide-sm', text: tr(' · viewing as {0}').replace('{0}', () => viewing), translate: 'no'}) : el('span', {class: 'hide-sm', text: me.admin ? ' · admin' : ''}));
  $('#appVersion').textContent = me.version ? 'v' + me.version : '';
  $('#homeHello').replaceChildren('Welcome back, ', el('em', {text: me.username, translate: 'no'}));
  $$('.admin-only').forEach(node => node.classList.toggle('hidden', !(me.admin || (me.moderator && node.classList.contains('mod-ok')))));
  $$('button[data-tab]').forEach(b => { if (ROLE_TABS.includes(b.dataset.tab)) b.classList.toggle('hidden', !canSee(b.dataset.tab)); });
  $$('.sees-all').forEach(node => node.classList.toggle('hidden', !me.sees_everyone));
  if (tab === 'activity' && !me.sees_everyone) { tabs.activity.resetActivity?.(); openTab('home'); }
  $$('[data-needs]').forEach(node => node.classList.toggle('hidden', !canSee(node.dataset.needs)));
  $$('[data-lacks]').forEach(node => node.classList.toggle('hidden', canSee(node.dataset.lacks)));
  $('#previewBar').classList.toggle('hidden', !me.preview);
  $('#previewText').textContent = !me.preview ? '' : tr(me.roles.length ? 'Preview: you see the page as the role "{0}" sees it. Nothing you could not do as that role works here.'
    : 'Preview: you see the page as somebody without a role sees it.').replace('{0}', () => viewing);
  renderMyRoles();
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
  select.append(el('option', {value: NO_ROLES, text: 'View as: no roles'}));
  for (const [id, role] of Object.entries(roles || {}))
    select.append(el('option', {value: id, text: tr('View as: {0}').replace('{0}', () => role.built_in ? tr(role.name) : role.name), translate: 'no'}));
  select.value = previewRole || '';
}
const NO_ROLES = '-';  // the server's word for it (panel.NO_ROLES)

// The roles as the server has them, {id: {name, text, tabs, built_in, admin_only}}.
function takeRoles(data) { setRoles(data.roles); renderViewAs(); }
async function loadRoles() { takeRoles(await api('/api/roles')); }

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
  $$('button[data-tab]').forEach(b => b.onclick = () => openTab(b.dataset.tab));
  $('#themeBtn').onclick = () => { try { localStorage.setItem(THEME_KEY, document.documentElement.classList.contains('light') ? 'dark' : 'light'); } catch { /* private mode */ } applyTheme(); };
  $('#homeLogo').onclick = ev => { ev.preventDefault(); openTab('home'); };
}
