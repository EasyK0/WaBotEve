import { $, $$, me, tab, tr } from '/core/i18n.js';
import { el, viewApi } from '/core/dom.js';
import { canSee } from '/core/roles.js';
import { learnMine } from '/core/player-status.js';
import { restoreDraft } from '/core/status.js';
import { showNote, sounds } from '/tabs/chat/sounds.js';
import { PINGS, noticeAnswers, pingLine } from '/tabs/chat/pings.js';
import { dropPhoto, renderChat, setChatMode } from '/tabs/chat/chat-view.js';
import { map } from '/tabs/map/map.js';
export {
  CHAT_SEEN_KEY, avatarImg, chat, renderOnline, roomAllowed, roomApi, roomKey, roomTab, storeGet
};

// Chat on Live: kept on the server, so it survives a refresh. It is also checked on other
// tabs, so the Live tab shows how many messages are new (and "@" when someone wrote your name).
// Two rooms share this one chat box (2026-12-01): "live" on the Live tab and "map" on the
// Map tab, with intel pings. The box moves to the tab that is open; both rooms are checked.
// One Chat, `chat`, keeps what the chat files share; each file keeps what only it uses.
class Chat {
  constructor() {
    this.room = 'live';  // the room the box shows
    this.rooms = {live: {version: null, data: null}, map: {version: null, data: null}};
    this.data = null;  // the shown room's last answer
    this.sending = false;
    this.mode = null;  // {kind: reply|edit, message}, set by setChatMode
    this.follow = true;  // the list stays at the newest message
    this.myName = '';  // my name in the chat, from my own messages
    this.answersSeen = null;  // answers to my pings, already noticed
    this.pushOn = false;  // this browser gets push notifications
    this.pushChecked = false;  // ... checked once for this login
    this.baseTitle = '';
  }
  init() { this.baseTitle = document.title; }
  reset() { for (const st of Object.values(this.rooms)) { st.version = null; st.data = null; } this.data = null; this.answersSeen = null; }
  setRoom(room) {
    if (room === this.room || !roomAllowed(room)) return;
    this.room = room;
    (room === 'map' ? $('#mapChatSlot') : $('#liveChatSlot')).append($('#chatCard'));
    $('#chatTitle').textContent = room === 'map' ? 'Map chat · intel and pings' : 'Chat · everyone on Live';
    $('#chatPingOpen').classList.toggle('hidden', room !== 'map');
    $('#chatPings').classList.add('hidden'); $('#chatPingOpen').classList.remove('on');
    setChatMode(null); dropPhoto(); $('#chatText').value = '';
    restoreDraft();
    this.data = this.rooms[room].data;
    if (this.data) renderChat(this.data); else { $('#chatList').textContent = ''; $('#chatOnline').classList.add('hidden'); }
  }
  async refresh(force) {
    await Promise.all(['live', 'map'].filter(roomAllowed).map(room => this.poll(room, force && room === this.room)));
    this.updateUnread();
  }
  async poll(room, force) {
    const st = this.rooms[room];
    // One question per room at a time: a slow answer (over 5 s) and the next round asking
    // the same "since" brought the same messages and rang their pings twice (2.9.3).
    if (st.busy && !force) return;
    st.busy = true;
    try { await this.pollOnce(room, st, force); } finally { st.busy = false; }
  }
  async pollOnce(room, st, force) {
    const here = room === this.room && tab === roomTab(room) && !document.hidden ? '&live=1' : '';
    const seen = document.hidden ? '' : '&seen=1';
    const was = me.status;
    const data = await viewApi(roomApi(room) + '?' + (st.version !== null && !force ? 'since=' + st.version : '') + here + seen);
    learnMine(data.mine, was);  // Do Not Disturb set in another window silences this one too
    if (room === this.room && data.online) renderOnline(data.online, data.online_avatars);
    if (data.same) return;
    if (room === this.room) { renderChat(data); return; }
    st.version = data.version; st.data = data;
    this.pingMentions(room);
    if (room === 'map') { map.drawPings(); noticeAnswers(data); }
  }
  // The map's chat can sit behind another tab of its window, the window can be folded or
  // closed and an open picker takes the place of the list: then nothing of it is read.
  inSight() { return $('#chatList').offsetParent !== null; }
  seenId(room) { return storeGet(roomKey(CHAT_SEEN_KEY, room)); }
  markSeen() {
    const below = $('#chatNewBelow');
    if (!this.data || tab !== roomTab(this.room) || document.hidden || !this.inSight()) { below.classList.add('hidden'); return; }
    const last = this.data.messages.reduce((a, m) => Math.max(a, m.id), 0);
    const seen = storeGet(roomKey(CHAT_SEEN_KEY, this.room));
    if (!this.follow) {
      // Reading older messages: what came in below is not read yet (audit 3, M4).
      const fresh = this.data.messages.filter(m => m.id > seen && !m.mine).length;
      // Always there while scrolled up (1.26.2): one click goes back to the newest message.
      below.classList.remove('hidden');
      below.textContent = tr(fresh ? fresh + ' new below ↓' : 'Jump to the newest ↓');
      return;
    }
    below.classList.add('hidden');
    if (last > seen) storeSet(roomKey(CHAT_SEEN_KEY, this.room), last);
  }
  updateUnread() {
    this.markSeen();
    let total = 0;
    for (const room of ['live', 'map']) {
      const data = this.rooms[room].data;
      // A new device starts with everything read, not "150 new".
      if (data && roomAllowed(room) && !storeGet(roomKey(CHAT_SEEN_KEY, room))) storeSet(roomKey(CHAT_SEEN_KEY, room), data.messages.reduce((a, m) => Math.max(a, m.id), 0) || 1);
      const seen = storeGet(roomKey(CHAT_SEEN_KEY, room));
      const fresh = data && roomAllowed(room) ? data.messages.filter(m => m.id > seen && !m.mine) : [];
      const atMe = fresh.some(m => m.mentions_me || loudPing(m.ping));
      total += fresh.length;
      // The tile, the top bar and the phone bar all carry the count.
      for (const button of [...$$('button[data-tab=' + roomTab(room) + ']'), ...(room === 'map' ? $$('#mapPanes [data-pane=chat]') : [])]) {
        let badge = button.querySelector('.badge');
        if (!fresh.length) { if (badge) badge.remove(); continue; }
        if (!badge) { badge = el('span', {class: 'badge', translate: 'no'}); button.append(badge); }
        badge.className = 'badge' + (atMe ? ' at' : '');
        badge.textContent = (atMe ? (room === 'map' ? '! ' : '@ ') : '') + fresh.length;
      }
    }
    document.title = total ? '(' + total + ') ' + this.baseTitle : this.baseTitle;
    const home = $('#homeLogo'), dot = home.querySelector('.badge');
    if (dot) dot.remove();
    if (total) home.append(el('span', {class: 'badge', translate: 'no', text: total}));
  }
  // "@name" in a message: the person named gets it highlighted, a short sound and, if they
  // allowed it, a browser notification.
  // Intel pings on the map also reach everyone who has the map, in their own language.
  pingMentions(room = this.room) {
    const data = this.rooms[room].data;
    if (!data) return;
    const key = roomKey(CHAT_PINGED_KEY, room), pinged = storeGet(key);
    const news = data.messages.filter(m => !m.mine && m.id > pinged);
    const last = data.messages.reduce((a, m) => Math.max(a, m.id), 0);
    if (!pinged) { storeSet(key, last || 1); return; }  // first visit: no old pings
    if (last > pinged) storeSet(key, last);
    if (!news.length) return;
    const S = sounds.settings();
    const lastOf = test => news.filter(test).pop();
    const alarmed = lastOf(x => x.ping && ALARM_PINGS.has(x.ping.kind)), named = lastOf(x => x.mentions_me);
    const pinged2 = lastOf(x => x.ping);
    if (alarmed && S.alarm) sounds.alarm();
    else if (named && S.at) sounds.chime();
    else if (pinged2 && S.red) sounds.beep(loudPing(pinged2.ping) ? 3 : 1);
    else if (S.all) sounds.softTick();
    const m = alarmed || named || pinged2;
    if (!m) return;
    // With push on, a hidden page leaves the notification to the push (no double alarm).
    if (window.Notification && Notification.permission === 'granted' && (document.hidden || tab !== roomTab(room)) && !(this.pushOn && document.hidden)) {
      const title = m.ping ? pingLine(m.ping) : tr('{0} wrote to you').replace('{0}', m.name);
      const loud = !!(m.ping && ALARM_PINGS.has(m.ping.kind));
      showNote(title, {body: m.ping ? m.name + (m.text ? ': ' + m.text : '') : (m.text || tr('Photo')),
        tag: m.ping ? 'wabot-' + m.ping.kind + '-' + (m.ping.system || 'all') + (m.ping.gate ? '-' + m.ping.gate : '') : 'wabot-' + room + '-' + m.id,
        icon: '/favicon.svg', renotify: false, requireInteraction: loud,
        data: {url: room === 'map' ? '/#map' : '/'}});
    }
  }
}
const chat = new Chat();

const CHAT_SEEN_KEY = 'wabotChatSeen', CHAT_PINGED_KEY = 'wabotChatPinged';
const roomKey = (key, room) => room === 'map' ? key + 'Map' : key;
const roomApi = room => room === 'map' ? '/api/map-chat' : '/api/chat';
const roomTab = room => room === 'map' ? 'map' : 'live';
function roomAllowed(room) { return !!me && (room === 'map' ? canSee('map') && canSee('mapnotes') : canSee('live')); }
// Per account, so two logins in one browser do not share what was read.
function storeGet(key) { try { return Number(localStorage.getItem(key + ':' + me.username)) || 0; } catch { return 0; } }
function storeSet(key, value) { try { localStorage.setItem(key + ':' + me.username, String(value)); } catch { /* private window */ } }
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
const loudPing = ping => !!(ping && PINGS[ping.kind] && PINGS[ping.kind].sev === 'red');
// Fight and help pings ring like an alarm and also reach a minimized or closed page (push).
const ALARM_PINGS = new Set(['fight', 'help', 'tackled', 'reinforce']);
