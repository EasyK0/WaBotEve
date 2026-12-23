import { el } from '/core/dom.js';
import { canSee, openTab } from '/core/roles.js';
import { map } from '/tabs/map/map.js';
export {
  $, $$, I18N, LANGS, NAMES, ROLE_CHOICES, ROLE_TABS, SYSNAMES, SYSTEMS, TAB_NAMES, THEME_KEY,
  applyTheme, clockSkew, guild, i18nReady, initI18n, live, me, previewRole, realAdmin, roles,
  setClockSkew, setGuild, setLive, setMe, setPreviewRole, setRealAdmin, setRoles, setTab, sysName,
  tab, tr, useLang, withSystemNames
};

// Page languages (2026-12-01). The page is written in English; for 中文 and Русский the
// words are swapped in from /i18n/<lang>.json while the page draws them. What people write
// (chat, names, notes, forum posts) carries translate="no" and is never changed.
// Light or dark look, kept in this browser; dark until someone picks light.
const THEME_KEY = 'wabot.theme';
function applyTheme() {
  let light = false;
  try { light = localStorage.getItem(THEME_KEY) === 'light'; } catch { /* private window */ }
  document.documentElement.classList.toggle('light', light);
  const button = document.getElementById('themeBtn');
  if (button) button.textContent = light ? '☾' : '☀';
}
const LANGS = {en: 'English', zh: '中文', ru: 'Русский'};
const I18N = {lang: 'en', exact: new Map(), patterns: [], observer: null, loading: false};
const I18N_ATTRS = ['placeholder', 'title', 'aria-label', 'label', 'alt'];
const I18N_INLINE = new Set(['B', 'STRONG', 'I', 'EM', 'SPAN', 'A', 'CODE', 'BR', 'KBD', 'SMALL']);
const LANG_KEY = 'wabotLang';
const I18N_BUILD = '__PAGE_BUILD__';  // the server writes the page build here (audit 3)
function storedLang() { try { return localStorage.getItem(LANG_KEY) || ''; } catch { return ''; } }
function rememberLang(lang) { try { localStorage.setItem(LANG_KEY, lang); } catch { /* private window */ } }
function guessLang() {
  const link = location.hash.match(/(?:^#|&)lang=(en|zh|ru)\b/);  // invite links carry the code's language
  if (link) {
    // Read once and taken out of the address (audit 3, M3): left there it beat the account's
    // own language after every reload, and the page reloaded itself without end.
    const rest = location.hash.slice(1).split('&').filter(p => !/^lang=/.test(p)).join('&');
    try { history.replaceState(null, '', location.pathname + location.search + (rest ? '#' + rest : '')); } catch { /* old browser */ }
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
      // "<i>icon</i>Sites, last 7 days" is not "{0} days": English words next to an element
      // inside a {0} would stay English. Then each part is translated by itself.
      if (m.slice(1).some(v => /<\w/.test(v) && /[A-Za-z]/.test(v.replace(/<(\w+)[^>]*>[^<]*<\/\1>|<br>/g, '')))) continue;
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
  // The public EVE apps page is built on the server: it gets the language in its address.
  for (const link of document.querySelectorAll('a[href="/apps"]')) link.href = '/apps?lang=' + lang;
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
  try { if (sessionStorage.getItem(key) === mark) return; sessionStorage.setItem(key, mark); } catch { /* private window */ }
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
let i18nReady = null;  // set by initI18n: settled once the page language's words are in
// System and Krai names as the EVE client shows them in each language ({lang: {English: local}}).
// Everyone loads all of them: a Chinese name in the chat becomes the English one for English readers.
const SYSNAMES = {names: {}, alias: new Map(), re: null};
const sysName = name => (SYSNAMES.names[I18N.lang] || {})[name] || name;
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
    ref.onclick = ev => { ev.stopPropagation(); if (canSee('map')) { if (tab !== 'map') openTab('map'); map.selectSystem(en, true); } };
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
const ROLE_RIGHTS = ['roster', 'nolink', 'mapnotes', 'users', 'bug', 'approved', 'fc'], ROLE_CHOICES = [...ROLE_TABS, ...ROLE_RIGHTS];
const TAB_NAMES = {live: 'Live', map: 'Map', ranking: 'Ranking', history: 'History', kills: 'Killboard', list762: '7.62 list', intel: 'Statistics', market: 'Market', roster: 'Edit 7.62 list', nolink: 'Site buttons without Discord', mapnotes: 'Map notes, chat and pings', users: 'Moderator: accounts and roles', bug: 'Mark a site bugged', approved: 'Other players on the map', fc: 'Every player on the map, and Activity'};
let previewRole = null, realAdmin = false, roles = null;
let me = null, guild = null, tab = 'home', live = null, clockSkew = 0;
// Other files change these through the setters: an imported name cannot be assigned.
function setPreviewRole(value) { previewRole = value; }
function setRealAdmin(value) { realAdmin = value; }
function setRoles(value) { roles = value; }
function setMe(value) { me = value; }
function setGuild(value) { guild = value; }
function setTab(value) { tab = value; }
function setLive(value) { live = value; }
function setClockSkew(value) { clockSkew = value; }

// Start-up (main.js): the look, the language and the system names, before anything is drawn.
function initI18n() {
  applyTheme();
  // The sidebar shows only icons on narrow windows and on the map: the name is the tooltip.
  for (const b of document.querySelectorAll('#topnav button, #topnav a')) b.title = b.lastChild.textContent.trim();
  const nativeConfirm = window.confirm.bind(window), nativePrompt = window.prompt.bind(window);
  window.confirm = message => nativeConfirm(tr(message));
  window.prompt = (message, value) => nativePrompt(tr(message), value);
  i18nReady = loadLang(guessLang()).catch(() => {});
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
    map.onSystemNames();
  }).catch(() => {});
}
