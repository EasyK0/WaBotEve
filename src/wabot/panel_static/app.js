// Page languages (2026-12-01). The page is written in English; for 中文 and Русский the
// words are swapped in from /i18n/<lang>.json while the page draws them. What people write
// (chat, names, notes, forum posts) carries translate="no" and is never changed.
// Light or dark look, kept in this browser; dark until someone picks light.
const THEME_KEY = 'wabot.theme';
function applyTheme() {
  let light = false;
  try { light = localStorage.getItem(THEME_KEY) === 'light'; } catch (e) { /* private window */ }
  document.documentElement.classList.toggle('light', light);
  const button = document.getElementById('themeBtn');
  if (button) button.textContent = light ? '☾' : '☀';
}
applyTheme();
// The sidebar shows only icons on narrow windows and on the map: the name is the tooltip.
for (const b of document.querySelectorAll('#topnav button, #topnav a')) b.title = b.lastChild.data.trim();
const LANGS = {en: 'English', zh: '中文', ru: 'Русский'};
const I18N = {lang: 'en', exact: new Map(), patterns: [], observer: null, loading: false};
const I18N_ATTRS = ['placeholder', 'title', 'aria-label', 'label', 'alt'];
const I18N_INLINE = new Set(['B', 'STRONG', 'I', 'EM', 'SPAN', 'A', 'CODE', 'BR', 'KBD', 'SMALL']);
const LANG_KEY = 'wabotLang';
const I18N_BUILD = '__PAGE_BUILD__';  // the server writes the page build here (audit 3)
function storedLang() { try { return localStorage.getItem(LANG_KEY) || ''; } catch (e) { return ''; } }
function rememberLang(lang) { try { localStorage.setItem(LANG_KEY, lang); } catch (e) { /* private window */ } }
function guessLang() {
  const link = location.hash.match(/(?:^#|&)lang=(en|zh|ru)\b/);  // invite links carry the code's language
  if (link) {
    // Read once and taken out of the address (audit 3, M3): left there it beat the account's
    // own language after every reload, and the page reloaded itself without end.
    const rest = location.hash.slice(1).split('&').filter(p => !/^lang=/.test(p)).join('&');
    try { history.replaceState(null, '', location.pathname + location.search + (rest ? '#' + rest : '')); } catch (e) { /* old browser */ }
    rememberLang(link[1]);
    return link[1];
  }
  const saved = storedLang();
  if (LANGS[saved]) return saved;
  const nav = (navigator.language || '').toLowerCase();
  return nav.startsWith('zh') ? 'zh' : nav.startsWith('ru') ? 'ru' : 'en';
}
const i18nKey = text => text.replace(/\s+/g, ' ').trim();
function compileI18n(dict) {
  I18N.exact = new Map(); I18N.patterns = [];
  for (const [key, value] of Object.entries(dict)) {
    if (key.startsWith('//')) continue;
    if (!/\{\d\}/.test(key)) { I18N.exact.set(i18nKey(key), value); continue; }
    const parts = key.split(/\{(\d)\}/), order = [];
    let re = '^';
    parts.forEach((part, i) => {
      if (i % 2) { re += '([\\s\\S]+?)'; order.push(+part); } else re += part.replace(/\s+/g, ' ').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    });
    const literal = parts.filter((_, i) => !(i % 2)).map(i18nKey).sort((a, b) => b.length - a.length)[0] || '';
    I18N.patterns.push({re: new RegExp(re + '$'), order, value, literal});
  }
  I18N.patterns.sort((a, b) => b.literal.length - a.literal.length);
}
// One string in the page language: whole strings first, then patterns like "{0} pilots".
function tr(text) {
  if (I18N.lang === 'en' || typeof text !== 'string' || !/[A-Za-z]/.test(text)) return text;
  const key = i18nKey(text);
  let out = I18N.exact.get(key);
  if (out === undefined) {
    for (const p of I18N.patterns) {
      if (p.literal && !key.includes(p.literal)) continue;
      const m = key.match(p.re);
      if (!m) continue;
      out = p.value.replace(/\{(\d)\}/g, (_, n) => {
        const v = m[p.order.indexOf(+n) + 1];
        return v === undefined ? '' : (I18N.exact.get(v) ?? v);
      });
      break;
    }
  }
  if (out === undefined) return text;
  return text.match(/^\s*/)[0] + out + text.match(/\s*$/)[0];
}
function i18nSkip(node) { return !!(node && node.closest && node.closest('[translate=no],script,style,textarea,pre')); }
function i18nText(node) { const t = tr(node.data); if (t !== node.data) node.data = t; }
function i18nAttrs(elm) {
  for (const a of I18N_ATTRS) {
    const v = elm.getAttribute(a);
    if (v) { const t = tr(v); if (t !== v) elm.setAttribute(a, t); }
  }
}
// "Press <b>Get a code</b> below": a sentence with bold words is translated as a whole; the
// inner elements (and their click handlers) stay, only their words change.
function i18nMixed(elm) {
  let text = false, kids = 0;
  for (const c of elm.childNodes) {
    if (c.nodeType === 3 && /[A-Za-z]/.test(c.data)) text = true;
    else if (c.nodeType === 1) {
      if (!I18N_INLINE.has(c.tagName) || c.firstElementChild || c.getAttribute('translate') === 'no') return false;
      kids++;
    }
  }
  if (!text || !kids) return false;
  const key = elm.innerHTML, out = tr(key);
  if (out === key) return false;
  const tpl = document.createElement('template'); tpl.innerHTML = out;
  const olds = [...elm.children], news = [...tpl.content.children];
  if (olds.length !== news.length || news.some(n => n.firstElementChild)) return false;
  news.forEach((n, i) => {
    const o = olds[i];
    if (o.tagName !== 'BR') o.textContent = tr(n.textContent);  // a {0} filled with an inner element's English text
    for (const a of I18N_ATTRS) if (n.hasAttribute(a)) o.setAttribute(a, n.getAttribute(a));
    n.replaceWith(o);
  });
  elm.replaceChildren(...tpl.content.childNodes);
  return true;
}
function i18nTree(elm) {
  if (elm.nodeType === 3) { i18nText(elm); return; }
  if (elm.nodeType !== 1 || elm.matches('[translate=no],script,style,textarea,pre')) return;
  i18nAttrs(elm);
  if (i18nMixed(elm)) return;
  for (const c of [...elm.childNodes]) i18nTree(c);
}
function i18nAdded(node) {
  const parent = node.parentElement;
  if (!parent || i18nSkip(parent)) return;
  if (node.nodeType === 1 && node.getAttribute('translate') === 'no') return;
  if (i18nMixed(parent)) return;
  i18nTree(node);
}
async function loadLang(lang) {
  if (lang === 'en' || !LANGS[lang]) return;
  I18N.loading = true;
  let dict;
  try {
    const version = I18N_BUILD.startsWith('__') ? '' : '?v=' + I18N_BUILD;
    const response = await fetch('/i18n/' + lang + '.json' + version, {credentials: 'same-origin'});
    if (!response.ok) return;
    dict = await response.json();
  } finally { I18N.loading = false; }
  compileI18n(dict);
  I18N.lang = lang;
  document.documentElement.lang = lang === 'zh' ? 'zh-CN' : lang;
  i18nTree(document.body);
  document.title = tr(document.title);
  I18N.observer = new MutationObserver(records => {
    for (const r of records) {
      if (r.type === 'characterData') { if (!i18nSkip(r.target.parentElement)) i18nText(r.target); }
      else if (r.type === 'attributes') { if (!i18nSkip(r.target)) i18nAttrs(r.target); }
      else for (const n of r.addedNodes) if (n.isConnected) i18nAdded(n);
    }
    I18N.observer.takeRecords();  // our own changes
  });
  I18N.observer.observe(document.body, {subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: I18N_ATTRS});
}
// The account's language wins after login; a change of language reloads the page.
// One reload per language change: a second one for the same language within a minute is a
// loop (audit 3, M3), so the page stays as it is.
function langReload(lang) {
  const key = 'wabotLangReload', mark = lang + '@' + Math.floor(Date.now() / 60000);
  try { if (sessionStorage.getItem(key) === mark) return; sessionStorage.setItem(key, mark); } catch (e) { /* private window */ }
  location.reload();
}
function useLang(lang) {
  if (!LANGS[lang] || lang === I18N.lang) return;
  rememberLang(lang);
  if (!$('#app').classList.contains('hidden')) { langReload(lang); return; }  // the map and chat too
  // A second dictionary while the first is still loading would leave the page half in one
  // language and half in the other, with two observers (audit 6, 6B-2): a reload instead.
  if (I18N.lang === 'en' && !I18N.loading) loadLang(lang).catch(() => {}); else langReload(lang);
}
const nativeConfirm = window.confirm.bind(window), nativePrompt = window.prompt.bind(window);
window.confirm = message => nativeConfirm(tr(message));
window.prompt = (message, value) => nativePrompt(tr(message), value);
const i18nReady = loadLang(guessLang()).catch(() => {});
// System and Krai names as the EVE client shows them in each language ({lang: {English: local}}).
// Everyone loads all of them: a Chinese name in the chat becomes the English one for English readers.
const SYSNAMES = {names: {}, alias: new Map(), re: null};
const sysName = name => (SYSNAMES.names[I18N.lang] || {})[name] || name;
fetch('/i18n/systems.json', {credentials: 'same-origin'}).then(r => r.ok ? r.json() : {}).then(data => {
  SYSNAMES.names = data || {};
  const alias = new Map();
  for (const names of Object.values(SYSNAMES.names)) for (const [en, local] of Object.entries(names)) {
    alias.set(en.toLowerCase(), en); if (local) alias.set(local.toLowerCase(), en);
  }
  SYSNAMES.alias = alias;
  const words = [...alias.keys()].sort((a, b) => b.length - a.length).map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  // Latin and Cyrillic names only as whole words; Chinese has no spaces between words.
  const han = words.filter(w => /\p{Script=Han}/u.test(w));
  SYSNAMES.re = words.length ? new RegExp('(?<![\\p{L}\\p{N}])(?:' + words.join('|') + ')(?![\\p{L}\\p{N}])' + (han.length ? '|' + han.join('|') : ''), 'giu') : null;
  if (typeof onSystemNames === 'function') onSystemNames();
}).catch(() => {});
// Free text (chat, notes) with every system name, written in any language, in the reader's language.
// Returns DOM nodes; a name is a link to the system on the map.
function withSystemNames(text) {
  if (!SYSNAMES.re || !text) return [document.createTextNode(text || '')];
  const out = [];
  let last = 0;
  for (const match of text.matchAll(SYSNAMES.re)) {
    const word = match[0], en = SYSNAMES.alias.get(word.toLowerCase());
    if (!en) continue;
    out.push(document.createTextNode(text.slice(last, match.index)));
    const shown = sysName(en);
    const ref = el('span', {class: 'sysref', text: shown, translate: 'no', title: shown === word ? en : word});
    ref.onclick = ev => { ev.stopPropagation(); if (typeof openTab === 'function' && canSee('map')) { if (tab !== 'map') openTab('map'); selectSystem(en, true); } };
    out.push(ref);
    last = match.index + word.length;
  }
  out.push(document.createTextNode(text.slice(last)));
  return out;
}
const $ = (s, root=document) => root.querySelector(s);
const $$ = (s, root=document) => [...root.querySelectorAll(s)];
const SYSTEMS = ['kino', 'niarja', 'archee'];
const NAMES = {kino: 'Kino', niarja: 'Niarja', archee: 'Archee'};
const ROLE_TABS = ['live', 'map', 'ranking', 'history', 'kills', 'list762', 'intel', 'market'];
const ROLE_RIGHTS = ['roster', 'nolink', 'mapnotes', 'users'], ROLE_CHOICES = [...ROLE_TABS, ...ROLE_RIGHTS];
const TAB_NAMES = {live: 'Live', map: 'Map', ranking: 'Ranking', history: 'History', kills: 'Killboard', list762: '7.62 list', intel: 'Statistics', market: 'Market', roster: 'Edit 7.62 list', nolink: 'Site buttons without Discord', mapnotes: 'Map notes, chat and pings', users: 'Moderator: accounts and roles'};
let previewRole = null, realAdmin = false, roles = null;
let me = null, guild = null, tab = 'home', period = 'week', logOffset = null, logFile = null, logGen = 0, logBusy = false, timers = [], live = null, clockSkew = 0;

function el(tag, attrs={}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === 'class') node.className = value; else if (key === 'text') node.textContent = value; else node.setAttribute(key, value);
  }
  node.append(...children.filter(c => c !== null && c !== undefined));
  return node;
}

async function api(path, options={}) {
  const init = {method: options.method || 'GET', headers: {'X-Wabot-Panel': '1'}, credentials: 'same-origin'};
  if (previewRole) init.headers['X-Wabot-View-As'] = previewRole;
  if (options.body !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(options.body); }
  const response = await fetch(path, init);
  const data = await response.json().catch(() => ({}));
  if (response.status === 401 && path !== '/api/login') { showLogin(true); throw new Error('Please log in.'); }
  if (!response.ok) throw new Error(data.error || ('Error ' + response.status));
  return data;
}
// An answer asked for before the view changed (server, killboard filter, "View as" role,
// login) is dropped instead of drawn over the new view (audit 5, 5C-5): viewGen counts the
// changes like logGen does for the log, and the next refresh asks again.
let viewGen = 0;
async function viewApi(path) {
  const gen = viewGen;
  const data = await api(path);
  if (gen !== viewGen) { const stale = new Error('Changed while loading'); stale.stale = true; throw stale; }
  return data;
}
const isStale = e => !!(e && e.stale);

let noticeTimer = null;
function notice(text, kind='info', withRestart=false) {
  const box = $('#notice');
  // Never scroll (audit 2): someone typing in the map chat keeps their place. When the
  // spot at the top of the page is out of sight, the notice floats over the screen.
  const float = box.parentElement.getBoundingClientRect().top < -40 || window.scrollY > 120;
  box.className = 'notice show ' + kind + (float ? ' float' : '');
  box.textContent = text;
  if (withRestart) {
    const b = el('button', {class: 'btn', text: 'Restart bot now'});
    b.onclick = ev => { ev.stopPropagation(); control('restart'); };
    box.append(b);
  }
  clearTimeout(noticeTimer);
  if (float) noticeTimer = setTimeout(() => { if (box.classList.contains('float')) clearNotice(); }, kind === 'error' ? 12000 : 7000);
}
function clearNotice() { $('#notice').className = 'notice'; }
$('#notice').addEventListener('click', () => { if ($('#notice').classList.contains('float')) clearNotice(); });

const pad = n => String(n).padStart(2, '0');
function hm(ts) { if (!ts) return '–'; const d = new Date(ts * 1000); return pad(d.getHours()) + ':' + pad(d.getMinutes()); }
// Dates in the page language, not the browser's (audit 2026-12-16: a Chinese page in an
// English browser showed "Dec 15").
const dateLang = () => ({zh: 'zh-CN', ru: 'ru-RU'})[I18N.lang];
function when(ts) {
  if (!ts) return '–';
  const d = new Date(ts * 1000), today = new Date();
  return d.toDateString() === today.toDateString() ? hm(ts) : d.toLocaleDateString(dateLang(), {day: 'numeric', month: 'short'}) + ' ' + hm(ts);
}
function countdown(seconds) { seconds = Math.max(0, Math.round(seconds)); return pad(Math.floor(seconds / 60)) + ':' + pad(seconds % 60); }
function isk(value) {
  if (value === null || value === undefined) return '–';
  const abs = Math.abs(value);
  if (abs >= 1e9) return (value / 1e9).toFixed(2) + ' B';
  if (abs >= 1e6) return (value / 1e6).toFixed(2) + ' M';
  if (abs >= 1e3) return (value / 1e3).toFixed(1) + ' k';
  return value.toFixed(2);
}
const now = () => Date.now() / 1000 - clockSkew;
const q = () => guild ? '?guild=' + encodeURIComponent(guild) : '';
const qp = extra => (guild ? '?guild=' + encodeURIComponent(guild) + '&' : '?') + extra;

// Login ---------------------------------------------------------------------

// expired: a request got 401 (api). When someone was logged in on this page, the session
// ended while it was in use, and a fresh page keeps nothing of the account (audit 5, 5C-1):
// the photo waiting in the chat, the /link code, typed passwords, the roster text...
function showLogin(expired) {
  const wasIn = me !== null;
  timers.forEach(clearInterval); timers = []; previewRole = null; pushChecked = false; pushOn = false;
  clearInterval(discordTimer); discordTimer = null;  // audit 5, 5C-2
  viewGen++;
  // Nothing of the last account stays in the page for the next one (audit 3).
  me = null; resetChats(); roles = null; realAdmin = false;
  // ... and none of its admin views either (audit 4, C-2): logs, audit, users, invites.
  logGen++; logBusy = false; logOffset = null; logFile = null;
  for (const id of ['#log', '#audit', '#users', '#inviteList', '#blocks']) { const box = $(id); if (box) box.textContent = ''; }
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
    signupMode = d.signup;
    // A link like https://…/#invite=ABCD-2345 opens sign-up with the code filled in.
    const m = location.hash.match(/invite=([A-Za-z0-9-]{8,9})/);
    if (m) { signingUp = true; $('#inviteCode').value = m[1].toUpperCase(); history.replaceState(null, '', location.pathname); }
    renderSignupSwitch();
  }).catch(() => {});
  langOptions($('#loginLang'), I18N.lang);
  $('#app').classList.add('hidden'); $('#login').classList.remove('hidden'); $('#username').focus();
}

// At most once a minute, so a server that keeps answering 401 cannot make the page reload
// without end; then the login form is shown in place, already emptied by showLogin.
function reloadAfterExpiry() {
  const key = 'wabotExpiredReload';
  let last = 0;
  try { last = +sessionStorage.getItem(key) || 0; sessionStorage.setItem(key, String(Date.now())); } catch (e) { return false; }
  if (Date.now() - last < 60000) return false;
  location.reload();
  return true;
}

// One failed request while logging in (the bot or proxy restarting) must not leave a dead
// page: the timers start first and stay single, and each start-up step retries by itself.
async function showApp() {
  timers.forEach(clearInterval); timers = [];
  $('#login').classList.add('hidden'); $('#app').classList.remove('hidden');
  try { me = await api('/api/me'); }
  catch (e) { if ($('#login').classList.contains('hidden')) { notice(e.message, 'error'); setTimeout(showApp, 5000); } return; }
  // The page's own language first (audit 6, 6B-2): an account answer that came before the
  // dictionary reloaded the page for the language that was still loading.
  await i18nReady;
  if (!me) return;
  if (me.lang && me.lang !== I18N.lang) useLang(me.lang);
  langOptions($('#myLang'), me.lang || 'en');
  resetChats(); setChatMode(null);
  realAdmin = me.admin || !!me.preview;
  renderAvatar({});
  timers = [setInterval(() => { if (!document.hidden) refreshStatus(); }, 10000),
            setInterval(refreshTab, 5000), setInterval(tick, 1000)];
  // Only for this login (audit 4, C-3): after a logout or a 401 (showLogin clears me) it stops.
  const who = me;
  const retry = step => step().catch(() => { if (me === who) setTimeout(() => { if (me === who) retry(step); }, 5000); });
  if (realAdmin || me.moderator) await retry(loadRoles);
  await retry(async () => { await loadGuilds(); });
  if (me !== who) return;
  refreshStatus();
  const wanted = location.hash.slice(1);
  if (wanted === 'map') tab = 'map';  // also the map's own window (second monitor)
  else if (/^[a-z0-9]+$/.test(wanted) && canSee(wanted)) tab = wanted;  // F5 keeps the tab
  openTab(tab);
  restoreDraft();
}

function langOptions(select, value) {
  select.textContent = '';
  for (const [code, name] of Object.entries(LANGS)) select.append(el('option', {value: code, text: name}));
  select.value = LANGS[value] ? value : 'en';
}
$('#loginLang').onchange = () => useLang($('#loginLang').value);

// Avatar (Account tab) -----------------------------------------------------------
function renderAvatar(info) {
  Object.assign(me, info);
  $('#avatarNow').src = me.avatar;
  $('#avatarState').textContent = me.avatar_mode === 'upload' ? 'You use your own picture.'
    : me.avatar_mode === 'auto' ? 'You use the default avatar.'
    : me.discord_avatar ? 'You use your Discord avatar.'
    : me.linked ? 'You use the default avatar. Your Discord account has no picture of its own (or the bot has not fetched it yet).'
    : 'You use the default avatar. Link Discord below to use your Discord avatar, or upload a picture.';
  $('#avatarDiscord').classList.toggle('hidden', !(me.discord_avatar && me.avatar_mode));
  $('#avatarAuto').classList.toggle('hidden', me.avatar_mode === 'auto' || (!me.avatar_mode && !me.discord_avatar));
  applyAccess();
}
async function squareAvatar(file) {
  if (!/^image\/(png|jpeg|webp)$/.test(file.type)) throw new Error('Only pictures can be used (PNG, JPEG or WebP).');
  let bitmap;
  try { bitmap = await createImageBitmap(file); }
  catch (e) { throw new Error('This picture cannot be read. Try a JPEG or PNG.'); }
  const side = Math.min(bitmap.width, bitmap.height);
  const canvas = document.createElement('canvas'); canvas.width = canvas.height = 256;
  canvas.getContext('2d').drawImage(bitmap, (bitmap.width - side) / 2, (bitmap.height - side) / 2, side, side, 0, 0, 256, 256);
  bitmap.close && bitmap.close();
  let blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/webp', 0.9));
  if (!blob || blob.type !== 'image/webp') blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
  return blob;
}
$('#avatarUpload').onclick = () => $('#avatarFile').click();
$('#avatarFile').onchange = async () => {
  const file = $('#avatarFile').files[0]; $('#avatarFile').value = '';
  if (!file) return;
  try {
    const blob = await squareAvatar(file);
    const response = await fetch('/api/me/avatar', {method: 'POST', body: blob, credentials: 'same-origin', headers: {'X-Wabot-Panel': '1', 'Content-Type': 'application/octet-stream'}});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || ('Error ' + response.status));
    renderAvatar(data); notice('Avatar saved.');
  } catch (e) { notice(e.message, 'error'); }
};
for (const [id, use] of [['#avatarDiscord', 'discord'], ['#avatarAuto', 'auto']]) {
  $(id).onclick = async () => {
    try { renderAvatar(await api('/api/me/avatar', {method: 'PUT', body: {use}})); notice('Avatar saved.'); }
    catch (e) { notice(e.message, 'error'); }
  };
}
$('#myLang').onchange = async () => {
  const lang = $('#myLang').value;
  try { await api('/api/me/lang', {method: 'PUT', body: {lang}}); me.lang = lang; useLang(lang); }
  catch (e) { notice(e.message, 'error'); $('#myLang').value = me.lang || 'en'; }
};

let signupMode = 'off', signingUp = false;
function renderSignupSwitch() {
  const box = $('#signupSwitch'); box.textContent = '';
  $('#signupFields').classList.toggle('hidden', !signingUp);
  $('#codeField').classList.toggle('hidden', !signingUp);
  $('#inviteLabel').textContent = signupMode === 'code' || signupMode === 'off' ? 'Invite code' : 'Invite code (optional)';
  $('#loginButton').textContent = signingUp ? 'Create account' : 'Log in';
  $('#password').autocomplete = signingUp ? 'new-password' : 'current-password';
  const link = el('a', {href: '#', text: signingUp ? 'I already have an account' : (signupMode === 'off' ? 'I have an invite code' : 'Create an account')});
  link.onclick = e => { e.preventDefault(); signingUp = !signingUp; $('#loginError').textContent = ''; $('#loginInfo').textContent = ''; renderSignupSwitch(); };
  box.append(link);
  if (signingUp && signupMode === 'approval') box.append(document.createTextNode(' · an admin approves new accounts, or use an invite code'));
}

$('#loginForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  if ($('#loginButton').disabled) return;  // a double click logs in once
  $('#loginButton').disabled = true;
  try { await submitLogin(); } finally { $('#loginButton').disabled = false; }
});
async function submitLogin() {
  $('#loginError').textContent = ''; $('#loginInfo').textContent = '';
  const body = {username: $('#username').value, password: $('#password').value, remember: $('#remember').checked};
  try {
    if (signingUp) {
      if (body.password !== $('#password2').value) throw new Error('The passwords are different.');
      body.code = $('#inviteCode').value;
      body.lang = I18N.lang;  // without a code the account keeps the language it signed up in
      const result = await api('/api/register', {method: 'POST', body});
      $('#password').value = ''; $('#password2').value = '';
      if (result.pending) {
        signingUp = false; renderSignupSwitch();
        $('#loginInfo').textContent = 'Account created. You can log in after an admin approves it.';
        return;
      }
    } else {
      await api('/api/login', {method: 'POST', body});
    }
    $('#password').value = '';
    await showApp();
  } catch (e) { $('#loginError').textContent = e.message; }
}

// A fresh page keeps nothing of the account (audit 4, C-2), but only once the server ended the
// session (audit 5, 5C-3): after a 502 the cookie still works, so the page says so and stays.
$('#logout').onclick = async () => { await disablePush(); pushChecked = false; try { await api('/api/logout', {method: 'POST'}); } catch (e) { notice(tr('Could not log out: {0} Try again.').replace('{0}', tr(e.message)), 'error'); return; } location.reload(); };

// Tabs and servers ----------------------------------------------------------

// Roles and the admin's "View as" preview -------------------------------------

function canSee(name) { return !ROLE_CHOICES.includes(name) || me.tabs.includes(name); }
function applyAccess() {
  $('#me').textContent = '';
  // The name stays as written; only " · admin" and " · viewing as" are page words (audit 5, 5C-4).
  $('#me').append(avatarImg(me.avatar), el('span', {text: me.username, translate: 'no'}),
    document.createTextNode(me.preview ? ' · viewing as ' + me.preview : me.admin ? ' · admin' : me.role !== 'trusted' ? ' · ' + me.role : ''));
  $('#appVersion').textContent = me.version ? 'v' + me.version : '';
  $('#homeHello').replaceChildren('Welcome back, ', el('em', {text: me.username, translate: 'no'}));
  $$('.admin-only').forEach(node => node.classList.toggle('hidden', !(me.admin || (me.moderator && node.classList.contains('mod-ok')))));
  $$('button[data-tab]').forEach(b => { if (ROLE_TABS.includes(b.dataset.tab)) b.classList.toggle('hidden', !canSee(b.dataset.tab)); });
  $$('[data-needs]').forEach(node => node.classList.toggle('hidden', !canSee(node.dataset.needs)));
  $('#previewBar').classList.toggle('hidden', !me.preview);
  $('#previewText').textContent = me.preview ? 'Preview: you see the page as the role "' + me.preview + '" sees it. Nothing you could not do as that role works here.' : '';
  $('#viewAs').classList.toggle('hidden', !realAdmin);
}
async function setPreview(role) {
  previewRole = role || null; viewGen++;
  try { me = await api('/api/me'); } catch (e) { previewRole = null; viewGen++; me = await api('/api/me'); notice(e.message, 'error'); }
  applyAccess();
  $('#viewAs').value = previewRole || '';
  live = null; actionKey = null; resetChats();
  openTab(tab);
}
function renderViewAs() {
  const select = $('#viewAs'); select.textContent = '';
  select.append(el('option', {value: '', text: 'View as: admin (you)'}));
  for (const name of Object.keys(roles || {})) select.append(el('option', {value: name, text: 'View as: ' + name}));
  select.value = previewRole || '';
}
$('#viewAs').onchange = () => setPreview($('#viewAs').value);
$('#previewExit').onclick = () => setPreview(null);

