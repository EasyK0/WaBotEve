import { $, me, tab } from '/core/i18n.js';
import { api, notice } from '/core/dom.js';
import { tabs } from '/core/tabs.js';
import { chat } from '/tabs/chat/chat.js';
export { discordTimer, initDiscord, loadDiscord, setDiscordTimer };

// Discord link ------------------------------------------------------------------

let discordTimer = null;
function setDiscordTimer(value) { discordTimer = value; }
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

function initDiscord() {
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
        if (data && data.bot === false) { clearInterval(discordTimer); discordTimer = null; $('#discordCode').classList.add('hidden'); notice('The bot is not running right now. Try again when it is back.', 'error'); return; }
        if (data && data.linked) { clearInterval(discordTimer); await loadDiscord(); tabs.live.setActionKey?.(null); notice('Linked. The site buttons are on the Live tab now.'); }
      }, 3000);
    } catch (e) { notice(e.message, 'error'); }
  };
  $('#boardNameSave').onclick = async () => {
    try {
      await api('/api/me/board-name', {method: 'PUT', body: {board_name: $('#boardName').value}});
      $('#boardName').blur(); await loadDiscord(); chat.reset();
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
      await loadDiscord(); tabs.live.setActionKey?.(null);
    } catch (e) { notice(e.message, 'error'); }
  };
}
