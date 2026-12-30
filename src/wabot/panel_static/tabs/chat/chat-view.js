import { $, $$, me, previewRole, tr } from '/core/i18n.js';
import { api, el, hm, isStale, notice, send, stamp, when } from '/core/dom.js';
import { avatarImg, chat, renderOnline, roomApi } from '/tabs/chat/chat.js';
import {
  answersView, bodyWithMentions, noticeAnswers, pingLine, pingView, renderBell
} from '/tabs/chat/pings.js';
import { map, svgEl } from '/tabs/map/map.js';
import { tabs } from '/core/tabs.js';
export { chatAnswer, chatCall, clearSent, dropPhoto, initChatView, placeChat, renderChat, setChatMode };

// A chat answer goes to the room it was asked from: when the person moved to the other room
// in the meantime, it is only kept for that room (audit 4, C-1). True when it was drawn.
function chatAnswer(room, data) {
  if (room === chat.room) { renderChat(data); return true; }
  if (chat.rooms[room]) { chat.rooms[room].data = data; chat.rooms[room].version = data.version; }
  return false;
}
async function chatCall(path, method, body, room = chat.room) {
  try { chatAnswer(room, await api(path, {method, body})); } catch (e) { notice(e.message, 'error'); }
}
// After sending: what was typed in the meantime stays in the box.
function clearSent(sent) {
  const input = $('#chatText');
  if (input.value.startsWith(sent)) input.value = input.value.slice(sent.length).trimStart();
}
const SAME_WRITER_SECONDS = 7 * 60;
function sameWriter(a, b) {
  return !!a && a.name === b.name && a.avatar === b.avatar && !a.discord === !b.discord && !a.ping && !b.ping && !a.kill && !b.kill && !b.reply
    && b.at - a.at < SAME_WRITER_SECONDS && Math.floor(a.at / 86400) === Math.floor(b.at / 86400);
}