async function loadRoles() {
  const saved = previewRole; previewRole = null;
  try { roles = (await api('/api/roles')).roles; } catch (e) { roles = roles || {trusted: {tabs: ROLE_TABS}}; }
  previewRole = saved;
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
    if (me.admin) {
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
$('#addRole').onclick = () => {
  const name = $('#newRole').value.trim().toLowerCase();
  if (!name) return;
  if (roles[name]) { notice('That role already exists.', 'error'); return; }
  roles[name] = {tabs: ['live']}; $('#newRole').value = '';
  renderRoles(); notice('Tick what "' + name + '" sees, then press Save roles.');
};
$('#saveRoles').onclick = async () => {
  try {
    const custom = Object.fromEntries(Object.entries(roles).filter(([n]) => n !== 'trusted'));
    roles = (await api('/api/roles', {method: 'PUT', body: {roles: custom}})).roles;
    renderRoles(); renderViewAs(); loadUsers(); loadAudit();
    notice('Roles saved. They apply at once.');
  } catch (e) { notice(e.message, 'error'); }
};

function openTab(name) {
  if (!$('[data-panel="' + name + '"]') || (!me.admin && (name === 'bot' || name === 'settings'))) name = 'home';
  const seenBefore = {live: storeGet(CHAT_SEEN_KEY), map: storeGet(roomKey(CHAT_SEEN_KEY, 'map'))};
  if (!canSee(name)) name = ROLE_TABS.find(t => me.tabs.includes(t)) || 'account';
  tab = name; clearNotice();
  $('#tabError').classList.toggle('hidden', true);
  if (!/invite=/.test(location.hash) && location.hash !== '#' + name) history.replaceState(null, '', name === 'home' ? location.pathname : '#' + name);
  $$('[data-panel]').forEach(p => p.classList.toggle('hidden', p.dataset.panel !== name));
  $$('#topnav button, #dock button').forEach(b => b.classList.toggle('on', b.dataset.tab === name));
  const current = $('#topnav button.on'); if (current) current.scrollIntoView({block: 'nearest'});
  if (name === 'bot') { logGen++; logBusy = false; logOffset = null; logFile = null; $('#log').textContent = ''; }
  if (name === 'settings') loadSettings();
  if (name === 'account' && canSee('live')) loadDiscord().catch(e => notice(e.message, 'error'));
  if (name === 'account' && me.admin) { loadUsers(); loadAudit(); }
  else if (name === 'account' && me.moderator) loadUsers();
  if (name === 'market') loadWatch().catch(e => notice(e.message, 'error'));
  if (name === 'skillplans') openPlanner();
  document.body.classList.toggle('widemain', name === 'map');
  if (name === 'map') sizeMapToPage();
  if (name === 'map') requestAnimationFrame(() => { if (!map.moved) fitMap(false); });
  if (name === 'map' && roomAllowed('map')) setChatRoom('map');
  if (name === 'map' && innerWidth <= 860 && !location.hash) setTimeout(() => { $('#mapWrap').scrollIntoView({block: 'start'}); if (!map.moved) fitMap(false); }, 150);
  else if (name === 'live') setChatRoom('live');
  if (name === roomTab(chatRoom)) { placeChat(seenBefore[chatRoom]); updateUnread(); }
  refreshTab();
}
$$('button[data-tab]').forEach(b => b.onclick = () => openTab(b.dataset.tab));
$('#me').onclick = () => openTab('account');
$('#themeBtn').onclick = () => { try { localStorage.setItem(THEME_KEY, document.documentElement.classList.contains('light') ? 'dark' : 'light'); } catch (e) { /* private mode */ } applyTheme(); };
$('#homeLogo').onclick = ev => { ev.preventDefault(); openTab('home'); };

// Skill plans: the EVE Remap Planner page, loaded only when this tab is first opened.
const PLANNER_URL = 'https://easyk0.github.io/EveRemapPlanner/';
function openPlanner() {
  const box = $('#plannerBox');
  if (box.firstChild) return;  // stays loaded, so a plan survives switching tabs
  box.append(el('iframe', {src: PLANNER_URL, title: 'EVE Remap Planner', loading: 'lazy',
    referrerpolicy: 'no-referrer', allow: 'clipboard-write',
    sandbox: 'allow-scripts allow-same-origin allow-forms allow-popups allow-downloads allow-modals',
    style: 'width:100%;height:100%;border:0;display:block'}));
}

async function loadGuilds() {
  const {servers} = await api('/api/guilds');
  const select = $('#guild'); select.textContent = '';
  for (const server of servers) select.append(el('option', {value: server.id, text: server.name}));
  if (!servers.some(s => s.id === guild)) guild = servers.length ? servers[0].id : null;
  select.value = guild || '';
  select.classList.toggle('hidden', servers.length < 2);
}
$('#guild').onchange = () => { guild = $('#guild').value; viewGen++; refreshTab(); };

// A tab whose data cannot be loaded says so, with the time of the data it still shows
// (audit 3, M5); before, errors were swallowed and old numbers looked current.
const tabLoaded = {};
function tabFailed(e, which = tab) {
  if (which !== tab || isStale(e)) return;
  const box = $('#tabError');
  const at = tabLoaded[which];
  const msg = (e && e.message) || 'No connection';
  box.textContent = at
    ? tr('Could not refresh this tab: {0} Shown: data from {1}.').replace('{0}', tr(msg)).replace('{1}', at.toLocaleTimeString())
    : tr('Could not load this tab: {0} It tries again in a few seconds.').replace('{0}', tr(msg));
  box.classList.remove('hidden');
}
function tabOk(which = tab) {
  tabLoaded[which] = new Date();
  if (which === tab) $('#tabError').classList.add('hidden');
}
// Home: the numbers above the tiles. The week's statistics are read once a minute.
const homeWeek = {at: 0, data: null, of: ''};
function kpiSpark(values) {
  const max = Math.max(1, ...values), svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  const line = document.createElementNS(svg.namespaceURI, 'path');
  line.setAttribute('d', values.map((v, i) => (i ? 'L' : 'M') + (i / Math.max(1, values.length - 1) * 100) + ' ' + (30 - v / max * 27)).join(' '));
  svg.setAttribute('viewBox', '0 0 100 30'); svg.setAttribute('preserveAspectRatio', 'none'); svg.setAttribute('class', 'kspark');
  svg.append(line);
  return svg;
}
function homeKpi(icon, label, value, hint, chart) {
  const card = kpi(label, value, hint);
  card.querySelector('.k').prepend(el('i', {text: icon}));
  if (chart) card.querySelector('.v').append(chart);
  return card;
}
async function homeKpis(overview) {
  const cards = [homeKpi('📡', 'Sites done today', String(overview.site.today), SYSTEMS.map(s => NAMES[s] + ' ' + overview.systems[s].today).join(' · '))];
  if (canSee('intel')) {
    const of = guild + '|' + (previewRole || '');  // another server or role: its own numbers
    if (Date.now() - homeWeek.at > 60000 || homeWeek.of !== of) { homeWeek.data = (await viewApi('/api/intel' + qp('period=7d'))).data; homeWeek.at = Date.now(); homeWeek.of = of; }
    const week = homeWeek.data, all = week.systems.all, busiest = week.hours.indexOf(Math.max(...week.hours));
    const hours = el('span', {class: 'kbars'}, ...week.hours.map(v => el('i', {style: 'height:' + Math.max(8, v / Math.max(1, ...week.hours) * 100) + '%'})));
    cards.push(
      homeKpi('📈', 'Sites this week', String(all.done), perDay(all.done_per_day) + ' per day', kpiSpark(week.daily.map(d => d.done))),
      homeKpi('💰', 'ISK this week', isk(all.isk_total), isk(all.isk_per_day) + ' per day'),
      homeKpi('🕐', 'Busiest hour (EVE)', all.done ? String(busiest).padStart(2, '0') + ':00' : '–', 'sites done by hour, last 7 days', hours));
  }
  $('#homeKpis').replaceChildren(...cards);
}

async function refreshTab() {
  const which = tab;
  if (tabLoaded[which] === undefined) $('#tabError').classList.add('hidden');
  // A browser tab in the background only keeps the chat (its pings ring) and does not
  // reload the page's tables every 5 s; it catches up the moment it is shown again.
  if (document.hidden && tabLoaded[which] !== undefined) {
    try { if (me) await refreshChat(); } catch (e) { /* next time */ }
    return;
  }
  try {
    if (tab === 'home' && canSee('live')) {  // the Live tile says where the site is
      const overview = (await viewApi('/api/overview' + q())).data;
      clockSkew = Date.now() / 1000 - overview.now;
      const view = siteView(overview.site);
      $('#homeLive').replaceChildren(view.state, view.cls ? '' : ' · ' + view.big);
      await homeKpis(overview);
    }
    // No Live tab (or a preview of such a role): nothing of it stays on Home (1.26.5).
    else if (tab === 'home') { $('#homeKpis').replaceChildren(); $('#homeLive').textContent = ''; }
    else if (tab === 'live') await refreshLive();
    else if (tab === 'map') await refreshMap();
    else if (tab === 'ranking') await refreshRanking();
    else if (tab === 'history') await refreshHistory('#history', 30);
    else if (tab === 'kills') await refreshKills('#kills', 150);
    else if (tab === 'list762') await refreshList();
    else if (tab === 'market') await refreshMarket();
    else if (tab === 'intel') await refreshIntel();
    else if (tab === 'bot') await refreshLog();
    tabOk(which);
  } catch (e) { if (!isStale(e)) tabFailed(e, which); }  // the next refresh tries again
  // Chat pings (@name, Fight) ring on every tab, even when this tab's data failed to load.
  try { if (me) await refreshChat(); } catch (e) { /* next time */ }
}

// Bot status ----------------------------------------------------------------

const STATES = {active: ['ok', 'Bot online'], activating: ['warn', 'Bot starting'], deactivating: ['warn', 'Bot stopping'],
  inactive: ['bad', 'Bot offline'], failed: ['bad', 'Bot crashed'], reloading: ['warn', 'Bot reloading']};

// After an update on the server every open page reloads itself (2026-12-02): it waits
// while someone is typing, says so once (audit 2), and keeps an unsent chat message: it is
// saved before the reload and put back afterwards, also when the page reloads while hidden.
// The build this page came with is written into it by the server.
let pageBuild = '__PAGE_BUILD__', pageOutdated = false, reloadNoticed = false;
if (pageBuild.startsWith('__')) pageBuild = null;
const DRAFT_KEY = 'wabot-draft';
function saveDraft() {
  const text = $('#chatText').value;
  try {
    if (text.trim() && chatRoom) sessionStorage.setItem(DRAFT_KEY, JSON.stringify({room: chatRoom, text, user: me && me.username}));
    else sessionStorage.removeItem(DRAFT_KEY);
  } catch (e) { /* private mode: nothing kept */ }
}
let pendingDraft = null;
try { pendingDraft = JSON.parse(sessionStorage.getItem(DRAFT_KEY) || 'null'); sessionStorage.removeItem(DRAFT_KEY); } catch (e) { pendingDraft = null; }
function restoreDraft() {
  if (!pendingDraft || !me || pendingDraft.user !== me.username || pendingDraft.room !== chatRoom) return;
  if (!$('#chatText').value) $('#chatText').value = String(pendingDraft.text).slice(0, 500);
  pendingDraft = null;
}
function busyTyping() {
  const a = document.activeElement;
  if (a && /^(INPUT|TEXTAREA)$/.test(a.tagName) && a.type !== 'checkbox' && a.value && a.id !== 'chatText') return true;
  const note = document.querySelector('#mapNoteText');
  return !!(note && note.value.trim());
}
function reloadWhenFree() {
  if (!pageOutdated) return;
  const chatting = document.activeElement === $('#chatText') && $('#chatText').value;
  if ((busyTyping() || chatting) && !document.hidden) {
    if (!reloadNoticed) notice('The page was updated. It reloads when you finish typing (or press F5).');
    reloadNoticed = true;
    return;
  }
  if (busyTyping()) return;  // a half-written map note or form: wait, even when hidden
  saveDraft();
  location.reload();
}
document.addEventListener('visibilitychange', () => { if (document.hidden) reloadWhenFree(); });
async function refreshStatus() {
  try {
    const s = await api('/api/status');
    if (s.page && pageBuild && s.page !== pageBuild) pageOutdated = true;
    if (s.page && !pageBuild) pageBuild = s.page;
    reloadWhenFree();
    const [cls, text] = STATES[s.state] || ['', 'Bot ' + s.state];
    $('#dot').className = 'dot ' + cls; $('#dot2').className = 'dot ' + cls;
    $('#botState').textContent = text;
    $('#stateText').textContent = text + (s.pending ? ' (' + s.pending + ' requested…)' : '');
    // A request the server helper has not taken for a minute (audit 3): say so to the admin.
    const stale = $('#controlStale');
    if (stale) {
      stale.classList.toggle('hidden', !s.pending_stale);
      if (s.pending_stale) stale.textContent = tr('The last start/stop request was not carried out for over a minute. Check wabot-control.path on the server (sudo systemctl status wabot-control.path). A new request replaces it.');
    }
    $('#since').textContent = s.state === 'active' && s.since ? s.since : '–';
    $('#restarts').textContent = s.restarts || '0';
    $('#version').textContent = s.version;
  } catch (e) { /* the next refresh tries again */ }
}

async function control(action) {
  if (action === 'stop' && !confirm('Stop the bot? Buttons and reminders stop working until you start it again.')) return;
  try {
    await api('/api/control', {method: 'POST', body: {action}});
    notice({start: 'Start requested.', stop: 'Stop requested.', restart: 'Restart requested. The bot is back in a few seconds.'}[action]);
    setTimeout(refreshStatus, 1500);
  } catch (e) { notice(e.message, 'error'); }
}
$$('[data-action]').forEach(b => b.onclick = () => control(b.dataset.action));

// One request at a time, and an answer from before the log was opened again (logGen) is
// dropped: it would append to the fresh log with the old offset (audit 4, C-4).
async function refreshLog() {
  if (logBusy) return;
  logBusy = true;
  const gen = ++logGen;
  let data;
  try { data = await api('/api/logs' + (logOffset === null ? '' : '?offset=' + logOffset + (logFile ? '&file=' + encodeURIComponent(logFile) : ''))); }
  finally { if (gen === logGen) logBusy = false; }
  if (gen !== logGen) return;
  const log = $('#log');
  if (data.reset) log.textContent = '';
  if (data.text) {
    log.textContent += data.text;
    if (log.textContent.length > 400000) log.textContent = log.textContent.slice(-300000);
    if ($('#follow').checked) log.scrollTop = log.scrollHeight;
  }
  logOffset = data.offset;
  logFile = data.file || null;
}

// Live ----------------------------------------------------------------------

async function refreshLive() {
  const overview = await viewApi('/api/overview' + q());
  clockSkew = Date.now() / 1000 - overview.data.now;
  live = overview.data;
  renderSystems();
  const side = [];
  if (canSee('ranking')) side.push(viewApi('/api/ranking' + qp('period=week')).then(rank => renderRanking($('#liveRanking'), rank.data.slice(0, 5))));
  if (canSee('ranking')) side.push(viewApi('/api/ranking' + qp('period=day')).then(rank => renderRanking($('#liveRankingDay'), rank.data.slice(0, 5))));
  if (canSee('history')) side.push(refreshHistory('#liveHistory', 5));
  if (canSee('kills')) side.push(refreshKills('#liveKills', 5));
  await Promise.all(side);
}

// Kino, Niarja and Archee share ONE site: it is in one of them at a time.
function siteView(site) {
  const active = site.active, last = site.last, t = now();
  if (active && active.status === 'claimed') {
    return {state: 'Site in progress · ' + NAMES[active.system], big: 'Running: ' + (active.runner || '?'), cls: 'hot', here: active.system,
      sub: 'since ' + hm(active.claimed_at) + ' · found by ' + active.finder};
  }
  if (active) return {state: 'Site reported · ' + NAMES[active.system], big: 'Found: ' + active.finder, cls: 'hot', here: active.system,
    sub: 'reported at ' + hm(active.found_at) + ' · waiting for a runner'};
  if (last && last.respawn_at > t) {
    return {state: 'Respawn in', big: countdown(last.respawn_at - t), cls: '', here: null,
      sub: 'last site: ' + NAMES[last.system] + ' · payout ' + hm(last.payout_at) + ' · done by ' + last.pilot};
  }
  if (last) return {state: 'Respawned · not reported yet', big: 'Up somewhere', cls: 'calm', here: null,
    sub: 'respawned at ' + when(last.respawn_at) + ' in Kino, Niarja or Archee · last site: ' + NAMES[last.system]};
  return {state: 'No data yet', big: '—', cls: 'calm', here: null, sub: ''};
}

function renderSystems() {
  if (!live) return;
  const view = siteView(live.site);
  const card = $('#site'); card.textContent = '';
  card.append(
    el('h2', {text: 'World Ark Sites'}),
    el('div', {class: 'state', text: view.state}),
    el('div', {class: 'big ' + view.cls, text: view.big, 'data-big': 'site'}),
    el('div', {class: 'sub', text: view.sub}),
    el('div', {class: 'sub', text: 'One site for Kino, Niarja and Archee together · ' + live.site.today + ' done today'}));
  const bug = live.site.bugged;
  if (bug) card.append(el('div', {class: 'sub bugnote', text: '⚠️ Last site marked bugged · ' + NAMES[bug.system] + ' · by ' + bug.by + ' · ' + hm(bug.at)}));
  renderSiteActions();
  const root = $('#systems'); root.textContent = '';
  for (const name of SYSTEMS) {
    const data = live.systems[name], last = data.last;
    const here = view.here === name;
    root.append(el('div', {class: 'sys' + (here ? '' : ' quiet'), style: '--c:var(--' + name + ')'},
      el('h2', {text: NAMES[name]}),
      el('div', {class: 'state', text: here ? 'The site is here' : (view.here ? 'No site here' : '—')}),
      el('dl', {},
        el('dt', {text: 'Last done here'}), el('dd', {text: last ? last.pilot + ' · ' + when(last.payout_at) : '–'}),
        el('dt', {text: 'Done today'}), el('dd', {text: String(data.today)}))));
  }
}

// Site buttons on the web page (after linking Discord under Account).
let actionKey = null, payoutValue = '';
function eveNow() { const d = new Date(Date.now() - clockSkew * 1000); return pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes()); }
function renderSiteActions() {
  const root = $('#siteActions');
  const active = live.site.active;
  const undo = active && active.status === 'open' && (live.admin || (active.found_mine && now() - active.found_at < 600));
  const key = [live.board, live.linked, live.admin, live.can_bug, active && active.id, active && active.status, active && active.mine, undo].join('|');
  if (key === actionKey) return;
  actionKey = key; root.textContent = '';
  if (!live.board) return;
  if (!live.linked) {
    const link = el('a', {href: '#', text: 'Link your Discord account'});
    link.onclick = e => { e.preventDefault(); openTab('account'); };
    root.append(el('div', {class: 'siteacts'}, el('span', {class: 'hint'},
      document.createTextNode('Want to report sites from here? '), link,
      document.createTextNode(' under Account.'))));
    return;
  }
  const box = el('div', {class: 'siteacts'});
  const button = (text, body, cls) => { const b = el('button', {class: 'btn' + (cls ? ' ' + cls : ''), text}); b.onclick = () => siteAction(body); return b; };
  if (!active) {
    box.append(el('span', {class: 'hint', text: 'Found the site?'}), ...SYSTEMS.map(n => button(NAMES[n], {action: 'report', system: n})));
  } else if (active.status === 'open') {
    box.append(button("I'm running it", {action: 'claim', site_id: active.id}));
    // Your own report, first 10 minutes: Release takes the misclick back (ping removed).
    if (undo) { const b = button('Release', {action: 'release', site_id: active.id}, 'secondary'); b.title = 'Clicked the wrong system? Take your report back, as if never sent.'; box.append(b); }
    box.append(button('Gone', {action: 'gone', site_id: active.id}, 'secondary'));
  } else if (active.mine) {
    const input = el('input', {type: 'text', inputmode: 'numeric', maxlength: '5', placeholder: 'HH:MM', 'aria-label': 'Payout time in EVE time'});
    input.value = payoutValue || eveNow();
    input.oninput = () => { payoutValue = input.value; };
    const done = el('button', {class: 'btn', text: 'Done'});
    done.onclick = () => siteAction({action: 'done', site_id: active.id, payout: input.value.trim()});
    box.append(el('div', {}, el('label', {text: 'Payout (EVE time)'}), input), done,
      button('Release', {action: 'release', site_id: active.id}, 'secondary'));
  } else if (live.admin) {
    // Admin: give someone else's run back to the board, or clear the site.
    box.append(el('span', {class: 'hint', text: 'Admin:'}),
      button('Release', {action: 'release', site_id: active.id}, 'secondary'),
      button('Gone', {action: 'gone', site_id: active.id}, 'secondary'));
  } else {
    box.append(el('span', {class: 'hint', text: 'Someone else is running it.'}));
  }
  root.append(box);
  // Same rules as Gone: an open site anyone, a run only its pilot or an admin.
  // Only Trusted and higher see it (can_bug).
  if (live.can_bug && active && (active.status === 'open' || active.mine || live.admin)) root.append(bugZone(active));
  if (siteBusy) $$('#siteActions button').forEach(b => b.disabled = true);
}

// "Site bugged" sits on its own, away from the other buttons, and asks first (2026-12-03):
// the first click only opens the question, which closes by itself after 15 seconds.
function bugZone(active) {
  const zone = el('div', {class: 'sitebug'});
  let timer = null;
  const closed = () => {
    clearTimeout(timer);
    zone.textContent = '';
    const open = el('button', {class: 'btn secondary bugbtn', type: 'button', text: '⚠️ Site bugged'});
    open.disabled = siteBusy;  // closed by the timer while another action is on its way (audit 6, 6B-1)
    open.title = 'The site broke in the game and cannot be finished? Take it off the board and tell Discord.';
    open.onclick = asking;
    zone.append(open);
  };
  const asking = () => {
    zone.textContent = '';
    const yes = el('button', {class: 'btn danger', type: 'button', text: 'Yes, it is bugged'});
    yes.onclick = () => { clearTimeout(timer); siteAction({action: 'bugged', site_id: active.id}); };
    const no = el('button', {class: 'btn secondary', type: 'button', text: 'Cancel'});
    no.onclick = closed;
    yes.disabled = siteBusy;
    zone.append(el('p', {class: 'bugask', text: 'Is the ' + NAMES[active.system] + ' site bugged? It is taken off the board, nothing is recorded, and Discord is told.'}), yes, no);
    timer = setTimeout(closed, 15000);
  };
  closed();
  return zone;
}

// One site action at a time (audit 6, 6B-1): buttons drawn again while one is on its way
// (the bugged question closing by itself after 15 s, a refresh) must not send a second one.
let siteBusy = false;
async function siteAction(body) {
  if (siteBusy) return;
  siteBusy = true;
  $$('#siteActions button').forEach(b => b.disabled = true);
  try {
    const {id} = await api('/api/site' + q(), {method: 'POST', body});
    let result = {done: false};
    for (let i = 0; i < 20 && !result.done; i++) {
      await new Promise(r => setTimeout(r, 1000));
      result = await api('/api/site/' + id);
    }
    if (!result.done) notice('The bot has not answered yet. Check Discord in a moment.', 'error');
    else notice(result.message, result.ok ? undefined : 'error');
    if (result.ok) payoutValue = '';
  } catch (e) { notice(e.message, 'error'); }
  finally { siteBusy = false; }
  actionKey = null;
  await refreshLive().catch(() => {});
}

function tick() {
  if (tab !== 'live' || !live) return;
  const view = siteView(live.site), big = $('[data-big="site"]');
  if (big && big.textContent !== tr(view.big)) renderSystems();
}

// Ranking, history, killfeed --------------------------------------------------

function renderRanking(root, rows) {
  root.textContent = '';
  if (!rows.length) { root.append(el('p', {class: 'empty', text: 'No finished sites in this period yet.'})); return; }
  const table = el('table');
  table.append(el('tr', {}, el('th'), el('th', {text: 'Pilot'}), ...SYSTEMS.map(s => el('th', {class: 'n', text: NAMES[s]})), el('th', {class: 'n', text: 'Total'})));
  for (const row of rows) {
    table.append(el('tr', {},
      el('td', {}, el('span', {class: 'rk' + (row.place <= 3 ? ' p' + row.place : ''), text: String(row.place)})),
      el('td', {text: row.pilot}),
      ...SYSTEMS.map(s => el('td', {class: 'n', text: String(row[s])})),
      el('td', {class: 'n total', text: String(row.total)})));
  }
  root.append(table);
}

async function refreshRanking() {
  const data = await viewApi('/api/ranking' + qp('period=' + period));
  renderRanking($('#ranking'), data.data);
}
$$('#periods button').forEach(b => b.onclick = () => {
  period = b.dataset.period;
  $$('#periods button').forEach(x => x.classList.toggle('active', x === b));
  refreshRanking().then(() => tabOk('ranking'), e => tabFailed(e, 'ranking'));
});

async function refreshHistory(selector, limit) {
  const data = await viewApi('/api/history' + q());
  const root = $(selector); root.textContent = '';
  const rows = data.data.slice(0, limit);
  if (!rows.length) { root.append(el('p', {class: 'empty', text: 'Nothing finished yet.'})); return; }
  const table = el('table');
  if (limit > 5) table.append(el('tr', {}, el('th', {text: 'System'}), el('th', {text: 'Pilot'}), el('th', {class: 'n', text: 'Payout'}), el('th', {class: 'n', text: 'Respawn'})));
  for (const row of rows) {
    table.append(el('tr', {},
      el('td', {}, el('span', {class: 'tag ' + row.system, text: NAMES[row.system]})),
      el('td', {text: row.pilot}),
      el('td', {class: 'n muted', text: when(row.payout_at)}),
      limit > 5 ? el('td', {class: 'n muted', text: when(row.respawn_at)}) : null));
  }
  root.append(table);
}

// Killboard: our own zKillboard for Pochven. Names come from the server.
let killView = 'all', killOpen = null, killData = null;
const IMG = 'https://images.evetech.net/';
function img(kind, id, size, px) {
  if (!id) return el('span', {style: 'display:inline-block;width:' + px + 'px;height:' + px + 'px'});
  const path = kind === 'char' ? 'characters/' + id + '/portrait' : kind === 'corp' ? 'corporations/' + id + '/logo' :
    kind === 'alli' ? 'alliances/' + id + '/logo' : kind === 'render' ? 'types/' + id + '/render' : 'types/' + id + '/icon';
  return el('img', {src: IMG + path + '?size=' + size, width: px, height: px, alt: '', loading: 'lazy'});
}
function killName(names, id, fallback) { return id ? (names[id] || '#' + id) : (fallback || '–'); }
function groupText(names, p) {
  return [p.corporation ? killName(names, p.corporation) : null, p.alliance ? killName(names, p.alliance) : null].filter(Boolean).join(' / ');
}
function systemName(kill, names) { return kill.system || killName(names, kill.system_id, '?'); }
function finalBlow(kill) { return (kill.party || []).find(p => p.final) || (kill.party || [])[0] || null; }

async function refreshKills(selector, limit) {
  const big = selector === '#kills';
  const data = await viewApi('/api/kills' + (big && killView === 'ours' ? '?view=ours' : ''));
  if (big) killData = data;
  const names = data.names || {}, root = $(selector); root.textContent = '';
  const kills = data.kills.slice(0, limit);
  if (big) { renderKillStats(data); renderRoster().catch(() => {}); }
  if (!kills.length) {
    root.append(el('p', {class: 'empty', text: big && killView === 'ours'
      ? (data.alliances.length ? 'No kills or losses of the 7.62 alliances in Pochven lately.' : 'No alliances chosen yet. An admin picks them for the Discord alliance feed.')
      : 'No recent Pochven kills, or the killfeed is off.'}));
    return;
  }
  const table = el('table', {class: 'kb'});
  for (const kill of kills) {
    const v = kill.victim || {}, fb = finalBlow(kill);
    const row = el('tr', {class: 'km' + (killOpen === kill.id && big ? ' open' : '')},
      el('td', {style: 'width:40px'}, img('icon', v.ship, 64, 36)),
      el('td', {class: 'kw'},
        kill.side ? el('span', {class: 'side s-' + kill.side, text: kill.side.toUpperCase()}) : null,
        el('b', {text: v.ship ? killName(names, v.ship) : 'Ship'}),
        document.createTextNode(' · '),
        el('span', {class: (kill.ours || []).includes(v.character) ? 'ours' : '', text: v.character ? killName(names, v.character) : (v.ship ? '' : 'Kill')}),
        el('div', {class: 'grp', text: groupText(names, v) || ' '})),
      big ? el('td', {class: 'kw hide-sm hide-open'},
        el('span', {class: 'grp', text: 'Final blow '}),
        el('span', {class: fb && (kill.ours || []).includes(fb.character) ? 'ours' : '', text: fb && fb.character ? killName(names, fb.character) : (fb && fb.ship ? killName(names, fb.ship) : '–')}),
        el('div', {class: 'grp', text: fb ? groupText(names, fb) || ' ' : ' '})) : null,
      el('td', {class: 'kw'}, el('span', {text: systemName(kill, names)}),
        el('div', {class: 'grp', text: when(kill.time)})),
      el('td', {class: 'n'},
        el('div', {class: 'isk' + (kill.value >= 1e9 ? ' big1' : ''), text: kill.value !== null && kill.value !== undefined ? isk(kill.value) : '–'}),
        el('div', {class: 'grp', text: kill.attackers ? (kill.solo ? 'solo' : kill.attackers + ' pilots') : ''})));
    row.onclick = () => {
      if (!big) { killOpen = kill.id; openTab('kills'); return; }
      killOpen = killOpen === kill.id ? null : kill.id;
      $$('#kills tr.km').forEach(r => r.classList.remove('open'));
      if (killOpen) row.classList.add('open');
      renderKillDetail(kill, names);
    };
    table.append(row);
  }
  root.append(table);
  if (big) renderKillDetail(kills.find(k => k.id === killOpen) || null, names);
}

let rosterLoaded = null;
async function renderRoster() {
  const box = $('#rosterBox');
  box.classList.toggle('hidden', killView !== 'ours');
  if (killView !== 'ours') return;
  if (rosterLoaded && Date.now() - rosterLoaded.at < 60000) return;
  const data = await api('/api/roster');
  rosterLoaded = {at: Date.now()};
  $('#rosterTitle').textContent = '7.62 pilots · ' + data.pilots.length;
  const root = $('#roster'); root.textContent = '';
  if (!data.pilots.length) { root.append(el('p', {class: 'empty', text: 'No pilots yet. An admin adds them under Settings.'})); return; }
  for (const pilot of data.pilots) root.append(el('div', {}, img('char', pilot.id, 64, 28), el('span', {text: pilot.now || pilot.name, class: pilot.id ? '' : 'muted', title: pilot.id ? (pilot.now ? 'Listed as ' + pilot.name : '') : 'Not found in EVE'})));
}

function renderKillStats(data) {
  const root = $('#killStats'); root.textContent = '';
  const day = data.kills.filter(k => now() - k.time < 86400);
  const value = day.reduce((sum, k) => sum + (k.value || 0), 0);
  const top = data.kills.reduce((best, k) => (k.value || 0) > ((best && best.value) || 0) ? k : best, null);
  const cards = [kpi('Kills · 24 h', String(day.length), data.kills.length + ' on the board'), kpi('ISK destroyed · 24 h', isk(value), 'total value')];
  if (killView === 'ours') {
    const kills = day.filter(k => k.side === 'kill'), losses = day.filter(k => k.side === 'loss');
    cards.push(kpi('Kills / losses · 24 h', kills.length + ' / ' + losses.length,
      isk(kills.reduce((s, k) => s + (k.value || 0), 0)) + ' killed · ' + isk(losses.reduce((s, k) => s + (k.value || 0), 0)) + ' lost'));
  }
  if (top) cards.push(kpi('Biggest kill', isk(top.value || 0), top.victim && top.victim.ship ? killName(data.names, top.victim.ship) : systemName(top, data.names)));
  root.append(...cards);
}

function closeKill() {
  killOpen = null;
  $$('#kills tr.km').forEach(r => r.classList.remove('open'));
  renderKillDetail(null, {});
}
function renderKillDetail(kill, names) {
  const root = $('#killDetail');
  // The list is drawn again every few seconds: stay where the reader was.
  const top = kill && root.dataset.kill === String(kill.id) ? root.scrollTop : 0;
  root.textContent = '';
  root.dataset.kill = kill ? String(kill.id) : '';
  root.classList.toggle('hidden', !kill);
  $('#killGrid').classList.toggle('open', !!kill);
  $('#killShade').classList.toggle('hidden', !kill);
  if (!kill) return;
  root.style.setProperty('--hh', document.querySelector('header').offsetHeight + 'px');
  const close = el('button', {class: 'kclose', type: 'button', title: 'Close (Esc)', 'aria-label': 'Close', text: '×'});
  close.onclick = closeKill; root.append(close);
  const v = kill.victim || {};
  const head = el('div', {class: 'head'},
    img('render', v.ship, 128, 96), img('char', v.character, 128, 96),
    el('div', {},
      el('p', {class: 'label', text: 'Killmail · ' + systemName(kill, names) + ' · ' + when(kill.time)}),
      el('h3', {}, kill.side ? el('span', {class: 'side s-' + kill.side, text: kill.side.toUpperCase()}) : null,
        document.createTextNode(v.character ? killName(names, v.character) : 'Unknown pilot')),
      el('div', {text: v.ship ? killName(names, v.ship) : (kill.victim ? 'Ship' : 'Details were not recorded for this older kill.')}),
      el('div', {class: 'grp muted', text: groupText(names, v)}),
      el('div', {class: 'row', style: 'gap:6px;margin-top:6px'}, img('corp', v.corporation, 64, 32), img('alli', v.alliance, 64, 32))));
  const money = x => x === null || x === undefined ? '–' : isk(x);
  const vals = el('div', {class: 'vals'},
    el('div', {}, el('span', {class: 'grp', text: 'Total value'}), el('b', {text: money(kill.value)})),
    el('div', {}, el('span', {class: 'grp', text: 'Destroyed'}), el('b', {text: money(kill.destroyed)})),
    el('div', {}, el('span', {class: 'grp', text: 'Dropped'}), el('b', {text: money(kill.dropped)})),
    el('div', {}, el('span', {class: 'grp', text: 'Damage taken'}), el('b', {text: v.damage ? v.damage.toLocaleString('en-US') : '–'})),
    el('div', {}, el('span', {class: 'grp', text: 'Attackers'}), el('b', {text: kill.attackers ? String(kill.attackers) + (kill.solo ? ' · solo' : '') : '–'})));
  const party = kill.party || [];
  const table = el('table', {class: 'kb'});
  table.append(el('tr', {}, el('th'), el('th', {text: 'Pilot · ship'}), el('th', {}), el('th', {class: 'n', text: 'Damage'})));
  const total = v.damage || party.reduce((s, p) => s + p.damage, 0) || 1;
  for (const p of party) {
    const share = Math.round(100 * p.damage / total);
    table.append(el('tr', {},
      el('td', {style: 'width:40px'}, img('char', p.character, 64, 36)),
      el('td', {class: 'kw'},
        el('b', {class: (kill.ours || []).includes(p.character) ? 'ours' : '', text: p.character ? killName(names, p.character) : (p.ship ? killName(names, p.ship) : 'NPC')}),
        p.final ? el('span', {class: 'fb', text: 'FINAL BLOW'}) : null,
        el('div', {class: 'grp', text: groupText(names, p) || ' '}),
        p.character && p.ship ? el('div', {class: 'grp', text: killName(names, p.ship) + (p.weapon && p.weapon !== p.ship ? ' · ' + killName(names, p.weapon) : '')}) : null),
      el('td', {style: 'width:40px'}, img('icon', p.ship, 64, 36)),
      el('td', {class: 'n'}, el('span', {text: p.damage.toLocaleString('en-US') + ' · ' + share + '%'}),
        el('div', {class: 'dmg'}, el('i', {style: 'width:' + Math.min(100, share) + '%'})))));
  }
  const more = kill.attackers && kill.attackers > party.length ? el('p', {class: 'muted small', text: 'Showing the ' + party.length + ' attackers with the most damage of ' + kill.attackers + '.'}) : null;
  const link = el('p', {class: 'small'}, el('a', {href: 'https://zkillboard.com/kill/' + encodeURIComponent(kill.id) + '/', target: '_blank', rel: 'noopener noreferrer', text: 'Full killmail on zKillboard ↗'}));
  root.append(el('div', {class: 'kd'}, head, vals, party.length ? table : null, more, link));
  root.scrollTop = top;
}
$('#killShade').onclick = closeKill;
document.addEventListener('keydown', e => { if (e.key === 'Escape' && killOpen && !$('#killDetail').classList.contains('hidden')) closeKill(); });

$$('#killViews button').forEach(b => b.onclick = () => {
  killView = b.dataset.view; killOpen = null; viewGen++;
  $$('#killViews button').forEach(x => x.classList.toggle('active', x === b));
  refreshKills('#kills', 150).catch(e => { if (!isStale(e)) notice(e.message, 'error'); });
});

// Chat on Live: kept on the server, so it survives a refresh. It is also checked on other
// tabs, so the Live tab shows how many messages are new (and "@" when someone wrote your name).
// Two rooms share this one chat box (2026-12-01): "live" on the Live tab and "map" on the
// Map tab, with intel pings. The box moves to the tab that is open; both rooms are checked.
let chatSending = false, chatData = null, chatMode = null, chatRoom = 'live';  // mode: {reply|edit, message}
const chatRooms = {live: {version: null, data: null}, map: {version: null, data: null}};
const CHAT_SEEN_KEY = 'wabotChatSeen', CHAT_PINGED_KEY = 'wabotChatPinged';
const roomKey = (key, room) => room === 'map' ? key + 'Map' : key;
const roomApi = (room = chatRoom) => room === 'map' ? '/api/map-chat' : '/api/chat';
const roomTab = room => room === 'map' ? 'map' : 'live';
function roomAllowed(room) { return !!me && (room === 'map' ? canSee('map') && canSee('mapnotes') : canSee('live')); }
function resetChats() { for (const st of Object.values(chatRooms)) { st.version = null; st.data = null; } chatData = null; answersSeen = null; }
function setChatRoom(room) {
  if (room === chatRoom || !roomAllowed(room)) return;
  chatRoom = room;
  (room === 'map' ? $('#mapChatSlot') : $('#liveChatSlot')).append($('#chatCard'));
  $('#chatTitle').textContent = room === 'map' ? 'Map chat · intel and pings' : 'Chat · everyone on Live';
  $('#chatPingOpen').classList.toggle('hidden', room !== 'map');
  $('#chatPings').classList.add('hidden'); $('#chatPingOpen').classList.remove('on');
  setChatMode(null); dropPhoto(); $('#chatText').value = '';
  restoreDraft();
  chatData = chatRooms[room].data;
  if (chatData) renderChat(chatData); else { $('#chatList').textContent = ''; $('#chatOnline').classList.add('hidden'); }
}
// Per account, so two logins in one browser do not share what was read.
function storeGet(key) { try { return Number(localStorage.getItem(key + ':' + me.username)) || 0; } catch (e) { return 0; } }
function storeSet(key, value) { try { localStorage.setItem(key + ':' + me.username, String(value)); } catch (e) { /* private window */ } }
async function refreshChat(force) {
  await Promise.all(['live', 'map'].filter(roomAllowed).map(room => pollRoom(room, force && room === chatRoom)));
  updateUnread();
}
async function pollRoom(room, force) {
  const st = chatRooms[room];
  const here = room === chatRoom && tab === roomTab(room) && !document.hidden ? '&live=1' : '';
  const seen = document.hidden ? '' : '&seen=1';
  const data = await viewApi(roomApi(room) + '?' + (st.version !== null && !force ? 'since=' + st.version : '') + here + seen);
  if (room === chatRoom && data.online) renderOnline(data.online, data.online_avatars);
  if (data.same) return;
  if (room === chatRoom) { renderChat(data); return; }
  st.version = data.version; st.data = data;
  pingMentions(room);
  if (room === 'map') { drawPings(); noticeAnswers(data); }
}
function renderOnline(names, avatars) {
  const box = $('#chatOnline');
  box.classList.toggle('hidden', !names.length);
  box.textContent = names.length ? 'Online: ' : '';
  names.forEach((name, i) => box.append(el('span', {class: 'op', translate: 'no'}, avatarImg((avatars || {})[name]), document.createTextNode(name + (i < names.length - 1 ? ',' : '')))));
}
// A round picture: uploaded, Discord, or the account's default triangle.
function avatarImg(src) {
  return el('img', {class: 'av', src: src || '/avatars/0.png', alt: '', loading: 'lazy', decoding: 'async', draggable: 'false'});
}
function markSeen() {
  const below = $('#chatNewBelow');
  if (!chatData || tab !== roomTab(chatRoom) || document.hidden) { below.classList.add('hidden'); return; }
  const last = chatData.messages.reduce((a, m) => Math.max(a, m.id), 0);
  const seen = storeGet(roomKey(CHAT_SEEN_KEY, chatRoom));
  if (!chatFollow) {
    // Reading older messages: what came in below is not read yet (audit 3, M4).
    const fresh = chatData.messages.filter(m => m.id > seen && !m.mine).length;
    // Always there while scrolled up (1.26.2): one click goes back to the newest message.
    below.classList.remove('hidden');
    below.textContent = tr(fresh ? fresh + ' new below ↓' : 'Jump to the newest ↓');
    return;
  }
  below.classList.add('hidden');
  if (last > seen) storeSet(roomKey(CHAT_SEEN_KEY, chatRoom), last);
}
const loudPing = ping => !!(ping && PINGS[ping.kind] && PINGS[ping.kind].sev === 'red');
function updateUnread() {
  markSeen();
  let total = 0;
  for (const room of ['live', 'map']) {
    const data = chatRooms[room].data;
    // A new device starts with everything read, not "150 new".
    if (data && roomAllowed(room) && !storeGet(roomKey(CHAT_SEEN_KEY, room))) storeSet(roomKey(CHAT_SEEN_KEY, room), data.messages.reduce((a, m) => Math.max(a, m.id), 0) || 1);
    const seen = storeGet(roomKey(CHAT_SEEN_KEY, room));
    const fresh = data && roomAllowed(room) ? data.messages.filter(m => m.id > seen && !m.mine) : [];
    const atMe = fresh.some(m => m.mentions_me || loudPing(m.ping));
    total += fresh.length;
    // The tile, the top bar and the phone bar all carry the count.
    for (const button of $$('button[data-tab=' + roomTab(room) + ']')) {
      let badge = button.querySelector('.badge');
      if (!fresh.length) { if (badge) badge.remove(); continue; }
      if (!badge) { badge = el('span', {class: 'badge', translate: 'no'}); button.append(badge); }
      badge.className = 'badge' + (atMe ? ' at' : '');
      badge.textContent = (atMe ? (room === 'map' ? '! ' : '@ ') : '') + fresh.length;
    }
  }
  document.title = total ? '(' + total + ') ' + baseTitle : baseTitle;
  const home = $('#homeLogo'), dot = home.querySelector('.badge');
  if (dot) dot.remove();
  if (total) home.append(el('span', {class: 'badge', translate: 'no', text: total}));
}
const baseTitle = document.title;
// "@name" in a message: the person named gets it highlighted, a short sound and, if they
// allowed it, a browser notification.
// Intel pings on the map also reach everyone who has the map, in their own language.
function pingMentions(room = chatRoom) {
  const data = chatRooms[room].data;
  if (!data) return;
  const key = roomKey(CHAT_PINGED_KEY, room), pinged = storeGet(key);
  const news = data.messages.filter(m => !m.mine && m.id > pinged);
  const last = data.messages.reduce((a, m) => Math.max(a, m.id), 0);
  if (!pinged) { storeSet(key, last || 1); return; }  // first visit: no old pings
  if (last > pinged) storeSet(key, last);
  if (!news.length) return;
  const S = sound();
  const lastOf = test => news.filter(test).pop();
  const alarmed = lastOf(x => x.ping && ALARM_PINGS.has(x.ping.kind)), named = lastOf(x => x.mentions_me);
  const pinged2 = lastOf(x => x.ping);
  if (alarmed && S.alarm) alarm();
  else if (named && S.at) chime();
  else if (pinged2 && S.red) beep(loudPing(pinged2.ping) ? 3 : 1);
  else if (S.all) softTick();
  const m = alarmed || named || pinged2;
  if (!m) return;
  // With push on, a hidden page leaves the notification to the push (no double alarm).
  if (window.Notification && Notification.permission === 'granted' && (document.hidden || tab !== roomTab(room)) && !(pushOn && document.hidden)) {
    const title = m.ping ? pingLine(m.ping) : tr('{0} wrote to you').replace('{0}', m.name);
    const loud = !!(m.ping && ALARM_PINGS.has(m.ping.kind));
    showNote(title, {body: m.ping ? m.name + (m.text ? ': ' + m.text : '') : (m.text || tr('Photo')),
      tag: m.ping ? 'wabot-' + m.ping.kind + '-' + (m.ping.system || 'all') + (m.ping.gate ? '-' + m.ping.gate : '') : 'wabot-' + room + '-' + m.id,
      icon: '/favicon.svg', renotify: false, requireInteraction: loud,
      data: {url: room === 'map' ? '/#map' : '/'}});
  }
}
// Fight and help pings ring like an alarm and also reach a minimized or closed page (push).
const ALARM_PINGS = new Set(['fight', 'help', 'tackled', 'reinforce']);
// Sounds. A browser plays them only after the first click or key on the page, so one sound
// player is made then and kept (a new one each time stayed silent).
let audioCtx = null;
function audio() {
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === 'suspended') audioCtx.resume().catch(() => {});
  } catch (e) { audioCtx = null; }
  return audioCtx;
}
for (const kind of ['pointerdown', 'keydown', 'touchend']) document.addEventListener(kind, audio, {capture: true, passive: true});
// Sound settings, per browser (2026-12-01).
function sound() {
  const s = UI.sound || {};
  return {at: s.at !== false, alarm: s.alarm !== false, red: s.red !== false, all: !!s.all, vol: typeof s.vol === 'number' ? s.vol : 70};
}
function tone(ctx, freq, at, length, volume, type = 'sine') {
  volume = Math.max(0.0002, volume * sound().vol / 70);
  const osc = ctx.createOscillator(), gain = ctx.createGain();
  osc.type = type; osc.frequency.value = freq;
  gain.gain.setValueAtTime(0.0001, at);
  gain.gain.exponentialRampToValueAtTime(volume, at + 0.015);
  gain.gain.exponentialRampToValueAtTime(0.0001, at + length);
  osc.connect(gain).connect(ctx.destination); osc.start(at); osc.stop(at + length + 0.02);
}
function beep(times = 1) {
  const ctx = audio(); if (!ctx) return;
  for (let i = 0; i < times; i++) tone(ctx, times > 1 ? 990 : 880, ctx.currentTime + 0.03 + i * 0.22, 0.18, 0.14);
}
function chime() {  // @your name: two rising notes
  const ctx = audio(); if (!ctx) return;
  tone(ctx, 784, ctx.currentTime + 0.03, 0.16, 0.16); tone(ctx, 1175, ctx.currentTime + 0.2, 0.28, 0.16);
}
function softTick() {  // any new message, when turned on
  const ctx = audio(); if (!ctx) return;
  tone(ctx, 1320, ctx.currentTime + 0.03, 0.08, 0.06);
}
function alarm() {  // fight / help: a short siren, three times
  const ctx = audio(); if (!ctx) return;
  for (let i = 0; i < 6; i++) tone(ctx, i % 2 ? 660 : 990, ctx.currentTime + 0.03 + i * 0.2, 0.18, 0.2, 'triangle');
}
async function showNote(title, options) {
  try {
    const reg = 'serviceWorker' in navigator ? await navigator.serviceWorker.getRegistration() : null;
    if (reg) await reg.showNotification(title, options);  // phones only allow this way
    else new Notification(title, options);
  } catch (e) { /* no notification here */ }
}
// Push: the browser wakes the page's worker even when the page is minimized or closed.
function pushKey(text) {
  const raw = atob(text.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - text.length % 4) % 4));
  return Uint8Array.from(raw, c => c.charCodeAt(0));
}
async function enablePush(loud) {
  if (!('serviceWorker' in navigator) || !window.PushManager || !window.isSecureContext || me.preview) {
    if (loud) notice('This browser cannot get notifications while the page is closed. You hear a sound while it is open.');
    return null;
  }
  try {
    const reg = await navigator.serviceWorker.register('/sw.js');
    await navigator.serviceWorker.ready;
    const info = await api('/api/push');
    if (!info.enabled || !info.key) return false;
    let sub = await reg.pushManager.getSubscription();
    const fresh = () => reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: pushKey(info.key)});
    // Made for another server key (the key was replaced): it would never ring, so renew it.
    const was = sub && sub.options && sub.options.applicationServerKey;
    if (was && btoa(String.fromCharCode(...new Uint8Array(was))) !== btoa(String.fromCharCode(...pushKey(info.key)))) { await sub.unsubscribe(); sub = null; }
    if (!sub) {
      try { sub = await fresh(); }
      catch (e) { const old = await reg.pushManager.getSubscription(); if (!old) throw e; await old.unsubscribe(); sub = await fresh(); }
    }
    const json = sub.toJSON();
    await api('/api/push', {method: 'POST', body: {endpoint: sub.endpoint, keys: json.keys || null}});
    pushOn = true;
    return true;
  } catch (e) {
    if (loud) notice(tr('Notifications while the page is closed could not be turned on: {0}').replace('{0}', e.message), 'error');
    return null;
  }
}
async function disablePush() {
  try {
    const reg = 'serviceWorker' in navigator ? await navigator.serviceWorker.getRegistration() : null;
    const sub = reg && await reg.pushManager.getSubscription();
    if (!sub) return;
    await api('/api/push/remove', {method: 'POST', body: {endpoint: sub.endpoint}}).catch(() => {});
    await sub.unsubscribe();
  } catch (e) { /* nothing to remove */ }
}
if ('serviceWorker' in navigator) navigator.serviceWorker.addEventListener('message', event => { if (event.data && event.data.open === 'map' && me) openTab('map'); });

