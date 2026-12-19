import { $, I18N, clockSkew, guild, previewRole } from '/core/i18n.js';
import { showLogin } from '/core/login.js';
import { control } from '/core/status.js';
export {
  api, clearNotice, countdown, dateLang, dateOnly, el, hm, initDom, isStale, isk, notice, now, pad, q, qp,
  stamp, viewApi, viewChanged, when
};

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
function viewChanged() { viewGen++; }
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

const pad = n => String(n).padStart(2, '0');
// Every time on the page is EVE time (UTC), with month names in the page language, never the
// browser's (a Polish browser showed "18 gru" on the English page).
function hm(ts) { if (!ts) return '–'; const d = new Date(ts * 1000); return pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes()); }
const dateLang = () => ({zh: 'zh-CN', ru: 'ru-RU'})[I18N.lang] || 'en-GB';
const day = (ts, year) => new Date(ts * 1000).toLocaleDateString(dateLang(), {day: 'numeric', month: 'short', timeZone: 'UTC', ...(year ? {year: 'numeric'} : {})});
const ymd = ts => new Date(ts * 1000).toISOString().slice(0, 10);
function when(ts) {
  if (!ts) return '–';
  return ymd(ts) === ymd(now()) ? hm(ts) : day(ts) + ' ' + hm(ts);
}
// A full stamp with the year, for things that can be months away (invites, checks).
const stamp = ts => ts ? day(ts, true) + ' ' + hm(ts) : '–';
const dateOnly = ts => ts ? day(ts, true) : '–';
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

function initDom() {
  $('#notice').addEventListener('click', () => { if ($('#notice').classList.contains('float')) clearNotice(); });
}