function setChatMode(mode) {  // {kind: reply|edit, message} or null
  chat.mode = mode;
  const bar = $('#chatBar'), input = $('#chatText');
  bar.classList.toggle('hidden', !mode);
  if (!mode) { chatCount(); return; }
  const m = mode.message;
  $('#chatBarText').textContent = mode.kind === 'edit' ? tr('Editing your message') : tr('Replying to') + ' ' + m.name + ': ' + (m.text || (m.ping ? pingLine(m.ping) : tr('photo')));
  if (mode.kind === 'edit') input.value = m.text;
  chatCount(); input.focus();
}
// The 500 characters a message can have (2.9.3): nothing is cut off any more; from 450 on a
// counter shows how many are used, red above the limit, and Send says it is too long.
const CHAT_MAX = 500;
function chatCount() {
  const n = $('#chatText').value.length, box = $('#chatCount');
  box.classList.toggle('hidden', n < CHAT_MAX - 50);
  box.classList.toggle('over', n > CHAT_MAX);
  box.textContent = n + '/' + CHAT_MAX;
}
// Where the chat list stands when a tab is opened (2026-12-01): at the first message
// not read yet, under a "New messages" line, or at the bottom when everything is read.
let chatNewFrom = 0;
function placeChat(seen) {
  const list = $('#chatList'), data = chat.data;
  const firstNew = data && data.messages.find(m => m.id > seen && !m.mine);
  chatNewFrom = firstNew ? firstNew.id : 0;
  if (data) renderChat(data);
  // Always the newest message (1.26.4); unread ones keep their "New messages" line above.
  // For a few seconds the list holds on to the bottom while avatars and photos load.
  chat.follow = true; chatPin = Date.now() + 4000;
  const put = () => { list.scrollTop = list.scrollHeight; };
  requestAnimationFrame(put); setTimeout(() => { if (Date.now() < chatPin) put(); }, 300);
}
let chatPin = 0;  // until when the chat holds on to the bottom; any scrolling by hand ends it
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
  const room = chat.room;  // the buttons below act on this room, even after a switch
  chat.rooms[chat.room].version = data.version; chat.rooms[chat.room].data = data; chat.data = data;
  const list = $('#chatList');
  const first = !list.querySelector('.chatmsg');
  // A hidden list (other tab) has no size: keep what the person last did there.
  const shown = list.clientHeight > 0, before = list.scrollTop;
  const atBottom = shown ? list.scrollHeight - list.scrollTop - list.clientHeight < 40 : chat.follow;
  const opened = list.querySelector('.chatmsg.open');
  const openId = opened ? opened.dataset.id : null;
  const menuRow = $('.reactmenu') && $('.reactmenu').closest('.chatmsg');
  const menuId = menuRow ? menuRow.dataset.id : null;
  // The keyboard stays on the button it was on, in the same message.
  const held = list.contains(document.activeElement) ? document.activeElement : null, heldRow = held && held.closest('.chatmsg');
  const heldAt = heldRow ? [...heldRow.querySelectorAll('button')].indexOf(held) : -1;
  list.textContent = '';
  if (!data.messages.length) list.append(el('p', {class: 'empty', text: 'No messages yet. Say hello.'}));
  const mine = data.messages.find(m => m.mine); if (mine) chat.myName = mine.name;
  let prev = null;
  for (const m of data.messages) {
    // Like Discord (2.19.0): more messages of one person within 7 minutes stand under the
    // first one without the avatar and the name again. A reply, a ping, another day or the
    // "New messages" line starts with the name again.
    const cont = sameWriter(prev, m) && !(chatNewFrom && m.id === chatNewFrom);
    prev = m;
    const row = el('div', {class: 'chatmsg' + (cont ? ' cont' : '') + (m.mine ? ' mine' : '') + (m.mentions_me ? ' mention' : '') + (String(m.id) === openId ? ' open' : ''), 'data-id': String(m.id)});
    const head = el('div', {class: 'head'},
      el('b', {text: m.name, translate: 'no'}), m.crab ? crabBadge(m.crab) : null, m.discord ? el('span', {class: 'src', text: 'Discord'}) : null,
      el('time', {text: when(m.at), title: stamp(m.at) + ' EVE'}),
      m.edited ? el('span', {class: 'edited', text: '(edited)'}) : null);
    if (!cont) row.append(avatarImg(m.avatar), head);
    else {
      row.append(el('time', {class: 'conttime', text: hm(m.at), title: stamp(m.at) + ' EVE'}));
      if (m.edited) row.append(el('div', {class: 'head'}, el('span', {class: 'edited', text: '(edited)'})));
    }
    if (m.reply) {
      const quote = el('div', {class: 'quote', translate: 'no'}, document.createTextNode('↩ '),
        m.reply.gone ? document.createTextNode(tr('message removed')) : el('b', {text: m.reply.name}),
        document.createTextNode(m.reply.gone ? '' : ' ' + (m.reply.text || (m.reply.ping ? pingLine(m.reply.ping) : m.reply.image ? '📷 ' + tr('photo') : ''))));
      quote.onclick = () => { const target = list.querySelector('[data-id="' + m.reply.id + '"]'); if (target) { target.scrollIntoView({block: 'center', behavior: 'smooth'}); target.classList.add('flash'); setTimeout(() => target.classList.remove('flash'), 1300); } };
      row.append(quote);
    }
    if (m.kill) row.append(tabs.mapKills.mkChatCard?.(m.kill, m.text) || '');
    else if (m.ping) row.append(pingView(m.ping));
    if (m.ping && chat.room === 'map') { const a = answersView(m, data.muted); if (a) row.append(a); }
    if (m.text && !m.kill) row.append(...messageBody(m, room));
    else if (m.image_gone && !m.gif) row.append(el('div', {class: 'body gone', text: 'Photo removed after 30 days'}));
    const src = m.image || m.gif;  // a GIF from Klipy has no copy here
    if (src) {
      const img = el('img', {src, alt: 'Photo from ' + m.name, loading: 'lazy'});
      // A photo that loads or fails (its box shrinks) keeps the newest message in sight (2.9.3).
      img.onload = img.onerror = () => { if (stick || chat.follow) list.scrollTop = list.scrollHeight; };
      img.onclick = () => openPhoto(src);
      const pic = el('div', {class: 'pic'}, img);
      if (m.gif) { pic.classList.add('fav'); pic.append(tabs.gifs.gifStar?.({gif: m.gif, preview: m.gif}) || ''); tabs.gifs.loadFavs?.(); }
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
    if (data.translate && m.text && !m.ping && !m.kill) act('文A', 'Translate', () => translateMessage(m, room));
    if (m.can_delete) act('✕', m.mine ? 'Remove your message' : 'Remove this message', () => {
      if (confirm('Remove this message from the chat for everyone?')) chatCall(roomApi(room) + '/' + m.id, 'DELETE', undefined, room);
    });
    if (m.author) act(m.author_muted ? '🔊' : '🔇', (m.author_muted ? 'Let ' : 'Mute ') + m.name + (m.author_muted ? ' write again' : ' in the chat'), async () => {
      if (!m.author_muted && !confirm('Mute ' + m.name + '? They can still read the chat but not write.')) return;
      try { await api('/api/chat-mute/' + encodeURIComponent(m.author), {method: 'PUT', body: {muted: !m.author_muted}}); await chat.refresh(true); }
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
  if (heldAt >= 0) {
    const again = [...list.querySelectorAll('.chatmsg[data-id="' + heldRow.dataset.id + '"] button')];
    (again.find(b => b.textContent === held.textContent) || again[heldAt])?.focus({preventScroll: true});
  }
  if (stick) { list.scrollTop = list.scrollHeight; chat.follow = true; }
  else if (shown) list.scrollTop = before;  // rebuilding the list must not move what is being read
  // The message being edited was removed (by a moderator, or on Discord): the edit bar goes too.
  if (chat.mode && chat.mode.kind === 'edit' && !data.messages.some(m => m.id === chat.mode.message.id)) {
    $('#chatText').value = ''; setChatMode(null);
  }
  chatCount();
  $('#chatMuted').classList.toggle('hidden', !data.muted);
  for (const id of ['#chatText', '#chatSend', '#chatPhoto', '#chatGifOpen', '#chatEmojiOpen', '#chatPingOpen']) $(id).disabled = !!data.muted;
  if (data.online) renderOnline(data.online, data.online_avatars);
  chat.pingMentions(); chat.updateUnread(); renderBell();
  if (chat.room === 'map') { map.drawPings(); noticeAnswers(data); }
}
// The Translate button (2.5.0): the server asks DeepL once per message and language.
// What was translated stays in this page, also when the list is drawn again.
const translations = new Map();  // "room:id" -> {src, text, show} or {src, pending}
function messageBody(m, room) {
  const t = translations.get(room + ':' + m.id);
  if (!t || t.src !== m.text) return [bodyWithMentions(m.text)];
  const toggle = (label, show) => {
    const b = el('button', {type: 'button', class: 'link', text: label});
    b.onclick = ev => { ev.stopPropagation(); t.show = show; renderChat(chat.data); };
    return b;
  };
  if (t.pending) return [bodyWithMentions(m.text), el('div', {class: 'trnote', text: 'Translating…'})];
  if (!t.show) return [bodyWithMentions(m.text), el('div', {class: 'trnote'}, toggle('Show translation', true))];
  return [bodyWithMentions(t.text), el('div', {class: 'trnote'}, el('span', {text: 'Translated'}), document.createTextNode(' · '), toggle('Show original', false))];
}
async function translateMessage(m, room) {
  const key = room + ':' + m.id, known = translations.get(key);
  if (known && known.src === m.text) {
    if (!known.pending) { known.show = !known.show; renderChat(chat.data); }
    return;
  }
  translations.set(key, {src: m.text, pending: true});
  renderChat(chat.data);
  try {
    const done = await api(roomApi(room) + '/' + m.id + '/translate', {method: 'POST'});
    translations.set(key, {src: m.text, text: done.text, show: true});
  } catch (e) {
    translations.delete(key);
    notice(e.message, 'error');
  }
  if (room === chat.room) renderChat(chat.data);
}
// Which reactions this person uses most, kept in this browser per account.
const REACT_USE_KEY = 'wabotReactUse';
function reactionUse() { try { return JSON.parse(localStorage.getItem(REACT_USE_KEY + ':' + me.username)) || {}; } catch { return {}; } }
function useReaction(emoji) {
  const use = reactionUse(); use[emoji] = (use[emoji] || 0) + 1;
  try { localStorage.setItem(REACT_USE_KEY + ':' + me.username, JSON.stringify(use)); } catch { /* private window */ }
}
function topReactions(all) {
  const use = reactionUse();
  return [...all].map((e, i) => [e, use[e] || 0, i]).sort((a, b) => b[1] - a[1] || a[2] - b[2]).slice(0, 3).map(x => x[0]);
}
function closeReactMenu() { const open = $('.reactmenu'); if (!open) return null; const opener = open.opener; open.remove(); return opener; }
// Escape closes the menu or panel that is open in the chat, and nothing behind it.
const CHAT_PANELS = {'#chatEmoji': '#chatEmojiOpen', '#chatPings': '#chatPingOpen', '#chatGifs': '#chatGifOpen', '#chatSound': '#chatSoundOpen, #chatBell'};
function closePanel(e) {
  if (e.key !== 'Escape' || e.defaultPrevented) return;
  const menu = $('.reactmenu'), panel = !menu && Object.keys(CHAT_PANELS).find(id => $(id).offsetParent);
  if (!menu && !panel) return;
  // The keyboard goes back to the button, but not away from a message being written.
  const back = (menu || $(panel)).contains(document.activeElement);
  const buttons = menu ? [closeReactMenu()] : [...$$(CHAT_PANELS[panel])];
  if (panel) { $(panel).classList.add('hidden'); buttons.forEach(b => b.classList.remove('on')); }
  if (back) buttons.find(b => b.offsetParent)?.focus();
  e.preventDefault();
}
function openPhoto(src) {
  const box = el('div', {class: 'lightbox', role: 'dialog', 'aria-label': 'Photo'}, el('img', {src, alt: 'Photo'}));
  const close = () => { box.remove(); document.removeEventListener('keydown', esc, true); };
  // First in line: Escape closes the photo only, not what is under it.
  const esc = e => { if (e.key === 'Escape') { close(); e.preventDefault(); } };
  box.onclick = close; document.addEventListener('keydown', esc, true);
  document.body.append(box);
}

// Photos are made smaller in the browser, so the server only stores them.
const PHOTO_SIDE = 1600, PHOTO_MAX = 2 * 1024 * 1024;
let chatPhoto = null;
async function shrinkPhoto(file) {
  if (!file.type.startsWith('image/')) throw new Error('Only photos can be sent.');
  let bitmap;
  try { bitmap = await createImageBitmap(file); }
  catch (e) { throw new Error('This photo cannot be read. Try a JPEG or PNG.', {cause: e}); }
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
  input.value = input.value.slice(0, start) + text + input.value.slice(end);
  input.focus(); input.selectionStart = input.selectionEnd = start + text.length;
  chatCount();
}
function buildEmoji() {
  const box = $('#chatEmoji');
  for (const e of EMOJI) {
    const b = el('button', {type: 'button', text: e[0], title: ':' + emojiName(e) + ':', style: e[0] === 'o7' ? 'font-size:16px;font-weight:600;color:var(--amber)' : ''});
    b.onclick = () => insertAtCursor(e[0] === 'o7' ? 'o7 ' : e[0]);
    box.append(b);
  }
}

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
  input.value = input.value.slice(0, suggest.from) + add + input.value.slice(caret);
  input.selectionStart = input.selectionEnd = suggest.from + add.length;
  suggest.list = []; renderSuggest(); input.focus(); chatCount();
}

function initChatView() {
  $('#chatBarDrop').onclick = () => { if (chat.mode && chat.mode.kind === 'edit') $('#chatText').value = ''; setChatMode(null); };
  for (const ev of ['wheel', 'touchstart', 'mousedown', 'keydown']) $('#chatList').addEventListener(ev, () => { chatPin = 0; }, {passive: true});
  $('#chatList').addEventListener('scroll', () => {
    const list = $('#chatList'), was = chat.follow;
    if (Date.now() < chatPin && list.clientHeight) { list.scrollTop = list.scrollHeight; return; }
    if (list.clientHeight) chat.follow = list.scrollHeight - list.scrollTop - list.clientHeight < 40;
    if (chat.follow !== was) chat.updateUnread();  // reached the bottom: now it is read
  }, {passive: true});
  // The list comes back (its window unfolded, a picker closed) or changes its size: it stays
  // at the newest message, and what came in meanwhile gets the "New messages" line.
  new ResizeObserver(() => {
    const list = $('#chatList');
    if (!list.clientHeight || !chat.follow || !chat.data) return;
    const seen = chat.seenId(chat.room);
    if (chat.data.messages.some(m => m.id > seen && !m.mine)) placeChat(seen);
    list.scrollTop = list.scrollHeight; chat.updateUnread();
  }).observe($('#chatList'));
  document.addEventListener('keydown', closePanel);
  $('#chatNewBelow').onclick = () => {
    const list = $('#chatList');
    list.scrollTop = list.scrollHeight; chat.follow = true; chat.updateUnread();
  };
  document.addEventListener('visibilitychange', () => { if (!document.hidden) chat.updateUnread(); });
  document.addEventListener('pointerdown', e => { if (!e.target.closest('.reactmenu,.acts .more')) closeReactMenu(); });
  $('#chatPhoto').onclick = () => $('#chatFile').click();
  $('#chatFile').onchange = () => { const f = $('#chatFile').files[0]; if (f) pickPhoto(f); };
  $('#chatPendingDrop').onclick = dropPhoto;
  $('#chatText').addEventListener('paste', e => {
    const item = [...(e.clipboardData ? e.clipboardData.items : [])].find(i => i.type.startsWith('image/'));
    if (item) { e.preventDefault(); pickPhoto(item.getAsFile()); }
  });
  buildEmoji();
  $('#chatText').addEventListener('input', () => {
    chatCount();
    const input = $('#chatText'), caret = input.selectionStart, before = input.value.slice(0, caret);
    // A whole ":name:" turns into the emoji at once.
    const whole = before.match(/(^|\s):([a-z0-9_+-]{2,}):$/i);
    if (whole) {
      const e = EMOJI.find(x => x[1].split(' ').includes(whole[2].toLowerCase()));
      if (e) {
        const from = caret - whole[2].length - 2, add = e[0] === 'o7' ? 'o7' : e[0];
        input.value = input.value.slice(0, from) + add + input.value.slice(caret);
        input.selectionStart = input.selectionEnd = from + add.length;
        suggest.list = []; renderSuggest(); chatCount(); return;
      }
    }
    const part = before.match(/(^|\s):([a-z0-9_+-]{2,})$/i);
    suggest = part ? {list: emojiMatches(part[2]), index: 0, from: caret - part[2].length - 1} : {list: [], index: 0, from: 0};
    // "@mi" suggests people who wrote in the chat or are online.
    const at = before.match(/(^|\s)@([^\s@]{0,20})$/);
    if (!part && at && chat.data) {
      const word = at[2].toLowerCase();
      const people = [...new Set([...(chat.data.online || []), ...chat.data.messages.map(m => m.name).reverse()])]
        .filter(n => n !== chat.myName && n.toLowerCase().startsWith(word)).slice(0, 8);
      suggest = {list: people.map(person => ({person})), index: 0, from: caret - at[2].length - 1};
    }
    renderSuggest();
  });
  $('#chatText').addEventListener('keydown', ev => {
    if (!suggest.list.length) { if (ev.key === 'Escape' && chat.mode) { $('#chatBarDrop').click(); ev.preventDefault(); } return; }
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
      ev.preventDefault();
      suggest.index = (suggest.index + (ev.key === 'ArrowDown' ? 1 : -1) + suggest.list.length) % suggest.list.length;
      renderSuggest();
    } else if (ev.key === 'Enter' || ev.key === 'Tab') { ev.preventDefault(); useSuggest(); }
    else if (ev.key === 'Escape') { suggest.list = []; renderSuggest(); ev.preventDefault(); }
  });
  $('#chatText').addEventListener('blur', () => setTimeout(() => { suggest.list = []; renderSuggest(); }, 150));
  $('#chatEmojiOpen').onclick = () => { tabs.gifs.closeGifs?.(); const box = $('#chatEmoji'); box.classList.toggle('hidden'); $('#chatEmojiOpen').classList.toggle('on', !box.classList.contains('hidden')); $('#chatPings').classList.add('hidden'); $('#chatPingOpen').classList.remove('on'); };
  $('#chatForm').addEventListener('submit', async (event) => {
    event.preventDefault();
    const input = $('#chatText'), sent = input.value, text = sent.trim();
    if ((!text && !chatPhoto && !(chat.mode && chat.mode.kind === 'edit')) || chat.sending) return;
    if (text.length > CHAT_MAX) { notice('A message has at most {0} characters.'.replace('{0}', CHAT_MAX), 'error'); input.focus(); return; }
    chat.sending = true; $('#chatSend').disabled = true;
    const room = chat.room;  // the answer and the cleared input belong to this room (audit 4, C-1)
    try {
      if (chatPhoto) {
        const headers = {'X-Wabot-Panel': '1', 'Content-Type': chatPhoto.blob.type};
        if (previewRole) headers['X-Wabot-View-As'] = previewRole;
        const reply = chat.mode && chat.mode.kind === 'reply' ? '&reply_to=' + chat.mode.message.id : '';
        const response = await send(roomApi(room) + '/image?text=' + encodeURIComponent(text) + reply, {method: 'POST', headers, body: chatPhoto.blob, credentials: 'same-origin'});
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.error || ('Error ' + response.status));
        if (chatAnswer(room, data)) dropPhoto();
      } else if (chat.mode && chat.mode.kind === 'edit') {
        chatAnswer(room, await api(roomApi(room) + '/' + chat.mode.message.id, {method: 'PUT', body: {text}}));
      } else {
        const body = {text};
        if (chat.mode && chat.mode.kind === 'reply') body.reply_to = chat.mode.message.id;
        chatAnswer(room, await api(roomApi(room), {method: 'POST', body}));
      }
      if (room === chat.room) {  // the other room's input, reply and photo stay as they are
        setChatMode(null);
        clearSent(sent); chatCount(); $('#chatEmoji').classList.add('hidden'); $('#chatEmojiOpen').classList.remove('on');
      }
    } catch (e) { notice(e.message, 'error'); }
    chat.sending = false; $('#chatSend').disabled = false; input.focus();
  });
}