// Intel pings: a fixed list, so each reader gets the words in their page language.
const SEV_COLOURS = {red: 'var(--danger)', amber: 'var(--amber)', ok: 'var(--ok)', info: 'var(--kino)'};
const PINGS = {
  fight: {e: '⚔️', label: 'Fight', sev: 'red'},
  hostiles: {e: '🔴', label: 'Hostiles', sev: 'red'},
  gatecamp: {e: '🚧', label: 'Gate camp', sev: 'red'},
  bubbles: {e: '🫧', label: 'Bubbles on the gate', sev: 'red'},
  tackled: {e: '🎯', label: "I'm tackled", sev: 'red'},
  help: {e: '🆘', label: 'Need help', sev: 'red'},
  reinforce: {e: '➕', label: 'Reinforcements needed', sev: 'red'},
  scout: {e: '👁️', label: 'Need a scout', sev: 'amber'},
  fleet: {e: '🛡️', label: 'Our fleet', sev: 'info'},
  comehere: {e: '📢', label: 'Come here', sev: 'amber'},
  retreat: {e: '🏃', label: 'Get out', sev: 'amber'},
  dockup: {e: '🏠', label: 'Dock up', sev: 'amber'},
  clear: {e: '✅', label: 'Clear', sev: 'ok'},
  left: {e: '👋', label: 'Hostiles left', sev: 'ok'},
  kill: {e: '🏆', label: 'Kill', sev: 'ok'},
  site: {e: '📍', label: 'Site here', sev: 'info'},
  sitetaken: {e: '🏴‍☠️', label: 'Site taken by hostiles', sev: 'red'},
  forming: {e: '🚩', label: 'Fleet forming', sev: 'amber', general: true},
  undock: {e: '🚀', label: 'Undock now', sev: 'amber', general: true},
  comms: {e: '🎧', label: 'Get on comms', sev: 'amber', general: true},
  reship: {e: '🔧', label: 'Reship', sev: 'amber', general: true},
  standdown: {e: '🛑', label: 'Stand down', sev: 'ok', general: true},
  pingfc: {e: '⭐', label: 'FC ping', sev: 'amber', general: true},
};
// Quick answers under a ping (2026-12-02): one per person, the same again takes it back.
// The server says which answers fit each ping (Sending scout under Need a scout…).
// Everyone can answer, the one who pinged too.
const PING_ANSWERS = {omw: ['🚀', 'On my way'], checking: ['👀', 'Checking'], cant: ['❌', "Can't come"], tackle: ['🎯', 'Sending tackle'],
  taking: ['🏴', 'Taking the site'], helping: ['🛡️', 'Coming to help'], scouting: ['🔭', 'Sending scout'], avoiding: ['↩️', 'Avoiding it'],
  joining: ['➕', 'Joining'], oncomms: ['🎧', 'On comms'], reshipping: ['🔧', 'Reshipping'], ok: ['👍', 'Got it']};
function answersView(m, muted) {
  const given = Object.fromEntries((m.answers || []).map(a => [a.key, a]));
  if (muted || me.preview) {
    if (!m.answers || !m.answers.length) return null;
    // An answer this page does not know yet (the server was updated, the page waits to reload)
    // is left out instead of stopping the whole chat (audit 6, 6B-4).
    return el('div', {class: 'answered', translate: 'no'}, ...m.answers.filter(a => PING_ANSWERS[a.key]).map((a, i) =>
      el('span', {}, document.createTextNode((i ? ' · ' : '') + PING_ANSWERS[a.key][0] + ' '), el('span', {translate: 'yes', text: PING_ANSWERS[a.key][1]}), document.createTextNode(': ' + a.names.join(', ')))));
  }
  const box = el('div', {class: 'answers'});
  for (const key of m.answer_keys || []) {
    if (!PING_ANSWERS[key]) continue;
    const [e, label] = PING_ANSWERS[key], a = given[key];
    const b = el('button', {type: 'button', class: a && a.mine ? 'mine' : '', title: a ? a.names.join(', ') : label},
      document.createTextNode(e + ' '), el('span', {text: label}), a ? el('b', {text: String(a.count || a.names.length), translate: 'no'}) : null);
    b.onclick = ev => { ev.stopPropagation(); chatCall('/api/map-chat/' + m.id + '/answer', 'POST', {answer: a && a.mine ? '' : key}); };
    box.append(b);
  }
  return box;
}
// Someone answered my ping: a chime and a short line at the top (the push covers a hidden page).
let answersSeen = null;
function noticeAnswers(data) {
  const now = new Set(), fresh = [];
  for (const m of data.messages) for (const a of (m.mine && m.ping && m.answers) || []) for (const n of PING_ANSWERS[a.key] ? a.names : []) {
    if (a.mine && (n === myChatName || n === me.username)) continue;  // my own answer to my own ping
    const sig = m.id + ':' + a.key + ':' + n; now.add(sig);
    if (answersSeen && !answersSeen.has(sig)) fresh.push(PING_ANSWERS[a.key][0] + ' ' + n + ': ' + tr(PING_ANSWERS[a.key][1]) + ' (' + pingLine(m.ping) + ')');
  }
  answersSeen = now;
  if (!fresh.length) return;
  if (sound().at) chime();
  notice(fresh.slice(-3).join(' · '));
}
function pingLine(ping) {
  const def = PINGS[ping.kind] || {e: '📡', label: ping.kind};
  return def.e + ' ' + tr(def.label) + (ping.system ? ' · ' + sysName(ping.system) : '') + (ping.gate ? ' → ' + sysName(ping.gate) : '') + (ping.count ? ' ×' + ping.count : '');
}
function pingView(ping) {
  const def = PINGS[ping.kind] || {e: '📡', label: ping.kind, sev: 'amber'};
  const box = el('div', {class: 'ping', style: '--k:' + SEV_COLOURS[def.sev]},
    el('span', {class: 'e', text: def.e}), el('span', {class: 'pl', text: def.label}));
  if (ping.system) {
    const b = el('button', {type: 'button', text: sysName(ping.system) + (ping.gate ? ' → ' + sysName(ping.gate) : ''), title: ping.gate ? tr('In {0}, gate to {1}').replace('{0}', sysName(ping.system)).replace('{1}', sysName(ping.gate)) : tr('Show on the map'), translate: 'no'});
    b.onclick = ev => { ev.stopPropagation(); if (tab !== 'map') openTab('map'); selectSystem(ping.system, true); };
    box.append(b);
  }
  if (ping.count) box.append(el('span', {class: 'cnt', text: '×' + ping.count, translate: 'no'}));
  return box;
}
(function buildPings() {
  for (const [kind, def] of Object.entries(PINGS)) {
    const b = el('button', {type: 'button', style: '--k:' + SEV_COLOURS[def.sev], 'data-ping': kind},
      el('span', {class: 'e', text: def.e}), el('span', {text: def.label}));
    b.onclick = () => sendPing(kind);
    (def.general ? $('#pingGeneral') : $('#pingGrid')).append(b);
  }
})();
function fillPingSystems() {
  const select = $('#pingSystem');
  if (select.options.length || !map.layout) return;
  select.append(el('option', {value: '', text: 'No system (whole map)'}),
    ...[...map.layout.systems].sort((a, b) => a.name.localeCompare(b.name)).map(x => el('option', {value: x.name, text: sysName(x.name) === x.name ? x.name : sysName(x.name) + ' · ' + x.name, translate: 'no'})));
}
// Gate camp and bubbles can sit on one gate of the system (2026-12-01).
const GATE_PINGS = new Set(['gatecamp', 'bubbles']);
function fillPingGates() {
  const select = $('#pingGate'), system = $('#pingSystem').value, was = select.value;
  select.textContent = '';
  select.classList.toggle('hidden', !system || !map.layout);
  if (!system || !map.layout) return;
  select.append(el('option', {value: '', text: 'Whole system'}),
    ...neighbours(system).map(n => el('option', {value: n, text: tr('Gate to {0}').replace('{0}', sysName(n)), translate: 'no'})));
  select.value = neighbours(system).includes(was) ? was : '';
}
$('#pingSystem').addEventListener('change', fillPingGates);
function openPings(system) {
  fillPingSystems();
  if (system !== undefined) $('#pingSystem').value = system || '';
  fillPingGates();
  $('#chatPings').classList.remove('hidden'); $('#chatPingOpen').classList.add('on');
  $('#chatEmoji').classList.add('hidden'); $('#chatEmojiOpen').classList.remove('on');
}
$('#chatPingOpen').onclick = () => {
  if (!$('#chatPings').classList.contains('hidden')) { $('#chatPings').classList.add('hidden'); $('#chatPingOpen').classList.remove('on'); return; }
  openPings(map.sel || $('#pingSystem').value);
};
// `quick` = from the right-click menu on the map: {system, count}, no chat text.
async function sendPing(kind, quick) {
  if (chatSending || !roomAllowed('map')) return;
  if (!quick && chatRoom !== 'map') return;
  const def = PINGS[kind], count = quick ? quick.count : parseInt($('#pingCount').value, 10);
  const ping = {kind};
  const system = quick ? quick.system : $('#pingSystem').value;
  if (!def.general && system) ping.system = system;
  const gate = quick ? quick.gate : $('#pingGate').value;
  if (GATE_PINGS.has(kind) && ping.system && gate) ping.gate = gate;
  if (!def.general && count > 0 && count < 1000) ping.count = count;
  const editing = !quick && chatMode && chatMode.kind === 'edit';
  const body = {text: editing || quick ? '' : $('#chatText').value.trim(), ping};
  if (!quick && chatMode && chatMode.kind === 'reply') body.reply_to = chatMode.message.id;
  chatSending = true;
  try {
    const data = await api('/api/map-chat', {method: 'POST', body});
    if (chatRoom === 'map') renderChat(data); else refreshChat(true).catch(() => {});
    if (!quick) {
      if (!editing) $('#chatText').value = '';
      $('#pingCount').value = ''; $('#pingGate').value = ''; setChatMode(null);
      $('#chatPings').classList.add('hidden'); $('#chatPingOpen').classList.remove('on');
    }
  } catch (e) { notice(e.message, 'error'); }
  chatSending = false;
}
// Right-click (or long-press) on a system: a small menu to ping it at once.
function closePingMenu() { const m = $('#pingMenu'); if (m) m.remove(); }
// `gate`: opened from a gate line, so only the gate pings, on that gate.
function openPingMenu(system, clientX, clientY, gate) {
  closePingMenu();
  if (!roomAllowed('map') || me.preview) return false;
  const count = el('input', {type: 'text', inputmode: 'numeric', maxlength: '3', placeholder: 'How many?', 'aria-label': 'How many'});
  const grid = el('div', {class: 'pinggrid'});
  const send = (kind, at) => { sendPing(kind, {system, gate: at, count: parseInt(count.value, 10)}); closePingMenu(); };
  for (const [kind, def] of Object.entries(PINGS)) {
    if (def.general || (gate && !GATE_PINGS.has(kind))) continue;
    const b = el('button', {type: 'button', style: '--k:' + SEV_COLOURS[def.sev]}, el('span', {class: 'e', text: def.e}), el('span', {text: def.label}));
    b.onclick = () => {
      if (gate || !GATE_PINGS.has(kind)) { send(kind, gate); return; }
      // Which gate? Each one by name, or the whole system.
      const pick = el('div', {class: 'pmgates'});
      for (const n of neighbours(system)) {
        const g = el('button', {type: 'button', text: tr('Gate to {0}').replace('{0}', sysName(n)), translate: 'no'});
        g.onclick = () => send(kind, n);
        pick.append(g);
      }
      const whole = el('button', {type: 'button', text: 'Whole system'});
      whole.onclick = () => send(kind, '');
      pick.append(whole);
      grid.replaceWith(el('div', {}, el('p', {class: 'pinghead', 'data-ic': def.e, text: 'Which gate?'}), pick));
    };
    grid.append(b);
  }
  const note = el('button', {type: 'button', class: 'chatbell', text: 'Pin a note', 'data-ic': '📌'});
  note.onclick = () => { closePingMenu(); selectSystem(system, true); setTimeout(() => { const t = $('#mapNoteText'); if (t) t.focus(); }, 400); };
  const title = gate ? tr('In {0}, gate to {1}').replace('{0}', sysName(system)).replace('{1}', sysName(gate)) : sysName(system);
  const menu = el('div', {id: 'pingMenu', class: 'pingmenu', role: 'menu'},
    el('div', {class: 'pmhead'}, el('b', {text: title, translate: 'no'}), count, gate ? null : note), grid);
  const here = pingsIn(system, gate);
  if (here) {
    const clear = el('button', {type: 'button', class: 'pmclear', 'data-ic': '🧹', text: (gate ? 'Clear the pings on this gate ({0})' : 'Clear the pings here ({0})').replace('{0}', here)});
    clear.onclick = () => { closePingMenu(); clearPings(system, gate); };
    menu.append(clear);
  }
  document.body.append(menu);
  // Place it next to the pointer, inside the window (CSS pixels: the page size setting is taken out).
  const zoom = parseFloat(document.documentElement.style.zoom) || 1;
  const vw = innerWidth / zoom, vh = innerHeight / zoom, w = menu.offsetWidth, h = menu.offsetHeight;
  menu.style.left = Math.max(6, Math.min(clientX / zoom + 4, vw - w - 6)) + 'px';
  menu.style.top = Math.max(6, Math.min(clientY / zoom + 4, vh - h - 6)) + 'px';
  if (matchMedia('(pointer: fine)').matches) count.focus();  // a phone would open its keyboard
  return true;
}
// Clearing every ping about one system at once, e.g. after the fight; anyone on the map can.
function pingsIn(system, gate) {
  const data = chatRooms.map.data;
  const at = m => gate ? (m.ping.system === system && m.ping.gate === gate) || (m.ping.system === gate && m.ping.gate === system) : m.ping.system === system && !m.ping.gate;  // gate camps have their own Clear
  return data ? data.messages.filter(m => m.ping && at(m)).length : 0;
}
async function clearPings(system, gate) {
  try {
    const data = await api('/api/map-chat/clear', {method: 'POST', body: gate ? {system, gate} : {system}});
    if (chatRoom === 'map') renderChat(data); else { chatRooms.map.data = data; chatRooms.map.version = data.version; }
    drawPings();
    if (map.sel) renderMapSide();
    notice('Pings cleared in {0}: {1}'.replace('{0}', sysName(system)).replace('{1}', data.cleared));
  } catch (e) { notice(e.message, 'error'); }
}
document.addEventListener('pointerdown', e => { if ($('#pingMenu') && !e.target.closest('#pingMenu')) closePingMenu(); }, true);
document.addEventListener('keydown', e => { if (e.key === 'Escape') closePingMenu(); });
// The 🔔 in the chat title, and one next to the input (the map's chat window hides the title).
$('#chatBell').onclick = $('#chatSoundOpen').onclick = () => {
  audio();  // lets this page play sounds from now on
  const box = $('#chatSound'), open = box.classList.toggle('hidden') === false;
  $('#chatBell').classList.toggle('on', open); $('#chatSoundOpen').classList.toggle('on', open);
  if (open) renderSound();
};
function renderSound() {
  const S = sound();
  $('#sndAt').checked = S.at; $('#sndAlarm').checked = S.alarm; $('#sndRed').checked = S.red; $('#sndAll').checked = S.all; $('#sndVol').value = S.vol;
  const perm = window.Notification ? Notification.permission : 'none';
  $('#sndNoteState').textContent = tr(perm === 'granted' ? 'Notifications are on in this browser.'
    : perm === 'denied' ? 'Notifications are blocked for this site. Allow them in the browser (the lock icon next to the address), then reload.'
    : perm === 'none' ? 'This browser cannot show notifications.' : 'Notifications are off.');
  $('#sndNoteOn').classList.toggle('hidden', perm !== 'default');
  $('#sndNoteTest').classList.toggle('hidden', perm !== 'granted');
}
for (const [id, field] of [['#sndAt', 'at'], ['#sndAlarm', 'alarm'], ['#sndRed', 'red'], ['#sndAll', 'all']]) {
  $(id).onchange = () => { UI.sound = {...(UI.sound || {}), [field]: $(id).checked}; saveUi(); };
}
$('#sndVol').oninput = () => { UI.sound = {...(UI.sound || {}), vol: Number($('#sndVol').value)}; saveUi(); };
$('#sndVol').onchange = () => chime();
$('#sndTest').onclick = () => { chime(); setTimeout(alarm, 900); };
$('#sndNoteTest').onclick = async () => {
  try {
    if (!await enablePush(true)) return;
    await api('/api/push/test', {method: 'POST'});
    notice('Test sent. Minimize this window: in a few seconds a notification should show up.');
  } catch (e) { notice(e.message, 'error'); }
};
$('#sndNoteOn').onclick = async () => {
  chime();
  if (!window.Notification) { notice('This browser cannot show notifications. You still hear a sound on this page.'); return; }
  const answer = await Notification.requestPermission();
  renderBell(); renderSound();
  if (answer !== 'granted') { notice('Notifications are blocked in this browser. You still hear a sound while the page is open.', 'error'); return; }
  const closed = await enablePush(true);
  if (closed !== null) notice(tr(closed ? 'Done. When someone writes @{0} or pings Fight or Need help, you get a sound and a notification, also when the page is minimized or closed.'
    : 'Done. When someone writes @{0}, you hear a sound and get a notification.').replace('{0}', myChatName || me.username));
};
let myChatName = '';
let pushChecked = false, pushOn = false;
function renderBell() {
  const on = window.Notification && Notification.permission === 'granted';
  $('#chatBell').textContent = on ? '🔔 Sounds · notifications on' : '🔔 Sounds';
  if (on && !pushChecked && me) { pushChecked = true; enablePush(false); }  // keeps this browser on the list
}
function bodyWithMentions(text) {
  // Highlight @Name of people in the chat (plain text nodes only, never HTML).
  const names = [...new Set(chatData.messages.map(m => m.name))].sort((a, b) => b.length - a.length);
  const span = el('div', {class: 'body', translate: 'no'});
  if (!names.length || !text.includes('@')) { span.append(...withSystemNames(text)); return span; }
  const pattern = new RegExp('@(' + names.map(n => n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')(?![\\w])', 'gi');
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    span.append(...withSystemNames(text.slice(last, match.index)), el('span', {class: 'at', text: match[0]}));
    last = match.index + match[0].length;
  }
  span.append(...withSystemNames(text.slice(last)));
  return span;
}
// A chat answer goes to the room it was asked from: when the person moved to the other room
// in the meantime, it is only kept for that room (audit 4, C-1). True when it was drawn.
function chatAnswer(room, data) {
  if (room === chatRoom) { renderChat(data); return true; }
  if (chatRooms[room]) { chatRooms[room].data = data; chatRooms[room].version = data.version; }
  return false;
}
async function chatCall(path, method, body, room = chatRoom) {
  try { chatAnswer(room, await api(path, {method, body})); } catch (e) { notice(e.message, 'error'); }
}
function setChatMode(mode) {
  chatMode = mode;
  const bar = $('#chatBar'), input = $('#chatText');
  bar.classList.toggle('hidden', !mode);
  if (!mode) return;
  const m = mode.message;
  $('#chatBarText').textContent = mode.kind === 'edit' ? tr('Editing your message') : tr('Replying to') + ' ' + m.name + ': ' + (m.text || (m.ping ? pingLine(m.ping) : tr('photo')));
  if (mode.kind === 'edit') input.value = m.text;
  input.focus();
}
$('#chatBarDrop').onclick = () => { if (chatMode && chatMode.kind === 'edit') $('#chatText').value = ''; setChatMode(null); };
// Where the chat list stands when a tab is opened (2026-12-01): at the first message
// not read yet, under a "New messages" line, or at the bottom when everything is read.
let chatFollow = true, chatNewFrom = 0;
function placeChat(seen) {
  const list = $('#chatList'), data = chatData;
  const firstNew = data && data.messages.find(m => m.id > seen && !m.mine);
  chatNewFrom = firstNew ? firstNew.id : 0;
  if (data) renderChat(data);
  // Always the newest message (1.26.4); unread ones keep their "New messages" line above.
  // For a few seconds the list holds on to the bottom while avatars and photos load.
  chatFollow = true; chatPin = Date.now() + 4000;
  const put = () => { list.scrollTop = list.scrollHeight; };
  requestAnimationFrame(put); setTimeout(() => { if (Date.now() < chatPin) put(); }, 300);
}
let chatPin = 0;  // until when the chat holds on to the bottom; any scrolling by hand ends it
for (const ev of ['wheel', 'touchstart', 'mousedown', 'keydown']) $('#chatList').addEventListener(ev, () => { chatPin = 0; }, {passive: true});
$('#chatList').addEventListener('scroll', () => {
  const list = $('#chatList'), was = chatFollow;
  if (Date.now() < chatPin && list.clientHeight) { list.scrollTop = list.scrollHeight; return; }
  if (list.clientHeight) chatFollow = list.scrollHeight - list.scrollTop - list.clientHeight < 40;
  if (chatFollow !== was) updateUnread();  // reached the bottom: now it is read
}, {passive: true});
$('#chatNewBelow').onclick = () => {
  const list = $('#chatList');
  list.scrollTop = list.scrollHeight; chatFollow = true; updateUnread();
};
// The week's top three site runners wear a crab badge with their place.
function crabBadge(place) {
  const line = (d, width) => svgEl('path', {d, fill: 'none', stroke: 'currentColor', 'stroke-width': width, 'stroke-linecap': 'round'});
  const crab = svgEl('svg', {viewBox: '0 0 24 24', fill: 'currentColor', 'aria-hidden': 'true'},
    svgEl('ellipse', {cx: 12, cy: 15, rx: 6.5, ry: 4.6}),
    line('M6.5 12.5 4 9M17.5 12.5 20 9', 1.8),
    svgEl('path', {d: 'M4.2 3.2a3.3 3.3 0 1 0 3 4.6L4.6 6.6 6.6 4.2a3.3 3.3 0 0 0-2.4-1zM19.8 3.2a3.3 3.3 0 1 1-3 4.6l2.6-1.2-2-2.4a3.3 3.3 0 0 1 2.4-1z'}),
    line('M5.8 16 2.5 15M6.2 18 3 19.3M7.6 19.6 5.6 22M18.2 16l3.3-1M17.8 18l3.2 1.3M16.4 19.6l2 2.4', 1.5),
    line('M10 10.8V9M14 10.8V9', 1.4));
  return el('span', {class: 'crab p' + place, title: 'Top crab this week: place ' + place}, crab, document.createTextNode('#' + place));
}

