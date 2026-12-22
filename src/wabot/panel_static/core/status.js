import { $, $$, me, tr } from '/core/i18n.js';
import { api, notice } from '/core/dom.js';
import { learnMine } from '/core/player-status.js';
import { chat } from '/tabs/chat/chat.js';
export { control, initStatus, refreshStatus, reloadPage, restoreDraft };

// Bot status ----------------------------------------------------------------

const STATES = {active: ['ok', 'Bot online'], activating: ['warn', 'Bot starting'], deactivating: ['warn', 'Bot stopping'],
  inactive: ['bad', 'Bot offline'], failed: ['bad', 'Bot crashed'], reloading: ['warn', 'Bot reloading']};

// After an update on the server every open page reloads itself (2026-12-02): it waits
// while someone is typing, says so once (audit 2), and keeps an unsent chat message: it is
// saved before the reload and put back afterwards, also when the page reloads while hidden.
// The build this page came with is written into it by the server.
let pageBuild = '__PAGE_BUILD__', pageOutdated = false, reloadNoticed = false;
const DRAFT_KEY = 'wabot-draft';
function saveDraft() {
  const text = $('#chatText').value;
  try {
    if (text.trim() && chat.room) sessionStorage.setItem(DRAFT_KEY, JSON.stringify({room: chat.room, text, user: me && me.username}));
    else sessionStorage.removeItem(DRAFT_KEY);
  } catch { /* private mode: nothing kept */ }
}
let pendingDraft = null;
function restoreDraft() {
  if (!pendingDraft || !me || pendingDraft.user !== me.username || pendingDraft.room !== chat.room) return;
  if (!$('#chatText').value) $('#chatText').value = String(pendingDraft.text);
  pendingDraft = null;
}
function busyTyping() {
  const a = document.activeElement;
  if (a && /^(INPUT|TEXTAREA)$/.test(a.tagName) && a.type !== 'checkbox' && a.value && a.id !== 'chatText') return true;
  // A password typed in: its form is half filled in, wherever the cursor is now.
  if ($$('input[type=password]').some(i => i.value && i.offsetParent)) return true;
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
// The same for a new role: at once, or when nobody is typing any more.
function reloadPage() { pageOutdated = true; reloadWhenFree(); }
async function refreshStatus() {
  const was = me && me.status;
  try {
    const s = await api('/api/status');
    learnMine(s.mine, was);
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
    botState = s.state; botPending = s.pending && !s.pending_stale ? s.pending : null;
    controlButtons();
  } catch { /* the next refresh tries again */ }
}

// Start/Restart/Stop (tester report 2026-12-21): all off while a request is on its way or
// waits on the server (a stale one may be replaced), Start off while the bot runs.
let botState = null, botPending = null, controlBusy = false;
function controlButtons() {
  $$('[data-action]').forEach(b => {
    b.disabled = controlBusy || !!botPending || (b.dataset.action === 'start' && (botState === 'active' || botState === 'activating'));
  });
}
async function control(action) {
  if (controlBusy) return;
  if (action === 'stop' && !confirm('Stop the bot? Buttons and reminders stop working until you start it again.')) return;
  if (action === 'restart' && !confirm('Restart the bot? It is offline for a few seconds; buttons and reminders pause meanwhile.')) return;
  controlBusy = true; controlButtons();
  try {
    await api('/api/control', {method: 'POST', body: {action}});
    notice({start: 'Start requested.', stop: 'Stop requested.', restart: 'Restart requested. The bot is back in a few seconds.'}[action]);
    botPending = action;
    setTimeout(refreshStatus, 1500);
  } catch (e) { notice(e.message, 'error'); }
  finally { controlBusy = false; controlButtons(); }
}

function initStatus() {
  if (pageBuild.startsWith('__')) pageBuild = null;
  try { pendingDraft = JSON.parse(sessionStorage.getItem(DRAFT_KEY) || 'null'); sessionStorage.removeItem(DRAFT_KEY); } catch { pendingDraft = null; }
  document.addEventListener('visibilitychange', () => { if (document.hidden) reloadWhenFree(); });
  $$('[data-action]').forEach(b => b.onclick = () => control(b.dataset.action));
}
