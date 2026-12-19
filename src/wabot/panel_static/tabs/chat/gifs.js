import { $, $$, tr } from '/core/i18n.js';
import { api, el, notice } from '/core/dom.js';
import { chat, roomApi } from '/tabs/chat/chat.js';
import { chatAnswer, setChatMode } from '/tabs/chat/chat-view.js';
export { closeGifs, gifStar, initGifs, loadFavs };

// GIF picker (1.26.0): search and favourites; the server loads the chosen GIF itself.
const gifs = {tab: 'trending', q: '', favs: [], loaded: false, timer: null, turn: 0};
const isFav = gif => gifs.favs.some(f => f.gif === gif);
function paintStars() {
  for (const b of $$('.gifstar')) { const on = isFav(b.dataset.gif); b.classList.toggle('on', on); b.title = tr(on ? 'Remove from favourites' : 'Add to favourites'); }
}
function loadFavs() {
  if (gifs.loaded) return Promise.resolve();
  gifs.loaded = true;
  return api(roomApi(chat.room) + '/gif-favourites').then(d => { gifs.favs = d.items; paintStars(); }, () => { gifs.loaded = false; });
}
function gifStar(item) {
  const b = el('button', {type: 'button', class: 'gifstar', text: '★'});
  b.dataset.gif = item.gif;
  if (isFav(item.gif)) b.classList.add('on');
  b.title = tr(isFav(item.gif) ? 'Remove from favourites' : 'Add to favourites');
  b.onclick = async ev => {
    ev.stopPropagation();
    try {
      gifs.favs = (await api(roomApi(chat.room) + '/gif-favourites', {method: 'PUT', body: {gif: item.gif, preview: item.preview, w: item.w, h: item.h, on: !isFav(item.gif)}})).items;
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
      const data = await api(roomApi(chat.room) + '/gifs' + (gifs.q ? '?q=' + encodeURIComponent(gifs.q) : ''));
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
  if (chat.sending) return;
  chat.sending = true;
  const room = chat.room, body = {url};
  if (chat.mode && chat.mode.kind === 'reply') body.reply_to = chat.mode.message.id;
  try {
    if (chatAnswer(room, await api(roomApi(room) + '/gif', {method: 'POST', body}))) setChatMode(null);
    closeGifs();
  } catch (e) { notice(e.message, 'error'); }
  chat.sending = false;
}

function initGifs() {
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
  // A click outside the picker (not on its GIF button) closes it.
  document.addEventListener('pointerdown', ev => {
    if (!$('#chatGifs').classList.contains('hidden') && !ev.target.closest('#chatGifs, #chatGifOpen')) closeGifs();
  });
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
}