function renderChat(data) {
  const room = chatRoom;  // the buttons below act on this room, even after a switch
  chatRooms[chatRoom].version = data.version; chatRooms[chatRoom].data = data; chatData = data;
  const list = $('#chatList');
  const first = !list.querySelector('.chatmsg');
  // A hidden list (other tab) has no size: keep what the person last did there.
  const shown = list.clientHeight > 0, before = list.scrollTop;
  const atBottom = shown ? list.scrollHeight - list.scrollTop - list.clientHeight < 40 : chatFollow;
  const opened = list.querySelector('.chatmsg.open');
  const openId = opened ? opened.dataset.id : null;
  const menuRow = $('.reactmenu') && $('.reactmenu').closest('.chatmsg');
  const menuId = menuRow ? menuRow.dataset.id : null;
  list.textContent = '';
  if (!data.messages.length) list.append(el('p', {class: 'empty', text: 'No messages yet. Say hello.'}));
  const mine = data.messages.find(m => m.mine); if (mine) myChatName = mine.name;
  for (const m of data.messages) {
    const row = el('div', {class: 'chatmsg' + (m.mine ? ' mine' : '') + (m.mentions_me ? ' mention' : '') + (String(m.id) === openId ? ' open' : ''), 'data-id': String(m.id)});
    const head = el('div', {class: 'head'},
      el('b', {text: m.name, translate: 'no'}), m.crab ? crabBadge(m.crab) : null, m.discord ? el('span', {class: 'src', text: 'Discord'}) : null,
      el('time', {text: when(m.at), title: new Date(m.at * 1000).toLocaleString(dateLang())}),
      m.edited ? el('span', {class: 'edited', text: '(edited)'}) : null);
    row.append(avatarImg(m.avatar), head);
    if (m.reply) {
      const quote = el('div', {class: 'quote', translate: 'no'}, document.createTextNode('↩ '),
        m.reply.gone ? document.createTextNode(tr('message removed')) : el('b', {text: m.reply.name}),
        document.createTextNode(m.reply.gone ? '' : ' ' + (m.reply.text || (m.reply.ping ? pingLine(m.reply.ping) : m.reply.image ? '📷 ' + tr('photo') : ''))));
      quote.onclick = () => { const target = list.querySelector('[data-id="' + m.reply.id + '"]'); if (target) { target.scrollIntoView({block: 'center', behavior: 'smooth'}); target.classList.add('flash'); setTimeout(() => target.classList.remove('flash'), 1300); } };
      row.append(quote);
    }
    if (m.ping) row.append(pingView(m.ping));
    if (m.ping && chatRoom === 'map') { const a = answersView(m, data.muted); if (a) row.append(a); }
    if (m.text) row.append(bodyWithMentions(m.text));
    else if (m.image_gone) row.append(el('div', {class: 'body gone', text: 'Photo removed after 30 days'}));
    if (m.image) {
      const img = el('img', {src: m.image, alt: 'Photo from ' + m.name, loading: 'lazy'});
      img.onload = () => { if (stick || chatFollow) list.scrollTop = list.scrollHeight; };
      img.onclick = () => openPhoto(m.image);
      const pic = el('div', {class: 'pic'}, img);
      if (m.gif) { pic.classList.add('fav'); pic.append(gifStar({gif: m.gif, preview: m.gif})); loadFavs(); }
      row.append(pic);
    } else if (m.image_gone && m.text) row.append(el('div', {class: 'pic gone', text: 'Photo removed after 30 days'}));
    if (m.reactions.length) {
      row.append(el('div', {class: 'reacts'}, ...m.reactions.map(r => {
        const b = el('button', {type: 'button', class: r.mine ? 'mine' : '', title: r.names.join(', '), text: r.emoji + ' ' + r.count, translate: 'no'});
        b.onclick = () => { if (!data.muted) chatCall(roomApi(room) + '/' + m.id + '/react', 'POST', {emoji: r.emoji}, room); };
        return b;
      })));
    }
    // Actions show on hover (or a tap on phones).
    const acts = el('div', {class: 'acts'});
    const act = (text, title, fn) => { const b = el('button', {type: 'button', text, title, 'aria-label': title}); b.onclick = ev => { ev.stopPropagation(); fn(); }; acts.append(b); };
    if (!data.muted) {
      // Like Discord: your 3 most used reactions, the rest behind the smiley button.
      const react = emoji => { useReaction(emoji); closeReactMenu(); chatCall(roomApi(room) + '/' + m.id + '/react', 'POST', {emoji}, room); };
      const picker = el('div', {class: 'picker'});
      for (const emoji of topReactions(data.reactions)) {
        const b = el('button', {type: 'button', text: emoji, title: 'React ' + emoji, translate: 'no'});
        b.onclick = ev => { ev.stopPropagation(); react(emoji); };
        picker.append(b);
      }
      const more = el('button', {type: 'button', class: 'more', text: '☺+', title: 'More reactions', 'aria-label': 'More reactions'});
      more.onclick = ev => {
        ev.stopPropagation();
        if (closeReactMenu() === more) return;
        const menu = el('div', {class: 'reactmenu', role: 'menu'});
        for (const emoji of data.reactions) {
          const b = el('button', {type: 'button', text: emoji, title: 'React ' + emoji, translate: 'no'});
          b.onclick = e2 => { e2.stopPropagation(); react(emoji); };
          menu.append(b);
        }
        menu.opener = more;
        acts.append(menu);
        // Open upwards when it would fall below the bottom of the chat list.
        const box = $('#chatList').getBoundingClientRect();
        if (menu.getBoundingClientRect().bottom > box.bottom) menu.classList.add('up');
      };
      picker.append(more);
      act('↩', 'Reply', () => setChatMode({kind: 'reply', message: m}));
      if (m.can_edit) act('✎', 'Edit (first 5 minutes)', () => setChatMode({kind: 'edit', message: m}));
      acts.append(picker);
    }
    if (m.can_delete) act('✕', m.mine ? 'Remove your message' : 'Remove this message', () => {
      if (confirm('Remove this message from the chat for everyone?')) chatCall(roomApi(room) + '/' + m.id, 'DELETE', undefined, room);
    });
    if (m.author) act(m.author_muted ? '🔊' : '🔇', (m.author_muted ? 'Let ' : 'Mute ') + m.name + (m.author_muted ? ' write again' : ' in the chat'), async () => {
      if (!m.author_muted && !confirm('Mute ' + m.name + '? They can still read the chat but not write.')) return;
      try { await api('/api/chat-mute/' + encodeURIComponent(m.author), {method: 'PUT', body: {muted: !m.author_muted}}); await refreshChat(true); }
      catch (e) { if (!isStale(e)) notice(e.message, 'error'); }
    });
    if (acts.childNodes.length) row.append(acts);
    row.onclick = ev => { if (ev.target.closest('button,img,.quote')) return; const was = row.classList.contains('open'); $$('.chatmsg.open').forEach(r => r.classList.remove('open')); row.classList.toggle('open', !was); };
    if (chatNewFrom && m.id === chatNewFrom && m !== data.messages[0]) list.append(el('div', {class: 'newline', text: 'New messages'}));
    list.append(row);
  }
  const stick = first || atBottom;
  if (menuId) {  // the list was rebuilt: open the same reaction menu again
    const more = list.querySelector('.chatmsg[data-id="' + menuId + '"] .acts .more');
    if (more) more.click();
  }
  if (stick) { list.scrollTop = list.scrollHeight; chatFollow = true; }
  else if (shown) list.scrollTop = before;  // rebuilding the list must not move what is being read
  $('#chatMuted').classList.toggle('hidden', !data.muted);
  for (const id of ['#chatText', '#chatSend', '#chatPhoto', '#chatGifOpen', '#chatEmojiOpen', '#chatPingOpen']) $(id).disabled = !!data.muted;
  if (data.online) renderOnline(data.online, data.online_avatars);
  pingMentions(); updateUnread(); renderBell();
  if (chatRoom === 'map') { drawPings(); noticeAnswers(data); }
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) updateUnread(); });
// Which reactions this person uses most, kept in this browser per account.
const REACT_USE_KEY = 'wabotReactUse';
function reactionUse() { try { return JSON.parse(localStorage.getItem(REACT_USE_KEY + ':' + me.username)) || {}; } catch (e) { return {}; } }
function useReaction(emoji) {
  const use = reactionUse(); use[emoji] = (use[emoji] || 0) + 1;
  try { localStorage.setItem(REACT_USE_KEY + ':' + me.username, JSON.stringify(use)); } catch (e) { /* private window */ }
}
function topReactions(all) {
  const use = reactionUse();
  return [...all].map((e, i) => [e, use[e] || 0, i]).sort((a, b) => b[1] - a[1] || a[2] - b[2]).slice(0, 3).map(x => x[0]);
}
function closeReactMenu() { const open = $('.reactmenu'); if (!open) return null; const opener = open.opener; open.remove(); return opener; }
document.addEventListener('pointerdown', e => { if (!e.target.closest('.reactmenu,.acts .more')) closeReactMenu(); });
function openPhoto(src) {
  const box = el('div', {class: 'lightbox', role: 'dialog', 'aria-label': 'Photo'}, el('img', {src, alt: 'Photo'}));
  const close = () => { box.remove(); document.removeEventListener('keydown', esc); };
  const esc = e => { if (e.key === 'Escape') close(); };
  box.onclick = close; document.addEventListener('keydown', esc);
  document.body.append(box);
}

// Photos are made smaller in the browser, so the server only stores them.
const PHOTO_SIDE = 1600, PHOTO_MAX = 2 * 1024 * 1024;
let chatPhoto = null;
async function shrinkPhoto(file) {
  if (!file.type.startsWith('image/')) throw new Error('Only photos can be sent.');
  let bitmap;
  try { bitmap = await createImageBitmap(file); }
  catch (e) { throw new Error('This photo cannot be read. Try a JPEG or PNG.'); }
  const scale = Math.min(1, PHOTO_SIDE / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(bitmap.width * scale)); canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close && bitmap.close();
  const encode = (type, quality) => new Promise(resolve => canvas.toBlob(resolve, type, quality));
  for (const quality of [0.82, 0.7, 0.55]) {
    let blob = await encode('image/webp', quality);
    if (!blob || blob.type !== 'image/webp') blob = await encode('image/jpeg', quality);  // Safari
    if (blob && blob.size <= PHOTO_MAX) return blob;
  }
  throw new Error('The photo is too big even after making it smaller.');
}
async function pickPhoto(file) {
  try {
    const blob = await shrinkPhoto(file);
    if (chatPhoto) URL.revokeObjectURL(chatPhoto.url);
    chatPhoto = {blob, url: URL.createObjectURL(blob)};
    $('#chatPendingImg').src = chatPhoto.url;
    $('#chatPendingInfo').textContent = 'Photo ready · ' + Math.round(blob.size / 1024) + ' KB · add text or press Send';
    $('#chatPending').classList.remove('hidden');
    $('#chatText').focus();
  } catch (e) { notice(e.message, 'error'); }
}
function dropPhoto() {
  if (chatPhoto) URL.revokeObjectURL(chatPhoto.url);
  chatPhoto = null; $('#chatPending').classList.add('hidden'); $('#chatFile').value = '';
}
$('#chatPhoto').onclick = () => $('#chatFile').click();
$('#chatFile').onchange = () => { const f = $('#chatFile').files[0]; if (f) pickPhoto(f); };
$('#chatPendingDrop').onclick = dropPhoto;
$('#chatText').addEventListener('paste', e => {
  const item = [...(e.clipboardData ? e.clipboardData.items : [])].find(i => i.type.startsWith('image/'));
  if (item) { e.preventDefault(); pickPhoto(item.getAsFile()); }
});

// Emoji with Discord-style names: the 😀 list, or type ":fi" for suggestions, ":fire:" turns into 🔥.
const EMOJI = [
  ['😀', 'grinning smile'], ['😂', 'joy lol'], ['🤣', 'rofl'], ['😅', 'sweat_smile'], ['😉', 'wink'], ['😎', 'sunglasses cool'],
  ['🤔', 'thinking'], ['😴', 'sleeping zzz'], ['😡', 'rage angry'], ['😭', 'sob cry'], ['😱', 'scream'], ['🥳', 'partying party'],
  ['👍', 'thumbsup +1 yes'], ['👎', 'thumbsdown -1 no'], ['👌', 'ok_hand ok'], ['🙏', 'pray please thanks'], ['💪', 'muscle strong'], ['👀', 'eyes look'],
  ['🤝', 'handshake deal'], ['👋', 'wave hi bye'], ['o7', 'o7 salute fly_safe'], ['🫡', 'saluting_face salute'], ['🔥', 'fire hot'], ['💀', 'skull dead'],
  ['☠️', 'skull_and_crossbones pirate'], ['💥', 'boom explosion'], ['🚀', 'rocket'], ['🛸', 'ufo ship'], ['⚔️', 'crossed_swords fight pvp'], ['🛡️', 'shield'],
  ['🎯', 'dart target'], ['💰', 'moneybag isk'], ['💸', 'money_with_wings'], ['📈', 'chart_up up'], ['📉', 'chart_down down'], ['⏰', 'alarm_clock timer'],
  ['✅', 'white_check_mark check done'], ['❌', 'x cross'], ['⚠️', 'warning'], ['❤️', 'heart love'], ['💔', 'broken_heart'], ['🍺', 'beer'],
  ['☕', 'coffee'], ['🎉', 'tada party'], ['🏆', 'trophy win'], ['🐀', 'rat'], ['🤡', 'clown'], ['🧠', 'brain'],
  ['😆', 'laughing'], ['🙂', 'slight_smile'], ['🙃', 'upside_down'], ['😏', 'smirk'], ['😬', 'grimacing'], ['🤯', 'exploding_head mindblown'],
  ['🥲', 'smiling_tear'], ['😤', 'triumph'], ['🤬', 'cursing'], ['🤮', 'vomiting'], ['🥶', 'cold'], ['🫠', 'melting'],
  ['💯', '100 hundred'], ['⭐', 'star'], ['⚡', 'zap lightning'], ['💎', 'gem diamond'], ['🐟', 'fish'], ['🍕', 'pizza'],
  ['🤖', 'robot bot'], ['👑', 'crown king'], ['🧨', 'firecracker dynamite'], ['🔫', 'gun'], ['🕐', 'clock time'], ['🌙', 'moon night'],
];
const emojiName = e => e[1].split(' ')[0];
function insertAtCursor(text) {
  const input = $('#chatText'), start = input.selectionStart ?? input.value.length, end = input.selectionEnd ?? start;
  input.value = (input.value.slice(0, start) + text + input.value.slice(end)).slice(0, 500);
  input.focus(); input.selectionStart = input.selectionEnd = Math.min(500, start + text.length);
}
(function buildEmoji() {
  const box = $('#chatEmoji');
  for (const e of EMOJI) {
    const b = el('button', {type: 'button', text: e[0], title: ':' + emojiName(e) + ':', style: e[0] === 'o7' ? 'font-size:16px;font-weight:600;color:var(--amber)' : ''});
    b.onclick = () => insertAtCursor(e[0] === 'o7' ? 'o7 ' : e[0]);
    box.append(b);
  }
})();

// ":fi" shows suggestions above the box; arrows choose, Enter or Tab puts it in, Esc closes.
let suggest = {list: [], index: 0, from: 0};
function emojiMatches(word) {
  word = word.toLowerCase();
  const starts = [], inside = [];
  for (const e of EMOJI) {
    const names = e[1].split(' ');
    if (names.some(n => n.startsWith(word))) starts.push(e);
    else if (names.some(n => n.includes(word))) inside.push(e);
  }
  return [...starts, ...inside].slice(0, 8);
}
function renderSuggest() {
  const box = $('#chatSuggest'); box.textContent = '';
  box.classList.toggle('hidden', !suggest.list.length);
  suggest.list.forEach((e, i) => {
    const b = el('button', {type: 'button', class: i === suggest.index ? 'on' : '', 'aria-selected': String(i === suggest.index)},
      el('span', {class: 'e', text: e.person ? '@' : e[0]}), el('span', {text: e.person ? e.person : ':' + emojiName(e) + ':'}));
    b.onmousedown = ev => { ev.preventDefault(); suggest.index = i; useSuggest(); };
    box.append(b);
  });
}
function useSuggest() {
  const e = suggest.list[suggest.index]; if (!e) return;
  const input = $('#chatText'), caret = input.selectionStart;
  const add = e.person ? '@' + e.person + ' ' : (e[0] === 'o7' ? 'o7' : e[0]) + ' ';
  input.value = (input.value.slice(0, suggest.from) + add + input.value.slice(caret)).slice(0, 500);
  input.selectionStart = input.selectionEnd = Math.min(500, suggest.from + add.length);
  suggest.list = []; renderSuggest(); input.focus();
}
$('#chatText').addEventListener('input', () => {
  const input = $('#chatText'), caret = input.selectionStart, before = input.value.slice(0, caret);
  // A whole ":name:" turns into the emoji at once.
  const whole = before.match(/(^|\s):([a-z0-9_+-]{2,}):$/i);
  if (whole) {
    const e = EMOJI.find(x => x[1].split(' ').includes(whole[2].toLowerCase()));
    if (e) {
      const from = caret - whole[2].length - 2, add = e[0] === 'o7' ? 'o7' : e[0];
      input.value = input.value.slice(0, from) + add + input.value.slice(caret);
      input.selectionStart = input.selectionEnd = from + add.length;
      suggest.list = []; renderSuggest(); return;
    }
  }
  const part = before.match(/(^|\s):([a-z0-9_+-]{2,})$/i);
  suggest = part ? {list: emojiMatches(part[2]), index: 0, from: caret - part[2].length - 1} : {list: [], index: 0, from: 0};
  // "@mi" suggests people who wrote in the chat or are online.
  const at = before.match(/(^|\s)@([^\s@]{0,20})$/);
  if (!part && at && chatData) {
    const word = at[2].toLowerCase();
    const people = [...new Set([...(chatData.online || []), ...chatData.messages.map(m => m.name).reverse()])]
      .filter(n => n !== myChatName && n.toLowerCase().startsWith(word)).slice(0, 8);
    suggest = {list: people.map(person => ({person})), index: 0, from: caret - at[2].length - 1};
  }
  renderSuggest();
});
$('#chatText').addEventListener('keydown', ev => {
  if (!suggest.list.length) { if (ev.key === 'Escape' && chatMode) { $('#chatBarDrop').click(); } return; }
  if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
    ev.preventDefault();
    suggest.index = (suggest.index + (ev.key === 'ArrowDown' ? 1 : -1) + suggest.list.length) % suggest.list.length;
    renderSuggest();
  } else if (ev.key === 'Enter' || ev.key === 'Tab') { ev.preventDefault(); useSuggest(); }
  else if (ev.key === 'Escape') { suggest.list = []; renderSuggest(); }
});
$('#chatText').addEventListener('blur', () => setTimeout(() => { suggest.list = []; renderSuggest(); }, 150));
$('#chatEmojiOpen').onclick = () => { closeGifs(); const box = $('#chatEmoji'); box.classList.toggle('hidden'); $('#chatEmojiOpen').classList.toggle('on', !box.classList.contains('hidden')); $('#chatPings').classList.add('hidden'); $('#chatPingOpen').classList.remove('on'); };
$('#chatForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const input = $('#chatText'), text = input.value.trim();
  if ((!text && !chatPhoto && !(chatMode && chatMode.kind === 'edit')) || chatSending) return;
  chatSending = true; $('#chatSend').disabled = true;
  const room = chatRoom;  // the answer and the cleared input belong to this room (audit 4, C-1)
  try {
    if (chatPhoto) {
      const headers = {'X-Wabot-Panel': '1', 'Content-Type': chatPhoto.blob.type};
      if (previewRole) headers['X-Wabot-View-As'] = previewRole;
      const reply = chatMode && chatMode.kind === 'reply' ? '&reply_to=' + chatMode.message.id : '';
      const response = await fetch(roomApi(room) + '/image?text=' + encodeURIComponent(text) + reply, {method: 'POST', headers, body: chatPhoto.blob, credentials: 'same-origin'});
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || ('Error ' + response.status));
      if (chatAnswer(room, data)) dropPhoto();
    } else if (chatMode && chatMode.kind === 'edit') {
      chatAnswer(room, await api(roomApi(room) + '/' + chatMode.message.id, {method: 'PUT', body: {text}}));
    } else {
      const body = {text};
      if (chatMode && chatMode.kind === 'reply') body.reply_to = chatMode.message.id;
      chatAnswer(room, await api(roomApi(room), {method: 'POST', body}));
    }
    if (room === chatRoom) {  // the other room's input, reply and photo stay as they are
      setChatMode(null);
      input.value = ''; $('#chatEmoji').classList.add('hidden'); $('#chatEmojiOpen').classList.remove('on');
    }
  } catch (e) { notice(e.message, 'error'); }
  chatSending = false; $('#chatSend').disabled = false; input.focus();
});

