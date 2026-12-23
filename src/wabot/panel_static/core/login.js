import {
  $, I18N, LANGS, i18nReady, me, realAdmin, setMe, setPreviewRole, setRealAdmin, setRoles, setTab,
  tab, useLang
} from '/core/i18n.js';
import { api, el, notice, viewChanged } from '/core/dom.js';
import { renderAvatar, renderSignupSwitch, setSigningUp, setSignupMode } from '/tabs/account/avatar.js';
import { canSee, loadRoles, openTab } from '/core/roles.js';
import { refreshTab } from '/core/refresh.js';
import { refreshStatus, restoreDraft } from '/core/status.js';
import { tabs } from '/core/tabs.js';
import { loadGuilds } from '/core/guilds.js';
import { closeStatusMenu } from '/core/player-status.js';
import { chat } from '/tabs/chat/chat.js';
import { dropPhoto, setChatMode } from '/tabs/chat/chat-view.js';
import { closePingMenu } from '/tabs/chat/pings.js';
import { map } from '/tabs/map/map.js';
import { closeMapMenus } from '/tabs/map/map-windows.js';
export { initLogin, langOptions, showApp, showLogin };

// Login ---------------------------------------------------------------------

let timers = [];
// expired: a request got 401 (api). When someone was logged in on this page, the session
// ended while it was in use, and a fresh page keeps nothing of the account (audit 5, 5C-1):
// the photo waiting in the chat, the /link code, typed passwords, the roster text...
function showLogin(expired) {
  const wasIn = me !== null;
  timers.forEach(clearInterval); timers = []; setPreviewRole(null); chat.pushChecked = false; chat.pushOn = false;
  clearInterval(tabs.discord.discordTimer); tabs.discord.setDiscordTimer?.(null);  // audit 5, 5C-2
  viewChanged();
  // Nothing of the last account stays in the page for the next one (audit 3).
  setMe(null); chat.reset(); setRoles(null); setRealAdmin(false);
  map.forget(); map.leaveFull(); tabs.mapPlayers.resetPlayers?.(); tabs.activity.resetActivity?.();
  closeStatusMenu(); closePingMenu(); closeMapMenus();
  // ... and none of its admin views either (audit 4, C-2): logs, audit, users, invites.
  tabs.log.resetLog?.();
  tabs.accounts.resetAccounts?.();
  for (const id of ['#log', '#audit', '#users', '#myRoles', '#inviteList', '#blocks', '#mapRightsLog', '#esiCharacters']) { const box = $(id); if (box) box.textContent = ''; }
  const shared = $('#signupCode'); if (shared) shared.value = '';
  $('#chatList').textContent = ''; $('#chatOnline').classList.add('hidden'); $('#chatText').value = '';
  const below = $('#chatNewBelow'); if (below) below.classList.add('hidden');
  $('#homeKpis').replaceChildren(); $('#homeLive').textContent = '';
  const failed = $('#tabError'); if (failed) failed.classList.add('hidden');
  dropPhoto();
  const code = $('#discordCode'); code.textContent = ''; code.classList.add('hidden');
  for (const id of ['#oldPassword', '#newPassword', '#rosterText']) $(id).value = '';
  for (const id of ['#inviteNew', '#servers']) $(id).textContent = '';
  $('#inviteNew').classList.add('hidden');
  if (wasIn && expired === true && reloadAfterExpiry()) return;
  api('/api/signup').then(d => {
    setSignupMode(d.signup);
    // A link like https://…/#invite=ABCD-2345 opens sign-up with the code filled in.
    const m = location.hash.match(/invite=([A-Za-z0-9-]{8,9})/);
    if (m) { setSigningUp(true); $('#inviteCode').value = m[1].toUpperCase(); history.replaceState(null, '', location.pathname); }
    renderSignupSwitch();
  }).catch(() => {});
  langOptions($('#loginLang'), I18N.lang);
  $('#app').classList.add('hidden'); $('#login').classList.remove('hidden'); $('#username').focus();
}

// At most once a minute, so a server that keeps answering 401 cannot make the page reload
// without end; then the login form is shown in place, already emptied by showLogin.
function reloadAfterExpiry() {
  const key = 'wabotExpiredReload';
  let last;
  try { last = +sessionStorage.getItem(key) || 0; sessionStorage.setItem(key, String(Date.now())); } catch { return false; }
  if (Date.now() - last < 60000) return false;
  location.reload();
  return true;
}

// One failed request while logging in (the bot or proxy restarting) must not leave a dead
// page: the timers start first and stay single, and each start-up step retries by itself.
async function showApp() {
  timers.forEach(clearInterval); timers = [];
  $('#login').classList.add('hidden'); $('#app').classList.remove('hidden');
  try { setMe(await api('/api/me')); }
  catch (e) { if ($('#login').classList.contains('hidden')) { notice(e.message, 'error'); setTimeout(showApp, 5000); } return; }
  // The page's own language first (audit 6, 6B-2): an account answer that came before the
  // dictionary reloaded the page for the language that was still loading.
  await i18nReady;
  if (!me) return;
  if (me.lang && me.lang !== I18N.lang) useLang(me.lang);
  langOptions($('#myLang'), me.lang || 'en');
  chat.reset(); setChatMode(null);
  setRealAdmin(me.admin || !!me.preview);
  renderAvatar({});
  timers = [setInterval(() => { if (!document.hidden) refreshStatus(); }, 10000),
            setInterval(() => refreshTab(true), 5000), setInterval(() => tabs.live.tick?.(), 1000)];
  // Only for this login (audit 4, C-3): after a logout or a 401 (showLogin clears me) it stops.
  const who = me;
  const retry = step => step().catch(() => { if (me === who) setTimeout(() => { if (me === who) retry(step); }, 5000); });
  if (realAdmin || me.moderator) await retry(loadRoles);
  await retry(loadGuilds);
  if (me !== who) return;
  refreshStatus();
  const wanted = location.hash.slice(1);
  const fromEve = wanted.startsWith('esi=');  // back from EVE's own login page
  if (fromEve) setTab('esi');
  else if (wanted === 'map') setTab('map');  // also the map's own window (second monitor)
  else if (/^[a-z0-9]+$/.test(wanted) && canSee(wanted)) setTab(wanted);  // F5 keeps the tab
  openTab(tab);
  if (fromEve) tabs.esi.finishEsi?.(wanted.slice(4));
  restoreDraft();
}

function langOptions(select, value) {
  select.textContent = '';
  for (const [code, name] of Object.entries(LANGS)) select.append(el('option', {value: code, text: name}));
  select.value = LANGS[value] ? value : 'en';
}

function initLogin() {
  $('#loginLang').onchange = () => useLang($('#loginLang').value);
}