// GIF picker (1.26.0): search and favourites; the server loads the chosen GIF itself.
const gifs = {tab: 'trending', q: '', favs: [], loaded: false, timer: null, turn: 0};
const isFav = gif => gifs.favs.some(f => f.gif === gif);
function paintStars() {
  for (const b of $$('.gifstar')) { const on = isFav(b.dataset.gif); b.classList.toggle('on', on); b.title = tr(on ? 'Remove from favourites' : 'Add to favourites'); }
}
function loadFavs() {
  if (gifs.loaded) return Promise.resolve();
  gifs.loaded = true;
  return api(roomApi(chatRoom) + '/gif-favourites').then(d => { gifs.favs = d.items; paintStars(); }, () => { gifs.loaded = false; });
}
function gifStar(item) {
  const b = el('button', {type: 'button', class: 'gifstar', text: '★'});
  b.dataset.gif = item.gif;
  if (isFav(item.gif)) b.classList.add('on');
  b.title = tr(isFav(item.gif) ? 'Remove from favourites' : 'Add to favourites');
  b.onclick = async ev => {
    ev.stopPropagation();
    try {
      gifs.favs = (await api(roomApi(chatRoom) + '/gif-favourites', {method: 'PUT', body: {gif: item.gif, preview: item.preview, w: item.w, h: item.h, on: !isFav(item.gif)}})).items;
      paintStars();
      if (gifs.tab === 'favs' && !$('#chatGifs').classList.contains('hidden')) renderGifs();
    } catch (e) { notice(e.message, 'error'); }
  };
  return b;
}
async function renderGifs() {
  const turn = ++gifs.turn, grid = $('#gifGrid');
  let items = gifs.favs, empty = 'No favourites yet. Point at a GIF and press the star.';
  if (gifs.tab !== 'favs') {
    try {
      const data = await api(roomApi(chatRoom) + '/gifs' + (gifs.q ? '?q=' + encodeURIComponent(gifs.q) : ''));
      items = data.items; empty = data.on ? 'No GIFs found.' : 'GIF search is off: an admin has to add the KLIPY key under Settings first. Favourites still work.';
    } catch (e) { items = []; empty = e.message; }
  }
  if (turn !== gifs.turn) return;  // a newer search is already on its way
  grid.textContent = '';
  if (!items.length) { grid.append(el('p', {class: 'empty', text: empty})); return; }
  const cols = el('div', {class: 'gifcols'});  // the columns sit inside the scrolling box
  grid.append(cols);
  for (const item of items) {
    const tile = el('div', {class: 'giftile'}, el('img', {src: item.preview, alt: item.title || 'GIF', loading: 'lazy', style: item.w && item.h ? 'aspect-ratio:' + item.w + '/' + item.h : ''}), gifStar(item));
    tile.onclick = () => sendGif(item.gif);
    cols.append(tile);
  }
  paintStars();
}
function closeGifs() { $('#chatGifs').classList.add('hidden'); $('#chatGifOpen').classList.remove('on'); }
async function sendGif(url) {
  if (chatSending) return;
  chatSending = true;
  const room = chatRoom, body = {url};
  if (chatMode && chatMode.kind === 'reply') body.reply_to = chatMode.message.id;
  try {
    if (chatAnswer(room, await api(roomApi(room) + '/gif', {method: 'POST', body}))) setChatMode(null);
    closeGifs();
  } catch (e) { notice(e.message, 'error'); }
  chatSending = false;
}
$('#chatGifOpen').onclick = async () => {
  const box = $('#chatGifs'), open = box.classList.contains('hidden');
  box.classList.toggle('hidden', !open); $('#chatGifOpen').classList.toggle('on', open);
  $('#chatEmoji').classList.add('hidden'); $('#chatEmojiOpen').classList.remove('on');
  if (!open) return;
  await loadFavs();
  renderGifs(); $('#gifSearch').focus();
};
$('#gifSearch').addEventListener('input', () => {
  clearTimeout(gifs.timer);
  gifs.timer = setTimeout(() => {
    gifs.q = $('#gifSearch').value.trim(); gifs.tab = 'trending';
    $$('#gifTabs button').forEach(x => x.classList.toggle('active', x.dataset.gifs === 'trending'));
    renderGifs();
  }, 400);
});
$('#gifSearch').addEventListener('keydown', ev => { if (ev.key === 'Escape') closeGifs(); });
$$('#gifTabs button').forEach(b => b.onclick = () => {
  gifs.tab = b.dataset.gifs;
  $$('#gifTabs button').forEach(x => x.classList.toggle('active', x === b));
  renderGifs();
});
$('#saveGifKey').onclick = async () => {
  try {
    const saved = await api('/api/admin-gifs', {method: 'PUT', body: {key: $('#gifKey').value}});
    $('#gifKey').value = ''; $('#gifKey').placeholder = tr(saved.set ? 'A key is saved' : 'No key yet');
    notice(saved.set ? 'GIF search key saved.' : 'GIF search is off.');
  } catch (e) { notice(e.message, 'error'); }
};

// Discord link ------------------------------------------------------------------

let discordTimer = null;
async function loadDiscord() {
  const data = await api('/api/discord');
  const state = $('#discordState');
  clearInterval(discordTimer); discordTimer = null;
  if (data.linked) {
    state.textContent = 'Linked: ' + (data.linked.name || 'your Discord account');
    state.style.color = 'var(--ok)';
    $('#discordCode').classList.add('hidden');
  } else {
    state.textContent = data.available ? 'Not linked' : 'Not available on this server';
    state.style.color = '';
    // An old /link code is not left on show (audit 5, 5C-1); Get a code makes a new one.
    $('#discordCode').textContent = ''; $('#discordCode').classList.add('hidden');
  }
  $('#discordGet').classList.toggle('hidden', !!data.linked || !data.available);
  $('#discordUnlink').classList.toggle('hidden', !data.linked);
  const noLink = data.nolink && !data.linked;
  $('#discordHow').classList.toggle('hidden', !!data.linked || noLink);
  $('#boardNameBox').classList.toggle('hidden', !noLink);
  if (noLink) {
    state.textContent = 'Site buttons on · as ' + data.board_name;
    $('#discordGet').classList.add('hidden');
    if (document.activeElement !== $('#boardName')) $('#boardName').value = data.board_name;
  }
  return data;
}
$('#discordGet').onclick = async () => {
  try {
    const {code} = await api('/api/discord/code', {method: 'POST'});
    const box = $('#discordCode'); box.textContent = '/link ' + code; box.classList.remove('hidden');
    notice('Type the /link line from the Discord card below on Discord. This page updates by itself once it worked.');
    clearInterval(discordTimer);
    let checks = 0;
    discordTimer = setInterval(async () => {
      if (!me || tab !== 'account' || ++checks > 200) { clearInterval(discordTimer); discordTimer = null; return; }
      const data = await api('/api/discord').catch(() => null);
      if (data && data.linked) { clearInterval(discordTimer); await loadDiscord(); actionKey = null; notice('Linked. The site buttons are on the Live tab now.'); }
    }, 3000);
  } catch (e) { notice(e.message, 'error'); }
};
$('#boardNameSave').onclick = async () => {
  try {
    await api('/api/me/board-name', {method: 'PUT', body: {board_name: $('#boardName').value}});
    $('#boardName').blur(); await loadDiscord(); resetChats();
    notice('Saved. The bot uses this name on Discord from now on.');
  } catch (e) { notice(e.message, 'error'); }
};
$('#discordUnlink').onclick = async () => {
  if (!confirm('Unlink your Discord account? The site buttons disappear from Live.')) return;
  try {
    const {id} = await api('/api/discord/unlink', {method: 'POST'});
    for (let i = 0; id && i < 15; i++) {
      await new Promise(r => setTimeout(r, 1000));
      const result = await api('/api/site/' + id);
      if (result.done) { notice(result.message, result.ok ? undefined : 'error'); break; }
    }
    await loadDiscord(); actionKey = null;
  } catch (e) { notice(e.message, 'error'); }
};

// Intel -----------------------------------------------------------------------

let intelPeriod = 'month', intelMonth = new Date().toISOString().slice(0, 7);  // months follow EVE time
function duration(seconds) {
  if (seconds === null || seconds === undefined) return '–';
  seconds = Math.round(seconds);
  if (seconds >= 3600) return Math.floor(seconds / 3600) + 'h ' + pad(Math.floor(seconds % 3600 / 60)) + 'm';
  return Math.floor(seconds / 60) + 'm ' + pad(seconds % 60) + 's';
}
const perDay = v => (v === null || v === undefined) ? '–' : v.toFixed(v < 10 ? 1 : 0);

function kpi(label, value, hint) {
  return el('div', {class: 'kpi'}, el('div', {class: 'k', text: label}), el('div', {class: 'v', text: value}), hint ? el('div', {class: 'h', text: hint}) : null);
}

function bars(values, labels, title) {
  const max = Math.max(1, ...values);
  const wrap = el('div');
  const chart = el('div', {class: 'bars'});
  values.forEach((v, i) => chart.append(el('div', {style: 'height:' + (v / max * 100) + '%', title: labels[i] + ': ' + v + ' ' + title})));
  const axis = el('div', {class: 'axis'});
  labels.forEach((l, i) => axis.append(el('span', {text: values.length > 12 && i % Math.ceil(values.length / 8) ? '' : l})));
  wrap.append(chart, axis);
  return wrap;
}

// 7.62 list: every pilot of the multibox forum, searchable.
const list = {pilots: [], at: 0, status: '', sort: 'owner', desc: false, shown: 200, posts: [], ids: {}, post: null};
const LIST_COLUMNS = [['name', 'Pilot'], ['status', 'Status'], ['peak', 'TZ (EVE)'], ['last_seen', 'Last seen'], ['owner', 'Owner / pack'], ['corp', 'Corporation'], ['ship', 'Ship']];
function agoText(ts) {
  if (!ts) return '–';
  const d = Math.floor((Date.now() / 1000 - ts) / 86400);
  return d <= 0 ? 'today' : d === 1 ? '1 day ago' : d + ' days ago';
}
async function refreshList() {
  if (Date.now() - list.at < 5 * 60000 && list.pilots.length) return;
  const data = await viewApi('/api/list762');
  list.pilots = data.pilots; list.at = Date.now(); list.hidden = data.hidden_packs || [];
  list.posts = (data.posts || []).map(post => {
    const m = post.title.match(/\((\d+) accounts?\)\s*$/);
    const head = post.text.split('**Pack list')[0];
    return {...post, owner: post.title.replace(/\s*\(\d+ accounts?\)\s*$/, ''), accounts: m ? +m[1] : null,
      status: !m ? '' : /^🚫/m.test(head) ? 'banned' : /^💤/m.test(head) ? 'inactive' : ''};
  }).sort((a, b) => (a.accounts !== null) - (b.accounts !== null) || (b.accounts || 0) - (a.accounts || 0) || a.title.localeCompare(b.title));
  // Keyed by pilot names: no prototype, so a pilot called "Constructor" is not Object's (audit 7, 7B-2).
  list.ids = Object.create(null);
  list.now = Object.create(null);
  for (const p of list.pilots) {
    if (p.id) list.ids[p.name.toLowerCase()] = p.id;
    if (p.now) list.now[p.name.toLowerCase()] = p.now;
  }
  // Owners' account numbers count the pilots added or moved on the site too.
  const perOwner = Object.create(null); for (const p of list.pilots) perOwner[p.owner] = (perOwner[p.owner] || 0) + 1;
  for (const post of list.posts) if (post.accounts !== null && perOwner[post.owner]) post.accounts = perOwner[post.owner];
  // Every pack of the owner banned (also when marked on the site): the post shows 🚫.
  for (const post of list.posts) {
    const own = list.pilots.filter(p => p.owner === post.owner);
    if (own.length && own.every(p => p.status === 'banned')) post.status = 'banned';
  }
  renderPosts();
  const owners = [...new Set(list.pilots.map(p => p.owner))].sort((a, b) => a.localeCompare(b));
  const select = $('#listOwner'), keep = select.value;
  select.textContent = '';
  select.append(el('option', {value: '', text: 'Every owner'}), ...owners.map(o => el('option', {value: o, text: o})));
  select.value = owners.includes(keep) ? keep : '';
  $('#listSource').textContent = (data.fetched_at ? 'From the Discord forum, read ' + new Date(data.fetched_at * 1000).toLocaleString(dateLang()) + '. The bot reads it again every 15 minutes.' : 'The bot has not read the forum yet. An admin sets it under Settings.')
    + (data.checked_at ? ' Killmails checked ' + new Date(data.checked_at * 1000).toLocaleString(dateLang()) + ' (every day).' : '');
  renderChanges(data.changes || []);
  renderList();
  showListView(list.view || 'list');
  if (me && canSee('roster')) refreshRosterNew().catch(() => {});
}
function renderChanges(changes) {
  const root = $('#listChangeRows'); root.textContent = '';
  $('#listViews button[data-view=changes]').textContent = 'Changes' + (changes.length ? ' · ' + changes.length : '');
  if (!changes.length) root.append(el('p', {class: 'muted small', text: 'No changes in the last 7 days.'}));
  for (const c of changes.slice(0, 50)) {
    root.append(el('div', {class: 'chg'}, el('span', {class: 't', text: new Date(c.at * 1000).toLocaleDateString()}), el('span', {text: c.text || c.kind})));
  }
}
let rosterData = null;
// One 7.62 list change at a time (audit 7, 7B-3): a double click on Add, Undo or Ignore sent
// the second request after the first had already taken the character off the check list.
let rosterBusy = false;
async function rosterPost(body) {
  if (rosterBusy) return;
  rosterBusy = true;
  try {
    await refreshRosterNew(await api('/api/roster-new', {method: 'POST', body}));
    if (body.action !== 'check' && body.action !== 'auto') { list.at = 0; refreshList().catch(() => {}); }
  } catch (e) { notice(e.message, 'error'); } finally { rosterBusy = false; }
}
function rosterRow(c, packs) {
  // Packs of the character's corporation first; nothing is picked by guesswork.
  const value = pk => pk.owner + '|' + pk.pack, label = pk => pk.owner + ' · ' + pk.pack;
  const same = packs.filter(pk => pk.corp_id && pk.corp_id === c.corp_id);
  const rest = packs.filter(pk => !same.includes(pk));
  const select = el('select', {class: 'pick'});
  select.append(el('option', {value: '', text: 'Pick a pack…'}));
  if (same.length) select.append(el('optgroup', {label: c.corp || 'Same corporation'}, ...same.map(pk => el('option', {value: value(pk), text: label(pk)}))));
  select.append(el('optgroup', {label: same.length ? 'Other packs' : 'All packs'}, ...rest.map(pk => el('option', {value: value(pk), text: label(pk)}))));
  // An owner's next pack is not on the forum yet: "New pack…" names it (2026-12-04).
  select.append(el('option', {value: NEW_PACK, text: 'New pack…'}));
  const guess = packs.find(pk => pk.pack + ' (' + pk.owner + ')' === c.guess);
  // A possible new pack gets no suggestion: its guess is the owner's old pack.
  select.value = guess && !c.new_pack ? value(guess) : '';
  const owner = el('input', {list: 'rosterOwners', maxlength: '60', placeholder: 'Owner', value: guess ? guess.owner : ''});
  const name = el('input', {maxlength: '60', placeholder: 'New pack name'});
  const fresh = el('div', {class: 'newpack hidden'}, owner, name);
  const add = el('button', {class: 'btn', text: 'Add'});
  const ready = () => select.value === NEW_PACK ? !!(owner.value.trim() && name.value.trim()) : !!select.value;
  add.disabled = !ready();
  select.onchange = () => { fresh.classList.toggle('hidden', select.value !== NEW_PACK); add.disabled = !ready(); };
  owner.oninput = name.oninput = () => { add.disabled = !ready(); };
  add.onclick = () => {
    if (select.value === NEW_PACK) { rosterPost({action: 'new_pack', ids: [c.id], owner: owner.value.trim(), pack: name.value.trim()}); return; }
    const [who, ...tail] = select.value.split('|'); rosterPost({action: 'add', id: c.id, owner: who, pack: tail.join('|')});
  };
  const ignore = el('button', {class: 'btn secondary', text: 'Ignore'}); ignore.onclick = () => rosterPost({action: 'ignore', id: c.id});
  const marks = [];
  if (c.new_pack) marks.push(el('span', {class: 'tag', title: 'Attacks with other characters that are not on the list, not as an alt of a listed pack', text: 'New pack?'}));
  if (c.returned) marks.push(el('span', {class: 'tag', title: 'Taken back out of a pack on the site', text: 'Undone'}));
  return el('tr', {},
    el('td', {}, el('div', {class: 'who2'}, img('char', c.id, 64, 22), el('a', {href: 'https://zkillboard.com/character/' + encodeURIComponent(c.id) + '/', target: '_blank', rel: 'noopener noreferrer', text: c.name || c.id}), ...marks)),
    el('td', {text: c.corp || '–'}),
    el('td', {title: c.analysed ? 'From its last ' + c.analysed + ' killmails' + (c.also && c.also.length ? ' · also ' + c.also.join(', ') : '') : 'Not analysed yet'},
      el('div', {text: c.ship ? c.ship + (c.also && c.also.length ? ' +' + c.also.length : '') : '–'}),
      c.peak ? el('div', {class: 'sub' + (c.peak_fits ? '' : ' bad'), text: 'TZ ' + c.peak + (c.pack_peak ? (c.peak_fits ? ' · fits pack ' : ' · pack plays ') + c.pack_peak : '')}) : ''),
    el('td', {class: 'nw', title: 'Killmails with the pack in its ship / with the pack / all'}, el('b', {text: String(c.same || 0)}), el('span', {class: 'sub', text: ' / ' + (c.together || 0) + ' / ' + (c.kills || 0)})),
    el('td', {class: 'nw', text: agoText(c.last_seen)}),
    el('td', {}, select, fresh), el('td', {}, el('div', {class: 'row', style: 'gap:6px;flex-wrap:nowrap'}, add, ignore)));
}
const NEW_PACK = 'new-pack';  // every pack's value is "owner|pack": this one has no "|"
// Possible new packs: the characters that attack together, one box per group (2026-12-04).
function renderNewPacks(fresh, packs, owners) {
  const lists = $('#rosterOwners'); lists.textContent = '';
  lists.append(...owners.map(o => el('option', {value: o})));
  const groups = new Map();
  for (const c of fresh) { const key = c.group || c.id; if (!groups.has(key)) groups.set(key, []); groups.get(key).push(c); }
  $('#rosterPacksCard').classList.toggle('hidden', !groups.size);
  $('#rosterPacksLabel').textContent = 'Possible new packs · ' + groups.size;
  const root = $('#rosterPacks'); root.textContent = '';
  for (const members of groups.values()) {
    const corps = [...new Set(members.map(c => c.corp).filter(Boolean))].join(', ');
    const guess = packs.find(pk => members.some(c => pk.pack + ' (' + pk.owner + ')' === c.guess));
    const owner = el('input', {list: 'rosterOwners', maxlength: '60', placeholder: 'Owner', value: guess ? guess.owner : ''});
    const name = el('input', {maxlength: '60', placeholder: 'New pack name'});
    const add = el('button', {class: 'btn', text: 'Add as new pack'});
    const ready = () => { add.disabled = !(owner.value.trim() && name.value.trim()); };
    owner.oninput = name.oninput = ready; ready();
    add.onclick = () => rosterPost({action: 'new_pack', ids: members.map(c => c.id), owner: owner.value.trim(), pack: name.value.trim()});
    const ignore = el('button', {class: 'btn secondary', text: 'Ignore all'});
    ignore.onclick = () => rosterPost({action: 'ignore_many', ids: members.map(c => c.id)});
    const table = el('table', {class: 'plist'}, el('tr', {}, ...['Character', 'Corporation', 'Flies · TZ', 'With pack', 'Last seen', 'Pack', ''].map(t => el('th', {text: t}))));
    members.forEach(c => table.append(rosterRow(c, packs)));
    root.append(el('div', {class: 'npack'},
      el('div', {}, el('b', {text: members.length === 1 ? '1 character' : members.length + ' characters'}),
        // Separate text nodes: each part is translated on its own.
        el('span', {class: 'muted small'}, corps ? ' · ' + corps : null, guess ? ' · ' : null, guess ? 'sometimes with ' + guess.owner + ' · ' + guess.pack : null)),
      el('div', {class: 'row', style: 'margin:8px 0;gap:8px;flex-wrap:wrap'}, owner, name, add, ignore),
      el('div', {style: 'overflow-x:auto'}, table)));
  }
}
async function refreshRosterNew(data) {
  data = rosterData = data || await api('/api/roster-new');
  const state = data.running_since ? 'Checking now, started ' + new Date(data.running_since * 1000).toLocaleTimeString() + ' (a full check can take 10-20 minutes)'
    : data.error ? 'Last check failed: ' + data.error
    : data.checked_at ? 'Last check ' + new Date(data.checked_at * 1000).toLocaleString(dateLang()) : 'Not checked yet. The first check runs after 12:00 UTC.';
  const asked = !data.running_since && data.requested_at && data.requested_at > (data.checked_at || 0);
  const run = data.last_run || {};
  const analysed = run.profiles || run.profiles_waiting ? ' · ' + (run.profiles || 0) + ' characters analysed' + (run.profiles_waiting ? ', ' + run.profiles_waiting + ' wait for the next check' : '') : '';
  // Separate text nodes: each part is translated on its own (audit 4, F-3).
  $('#rosterState').replaceChildren(...[asked ? 'Check asked, the bot starts it within 5 minutes. Before that: ' : '', state, analysed].filter(Boolean));
  $('#rosterIntro').textContent = 'Every day the bot reads the killmails of the packs\' corporations and counts how often a character that is not on the list attacks together with a pack, in the same ship as the pack. '
    + (data.auto_kills || 5) + ' or more such killmails: added to that pack automatically. ' + (data.likely_kills || 2) + ' or more: a likely alt for you to confirm. For those characters and the ones already added it then reads their own last 100 killmails: the ships they fly and the hours they play. Nothing is written to the forum.';
  $('#rosterAuto').checked = data.auto_on !== false;
  const all = data.new || [], fresh = all.filter(c => c.new_pack), likely = all.filter(c => c.likely && !c.new_pack), other = all.filter(c => !c.likely && !c.new_pack), auto = data.auto || [], packs = data.packs || [];
  renderNewPacks(fresh, packs, data.owners || []);
  const waiting = likely.length + new Set(fresh.map(c => c.group || c.id)).size;
  $('#listViews button[data-view=new]').textContent = 'New characters' + (waiting ? ' · ' + waiting : '');
  const head = () => el('tr', {}, ...['Character', 'Corporation', 'Flies · TZ', 'With pack', 'Last seen', 'Pack', ''].map(t => el('th', {text: t})));
  $('#rosterLikelyLabel').textContent = 'Likely alts · ' + likely.length;
  const table = $('#rosterNew'); table.textContent = ''; table.append(head());
  likely.forEach(c => table.append(rosterRow(c, packs)));
  if (!likely.length) table.append(el('tr', {}, el('td', {colspan: 7, class: 'muted', text: 'Nobody waiting.'})));
  $('#rosterAddAll').disabled = $('#rosterIgnoreLikely').disabled = !likely.length;
  $('#rosterAutoLabel').textContent = 'Added automatically · ' + auto.length;
  const autoTable = $('#rosterAutoRows'); autoTable.textContent = '';
  autoTable.append(el('tr', {}, ...['Character', 'Corporation', 'Pack', 'Killmails together', 'Added', ''].map(t => el('th', {text: t}))));
  for (const c of auto) {
    const remove = el('button', {class: 'btn secondary', text: 'Remove'}); remove.onclick = () => rosterPost({action: 'ignore', id: c.id});
    const undo = el('button', {class: 'btn secondary', text: 'Undo'}); undo.onclick = () => rosterPost({action: 'undo', id: c.id});
    autoTable.append(el('tr', {},
      el('td', {}, el('div', {class: 'who2'}, img('char', c.id, 64, 22), el('a', {href: 'https://zkillboard.com/character/' + encodeURIComponent(c.id) + '/', target: '_blank', rel: 'noopener noreferrer', text: c.name || c.id}))),
      el('td', {text: c.corp || '–'}), el('td', {text: c.owner + ' · ' + c.pack}), el('td', {text: String(c.kills || 0)}),
      el('td', {class: 'nw', text: c.at ? new Date(c.at * 1000).toLocaleDateString() : '–'}), el('td', {}, el('div', {class: 'row', style: 'gap:6px;flex-wrap:nowrap'}, undo, remove))));
  }
  if (!auto.length) autoTable.append(el('tr', {}, el('td', {colspan: 6, class: 'muted', text: 'Nobody yet.'})));
  // Added by hand: a wrong pack is taken back with Undo (2026-12-04).
  const added = data.added || [];
  $('#rosterAddedLabel').textContent = 'Added on the site · ' + (data.added_total || added.length);
  const addedTable = $('#rosterAddedRows'); addedTable.textContent = '';
  addedTable.append(el('tr', {}, ...['Character', 'Corporation', 'Pack', 'Added', ''].map(t => el('th', {text: t}))));
  for (const c of added) {
    const undo = el('button', {class: 'btn secondary', text: 'Undo'}); undo.onclick = () => rosterPost({action: 'undo', id: c.id});
    addedTable.append(el('tr', {},
      el('td', {}, el('div', {class: 'who2'}, img('char', c.id, 64, 22), el('a', {href: 'https://zkillboard.com/character/' + encodeURIComponent(c.id) + '/', target: '_blank', rel: 'noopener noreferrer', text: c.name || c.id}))),
      el('td', {text: c.corp || '–'}), el('td', {text: c.owner + ' · ' + c.pack}),
      el('td', {class: 'nw', text: c.at ? new Date(c.at * 1000).toLocaleDateString() : '–'}), el('td', {}, undo)));
  }
  if (!added.length) addedTable.append(el('tr', {}, el('td', {colspan: 5, class: 'muted', text: 'Nobody yet.'})));
  $('#rosterOtherLabel').textContent = 'Others in the same corporations · ' + other.length + (data.total > all.length ? ' of ' + (data.total - likely.length) : '');
  const otherTable = $('#rosterOther'); otherTable.textContent = ''; otherTable.append(head());
  other.forEach(c => otherTable.append(rosterRow(c, packs)));
  $('#rosterShowOther').disabled = $('#rosterIgnoreOther').disabled = !other.length;
}
$('#rosterCheck').onclick = () => rosterPost({action: 'check'});
$('#rosterAuto').onchange = () => rosterPost({action: 'auto', on: $('#rosterAuto').checked});
$('#rosterAddAll').onclick = () => rosterPost({action: 'add_many', ids: (rosterData.new || []).filter(c => c.likely).map(c => c.id)});
$('#rosterIgnoreLikely').onclick = () => rosterPost({action: 'ignore_many', ids: (rosterData.new || []).filter(c => c.likely).map(c => c.id)});
$('#rosterIgnoreOther').onclick = () => rosterPost({action: 'ignore_many', ids: (rosterData.new || []).filter(c => !c.likely).map(c => c.id)});
$('#rosterShowOther').onclick = () => {
  const hidden = $('#rosterOther').classList.toggle('hidden');
  $('#rosterShowOther').textContent = hidden ? 'Show' : 'Hide';
};
function listMatches() {
  const words = $('#listSearch').value.toLowerCase().split(/\s+/).filter(Boolean);
  const owner = $('#listOwner').value;
  return list.pilots.filter(p => {
    if (list.status && p.status !== list.status) return false;
    if (owner && p.owner !== owner) return false;
    const hay = [p.name, p.now || '', p.owner, p.pack, p.corp, p.corp_now, p.ship, p.last_ship, ...(p.also || [])].join(' ').toLowerCase();
    return words.every(w => hay.includes(w));
  });
}
function renderList() {
  const rows = listMatches();
  const key = list.sort, dir = list.desc ? -1 : 1;
  rows.sort((a, b) => (key === 'last_seen' ? dir * ((a.last_seen || 0) - (b.last_seen || 0))
    : dir * String(a[key] || '').localeCompare(String(b[key] || ''))) || a.name.localeCompare(b.name));
  $('#listCount').textContent = rows.length + ' of ' + list.pilots.length + ' pilots';
  const table = $('#listTable'); table.textContent = '';
  const head = el('tr');
  for (const [k, label] of LIST_COLUMNS) {
    const th = el('th', {class: k === key ? 'on' : '', text: label + (k === key ? (list.desc ? ' ↓' : ' ↑') : '')});
    th.onclick = () => { list.desc = list.sort === k ? !list.desc : false; list.sort = k; renderList(); };
    head.append(th);
  }
  table.append(head);
  const ext = (href, text) => el('a', {href, target: '_blank', rel: 'noopener noreferrer', text, title: text});
  for (const p of rows.slice(0, list.shown)) {
    const also = p.also && p.also.length ? p.also : null;
    const own = ownerCell(p);
    // Class per column: phones lay each row out as a card (c-pilot, c-st, ...).
    table.append(el('tr', {},
      el('td', {class: 'c-pilot'}, el('div', {class: 'who2'}, img('char', p.id, 64, 26),
        p.id ? ext('https://zkillboard.com/character/' + encodeURIComponent(p.id) + '/', p.now || p.name) : el('span', {text: p.name, title: 'Not found in EVE'})),
        p.now ? el('div', {class: 'sub', text: 'was ' + p.name}) : null),
      el('td', {class: 'c-st nw st-' + p.status, text: STATUS_TEXT[p.status] || p.status}),
      el('td', {class: 'c-tz nw', text: p.peak || '–', title: p.analysed ? 'From its own last ' + p.analysed + ' killmails' + (p.pack_peak && p.pack_peak !== p.peak ? ' · the pack: ' + p.pack_peak : '') : ''}),
      el('td', {class: 'c-seen nw'}, p.kill ? el('a', {href: 'https://zkillboard.com/kill/' + encodeURIComponent(p.kill) + '/', target: '_blank', rel: 'noopener noreferrer', text: agoText(p.last_seen), title: p.last_ship || ''}) : el('span', {text: agoText(p.last_seen)})),
      own,
      el('td', {class: 'c-corp'}, el('div', {class: 'who2'}, img('corp', p.corp_id, 64, 22),
        p.corp_id ? ext('https://zkillboard.com/corporation/' + encodeURIComponent(p.corp_id) + '/', p.corp) : el('span', {text: p.corp})),
        p.left ? el('div', {class: 'sub'}, el('span', {text: 'now: ' + (p.corp_now || '?'), title: p.corp_now || ''}), el('span', {class: 'left', text: 'moved', title: 'Not in the corporation the forum names any more'})) : ''),
      el('td', {class: 'c-ship', title: also ? 'Also: ' + also.join(', ') : ''}, el('span', {text: p.ship || p.last_ship || '–'}), also ? el('span', {class: 'sub', text: ' +' + also.length}) : '')));
  }
  if (!rows.length) table.append(el('tr', {}, el('td', {colspan: LIST_COLUMNS.length, class: 'muted', text: list.pilots.length ? 'Nobody matches.' : 'No pilots yet.'})));
  $('#listMore').classList.toggle('hidden', rows.length <= list.shown);
}
function ownerCell(p) {
  // Two lines at most: owner, then pack and hunting area (three stacked lines made every row tall).
  const td = el('td', {class: 'c-own', style: 'cursor:pointer', title: (p.note ? p.note + ' · ' : '') + tr('Open the forum post')}, el('span', {class: 'own', text: p.owner}));
  if (p.pack || p.hunt_area) td.append(el('div', {class: 'sub opk'}, p.pack ? el('span', {class: 'pk', text: p.pack, title: p.pack}) : null,
    p.hunt_area ? el('span', {text: huntText(p, false), title: huntText(p, true)}) : null));
  td.onclick = () => openPost(list.posts.find(x => x.owner === p.owner), p.name);
  return td;
}
function renderPosts() {
  const q = $('#postSearch').value.trim().toLowerCase();
  const root = $('#postList'); root.textContent = '';
  const all = el('button', {class: list.post ? '' : 'active'}, el('span', {text: 'All pilots (table)'}), el('span', {class: 'cnt', text: String(list.pilots.length)}));
  all.onclick = () => openPost(null);
  root.append(all, el('div', {class: 'sep'}));
  let info = true;
  for (const post of list.posts || []) {
    if (q && !post.title.toLowerCase().includes(q) && !post.text.toLowerCase().includes(q)) continue;
    if (info && post.accounts !== null) { info = false; root.append(el('div', {class: 'sep'})); }
    const mark = post.status === 'banned' ? '🚫 ' : post.status === 'inactive' ? '💤 ' : '';
    const b = el('button', {class: list.post === post.id ? 'active' : ''},
      el('span', {text: mark + post.owner}), el('span', {class: 'cnt', text: post.accounts === null ? '' : String(post.accounts)}));
    b.onclick = () => openPost(post, q);
    root.append(b);
  }
}
const PACK_GROUP = /^(\s*[-•*]\s*\*\*[^*]+\*\*\s*\(\d+\)[^:]*):\s*(.+)$/;
function inlineMd(text) {
  const out = []; let last = 0;
  const re = /\*\*([^*]+)\*\*|<(https?:\/\/[^>\s]+)>|<#(\d+)>|(https?:\/\/[^\s<>]+)/g;
  let m;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(document.createTextNode(text.slice(last, m.index)));
    if (m[1] !== undefined) out.push(el('b', {text: m[1]}));
    else if (m[2] || m[4]) {
      const url = m[2] || m[4];
      out.push(el('a', {href: url, target: '_blank', rel: 'noopener noreferrer', text: url.includes('zkillboard.com') ? 'zKillboard ↗' : url}));
    } else {
      const post = (list.posts || []).find(p => p.id === m[3]);
      const span = el('span', {class: 'mention', text: '#' + (post ? post.owner : 'post')});
      if (post) span.onclick = () => openPost(post);
      out.push(span);
    }
    last = re.lastIndex;
  }
  if (last < text.length) out.push(document.createTextNode(text.slice(last)));
  return out;
}
// The forum's account states, as page words (audit 5, 5C-4); the class keeps the raw state.
const STATUS_TEXT = {active: 'Active', inactive: 'Inactive', banned: 'Banned'};
// Where a pack usually kills: its part of Pochven first, then the system (less important).
function huntText(p, long) {
  if (!p || !p.hunt_area) return '';
  const pct = n => p.hunt_kills ? Math.round(100 * n / p.hunt_kills) + '%' : '';
  if (!long) return '📍 ' + p.hunt_area + (p.hunt_system ? ' · ' + p.hunt_system : '');
  return 'Usually in ' + p.hunt_area + ' (' + pct(p.hunt_area_kills) + ' of ' + p.hunt_kills + ' killmails with the pack)'
    + (p.hunt_system ? ' · most kills in ' + p.hunt_system + ' (' + pct(p.hunt_system_kills) + ')' : '');
}

function pilotChip(name, hit, drag, mark) {
  const id = list.ids[name.toLowerCase()], now = (list.now || {})[name.toLowerCase()];
  const attrs = {class: 'pilot' + (hit ? ' hit' : '') + (drag ? ' drag' : '') + (mark ? ' site' : ''),
    // Each part translated on its own: glued together they matched no entry (audit 6, 6B-6).
    title: [mark, now ? 'Listed as ' + name : '', id ? 'Open on zKillboard' : 'Not found in EVE', drag ? 'drag to another pack' : ''].filter(Boolean).map(tr).join(' · ')};
  const chip = id
    ? el('a', {...attrs, href: 'https://zkillboard.com/character/' + encodeURIComponent(id) + '/', target: '_blank', rel: 'noopener noreferrer'}, img('char', id, 32, 20), el('span', {text: now || name}))
    : el('span', attrs, img('char', null, 32, 20), el('span', {text: name}));
  if (drag) {
    chip.draggable = true;
    chip.addEventListener('dragstart', e => { e.dataTransfer.setData('text/plain', name); e.dataTransfer.effectAllowed = 'move'; $('#postView').classList.add('dragging'); });
    chip.addEventListener('dragend', () => { $('#postView').classList.remove('dragging'); $$('.packbox.over').forEach(b => b.classList.remove('over')); });
  }
  return chip;
}
const PACK_HEAD = /^##\s*Pack\s+(.+?)\s*\(\d+ accounts?\)/;
async function movePilot(post, name, pack) {
  if (rosterBusy) return;
  rosterBusy = true;
  try {
    await api('/api/roster-new', {method: 'POST', body: {action: 'move', name, pack}});
    list.at = 0; await refreshList();
    openPost(list.posts.find(x => x.title === post.title) || null, name);
    notice(name + ' is now in pack ' + pack + '. The forum post stays as it is.', 'info');
  } catch (e) { if (!isStale(e)) notice(e.message, 'error'); } finally { rosterBusy = false; }
}
async function packView(post, body) {
  if (rosterBusy) return;
  rosterBusy = true;
  try {
    await api('/api/roster-new', {method: 'POST', body});
    list.at = 0; await refreshList();
    openPost(list.posts.find(x => x.title === post.title) || null);
  } catch (e) { if (!isStale(e)) notice(e.message, 'error'); } finally { rosterBusy = false; }
}
function openPost(post, highlight) {
  list.post = post ? post.id : null;
  $('#postView').classList.toggle('hidden', !post);
  $('#listCard').classList.toggle('hidden', !!post);
  $('#viewList').classList.remove('haspost');
  renderPosts();
  if (!post) return;
  const q = (highlight || '').toLowerCase();
  const view = $('#postView'); view.textContent = '';
  const back = el('button', {class: 'btn', text: tr('← All pilots')}); back.onclick = () => openPost(null);
  const body = el('div', {class: 'pv'});
  // Where every pilot of this owner is now (the forum, moved by hand, or added by the check).
  // The post is drawn like on the forum, with those pilots in their pack's ship group and
  // the account numbers counted again.
  const mine = list.pilots.filter(p => p.owner === post.owner);
  const byName = Object.create(null); mine.forEach(p => { byName[p.name.toLowerCase()] = p; });
  const perPack = Object.create(null); mine.forEach(p => { perPack[p.pack] = (perPack[p.pack] || 0) + 1; });
  const packNames = Object.keys(perPack);
  const canMove = !!me && canSee('roster') && packNames.length > 1;
  // Admins and editors (the 7.62 list right) remove empty packs from the site (2026-12-04).
  const canEdit = !!me && canSee('roster');
  const hidden = new Set((list.hidden || []).filter(k => k.startsWith(post.owner + '|')).map(k => k.slice(post.owner.length + 1)));
  const headings = new Set();
  const ownerBanned = mine.some(p => p.owner_banned);
  // What the pilots on the site say about a pack now (moved, added, banned, last seen),
  // so the post's descriptions follow the list instead of the forum text (2026-12-04).
  const most = values => {
    const count = {}; let best = '';
    for (const v of values) if (v) { count[v] = (count[v] || 0) + 1; if (!best || count[v] > count[best]) best = v; }
    return best;
  };
  const packFacts = name => {
    const rows = mine.filter(p => p.pack === name);
    const corp = most(rows.map(p => p.corp)), now = most(rows.map(p => p.corp_now));
    const seen = Math.max(0, ...rows.map(p => p.last_seen || 0));
    const status = rows.length && rows.every(p => p.status === 'banned') ? '🚫 banned' : rows.length && rows.every(p => p.status === 'inactive') ? '💤 inactive' : '';
    return {count: rows.length, corp, now: now && now !== corp ? now : '', peak: most(rows.map(p => p.peak)), seen, status};
  };
  const packLine = name => {
    const f = packFacts(name);
    return [name + ': ' + f.count + ' accounts', f.corp, f.now ? 'now mostly in ' + f.now : '', f.peak ? 'peak ' + f.peak + ' EVE time' : '',
      f.seen ? 'last seen ' + agoText(f.seen) : '', f.status].filter(Boolean).join(', ');
  };
  const listed = new Set();
  let listEnd = null;
  const addSiteOnlyToList = () => {
    if (!listEnd) return;
    for (const name of packNames.filter(n => n && !listed.has(n) && !headings.has(n) && !(hidden.has(n) && !perPack[n]))) {
      listed.add(name);
      const line = el('div', {class: 'li'}, el('span', {text: packLine(name)}), el('span', {class: 'muted small', text: tr(' · only on the site')}));
      listEnd.after(line); listEnd = line;
    }
    listEnd = null;
  };
  const dropZone = (zone, target) => {
    if (!canMove) return;
    zone.addEventListener('dragover', e => { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; zone.classList.add('over'); });
    zone.addEventListener('dragleave', e => { if (!zone.contains(e.relatedTarget)) zone.classList.remove('over'); });
    zone.addEventListener('drop', e => {
      e.preventDefault(); zone.classList.remove('over');
      const name = e.dataTransfer.getData('text/plain'), p = byName[(name || '').toLowerCase()];
      if (p && p.pack !== target) movePilot(post, p.name, target);
    });
  };
  let first = null, box = body, pack = null, groups = [], headEl = null, headText = '', changed = 0;
  const chipFor = n => {
    const p = byName[n.toLowerCase()], hit = q && (n + ' ' + ((list.now || {})[n.toLowerCase()] || '')).toLowerCase().includes(q);
    const mark = !p ? '' : p.added === 'auto' ? 'Added automatically' : p.added ? 'Added from the daily check' : p.moved_from ? 'Moved here from ' + p.moved_from : '';
    if (mark) changed++;
    const c = pilotChip(n, hit, canMove && !!p, mark); if (hit && !first) first = c; return c;
  };
  const closePack = () => {
    if (pack === null) return;
    // Pilots that are in this pack on the site but not in the forum text under it:
    // into the group of their ship, or a new group like the forum would have.
    const shown = new Set(groups.flatMap(g => g.names.map(n => n.toLowerCase())));
    for (const p of mine.filter(x => x.pack === pack && !shown.has(x.name.toLowerCase()))) {
      const ship = p.ship || p.last_ship || '';
      let g = groups.find(x => x.ship.toLowerCase() === ship.toLowerCase() && (ship || x.made));
      if (!g) {
        g = {ship, made: true, header: '**' + (ship || 'Ship not seen yet') + '** (0)', names: [], label: el('span'), chips: el('div', {class: 'names'})};
        g.node = el('div', {}, el('div', {class: 'li'}, g.label), g.chips);
        box.append(g.node); groups.push(g);
      }
      g.names.push(p.name);
    }
    let total = 0;
    for (const g of groups) {
      total += g.names.length;
      g.node.classList.toggle('hidden', !g.names.length);
      g.label.textContent = '';
      g.label.append(...inlineMd(g.header.replace(/\(\d+\)/, '(' + g.names.length + ')')));
      g.chips.textContent = ''; g.chips.append(...g.names.map(chipFor));
    }
    headEl.textContent = '';
    headEl.append(...inlineMd(headText.replace(/\(\d+ accounts?\)/, '(' + total + ' accounts)')));
    const rows = mine.filter(x => x.pack === pack);
    if (total && canEdit) {
      // Admins and editors mark a pack banned on the site (2026-12-04); the forum stays.
      const here = rows.some(x => x.banned_here), target = pack;
      if (here) headEl.append(el('span', {class: 'tag', title: tr('Marked banned on the site'), text: tr('🚫 Banned')}));
      // A banned player's packs are switched with the player's button at the top.
      if (!ownerBanned && (here || !rows.every(x => x.status === 'banned'))) {
        const ban = el('button', {class: 'btn secondary rm', text: tr(here ? 'Not banned' : 'Mark banned'), title: tr('Only on the site. The forum post stays as it is.')});
        ban.onclick = () => packView(post, {action: here ? 'unban_pack' : 'ban_pack', owner: post.owner, pack: target});
        headEl.append(ban);
      }
    }
    if (!total && canEdit) {
      const target = pack, rm = el('button', {class: 'btn secondary rm', text: tr('Remove empty pack'), title: tr('Hides it on the site. The forum post stays as it is.')});
      rm.onclick = () => packView(post, {action: 'hide_pack', owner: post.owner, pack: target});
      headEl.append(rm);
    }
  };
  for (const raw of post.text.split('\n')) {
    let line = raw.trimEnd();
    const group = line.match(PACK_GROUP);
    const head = line.match(PACK_HEAD);
    if (head) {
      addSiteOnlyToList();
      closePack();
      pack = head[1].trim(); groups = []; headings.add(pack);
      box = el('div', {class: 'packbox'});
      dropZone(box, pack);
      // A removed empty pack is drawn off the page (its lines still go into the box).
      if (!(hidden.has(pack) && !perPack[pack])) body.append(box);
      headText = line.replace(/^##+\s+/, ''); headEl = el('h4');
      box.append(headEl);
      const where = huntText(mine.find(x => x.pack === pack && x.hunt_area), true);
      if (where) box.append(el('div', {class: 'muted small', text: '📍 ' + tr(where)}));
    } else if (group) {
      let names = group[2].split(',').map(x => x.trim()).filter(Boolean);
      if (pack === null) {
        box.append(el('div', {}, el('div', {class: 'li'}, el('span', {}, ...inlineMd(group[1].replace(/^\s*[-•*]\s*/, '')))), el('div', {class: 'names'}, ...names.map(chipFor))));
        continue;
      }
      // A pilot moved to another pack leaves this group.
      names = names.filter(n => !byName[n.toLowerCase()] || byName[n.toLowerCase()].pack === pack);
      const ship = (group[1].match(/\*\*([^*]+)\*\*/) || [])[1] || '';
      const g = {ship: ship.trim(), header: group[1].replace(/^\s*[-•*]\s*/, ''), names, label: el('span'), chips: el('div', {class: 'names'})};
      g.node = el('div', {}, el('div', {class: 'li'}, g.label), g.chips);
      box.append(g.node); groups.push(g);
    } else if (/^#\s/.test(line)) box.append(el('h3', {}, ...inlineMd(line.replace(/^#\s+/, ''))));
    else if (/^##+\s/.test(line)) { closePack(); pack = null; box = body; box.append(el('h4', {}, ...inlineMd(line.replace(/^##+\s+/, '')))); }
    else if (/^\s*[-•*]\s/.test(line)) {
      // "Pack list" lines above the packs: "- Name: 20 accounts, corporation, peak ..."
      const item = pack === null && mine.length ? line.match(/^(\s*[-•*]\s+)(.+?):\s*\d+ accounts?/) : null;
      if (item && hidden.has(item[2].trim()) && !perPack[item[2].trim()]) continue;
      if (item) listed.add(item[2].trim());
      // A pack with pilots on the site: its line is written from them.
      if (item && perPack[item[2].trim()]) line = item[1] + packLine(item[2].trim());
      const li = el('div', {class: 'li'}, el('span', {}, ...inlineMd(line.replace(/^\s*[-•*]\s+/, ''))));
      box.append(li);
      if (item) listEnd = li;
    }
    else if (!line.trim()) box.append(el('div', {class: 'gap'}));
    else if (/^[^#*\-•].*\(\d+ accounts?\)$/.test(line.trim())) continue;  // old thread renames
    else {
      if (pack === null && mine.length) line = line.replace(/Accounts:\s*\d+/, 'Accounts: ' + mine.length).replace(/Packs:\s*\d+/, 'Packs: ' + packNames.filter(Boolean).length);
      if (pack === null && mine.length && /^Favorite ships:/.test(line.trim())) {
        const ships = {};
        for (const p of mine) { const ship = p.ship || p.last_ship; if (ship) ships[ship] = (ships[ship] || 0) + 1; }
        const top = Object.entries(ships).sort((a, b) => b[1] - a[1]).slice(0, 8);
        if (top.length) line = 'Favorite ships: ' + top.map(([ship, n]) => n + '× ' + ship).join(', ');
      }
      box.append(el('p', {}, ...inlineMd(line)));
    }
  }
  addSiteOnlyToList();
  closePack();
  // Packs made on the site (an owner's next pack) are not on the forum yet: drawn after it.
  // A post with pack headings: every other pack is one made on the site, also when forum
  // pilots were dragged into it later (it vanished then, 2026-12-04). A post without them
  // lists its pilots already, so only packs of site-added pilots are drawn.
  const siteOnly = packNames.filter(n => n && !headings.has(n) && (headings.size || mine.every(p => p.pack !== n || p.added)));
  for (const name of siteOnly) {
    pack = name; groups = []; headings.add(name);
    box = el('div', {class: 'packbox'}); body.append(box); dropZone(box, name);
    headText = 'Pack ' + name + ' (' + perPack[name] + ' accounts)'; headEl = el('h4');
    const facts = packFacts(name), where = huntText(mine.find(x => x.pack === name && x.hunt_area), true);
    box.append(headEl, el('div', {class: 'muted small', text: tr('Only on the site: not in the forum post yet')}));
    if (where) box.append(el('div', {class: 'muted small', text: '📍 ' + tr(where)}));
    const about = [facts.corp, facts.now ? 'now mostly in ' + facts.now : '', facts.peak ? 'peak ' + facts.peak + ' EVE time' : '', facts.status].filter(Boolean);
    if (about.length) box.append(el('p', {text: about.join(' | ')}));
    closePack();
  }
  const gone = [...hidden].filter(n => !perPack[n]);
  if (gone.length && canEdit) {
    const show = el('button', {class: 'btn secondary', text: tr('Show removed packs · ' + gone.length)});
    show.onclick = () => packView(post, {action: 'show_pack', owner: post.owner});
    body.append(el('div', {class: 'row', style: 'margin-top:10px'}, show));
  }
  const source = 'From the Discord forum' + (changed ? ' · ' + changed + ' added or moved on the site (dotted)' : '') + (canMove ? ' · drag a pilot onto another pack to move it' : '');
  // The whole player banned on the site, every pack (2026-12-04).
  let banOwner = null;
  if (canEdit && mine.length) {
    banOwner = el('button', {class: 'btn secondary', text: tr(ownerBanned ? 'Player not banned' : 'Mark player banned'), title: tr('All packs of this player, only on the site. The forum post stays as it is.')});
    banOwner.onclick = () => packView(post, {action: ownerBanned ? 'unban_owner' : 'ban_owner', owner: post.owner});
  }
  // The owner on top, then one table per pack (2026-12-11); the forum post stays below, folded.
  let hitRow = null;
  const ownerStatus = ownerBanned || post.status === 'banned' ? 'banned' : post.status === 'inactive' ? 'inactive' : 'active';
  const lastSeen = Math.max(0, ...mine.map(p => p.last_seen || 0));
  const where = huntText(mine.find(x => x.hunt_area), false);
  const kpiBox = (value, label, cls) => el('div', {}, el('b', {class: cls || '', text: value}), el('span', {text: tr(label)}));
  const banner = el('div', {class: 'oban st-' + ownerStatus},
    el('div', {}, el('h2', {text: post.owner}),
      el('div', {class: 'muted small'}, el('span', {class: 'st-' + ownerStatus, text: tr(STATUS_TEXT[ownerStatus])}),
        el('span', {text: ' · ' + packNames.filter(Boolean).length + ' ' + tr('packs') + (where ? ' · ' + where : '')}))),
    el('div', {class: 'okpi'}, kpiBox(String(mine.length), 'pilots'),
      kpiBox(lastSeen ? agoText(lastSeen) : '–', 'last seen', lastSeen && Date.now() / 1000 - lastSeen < 7 * 86400 ? 'ok' : ''),
      kpiBox(most(mine.map(p => p.peak)) || '–', 'peak EVE')));
  const packTables = el('div');
  for (const name of packNames.filter(Boolean)) {
    const rows = mine.filter(p => p.pack === name).sort((a, b) => (b.last_seen || 0) - (a.last_seen || 0));
    const f = packFacts(name), ship = most(rows.map(p => p.ship || p.last_ship));
    const table = el('table', {class: 'plist ptab'}, el('tr', {},
      ...['Pilot', 'Corporation', 'Ship', 'Peak', 'Last seen'].map((h, i) => el('th', {class: i === 1 || i === 2 ? 'hide-sm' : '', text: tr(h)}))));
    for (const p of rows) {
      const hit = q && (p.name + ' ' + (p.now || '')).toLowerCase().includes(q);
      const mark = p.added === 'auto' ? 'Added automatically' : p.added ? 'Added from the daily check' : p.moved_from ? 'Moved here from ' + p.moved_from : '';
      const tr2 = el('tr', {class: hit ? 'hit' : ''},
        el('td', {}, el('div', {class: 'who2'}, img('char', p.id, 64, 24),
          p.id ? el('a', {href: 'https://zkillboard.com/character/' + encodeURIComponent(p.id) + '/', target: '_blank', rel: 'noopener noreferrer', text: p.now || p.name}) : el('span', {text: p.name}),
          mark ? el('span', {class: 'tag', title: tr(mark), text: tr('site')}) : ''),
          p.now ? el('div', {class: 'sub', text: 'was ' + p.name}) : null),
        el('td', {class: 'hide-sm'}, el('span', {text: p.corp || '–'}), p.left ? el('span', {class: 'left', text: 'moved', title: 'now: ' + (p.corp_now || '?')}) : ''),
        el('td', {class: 'hide-sm', text: p.ship || p.last_ship || '–'}),
        el('td', {class: 'nw mono', text: p.peak || '–'}),
        el('td', {class: 'nw st-' + p.status}, p.kill ? el('a', {href: 'https://zkillboard.com/kill/' + encodeURIComponent(p.kill) + '/', target: '_blank', rel: 'noopener noreferrer', text: agoText(p.last_seen)}) : el('span', {text: agoText(p.last_seen)})));
      if (canMove) {
        tr2.draggable = true; tr2.classList.add('drag'); tr2.title = tr('drag to another pack');
        tr2.addEventListener('dragstart', e => { e.dataTransfer.setData('text/plain', p.name); e.dataTransfer.effectAllowed = 'move'; $('#postView').classList.add('dragging'); });
        tr2.addEventListener('dragend', () => { $('#postView').classList.remove('dragging'); $$('.packbox.over').forEach(b => b.classList.remove('over')); });
      }
      if (hit && !hitRow) hitRow = tr2;
      table.append(tr2);
    }
    const box = el('div', {class: 'packbox ppack'},
      el('div', {class: 'phead'}, ship && ship.toLowerCase() !== name.toLowerCase() ? el('span', {class: 'shiptag', text: ship}) : '', el('b', {text: name}),
        el('span', {class: 'muted small', text: [rows.length + ' ' + tr('accounts'), f.corp, f.status].filter(Boolean).join(' · ')})),
      el('div', {style: 'overflow-x:auto'}, table));
    dropZone(box, name);
    packTables.append(box);
  }
  const forum = el('details', {class: 'fpost'}, el('summary', {text: tr('Forum post') + (canEdit ? ' · ' + tr('pack buttons') : '')}), body);
  view.append(el('div', {class: 'row', style: 'justify-content:space-between;margin-bottom:12px;gap:12px;flex-wrap:wrap'}, back, banOwner, el('span', {class: 'muted small', text: tr(source)})),
    banner, packTables, forum);
  $('#viewList').classList.add('haspost');
  if (hitRow) hitRow.scrollIntoView({block: 'center'}); else view.scrollIntoView({block: 'start'});
}
$('#postSearch').oninput = () => renderPosts();
function showListView(view) {
  if (view === 'new' && !(me && canSee('roster'))) view = 'list';
  list.view = view;
  $('#viewList').classList.toggle('hidden', view !== 'list');
  $('#viewChanges').classList.toggle('hidden', view !== 'changes');
  $('#viewNew').classList.toggle('hidden', view !== 'new');
  $$('#listViews button').forEach(b => b.classList.toggle('active', b.dataset.view === view));
}
$$('#listViews button').forEach(b => b.onclick = () => showListView(b.dataset.view));

$('#listSearch').oninput = () => { list.shown = 200; renderList(); };
$('#listOwner').onchange = () => { list.shown = 200; renderList(); };
$('#listMore').onclick = () => { list.shown += 300; renderList(); };
$$('#listStatus button').forEach(b => b.onclick = () => {
  list.status = b.dataset.status; list.shown = 200;
  $$('#listStatus button').forEach(x => x.classList.toggle('active', x === b));
  renderList();
});

async function refreshIntel() {
  const {data} = await viewApi('/api/intel' + qp('period=' + (intelPeriod === 'month' ? intelMonth : intelPeriod)));
  $('#intelMonthNav').classList.toggle('hidden', intelPeriod !== 'month');
  $('#intelMonthName').textContent = new Date(intelMonth + '-01T00:00:00Z').toLocaleDateString(document.documentElement.lang || undefined, {month: 'long', year: 'numeric', timeZone: 'UTC'});
  $('#intelNext').disabled = intelMonth >= new Date().toISOString().slice(0, 7);
  const all = data.systems.all;
  const k = $('#kpis'); k.textContent = '';
  k.append(
    kpi('Avg run time', duration(all.avg_run), 'median ' + duration(all.median_run)),
    kpi('Sites done / day', perDay(all.done_per_day), all.done + ' in total'),
    kpi('Sites reported / day', perDay(all.reported_per_day), all.reported + ' reported'),
    kpi('ISK / day', isk(all.isk_per_day), isk(all.isk_total) + ' in total (at today’s payout)'),
    kpi('LP / day', isk(all.lp_per_day), isk(all.lp_total) + ' LP in total'),
    kpi('Respawn pickup', duration(all.avg_pickup), 'respawn → next report'));

  const rows = [
    ['Sites done', s => String(s.done)], ['Done per day', s => perDay(s.done_per_day)],
    ['Reported per day', s => perDay(s.reported_per_day)], ['Avg run time', s => duration(s.avg_run)],
    ['Median run time', s => duration(s.median_run)], ['Fastest run', s => duration(s.fastest_run)],
    ['Respawn pickup', s => duration(s.avg_pickup)],
    ['ISK per site', s => s.isk_per_site === null ? '–' : isk(s.isk_per_site)], ['ISK total', s => isk(s.isk_total)],
    ['ISK per day', s => isk(s.isk_per_day)],
    ['LP per site', s => s.lp_per_site === null ? '–' : isk(s.lp_per_site)], ['LP total', s => isk(s.lp_total)],
    ['LP per day', s => isk(s.lp_per_day)]];
  const table = el('table');
  table.append(el('tr', {}, el('th'), ...SYSTEMS.map(n => el('th', {class: 'n'}, el('span', {class: 'tag ' + n, text: NAMES[n]}))), el('th', {class: 'n', text: 'All'})));
  for (const [label, value] of rows) {
    table.append(el('tr', {}, el('td', {class: 'muted', text: label}),
      ...SYSTEMS.map(n => el('td', {class: 'n', text: value(data.systems[n])})), el('td', {class: 'n total', text: value(all)})));
  }
  $('#intelSystems').textContent = ''; $('#intelSystems').append(table);

  $('#daily').textContent = '';
  $('#daily').append(bars(data.daily.map(d => d.done), data.daily.map(d => d.day.slice(8)), 'sites'));
  $('#hours').textContent = '';
  $('#hours').append(bars(data.hours, data.hours.map((_, h) => pad(h)), 'sites'));

  const pilots = el('table');
  pilots.append(el('tr', {}, el('th', {text: 'Pilot'}), el('th', {class: 'n', text: 'Done'}), el('th', {class: 'n', text: 'Reported'}),
    el('th', {class: 'n', text: 'Per day'}), el('th', {class: 'n', text: 'Avg run'}), el('th', {class: 'n', text: 'Fastest'}), el('th', {class: 'n', text: 'ISK'}), el('th', {class: 'n', text: 'LP'})));
  for (const p of data.pilots) {
    pilots.append(el('tr', {}, el('td', {text: p.pilot}), el('td', {class: 'n', text: String(p.done)}), el('td', {class: 'n', text: String(p.reported)}),
      el('td', {class: 'n', text: perDay(p.per_day)}), el('td', {class: 'n', text: duration(p.avg_run)}), el('td', {class: 'n', text: duration(p.fastest_run)}),
      el('td', {class: 'n total', text: isk(p.isk)}), el('td', {class: 'n', text: isk(p.lp)})));
  }
  $('#intelPilots').textContent = '';
  $('#intelPilots').append(data.pilots.length ? pilots : el('p', {class: 'empty', text: 'No sites in this period yet.'}));
}
$$('#intelPeriods button').forEach(b => b.onclick = () => {
  intelPeriod = b.dataset.intel;
  $$('#intelPeriods button').forEach(x => x.classList.toggle('active', x === b));
  refreshIntel().then(() => tabOk('intel'), e => tabFailed(e, 'intel'));
});

for (const [id, step] of [['#intelPrev', -1], ['#intelNext', 1]]) $(id).onclick = () => {
  const d = new Date(intelMonth + '-01T00:00:00Z');
  d.setUTCMonth(d.getUTCMonth() + step);
  intelMonth = d.toISOString().slice(0, 7);
  refreshIntel().then(() => tabOk('intel'), e => tabFailed(e, 'intel'));
};

// Watchlist -------------------------------------------------------------------

let watch = null, searchTimer = null, searchGen = 0;
const VERDICT_COLOURS = {good: 'var(--ok)', neutral: 'var(--amber)', weak: 'var(--danger)'};

async function loadWatch() {
  watch = await api('/api/watchlist');
  const chips = $('#windows'); chips.textContent = '';
  for (const days of watch.windows) {
    const b = el('button', {class: days === watch.window ? 'active' : '', text: days + ' days'});
    b.onclick = async () => { await saveWatch(watch.items.map(i => i.type_id), days); };
    chips.append(b);
  }
  renderWatch();
}

async function saveWatch(items, window) {
  try { watch = await api('/api/watchlist', {method: 'PUT', body: {items, window}}); }
  catch (e) { notice(e.message, 'error'); return; }
  await loadWatch();
}

function spark(days) {
  if (days.length < 2) return null;
  const values = days.map(d => d.average), lo = Math.min(...values), hi = Math.max(...values);
  const points = values.map((v, i) => (i / (values.length - 1) * 100).toFixed(2) + ',' + (hi === lo ? 20 : 38 - (v - lo) / (hi - lo) * 36).toFixed(2)).join(' ');
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 100 40'); svg.setAttribute('preserveAspectRatio', 'none'); svg.setAttribute('class', 'spark');
  const line = document.createElementNS('http://www.w3.org/2000/svg', 'polyline');
  line.setAttribute('points', points); line.setAttribute('fill', 'none'); line.setAttribute('stroke', 'currentColor');
  line.setAttribute('stroke-width', '1.5'); line.setAttribute('vector-effect', 'non-scaling-stroke');
  svg.style.color = 'var(--amber)'; svg.append(line);
  return svg;
}

function renderWatch() {
  const root = $('#watch'); root.textContent = '';
  if (!watch.items.length) { root.append(el('p', {class: 'empty', text: 'Search above and add the items you want to follow.'})); return; }
  for (const item of watch.items) {
    const box = el('div', {class: 'witem'}, el('h3', {text: item.name}), el('div', {class: 'muted small', text: 'Loading…'}));
    const remove = el('button', {class: 'x', title: 'Stop following', text: '×'});
    remove.onclick = () => saveWatch(watch.items.filter(i => i.type_id !== item.type_id).map(i => i.type_id), watch.window);
    box.append(remove); root.append(box);
    api('/api/watch/' + item.type_id + '?window=' + watch.window).then(data => fillWatch(box, data, remove)).catch(e => {
      box.lastChild.previousSibling.textContent = e.message;
    });
  }
}

function fillWatch(box, data, remove) {
  box.textContent = '';
  const a = data.analysis;
  box.style.setProperty('--v', a ? VERDICT_COLOURS[a.verdict] : 'var(--dim)');
  box.append(el('h3', {text: data.name}), remove,
    el('div', {class: 'verdict', text: a ? a.label : 'Not enough history'}));
  const dl = el('dl');
  const add = (k, v) => dl.append(el('dt', {text: k}), el('dd', {text: v}));
  add('Best buy', isk(data.best_buy)); add('Best sell', isk(data.best_sell));
  if (a) {
    add('Avg ' + data.window + 'd', isk(a.average)); add('Avg 7d', isk(a.avg7));
    add('Low', isk(a.low)); add('High', isk(a.high));
    add('Position', a.position.toFixed(0) + ' %'); add('Trend', (a.trend >= 0 ? '+' : '') + a.trend.toFixed(1) + ' %');
    add('Volume / day', a.volume < 100 ? a.volume.toFixed(1) : Math.round(a.volume).toLocaleString());
    add('Best day', a.best_weekday || '–');
    add('Instant sell', isk(a.instant_net)); add('Listing', isk(a.listing_net));
  }
  box.append(dl);
  if (a) {
    const bar = el('div', {class: 'posbar', title: 'Where today\'s price sits between the low and the high of the period'}, el('i', {style: 'left:calc(' + a.position + '% - 1px)'}));
    box.append(bar);
    const chart = spark(a.days); if (chart) box.append(chart);
    if (a.notes.length) box.append(el('div', {class: 'muted small', text: a.notes.join(' · ')}));
  }
  box.append(el('div', {class: 'muted small', style: 'margin-top:6px', text: 'Net per unit after tax and fees · prices ' + when(data.fetched_at)}));
}

$('#itemSearch').addEventListener('input', () => {
  clearTimeout(searchTimer);
  const asked = ++searchGen;
  searchTimer = setTimeout(async () => {
    const q = $('#itemSearch').value.trim(), box = $('#itemResults');
    if (q.length < 2) { box.classList.add('hidden'); return; }
    const {items} = await api('/api/items?q=' + encodeURIComponent(q)).catch(() => ({items: []}));
    // A slower answer for what was typed before must not replace the newer list (audit 6, 6B-7).
    if (asked !== searchGen) return;
    box.textContent = '';
    for (const item of items) {
      const b = el('button', {text: item.name});
      b.onclick = () => {
        box.classList.add('hidden'); $('#itemSearch').value = '';
        if (!watch.items.some(i => i.type_id === item.type_id)) saveWatch([...watch.items.map(i => i.type_id), item.type_id], watch.window);
      };
      box.append(b);
    }
    if (!items.length) box.append(el('div', {class: 'empty', style: 'padding:8px 10px', text: 'No market item found.'}));
    box.classList.remove('hidden');
  }, 250);
});
document.addEventListener('click', e => { if (!e.target.closest('#itemResults') && e.target.id !== 'itemSearch') $('#itemResults').classList.add('hidden'); });

// Market ----------------------------------------------------------------------

async function refreshMarket() {
  const {market} = await viewApi('/api/market');
  const root = $('#market'); root.textContent = '';
  if (!market) {
    $('#marketUpdated').textContent = '';
    root.append(el('p', {class: 'empty', text: 'No market report yet. It appears after the next report the bot sends to Discord.'}));
    return;
  }
  $('#marketUpdated').textContent = 'Last report: ' + when(market.updated_at);
  const table = el('table');
  table.append(el('tr', {}, el('th', {text: 'Item'}), el('th', {class: 'n', text: 'Best buy'}), el('th', {class: 'n', text: 'Best sell'}),
    el('th', {class: 'n hide-sm', text: 'Spread'}), el('th', {class: 'n', text: 'Status'})));
  for (const item of market.items) {
    const nameCell = el('td', {}, el('div', {text: item.name}));
    if (item.locations && item.locations.length) {
      nameCell.append(el('div', {class: 'locations', text: item.locations.map(l => l.name + ': ' + isk(l.best_buy) + ' / ' + isk(l.best_sell)).join(' · ')}));
    }
    let status = '';
    if (item.state === 'Error') status = el('span', {class: 'status ERR', text: 'NO DATA'});
    else if (item.status) status = el('span', {class: 'status ' + item.status.split(' ')[0], text: item.status});
    table.append(el('tr', {}, nameCell,
      el('td', {class: 'n', text: item.state === 'Error' ? '–' : isk(item.best_buy)}),
      el('td', {class: 'n', text: item.state === 'Error' ? '–' : isk(item.best_sell)}),
      el('td', {class: 'n hide-sm', text: item.spread_percent === null || item.spread_percent === undefined ? '–' : item.spread_percent.toFixed(1) + ' %'}),
      el('td', {class: 'n'}, status)));
  }
  root.append(table);
  root.append(el('p', {class: 'muted small', text: 'Prices in ISK. Buy / sell per location. Do not trade on data marked NO DATA.'}));
}

// Settings (admin) ------------------------------------------------------------

const BOARD_FIELDS = [
  ['channel_id', 'Board channel ID', ''], ['timer_channel_id', 'Reminder channel ID', 'Empty = the board channel'],
];
const ROLE_FIELDS = [['kino_role_id', '@Kino role ID'], ['niarja_role_id', '@Niarja role ID'], ['archee_role_id', '@Archee role ID']];
const CHAT_FIELDS = [['chat_channel_id', 'Live chat channel ID', 'Empty = off'], ['map_chat_channel_id', 'Map chat channel ID', 'Empty = off']];
const FEATURE_NAMES = {timers: 'Respawn timers', market: 'Market reports', pvp: 'PvP killfeed'};

function field(parent, label, value, placeholder) {
  const input = el('input', {type: 'text', inputmode: 'numeric'}); input.value = value || '';
  if (placeholder) input.placeholder = tr(placeholder);
  parent.append(el('div', {}, el('label', {text: label}), input));
  return input;
}

function settingsPart(card, title, hint, columns) {
  card.append(el('p', {class: 'label', text: title, style: 'margin-top:20px'}));
  if (hint) card.append(el('p', {class: 'muted small', text: hint}));
  const grid = el('div', {class: 'fields c' + columns}); card.append(grid);
  return grid;
}

function renderServers(settings) {
  const root = $('#servers'); root.textContent = '';
  for (const server of settings.servers) {
    const card = el('div', {class: 'card'}, el('p', {class: 'label', text: 'Discord server · ' + (server.name || server.id)}));
    const top = el('div', {class: 'fields c2'}); card.append(top);
    const name = field(top, 'Name on this page', server.name);
    name.removeAttribute('inputmode');
    top.append(el('div', {}, el('label', {text: 'Server ID'}), el('input', {type: 'text', value: server.id, disabled: '', class: 'mono'})));
    const features = {};
    const featureRow = el('div', {class: 'row'});
    for (const [key, label] of Object.entries(FEATURE_NAMES)) {
      const box = el('input', {type: 'checkbox'}); box.checked = !!server.features[key];
      featureRow.append(el('label', {class: 'check'}, box, document.createTextNode(label))); features[key] = box;
    }
    card.append(featureRow);
    const inputs = {};
    const board = settingsPart(card, 'Site board', 'Leave the board channel empty to turn the board off. Needs Respawn timers on.', 2);
    for (const [key, label, hint] of BOARD_FIELDS) inputs[key] = field(board, label, server.site_board[key], hint);
    const roles = el('div', {class: 'fields c3'}); card.append(roles);
    for (const [key, label] of ROLE_FIELDS) inputs[key] = field(roles, label, server.site_board[key]);
    const keep = el('input', {type: 'checkbox'}); keep.checked = server.site_board.keep_timer_command;
    card.append(el('label', {class: 'check'}, keep, document.createTextNode('Keep the /timer command next to the board')));
    const chats = settingsPart(card, 'Chats on Discord', 'The panel chat and this Discord channel share messages both ways. Each chat needs its own channel. The bot needs Message Content Intent (Discord Developer Portal) and Manage Webhooks in the channel.', 2);
    for (const [key, label, hint] of CHAT_FIELDS) inputs[key] = field(chats, label, server.site_board[key], hint);
    const save = el('button', {class: 'btn', text: 'Save'});
    card.append(el('div', {class: 'row', style: 'margin-top:16px'}, save, el('span', {class: 'muted small', text: 'The bot uses the changes after a restart (Bot page).'})));
    save.onclick = async () => {
      const board = {keep_timer_command: keep.checked};
      for (const key in inputs) board[key] = inputs[key].value;
      const body = {name: name.value, features: Object.fromEntries(Object.entries(features).map(([k, b]) => [k, b.checked])), site_board: board};
      save.disabled = true;
      try {
        const data = await api('/api/servers/' + encodeURIComponent(server.id), {method: 'PUT', body});
        renderServers(data.settings);
        notice('Saved. The bot uses the new settings after a restart.', 'info', true);
        loadGuilds();
      } catch (e) { notice(e.message, 'error'); }
      finally { save.disabled = false; }
    };
    root.append(card);
  }
}

async function loadSettings() {
  api('/api/roster').then(data => {
    $('#rosterText').value = data.manual.join('\n');
    $('#rosterCount').textContent = ' ' + data.pilots.length + ' pilots in total';
    $('#rosterForum').value = data.forum.channel_id || '';
    const f = data.forum, state = $('#rosterForumState');
    state.style.color = f.error ? 'var(--danger)' : 'var(--muted)';
    state.textContent = ' ' + (f.error ? f.error : f.fetched_at ? 'Last read ' + when(f.fetched_at) + ': ' + f.posts.length + ' posts.' : f.channel_id ? 'Waiting for the bot…' : 'No forum set.');
  }).catch(() => {});
  try {
    api('/api/admin-gifs').then(g => { $('#gifKey').placeholder = tr(g.set ? 'A key is saved' : 'No key yet'); }, () => {});
    const payout = await api('/api/isk');
    for (const n of SYSTEMS) {
      $('#isk' + NAMES[n]).value = payout.isk_per_site[n] !== undefined ? payout.isk_per_site[n].toLocaleString('en-US') : '';
      $('#lp' + NAMES[n]).value = payout.lp_per_site[n] !== undefined ? payout.lp_per_site[n].toLocaleString('en-US') : '';
    }
    const settings = await api('/api/settings');
    renderServers(settings);
    $('#admin').value = settings.admin_user_id;
  } catch (e) { notice(e.message, 'error'); }
}

$('#saveRosterForum').onclick = async () => {
  try {
    await api('/api/admin-roster-forum', {method: 'PUT', body: {channel_id: $('#rosterForum').value}});
    rosterLoaded = null;
    notice('Saved. The bot reads the forum within a few seconds; open Settings again to see the result.');
  } catch (e) { notice(e.message, 'error'); }
};

$('#saveRoster').onclick = async () => {
  try {
    const result = await api('/api/admin-roster', {method: 'PUT', body: {text: $('#rosterText').value}});
    $('#rosterCount').textContent = ' ' + result.count + ' pilots';
    rosterLoaded = null;
    notice('7.62 list saved: ' + result.count + ' pilots.');
  } catch (e) { notice(e.message, 'error'); }
};

$('#saveIsk').onclick = async () => {
  const body = {isk: {}, lp: {}};
  for (const n of SYSTEMS) { body.isk[n] = $('#isk' + NAMES[n]).value; body.lp[n] = $('#lp' + NAMES[n]).value; }
  try {
    await api('/api/isk', {method: 'PUT', body});
    notice('Payout per site saved. Statistics uses it right away.');
  } catch (e) { notice(e.message, 'error'); }
};

// Same reading as the server (parse_amount): commas, spaces or dots separate thousands;
// "1.500" is 1500 like on the server, "1.5e9" stays 1.5e9 (audit 3, M10).
function amount(text) {
  text = String(text).replace(/[\s_\u00a0]|isk|lp/gi, '');
  if (!text) return null;
  if ((text.match(/,/g) || []).length > 1 || (text.includes(',') && text.includes('.'))) text = text.replace(/,/g, '');
  else if ((text.match(/\./g) || []).length > 1) text = text.replace(/\./g, '');
  else if (/^-?[1-9][0-9]{0,2}\.[0-9]{3}$/.test(text)) text = text.replace('.', '');
  else if (text.includes(',')) { const [w, r] = text.split(','); text = /^[0-9]{3}$/.test(r) && /^-?[1-9][0-9]{0,2}$/.test(w) ? w + r : w + '.' + r; }
  const n = Number(text);
  return Number.isFinite(n) ? n : null;
}
let calc = null;
function updateCalc() {
  const ib = amount($('#calcIskBefore').value), ia = amount($('#calcIskAfter').value);
  const lb = amount($('#calcLpBefore').value), la = amount($('#calcLpAfter').value);
  const iskGain = ib !== null && ia !== null ? ia - ib : null, lpGain = lb !== null && la !== null ? la - lb : null;
  calc = {isk: iskGain, lp: lpGain};
  $('#calcResult').textContent = (iskGain === null && lpGain === null) ? '–' :
    'This site paid ' + (iskGain === null ? '?' : iskGain.toLocaleString('en-US')) + ' ISK and ' + (lpGain === null ? '?' : lpGain.toLocaleString('en-US')) + ' LP';
}
['#calcIskBefore', '#calcIskAfter', '#calcLpBefore', '#calcLpAfter'].forEach(id => $(id).addEventListener('input', updateCalc));
$$('[data-calc]').forEach(b => b.onclick = () => {
  if (!calc || (calc.isk === null && calc.lp === null)) { notice('Fill in the wallet before and after first.', 'error'); return; }
  const name = NAMES[b.dataset.calc];
  if (calc.isk !== null) $('#isk' + name).value = calc.isk.toLocaleString('en-US');
  if (calc.lp !== null) $('#lp' + name).value = calc.lp.toLocaleString('en-US');
  notice(name + ' filled in. Press Save to keep it.');
});

$('#saveAdmin').onclick = async () => {
  try {
    const data = await api('/api/admin', {method: 'PUT', body: {admin_user_id: $('#admin').value}});
    $('#admin').value = data.settings.admin_user_id;
    notice('Saved. The bot uses the new admin after a restart.', 'info', true);
  } catch (e) { notice(e.message, 'error'); }
};

// Accounts ----------------------------------------------------------------------

function renderUsers(users) {
  const table = $('#users'); table.textContent = '';
  for (const user of users) {
    const cell = el('td', {class: 'n'});
    if (user.admin && !me.admin) {
      cell.textContent = 'admin only'; cell.className = 'n muted';
      table.append(el('tr', {}, el('td', {translate: 'no'}, avatarImg(user.avatar), document.createTextNode(user.username)), el('td', {class: 'muted', text: 'admin'}), el('td', {class: 'muted', text: (LANGS[user.lang] || user.lang), translate: 'no'}), cell));
      continue;
    }
    if (user.username !== me.username) {
      const del = el('button', {class: 'btn danger', text: user.pending ? 'Reject' : 'Remove'});
      del.onclick = async () => {
        if (!confirm('Remove the account ' + user.username + '? It is logged out at once.')) return;
        try { renderUsers((await api('/api/users/' + encodeURIComponent(user.username), {method: 'DELETE'})).users); loadAudit(); }
        catch (e) { notice(e.message, 'error'); }
      };
      cell.append(del);
    } else { cell.textContent = 'you'; cell.className = 'n muted'; }
    if (user.pending) {
      const ok = el('button', {class: 'btn', text: 'Approve', style: 'margin-right:6px'});
      ok.onclick = async () => {
        try { renderUsers((await api('/api/users/' + encodeURIComponent(user.username) + '/approve', {method: 'POST'})).users); loadAudit(); }
        catch (e) { notice(e.message, 'error'); }
      };
      cell.prepend(ok);
    }
    if (user.own_avatar) {
      const reset = el('button', {class: 'btn secondary', text: 'Reset avatar', style: 'margin-right:6px', title: 'Remove the picture this account uploaded'});
      reset.onclick = async () => {
        if (!confirm('Remove the picture ' + user.username + ' uploaded? They get their Discord avatar or the default one.')) return;
        try { renderUsers((await api('/api/users/' + encodeURIComponent(user.username) + '/avatar', {method: 'DELETE'})).users); notice('Avatar reset.'); }
        catch (e) { notice(e.message, 'error'); }
      };
      cell.prepend(reset);
    }
    const rename = el('button', {class: 'btn', text: 'Rename', style: 'margin-right:6px', title: 'Change the login name'});
    rename.onclick = async () => {
      const name = prompt('New login name for ' + user.username + ' (letters, digits, . - _). Their role, Discord link, watchlist and chat move along.', user.username);
      if (name === null || name.trim() === user.username) return;
      try {
        const data = await api('/api/users/' + encodeURIComponent(user.username) + '/name', {method: 'PUT', body: {username: name}});
        if (user.username === me.username) { location.reload(); return; }
        renderUsers(data.users); loadAudit(); notice(user.username + ' is now ' + name.trim() + '.');
      } catch (e) { notice(e.message, 'error'); }
    };
    cell.prepend(rename);
    let kind;
    if (user.pending) kind = el('td', {style: 'color:var(--amber)', text: 'waiting for approval'});
    else if (user.admin) kind = el('td', {class: 'muted', text: 'admin'});
    else {
      const select = el('select', {'aria-label': 'Role of ' + user.username});
      for (const name of Object.keys(roles || {trusted: 1})) select.append(el('option', {value: name, text: name}));
      select.value = user.role || 'trusted';
      select.onchange = async () => {
        try { renderUsers((await api('/api/users/' + encodeURIComponent(user.username) + '/role', {method: 'PUT', body: {role: select.value}})).users); loadAudit(); notice(user.username + ' is now ' + select.value + '.'); }
        catch (e) { notice(e.message, 'error'); }
      };
      kind = el('td', {}, select);
    }
    const lang = el('select', {'aria-label': 'Page language of ' + user.username, translate: 'no'});
    langOptions(lang, user.lang);
    lang.onchange = async () => {
      try {
        renderUsers((await api('/api/users/' + encodeURIComponent(user.username) + '/lang', {method: 'PUT', body: {lang: lang.value}})).users); loadAudit();
        if (user.username === me.username) { me.lang = lang.value; langOptions($('#myLang'), lang.value); useLang(lang.value); }
      } catch (e) { notice(e.message, 'error'); }
    };
    table.append(el('tr', {}, el('td', {text: user.username, translate: 'no'}), kind, el('td', {}, lang), cell));
  }
}

function renderBlocks(blocks) {
  const box = $('#blocks'); box.textContent = '';
  if (!blocks.length) { box.append(el('p', {class: 'muted small', text: 'Nothing is blocked.'})); return; }
  const table = el('table', {class: 'kb'});
  for (const b of blocks) {
    const who = b.key.split(':').slice(1).join(':');
    // The cell keeps the name as written (translate=no), so the words are translated here
    // (audit 6, 6B-5); a function, so a "$" in the name is not read as a replace pattern.
    const what = tr(b.key.startsWith('ip:') ? 'address {0}' : b.key.startsWith('pw:') ? 'account {0} (changing its password)' : 'account {0}')
      .replace('{0}', () => who);
    const when = b.at ? new Date(b.at * 1000).toLocaleString(dateLang()) : '';
    const lift = el('button', {class: 'btn', text: b.until ? 'End the wait' : 'Unblock'});
    lift.onclick = async () => {
      try { renderBlocks((await api('/api/users-blocks/' + encodeURIComponent(b.key), {method: 'DELETE'})).blocks); loadAudit(); notice('Unblocked.'); }
      catch (e) { notice(e.message, 'error'); }
    };
    table.append(el('tr', {}, el('td', {text: what, translate: 'no'}), el('td', {class: 'muted', text: when}), el('td', {class: 'muted', text: (b.until ? tr('new browsers wait until {0}').replace('{0}', new Date(b.until * 1000).toLocaleTimeString()) + ' · ' : '') + tr('{0} wrong passwords').replace('{0}', b.wrong || '?')}), el('td', {class: 'n'}, lift)));
  }
  box.append(table);
}
async function loadBlocks() {
  try { renderBlocks((await api('/api/users-blocks')).blocks); } catch (e) { /* admins only */ }
}

async function loadUsers() {
  try {
    const data = await api('/api/users');
    renderUsers(data.users);
    if (!me.admin) return;
    loadBlocks();
    $('#signupMode').value = data.signup; $('#signupCode').value = data.signup_code;
    langOptions($('#signupCodeLang'), data.signup_code_lang || 'en');
    if (!$('#inviteLang').options.length) langOptions($('#inviteLang'), 'en');
    const codeRole = data.signup_code_role || 'trusted';
    renderInvites(data.invites || []);
    try {
      const roles = Object.keys((await api('/api/roles')).roles);
      const select = $('#inviteRole'), keep = select.value;
      select.textContent = '';
      select.append(...roles.map(r => el('option', {value: r, text: r === 'trusted' ? 'trusted (default)' : r})));
      select.value = roles.includes(keep) ? keep : 'trusted';
      const shared = $('#signupCodeRole'); shared.textContent = '';
      shared.append(...roles.map(r => el('option', {value: r, text: r === 'trusted' ? 'trusted (default)' : r})));
      shared.value = roles.includes(codeRole) ? codeRole : 'trusted';
    } catch (e) { /* roles stay as they are */ }
  } catch (e) { notice(e.message, 'error'); }
}
function renderInvites(invites) {
  const root = $('#inviteList'); root.textContent = '';
  if (!invites.length) { root.append(el('p', {class: 'muted small', text: 'No codes waiting.'})); return; }
  const table = el('table');
  table.append(el('tr', {}, el('th', {text: 'Code'}), el('th', {text: 'Role'}), el('th', {text: 'Language'}), el('th', {text: 'Used'}), el('th', {text: 'For'}), el('th', {text: 'Expires'}), el('th')));
  for (const inv of invites) {
    const codeCell = el('td');
    if (inv.code) {
      const c1 = el('button', {class: 'btn secondary', text: 'Copy code', style: 'margin-left:8px'}); c1.onclick = () => copyText(inv.code, c1);
      const c2 = el('button', {class: 'btn secondary', text: 'Copy link', style: 'margin-left:6px'}); c2.onclick = () => copyText(inviteLink(inv.code, inv.lang), c2);
      codeCell.append(el('span', {class: 'mono', style: 'font-size:16px;letter-spacing:.08em;user-select:all', text: inv.code}), c1, c2);
    } else codeCell.append(el('span', {class: 'mono muted', text: inv.hint + '-···· (old code, make a new one)'}));
    const del = el('button', {class: 'btn', text: 'Delete'});
    del.onclick = async () => {
      try { renderInvites((await api('/api/users-invites/' + encodeURIComponent(inv.id), {method: 'DELETE'})).invites); loadAudit(); }
      catch (e) { notice(e.message, 'error'); }
    };
    table.append(el('tr', {}, codeCell, el('td', {text: inv.role}), el('td', {text: LANGS[inv.lang] || 'English', translate: 'no'}), el('td', {class: 'mono', text: inv.used + ' / ' + (inv.uses ? inv.uses : '∞')}),
      el('td', {text: inv.note || '–'}), el('td', {text: new Date(inv.expires * 1000).toLocaleString(dateLang())}), el('td', {}, del)));
  }
  root.append(table);
}
function inviteLink(code, lang) { return location.origin + '/#invite=' + code + (lang && lang !== 'en' ? '&lang=' + lang : ''); }
function copyText(text, button) {
  const done = () => { const old = button.textContent; button.textContent = 'Copied ✓'; setTimeout(() => { button.textContent = old; }, 1500); };
  const fallback = () => {
    const area = el('textarea', {style: 'position:fixed;top:0;left:0;opacity:0'}); area.value = text;
    document.body.append(area); area.select();
    try { document.execCommand('copy'); done(); } catch (e) { prompt('Copy this:', text); }
    area.remove();
  };
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, fallback); else fallback();
}
$('#makeInvite').onclick = async () => {
  try {
    const lang = $('#inviteLang').value || 'en';
    const data = await api('/api/users-invites', {method: 'POST', body: {role: $('#inviteRole').value, lang, note: $('#inviteNote').value, uses: +$('#inviteUses').value, days: +$('#inviteDays').value}});
    const link = inviteLink(data.code, lang);
    const box = $('#inviteNew'); box.textContent = ''; box.classList.remove('hidden');
    const b1 = el('button', {class: 'btn', text: 'Copy code'}); b1.onclick = () => copyText(data.code, b1);
    const b2 = el('button', {class: 'btn', text: 'Copy link'}); b2.onclick = () => copyText(link, b2);
    box.append(el('p', {class: 'label', text: 'New code · role ' + $('#inviteRole').value + ' · ' + ($('#inviteUses').value === '0' ? 'no limit' : $('#inviteUses').value + (($('#inviteUses').value === '1') ? ' account' : ' accounts')) + ' · ' + $('#inviteDays').selectedOptions[0].textContent + ' · ' + LANGS[lang]}),
      el('p', {class: 'mono', style: 'font-size:22px;letter-spacing:.12em;margin:4px 0', text: data.code}),
      el('p', {class: 'small muted mono', style: 'overflow-wrap:anywhere', text: link}),
      el('div', {class: 'row'}, b1, b2));
    $('#inviteNote').value = '';
    renderInvites(data.invites); loadAudit();
  } catch (e) { notice(e.message, 'error'); }
};
$('#saveSignup').onclick = async () => {
  try {
    await api('/api/users-signup', {method: 'PUT', body: {mode: $('#signupMode').value, code: $('#signupCode').value, code_role: $('#signupCodeRole').value || 'trusted', code_lang: $('#signupCodeLang').value || 'en'}});
    notice('Sign-up saved.'); loadAudit();
  } catch (e) { notice(e.message, 'error'); }
};
async function loadAudit() { if (!me || !me.admin) return; try { $('#audit').textContent = (await api('/api/audit')).lines.join('\n'); } catch (e) { /* admins only */ } }

$('#saveUser').onclick = async () => {
  try {
    const data = await api('/api/users', {method: 'POST', body: {username: $('#newUser').value, password: $('#newUserPassword').value, admin: $('#newUserAdmin').checked}});
    renderUsers(data.users);
    notice('Account ' + $('#newUser').value.trim() + ' saved. Give the login and password to that person.');
    $('#newUser').value = ''; $('#newUserPassword').value = ''; $('#newUserAdmin').checked = false;
    loadAudit();
  } catch (e) { notice(e.message, 'error'); }
};

$('#changePassword').onclick = async () => {
  try {
    await api('/api/me/password', {method: 'PUT', body: {old_password: $('#oldPassword').value, new_password: $('#newPassword').value}});
    $('#oldPassword').value = ''; $('#newPassword').value = '';
    notice('Password changed. Your other logins were ended.');
  } catch (e) { notice(e.message, 'error'); }
};

api('/api/me').then(showApp).catch(() => showLogin());

// Pochven map -----------------------------------------------------------------
// 27 systems with their gates; people pin notes on systems ("what's happening where").
// The layout comes from the server once; notes refresh with the tab like the chat.

const MAP_KINDS = {hostile: ['Hostiles', 'var(--danger)', '☠️'], caution: ['Caution', 'var(--amber)', '⚠️'],
  friendly: ['Friendly', 'var(--ok)', '🛡️'], info: ['Info', 'var(--c-b9a6a3)', 'ℹ️']};
const MAP_KIND_ORDER = ['hostile', 'caution', 'friendly', 'info'];
// A note kind this page does not know yet is drawn as Info (audit 6, 6B-4).
const mapKind = kind => MAP_KINDS[kind] || MAP_KINDS.info;
const KRAI_COLOURS = {perun: 'var(--kino)', svarog: 'var(--niarja)', veles: 'var(--archee)'};
// Empty spots inside each Krai's loop, for its name (layout units).
const KRAI_LABELS = {perun: [431, 190], svarog: [628, 392], veles: [234, 392]};
const MAP_SCALE = 2, SVGNS = 'http://www.w3.org/2000/svg';
const map = {layout: null, version: null, notes: [], canWrite: false, sel: null, nodes: {}, gates: [],
  view: {k: 1, x: 0, y: 0}, moved: false, kind: 'hostile', labels: true, side: true};
try { Object.assign(map, JSON.parse(localStorage.getItem('wabotMap') || '{}')); } catch (e) { /* private window */ }
function saveMapPrefs() {
  try { localStorage.setItem('wabotMap', JSON.stringify({labels: map.labels, side: map.side, kind: map.kind})); } catch (e) { /* private window */ }
}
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
const mapSystem = name => map.layout && map.layout.systems.find(s => s.name === name);
const neighbours = name => map.layout.gates.filter(g => g.includes(name)).map(g => g[0] === name ? g[1] : g[0]);

async function refreshMap(force) {
  const first = !map.layout;
  const data = await viewApi('/api/map?' + (first ? 'layout=1' : 'since=' + (force ? '' : map.version ?? '')));
  if (data.layout) { map.layout = data.layout; buildMap(); }
  if (!data.same) { map.version = data.version; map.notes = data.notes; map.canWrite = data.can_write; const was = map.hidden; map.hidden = !!data.notes_hidden; applyMapNotesAccess(); if (!first && was !== map.hidden) renderMapSide(); }
  map.notes = map.notes.filter(n => !n.until || n.until > now());
  drawNotes();
  if (first) { renderMapSide(); requestAnimationFrame(() => fitMap(false)); }
}

function buildMap() {
  const view = $('#mapView'); view.textContent = '';
  const P = s => [s.x * MAP_SCALE, s.y * MAP_SCALE];
  const gates = svgEl('g'), krai = svgEl('g'), systems = svgEl('g');
  for (const [key, [x, y]] of Object.entries(KRAI_LABELS))
    krai.append(svgEl('text', {class: 'krai', x: x * MAP_SCALE, y: y * MAP_SCALE, fill: KRAI_COLOURS[key], text: sysName(map.layout.krai[key])}));
  map.gates = [];
  for (const [a, b] of map.layout.gates) {
    const A = mapSystem(a), B = mapSystem(b);
    const line = svgEl('line', {class: 'gate' + (A.krai !== B.krai ? ' cross' : ''), x1: P(A)[0], y1: P(A)[1], x2: P(B)[0], y2: P(B)[1]});
    map.gates.push([a, b, line]); gates.append(line);
    const hit = svgEl('line', {class: 'gatehit', x1: P(A)[0], y1: P(A)[1], x2: P(B)[0], y2: P(B)[1]});
    hit.append(svgEl('title', {text: tr('Right-click: gate camp on this gate')}));
    hit.addEventListener('contextmenu', e => {
      const d = name => { const r = map.nodes[name].g.getBoundingClientRect(); return Math.hypot(r.x + r.width / 2 - e.clientX, r.y + r.height / 2 - e.clientY); };
      const [here, there] = d(a) <= d(b) ? [a, b] : [b, a];
      if (openPingMenu(here, e.clientX, e.clientY, there)) e.preventDefault();
    });
    gates.append(hit);
  }
  map.gatePings = svgEl('g');
  map.nodes = {};
  for (const s of map.layout.systems) {
    const [w, h] = sysBox(s), [x, y] = P(s);
    const g = svgEl('g', {class: 'sysg' + (s.home ? ' home' : ''), transform: `translate(${x},${y})`, 'data-sys': s.name, tabindex: '0', role: 'button', 'aria-label': sysName(s.name), translate: 'no'});
    const title = svgEl('title', {text: sysName(s.name)});
    g.append(title, svgEl('polygon', {class: 'box', points: cutBox(w, h)}),
      svgEl('rect', {class: 'stripe', x: -w/2, y: -h/2, width: w - 9, height: 3, fill: KRAI_COLOURS[s.krai]}));
    if (s.home) g.append(svgEl('polygon', {class: 'homemark', points: `${-w/2+14},${-6} ${-w/2+21},${7} ${-w/2+7},${7}`}));
    g.append(svgEl('text', {class: 'nm', x: s.home ? 6 : 0, y: 1, text: sysName(s.name)}));
    const dyn = svgEl('g'), pingG = svgEl('g');
    g.append(dyn, pingG);
    g.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); selectSystem(s.name, true); } });
    g.addEventListener('contextmenu', e => { if (openPingMenu(s.name, e.clientX, e.clientY)) e.preventDefault(); });
    map.nodes[s.name] = {g, dyn, pingG, title, w, h};
    systems.append(g);
  }
  view.append(krai, gates, systems, map.gatePings);
  $('#mapNames').replaceChildren(...map.layout.systems.map(s => el('option', {value: sysName(s.name)})).sort((a, b) => a.value.localeCompare(b.value)));
  const legend = $('#mapLegend'); legend.textContent = '';
  for (const [key, label] of Object.entries(map.layout.krai))
    legend.append(el('span', {translate: 'no'}, el('i', {class: 'k', style: 'background:' + KRAI_COLOURS[key]}), sysName(label)));
  for (const kind of MAP_KIND_ORDER)
    legend.append(el('span', {class: 'nk'}, el('i', {class: 'n', style: 'background:' + MAP_KINDS[kind][1]}), MAP_KINDS[kind][0]));
  if (map.sel) selectSystem(map.sel, false);
}

// The system names came after the map was drawn (a slow line, the map's own window): the
// map, the ping list and the chat are drawn again in the page language. The hook was called
// when systems.json arrived but never defined (audit 6, 6B-3).
function onSystemNames() {
  if (map.layout) { buildMap(); drawNotes(); }
  const select = $('#pingSystem');
  if (select.options.length) { const was = select.value; select.textContent = ''; fillPingSystems(); select.value = was; fillPingGates(); }
  if (me && chatData) renderChat(chatData);
}
function notesOf(name) { return map.notes.filter(n => n.system === name).sort((a, b) => b.at - a.at); }
function drawNotes() {
  if (!map.layout) return;
  for (const [name, node] of Object.entries(map.nodes)) {
    const notes = notesOf(name);
    node.dyn.textContent = '';
    node.title.textContent = sysName(name) + (notes.length ? '\n' + notes.map(n => mapKind(n.kind)[2] + ' ' + tr(mapKind(n.kind)[0]) + ': ' + n.text).join('\n') : '');
    if (!notes.length) continue;
    const worst = MAP_KIND_ORDER.find(k => notes.some(n => n.kind === k));
    const colour = mapKind(worst)[1];
    if (worst === 'hostile') node.dyn.append(svgEl('polygon', {class: 'ring', points: cutBox(node.w, node.h), stroke: colour}));
    node.dyn.append(svgEl('g', {class: 'badge'}, svgEl('circle', {cx: node.w/2 - 2, cy: -node.h/2, r: 11, fill: colour}),
      svgEl('text', {x: node.w/2 - 2, y: -node.h/2 + 1, text: notes.length > 9 ? '9+' : notes.length})));
    if (map.labels) {
      const text = notes[0].text.length > 24 ? notes[0].text.slice(0, 23) + '…' : notes[0].text;
      node.dyn.append(svgEl('text', {class: 'lbl', x: 0, y: node.h/2 + 15, text}));
    }
  }
  drawPings();
  $('#mapCount').textContent = map.notes.length;
  if ($('#mapCountBar')) $('#mapCountBar').textContent = map.notes.length || '';
  renderNoteList($('#mapNotes'), [...map.notes].sort((a, b) => b.at - a.at), true);
  if ($('#mapSysNotes')) renderNoteList($('#mapSysNotes'), notesOf(map.sel), false);
}

// The newest ping on each system shows on the map for 20 minutes (pulsing for the first 5).
const PING_SHOW_SECONDS = 20 * 60, PING_PULSE_SECONDS = 5 * 60;
function drawPings() {
  if (!map.layout) return;
  const data = chatRooms.map.data, latest = {};
  const atGate = {};
  if (data && roomAllowed('map')) for (const m of data.messages) {
    if (!m.ping || !m.ping.system || now() - m.at >= PING_SHOW_SECONDS) continue;
    if (m.ping.gate) atGate[m.ping.system + '>' + m.ping.gate] = m; else latest[m.ping.system] = m;
  }
  drawGatePings(atGate);
  for (const [name, node] of Object.entries(map.nodes)) {
    node.pingG.textContent = '';
    const m = latest[name];
    if (!m) continue;
    const def = PINGS[m.ping.kind] || {e: '📡', sev: 'amber'}, colour = SEV_COLOURS[def.sev];
    if (now() - m.at < PING_PULSE_SECONDS) node.pingG.append(svgEl('polygon', {class: 'pingring', points: cutBox(node.w + 12, node.h + 12), stroke: colour}));
    node.pingG.append(svgEl('text', {class: 'pingmark', x: -node.w / 2 + 4, y: -node.h / 2 - 6, text: def.e}));
  }
}

function drawGatePings(atGate) {
  if (!map.gatePings) return;
  map.gatePings.textContent = '';
  for (const [, , line] of map.gates) line.classList.remove('camp');
  for (const m of Object.values(atGate)) {
    const {system, gate} = m.ping, A = mapSystem(system), B = mapSystem(gate);
    const entry = map.gates.find(([a, b]) => (a === system && b === gate) || (a === gate && b === system));
    if (!A || !B || !entry) continue;
    entry[2].classList.add('camp');
    const ax = A.x * MAP_SCALE, ay = A.y * MAP_SCALE, bx = B.x * MAP_SCALE, by = B.y * MAP_SCALE, len = Math.hypot(bx - ax, by - ay) || 1;
    const node = map.nodes[system], t = Math.min(0.45, Math.max(0.28, (Math.max(node.w, node.h) / 2 + 20) / len));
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
    map.gatePings.append(g);
  }
}

function renderNoteList(box, notes, withSystem) {
  box.textContent = '';
  if (!notes.length) { box.append(el('p', {class: 'empty', text: withSystem ? 'Nothing pinned. Click a system on the map to add a note.' : 'No notes here.'})); return; }
  for (const n of notes) {
    const left = n.until ? duration(n.until - now()) + ' left' : 'stays until removed';
    const tx = el('div', {class: 'tx'});
    if (withSystem) { const b = el('b', {text: sysName(n.system), title: tr('Show on the map'), translate: 'no'}); b.onclick = () => selectSystem(n.system, true); tx.append(b); }
    tx.append(...withSystemNames(n.text));
    tx.setAttribute('translate', 'no');
    const kind = mapKind(n.kind);
    const item = el('div', {class: 'note', style: '--k:' + kind[1]}, el('span', {class: 'kd', title: kind[0], text: kind[2], 'aria-hidden': 'true'}), tx);
    if (n.can_delete && map.canWrite) {
      const x = el('button', {class: 'x', type: 'button', title: 'Remove this note', 'aria-label': 'Remove this note', text: '✕'});
      x.onclick = async () => {
        try { const d = await api('/api/map/notes/' + n.id, {method: 'DELETE'}); map.version = d.version; map.notes = d.notes; drawNotes(); }
        catch (e) { notice(e.message, 'error'); }
      };
      item.append(x);
    } else item.append(el('span'));
    item.append(el('div', {class: 'by'}, el('span', {text: n.name, translate: 'no'}), el('span', {text: ' · ' + when(n.at) + ' · '}), el('span', {text: left})));
    box.append(item);
  }
}

function applyMapNotesAccess() {
  $('#mapNotesCard').classList.toggle('hidden', map.hidden);
  $('#mapLabels').classList.toggle('hidden', map.hidden);
  $$('#mapLegend .nk').forEach(n => n.classList.toggle('hidden', map.hidden));
  applyWidgets();
}
function renderMapSide() {
  const box = $('#mapSys'); box.textContent = '';
  const s = map.sel && mapSystem(map.sel);
  if (!s) {
    box.style.removeProperty('--c');
    box.append(el('p', {class: 'label', text: 'Pochven map'}),
      el('p', {class: 'small muted', style: 'margin:0 0 8px', text: map.hidden ? 'Click a system to see its gates. Notes about what is happening where are for higher roles.' : 'Click a system to see its gates and pin a note (hostiles, a camp, our fleet). Everyone who has the map notes sees them at once.'}),
      map.hidden ? null : el('p', {class: 'small muted', style: 'margin:0 0 8px', text: 'Right-click a system (or hold it on a phone) to ping it at once.', 'data-ic': '📡'}),
      el('p', {class: 'small muted', style: 'margin:0', text: 'Drag to move, scroll or pinch to zoom. Keys: + − zoom, 0 fit, F full screen, Esc close.'}));
    return;
  }
  box.style.setProperty('--c', KRAI_COLOURS[s.krai]);
  const gates = el('div', {class: 'gates'}, 'Gates to ');
  neighbours(s.name).forEach((n, i) => {
    if (i) gates.append(' · ');
    const b = el('button', {type: 'button', text: sysName(n), translate: 'no'}); b.onclick = () => selectSystem(n, true); gates.append(b);
  });
  const close = el('button', {class: 'chatbell', type: 'button', text: '✕ Close', style: 'margin-left:auto'});
  close.onclick = () => selectSystem(null);
  const pingHere = roomAllowed('map') && !map.hidden ? el('button', {class: 'chatbell', type: 'button', text: '📡 Ping', title: 'Send an intel ping about this system'}) : null;
  if (pingHere) pingHere.onclick = () => { openPings(s.name); $('#chatCard').scrollIntoView({block: 'nearest', behavior: 'smooth'}); };
  const here = pingHere && !me.preview ? pingsIn(s.name) : 0;
  const clearHere = here ? el('button', {class: 'chatbell', type: 'button', text: '🧹 ' + here, title: 'Clear the pings here'}) : null;
  if (clearHere) clearHere.onclick = () => clearPings(s.name);
  box.append(el('h3', {}, el('span', {text: sysName(s.name), title: s.name, translate: 'no'}), pingHere, clearHere, close), el('p', {class: 'sub', text: sysName(map.layout.krai[s.krai]) + (s.home ? ' · home system' : '')}), gates,
    ...(map.hidden ? [] : [el('div', {class: 'notes', id: 'mapSysNotes'})]));
  if (map.hidden) return;
  if (map.canWrite) {
    const kinds = el('div', {class: 'kinds', role: 'radiogroup', 'aria-label': 'Note type'});
    for (const k of MAP_KIND_ORDER) {
      const b = el('button', {type: 'button', class: k === map.kind ? 'on' : '', style: '--k:' + MAP_KINDS[k][1], role: 'radio', 'aria-checked': String(k === map.kind), text: MAP_KINDS[k][0], 'data-ic': MAP_KINDS[k][2]});
      b.onclick = () => { map.kind = k; saveMapPrefs(); $$('button', kinds).forEach(x => { x.classList.toggle('on', x === b); x.setAttribute('aria-checked', String(x === b)); }); };
      kinds.append(b);
    }
    const text = el('input', {type: 'text', id: 'mapNoteText', maxlength: String(map.layout.max_text), placeholder: tr('What is happening in {0}?').replace('{0}', sysName(s.name)), autocomplete: 'off', 'aria-label': 'Note'});
    const hours = el('select', {id: 'mapNoteHours', 'aria-label': 'How long the note stays'});
    for (const h of map.layout.hours) hours.append(el('option', {value: h, text: h ? 'Stays ' + h + ' h' : 'Until removed'}));
    hours.value = map.layout.default_hours;
    const add = el('button', {class: 'btn', text: 'Pin note'});
    const form = el('form', {class: 'noteform'}, el('p', {class: 'label', style: 'margin:12px 0 0', text: 'Pin a note'}), kinds, text, el('div', {class: 'row'}, hours, add));
    form.onsubmit = async e => {
      e.preventDefault();
      if (!text.value.trim()) { text.focus(); return; }
      add.disabled = true;
      try {
        const d = await api('/api/map/notes', {method: 'POST', body: {system: s.name, kind: map.kind, text: text.value, hours: Number(hours.value)}});
        map.version = d.version; map.notes = d.notes; text.value = ''; drawNotes();
      } catch (err) { notice(err.message, 'error'); }
      add.disabled = false;
    };
    box.append(form);
  } else box.append(el('p', {class: 'small muted', style: 'margin:10px 0 0', text: 'Preview: this role could pin notes here.'}));
  renderNoteList($('#mapSysNotes'), notesOf(s.name), false);
}

function selectSystem(name, centre) {
  map.sel = name && mapSystem(name) ? name : null;
  const lit = new Set(map.sel ? [map.sel, ...neighbours(map.sel)] : []);
  for (const [n, node] of Object.entries(map.nodes)) node.g.classList.toggle('sel', n === map.sel);
  for (const [a, b, line] of map.gates) line.classList.toggle('lit', !!map.sel && (a === map.sel || b === map.sel));
  renderMapSide();
  if (map.sel && centre) {
    const s = mapSystem(map.sel), r = stageSize();
    const k = Math.max(map.view.k, 0.9);
    setView(k, r.width / 2 - s.x * MAP_SCALE * k, r.height / 2 - s.y * MAP_SCALE * k, true);
  }
  if (map.sel && mwFloat()) { const st = mwState('sys'); if (st.off || st.min) { st.off = st.min = false; saveUi(); applyWidgets(); } }
  else if (map.sel && !map.side && window.innerWidth > 860) { map.side = true; applyMapSide(); }
  if (map.sel && !$('#chatPings').classList.contains('hidden')) { $('#pingSystem').value = map.sel; fillPingGates(); }
}

// Moving and zooming (in the stage's CSS pixels, so the page size setting does not matter)
const stageSize = () => ({width: $('#mapStage').clientWidth, height: $('#mapStage').clientHeight});
// 0.1: all of Pochven fits on a 320 px wide phone (iPhone SE) too (audit 3, H2).
const MAP_MIN_K = 0.1, MAP_MAX_K = 4;
const mapZoom = k => Math.min(MAP_MAX_K, Math.max(MAP_MIN_K, k));
function setView(k, x, y, animate) {
  map.view = {k: mapZoom(k), x, y};
  const view = $('#mapView');
  view.classList.toggle('anim', !!animate);
  view.style.transition = animate ? 'transform .35s ease' : '';
  view.style.transform = `translate(${map.view.x}px,${map.view.y}px) scale(${map.view.k})`;
}
function fitMap(animate) {
  if (!map.layout) return;
  const r = stageSize();
  if (!r.width || !r.height) return;
  const xs = map.layout.systems.map(s => s.x * MAP_SCALE), ys = map.layout.systems.map(s => s.y * MAP_SCALE);
  // Leave the toolbar's height free at the top, so it never covers a system (audit 2).
  const tools = $('#mapStage .maptools');
  const pad = 90, top = Math.max(50, tools ? tools.offsetTop + tools.offsetHeight + 6 : 0);
  const x0 = Math.min(...xs) - pad, x1 = Math.max(...xs) + pad, y0 = Math.min(...ys) - pad, y1 = Math.max(...ys) + pad;
  const k = Math.min(r.width / (x1 - x0), (r.height - top) / (y1 - y0));
  setView(k, (r.width - (x1 - x0) * k) / 2 - x0 * k, top + (r.height - top - (y1 - y0) * k) / 2 - y0 * k, animate);
  map.moved = false;
}
function zoomAt(factor, px, py) {
  const k = mapZoom(map.view.k * factor), f = k / map.view.k;
  setView(k, px - (px - map.view.x) * f, py - (py - map.view.y) * f);
  map.moved = true;
}
// The system within 24 screen pixels of a tap (a finger is wider than a zoomed-out box).
function nearSystem(p) {
  if (!map.layout || !map.nodes) return null;
  const {k, x, y} = map.view, mx = (p[0] - x) / k, my = (p[1] - y) / k;
  let best = null, bestD = 24;
  for (const s of map.layout.systems) {
    const node = map.nodes[s.name];
    if (!node) continue;
    const dx = Math.max(0, Math.abs(mx - s.x * MAP_SCALE) - node.w / 2) * k;
    const dy = Math.max(0, Math.abs(my - s.y * MAP_SCALE) - node.h / 2) * k;
    const d = Math.hypot(dx, dy);
    if (d <= bestD) { best = s.name; bestD = d; }
  }
  return best;
}
function zoomCentre(factor) { const r = stageSize(); zoomAt(factor, r.width / 2, r.height / 2); }
(() => {
  const stage = $('#mapStage'), pointers = new Map();
  let start = null, pinch = null;
  const local = e => { const r = stage.getBoundingClientRect(), z = r.width / stage.clientWidth || 1; return [(e.clientX - r.left) / z, (e.clientY - r.top) / z]; };
  stage.addEventListener('pointerdown', e => {
    if (e.target.closest('.maptools') || e.button > 0) return;
    stage.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId, local(e));
    if (pointers.size === 1) {
      start = {p: local(e), view: {...map.view}, sys: e.target.closest('.sysg'), moved: false, target: e.target, x: e.clientX, y: e.clientY};
      // A long press opens the ping or gate menu on every phone: iPhones never send the
      // right-click event for it (audit 2).
      if (e.pointerType !== 'mouse') {
        const held = start;
        held.timer = setTimeout(() => {
          if (start !== held || held.moved || pointers.size !== 1) return;
          held.menu = true;
          held.target.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: held.x, clientY: held.y}));
          if (navigator.vibrate) try { navigator.vibrate(15); } catch (err) { /* not allowed */ }
        }, 500);
      }
    }
    if (pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      pinch = {d: Math.hypot(a[0] - b[0], a[1] - b[1]), view: {...map.view}, m: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]};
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
      setView(k, m[0] - (pinch.m[0] - pinch.view.x) * f, m[1] - (pinch.m[1] - pinch.view.y) * f);
      map.moved = true;
    } else if (start) {
      const [x, y] = local(e), dx = x - start.p[0], dy = y - start.p[1];
      if (!start.moved && Math.hypot(dx, dy) < 8) return;
      start.moved = true; clearTimeout(start.timer); stage.classList.add('drag');
      setView(start.view.k, start.view.x + dx, start.view.y + dy);
      map.moved = true;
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
        const near = !start.sys && !mark && e.pointerType !== 'mouse' ? nearSystem(start.p) : null;
        if (mark) openPingMenu(mark.dataset.sys, e.clientX, e.clientY, mark.dataset.gate);
        else if (near) selectSystem(near, window.innerWidth <= 860);
        else selectSystem(start.sys ? start.sys.dataset.sys : null, !!start.sys && window.innerWidth <= 860);
      }
      start = null;
    } else if (pointers.size === 1) {
      const p = [...pointers.values()][0];
      start = {p, view: {...map.view}, sys: null, moved: true};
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
    zoomAt(Math.pow(1.0018, -e.deltaY * (e.deltaMode === 1 ? 30 : 1)), x, y);
  }, {passive: false});
  stage.addEventListener('dblclick', e => { if (!e.target.closest('.maptools')) { const [x, y] = local(e); zoomAt(1.6, x, y); } });
  new ResizeObserver(() => { if (tab === 'map' && !map.moved) fitMap(false); }).observe(stage);
})();
$('#mapIn').onclick = () => zoomCentre(1.3);
$('#mapOut').onclick = () => zoomCentre(1 / 1.3);
$('#mapFit').onclick = () => fitMap(true);
$('#mapLabels').onclick = () => { map.labels = !map.labels; saveMapPrefs(); $('#mapLabels').classList.toggle('on', map.labels); drawNotes(); };
$('#mapLabels').classList.toggle('on', map.labels);
function applyMapSide() { $('#mapWrap').classList.toggle('noside', !map.side && !(typeof mwFloat === 'function' && mwFloat())); $('#mapSideBtn').classList.toggle('on', map.side); }
$('#mapSideBtn').onclick = () => { map.side = !map.side; saveMapPrefs(); applyMapSide(); };
applyMapSide();
$('#mapWindow').onclick = () => window.open(location.origin + '/#map', 'pochvenMap', 'popup,width=1500,height=900');
function toggleMapFull() {
  const wrap = $('#mapWrap');
  if (document.fullscreenElement) { document.exitFullscreen(); return; }
  if (wrap.classList.contains('full')) { wrap.classList.remove('full'); }
  else if (wrap.requestFullscreen) wrap.requestFullscreen().catch(() => wrap.classList.add('full'));
  else wrap.classList.add('full');
  setTimeout(() => updateFullButton(), 50);
}
function updateFullButton() {
  const on = !!document.fullscreenElement || $('#mapWrap').classList.contains('full');
  $('#mapFull').textContent = on ? 'Exit full screen' : 'Full screen';
  $('#mapFull').classList.toggle('on', on);
}
$('#mapFull').onclick = toggleMapFull;

// Page size, side panel width and chat height: each viewer sets them for this browser.
const UI_KEY = 'wabotUi';
const UI = (() => { try { return JSON.parse(localStorage.getItem(UI_KEY)) || {}; } catch (e) { return {}; } })();
function saveUi() { try { localStorage.setItem(UI_KEY, JSON.stringify(UI)); } catch (e) { /* private window */ } }
function applyUi() {
  const scale = Math.min(1.6, Math.max(0.7, UI.scale || 1));
  document.documentElement.style.zoom = scale === 1 ? '' : String(scale);
  $('#uiReset').textContent = Math.round(scale * 100) + '%';
  if (UI.side) $('#mapWrap').style.setProperty('--side', UI.side + 'px');
  if (UI.chat) document.documentElement.style.setProperty('--chat-h', UI.chat + 'px');
}
function uiScale(step) { UI.scale = step ? Math.round(Math.min(1.6, Math.max(0.7, (UI.scale || 1) + step)) * 10) / 10 : 1; saveUi(); applyUi(); sizeMapToPage(); }
$('#uiSmaller').onclick = () => uiScale(-0.1);
$('#uiBigger').onclick = () => uiScale(0.1);
$('#uiReset').onclick = () => uiScale(0);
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

// Windows on the map (like Wanderer): they float over the map, are dragged by their bar (and snap
// to the edges and to each other), resized from the corner, folded or hidden; or they sit docked in
// the side panel as before. Each viewer's layout is kept in this browser.
const MW_NAMES = {sys: 'System', chat: 'Map chat', notes: "What's happening"};
const MW_DEFAULT = {sys: {x: 10, w: 360, h: 330}, notes: {x: 10, below: 'sys', w: 360, h: 260}, chat: {r: 10, w: 390, h: 560}};
const mwOf = w => $(`#mapWrap .mw[data-w="${w}"]`);
// Floating windows cover the map on a narrow screen: there they are the person's own choice.
const mwFloat = () => window.innerWidth > 860 && (UI.float === true || (UI.float !== false && window.innerWidth > 1300));
function mwState(w) { UI.widgets = UI.widgets || {}; return (UI.widgets[w] = UI.widgets[w] || {}); }
function mwAvailable(w) { return w === 'chat' ? roomAllowed('map') : w === 'notes' ? !map.hidden : true; }
const mwTop0 = () => { const t = $('#mapStage .maptools'); return t.offsetTop + t.offsetHeight + 8; };
let mwZ = 4, mwPlacing = false, mwPlaced = null, mwWrapW = 0, mwWrapH = 0;
function mwPlace(w) {
  const box = mwOf(w), st = mwState(w), d = MW_DEFAULT[w], wrap = $('#mapWrap');
  const W = wrap.clientWidth, H = wrap.clientHeight;
  if (!W || !H) return;
  const width = Math.max(300, Math.min(st.w || d.w, W - 20));
  let y = st.y;
  if (y == null) y = d.below && mwOf(d.below).offsetParent ? mwOf(d.below).offsetTop + mwOf(d.below).offsetHeight + 6 : mwTop0();
  let x = st.x ?? (d.r != null ? W - width - d.r : d.x);
  x = Math.max(0, Math.min(x, W - 80)); y = Math.max(0, Math.min(y, H - 34));
  const height = Math.max(120, Math.min(st.h || d.h, H - y - 6));
  Object.assign(box.style, {left: x + 'px', top: y + 'px', width: width + 'px', height: height + 'px'});
}
function applyWidgets() {
  const float = mwFloat(), wrap = $('#mapWrap');
  mwPlacing = true;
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
  // Placed in order, so a window that sits below another by default finds it already placed.
  if (float) for (const w of ['sys', 'chat', 'notes']) mwPlace(w);
  else for (const box of $$('#mapWrap .mw')) box.removeAttribute('style');
  if (float) wrap.classList.remove('noside'); else applyMapSide();
  clearTimeout(mwPlaced); mwPlaced = setTimeout(() => { mwPlacing = false; }, 250);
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
for (const box of $$('#mapWrap .mw')) {
  const w = box.dataset.w, bar = box.querySelector('.mwbar');
  const fold = el('button', {type: 'button', class: 'mwmin', title: 'Fold', text: '–'});
  const hide = el('button', {type: 'button', class: 'mwx', title: 'Hide (show it again under Windows)', text: '×'});
  bar.textContent = '';
  bar.append(el('span', {class: 't'}, el('span', {text: MW_NAMES[w]}), w === 'notes' ? el('span', {class: 'n', id: 'mapCountBar'}) : ''), fold, hide);
  fold.onclick = () => { const st = mwState(w); st.min = !st.min; saveUi(); applyWidgets(); };
  hide.onclick = () => { mwState(w).off = true; saveUi(); applyWidgets(); };
  bar.addEventListener('dblclick', e => { if (!e.target.closest('button')) fold.onclick(); });
  box.addEventListener('pointerdown', () => { if (mwFloat()) box.style.zIndex = String(++mwZ); }, true);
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
    if (mwPlacing || !mwFloat() || box.classList.contains('min') || !box.offsetWidth || !box.style.width) return;
    Object.assign(mwState(w), {w: Math.round(parseFloat(box.style.width)), h: Math.round(parseFloat(box.style.height))});
    clearTimeout(saveSoon); saveSoon = setTimeout(saveUi, 300);
  }).observe(box);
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
let mwResize = null;
new ResizeObserver(() => {
  const wrap = $('#mapWrap');
  if (wrap.clientWidth === mwWrapW && wrap.clientHeight === mwWrapH) return;
  mwWrapW = wrap.clientWidth; mwWrapH = wrap.clientHeight;
  clearTimeout(mwResize); mwResize = setTimeout(applyWidgets, 60);
}).observe($('#mapWrap'));
window.addEventListener('resize', () => { clearTimeout(mwResize); mwResize = setTimeout(applyWidgets, 150); });
// The map takes the whole window under the menu: its height is the window's, in CSS pixels
// (the page size setting zooms everything), minus the menu bar.
function sizeMapToPage() {
  const zoom = parseFloat(document.documentElement.style.zoom) || 1, head = $('header');
  const headH = head ? head.offsetHeight : 0, dockH = $('#dock') ? $('#dock').offsetHeight : 0;
  document.documentElement.style.setProperty('--head-h', headH * zoom + 'px');
  document.documentElement.style.setProperty('--map-h', Math.max(360, Math.floor(innerHeight / zoom - headH - dockH)) + 'px');
}
if ($('header')) new ResizeObserver(sizeMapToPage).observe($('header'));
window.addEventListener('resize', sizeMapToPage);
applyUi();
sizeMapToPage();
applyWidgets();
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
  else if (e.key === 'Escape') { if ($('#mapWrap').classList.contains('full')) { $('#mapWrap').classList.remove('full'); updateFullButton(); } else selectSystem(null); }
  else return;
  e.preventDefault();
});

// Back from the background: the tables are fresh at once, not after the next 5 s step.
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && me) { refreshStatus(); refreshTab(); }
});
