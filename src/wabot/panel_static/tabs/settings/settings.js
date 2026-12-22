import { $, NAMES, SYSTEMS, tr } from '/core/i18n.js';
import { api, el, notice, when } from '/core/dom.js';
import { tabs } from '/core/tabs.js';
import { loadGuilds } from '/core/guilds.js';
export { initSettings, loadSettings };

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
    const card = el('div', {class: 'card'}, el('p', {class: 'label', text: 'Discord server · ' + (server.name || 'no name yet')}));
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
        loadGuilds().catch(() => {});
      } catch (e) { notice(e.message, 'error'); }
      finally { save.disabled = false; }
    };
    root.append(card);
  }
}

async function loadSettings() {
  api('/api/roster').then(data => {
    $('#rosterText').value = data.manual.join('\n');
    $('#rosterCount').textContent = ' ' + data.pilots.length + ' pilots in total' + (data.unknown ? ' · ' + data.unknown + ' not found in EVE' : '');
    $('#rosterForum').value = data.forum.channel_id || '';
    const f = data.forum, state = $('#rosterForumState');
    state.style.color = f.error ? 'var(--danger)' : 'var(--muted)';
    state.textContent = ' ' + (f.error ? f.error : f.fetched_at ? 'Last read ' + when(f.fetched_at) + ': ' + f.posts.length + ' posts.' : f.channel_id ? 'Waiting for the bot…' : 'No forum set.');
  }).catch(() => {});
  try {
    api('/api/admin-translate').then(showTranslate, () => {});
    api('/api/admin-apps').then(showApps, () => {});
    api('/api/admin-esi').then(showEsiLogin, () => {});
    api('/api/admin-gifs').then(g => { $('#gifKey').placeholder = tr(g.set ? 'A key is saved' : 'No key yet'); }, () => {});
    const payout = await api('/api/isk');
    for (const n of SYSTEMS) {
      $('#isk' + NAMES[n]).textContent = payout.isk_per_site[n].toLocaleString('en-US');
      $('#lp' + NAMES[n]).textContent = payout.lp_per_site[n].toLocaleString('en-US');
    }
    const settings = await api('/api/settings');
    renderServers(settings);
    $('#admin').value = settings.admin_user_id;
    $('#alertLogChannel').value = settings.log_channel_id || '';
    $('#alertListChannel').value = settings.list_channel_id || '';
    $('#alertListPochven').checked = !!settings.list_pochven;
  } catch (e) { notice(e.message, 'error'); }
}

// The app registered at developers.eveonline.com that lets players connect a character.
function showEsiLogin(d) {
  $('#esiClientId').value = d.client_id; $('#esiSecret').value = '';
  $('#esiSecret').placeholder = tr(d.has_secret ? 'A key is saved' : 'No key yet');
  $('#esiCallback').textContent = new URL(d.callback, location.href).href; $('#esiGroups').value = d.groups.join('\n');
}

// EVE apps page: one tick per app, ticked = shown on /apps.
function showApps(data) {
  const list = $('#appsList'); list.textContent = '';
  for (const app of data.apps) {
    const box = el('input', {type: 'checkbox', 'data-app': app.id});
    box.checked = !app.hidden;
    list.append(el('label', {class: 'check'}, box, ' ', el('span', {text: app.name, translate: 'no'})));
  }
}

function showTranslate(t) {
  $('#deeplKey').placeholder = tr(t.set ? 'A key is saved' : 'No key yet');
  $('#deeplUsage').textContent = t.usage ? t.usage.used.toLocaleString('en-US') + ' / ' + t.usage.limit.toLocaleString('en-US') + ' ' + tr('characters used') : '';
  $('#deeplGlossary').value = t.glossary;
  const state = $('#deeplGlossaryState');
  state.style.color = t.glossary_error ? 'var(--danger)' : 'var(--muted)';
  state.textContent = ' ' + (t.glossary_error ? t.glossary_error : t.rows + ' ' + tr(t.glossary_on ? 'shortcuts sent to DeepL' : 'shortcuts'))
    + (t.skipped ? ' · ' + tr('{0} lines skipped (not "shortcut | English | Chinese | Russian", too long or a shortcut again)').replace('{0}', t.skipped) : '');
}
async function saveTranslate(body, done) {
  try { showTranslate(await api('/api/admin-translate', {method: 'PUT', body})); notice(done); }
  catch (e) { notice(e.message, 'error'); }
}

function initSettings() {
  $('#saveEsi').onclick = async () => {
    const groups = $('#esiGroups').value.split('\n').map(l => l.trim()).filter(Boolean);
    try { showEsiLogin(await api('/api/admin-esi', {method: 'PUT', body: {client_id: $('#esiClientId').value, secret: $('#esiSecret').value, groups}})); notice('EVE login saved.'); }
    catch (e) { notice(e.message, 'error'); }
  };
  $('#saveApps').onclick = async () => {
    const hidden = [...$('#appsList').querySelectorAll('input[data-app]')].filter(b => !b.checked).map(b => b.dataset.app);
    try { showApps(await api('/api/admin-apps', {method: 'PUT', body: {hidden}})); notice('EVE apps page saved.'); }
    catch (e) { notice(e.message, 'error'); }
  };
  // An empty field keeps the saved key; Remove key turns the feature off (tester report 2026-12-21).
  $('#saveDeeplKey').onclick = async () => {
    const key = $('#deeplKey').value;
    if (!key.trim()) { notice('Paste a key first. The saved key stays.'); return; }
    await saveTranslate({key}, 'Translation key saved.');
    $('#deeplKey').value = '';
  };
  $('#removeDeeplKey').onclick = async () => {
    if (!confirm('Remove the DeepL key? The Translate button disappears from the chats.')) return;
    await saveTranslate({remove: true}, 'Translation is off.');
    $('#deeplKey').value = '';
  };
  $('#removeGifKey').onclick = async () => {
    if (!confirm('Remove the KLIPY key? The GIF button then only shows favourites.')) return;
    try {
      const saved = await api('/api/admin-gifs', {method: 'PUT', body: {remove: true}});
      $('#gifKey').value = ''; $('#gifKey').placeholder = tr(saved.set ? 'A key is saved' : 'No key yet');
      notice('GIF search is off.');
    } catch (e) { notice(e.message, 'error'); }
  };
  $('#deeplTestGo').onclick = async () => {
    const lines = $('#deeplTest').value.split('\n').filter(l => l.trim()).slice(0, 30), out = [];
    for (const line of lines) {
      try { out.push(line + '\n→ ' + (await api('/api/admin-translate/test', {method: 'POST', body: {text: line, lang: $('#deeplTestLang').value}})).text); }
      catch (e) { out.push(line + '\n→ ' + e.message); }
    }
    $('#deeplTestOut').textContent = out.join('\n\n');
  };
  $('#saveDeeplGlossary').onclick = () => saveTranslate({glossary: $('#deeplGlossary').value}, 'Shortcuts saved.');
  $('#saveRosterForum').onclick = async () => {
    try {
      await api('/api/admin-roster-forum', {method: 'PUT', body: {channel_id: $('#rosterForum').value}});
      tabs.kills.setRosterLoaded?.(null);
      notice('Saved. The bot reads the forum within a few seconds; open Settings again to see the result.');
    } catch (e) { notice(e.message, 'error'); }
  };
  $('#saveRoster').onclick = async () => {
    try {
      await api('/api/admin-roster', {method: 'PUT', body: {text: $('#rosterText').value}});
      // The whole list (forum + extra names), as when Settings opens; the answer counts only the extra names.
      const total = (await api('/api/roster')).pilots.length;
      $('#rosterCount').textContent = ' ' + total + ' pilots in total';
      tabs.kills.setRosterLoaded?.(null);
      notice('7.62 list saved: ' + total + ' pilots.');
    } catch (e) { notice(e.message, 'error'); }
  };
  $('#saveAdmin').onclick = async () => {
    try {
      const data = await api('/api/admin', {method: 'PUT', body: {
        admin_user_id: $('#admin').value,
        log_channel_id: $('#alertLogChannel').value,
        list_channel_id: $('#alertListChannel').value,
        list_pochven: $('#alertListPochven').checked,
      }});
      $('#admin').value = data.settings.admin_user_id;
      $('#alertLogChannel').value = data.settings.log_channel_id || '';
      $('#alertListChannel').value = data.settings.list_channel_id || '';
      $('#alertListPochven').checked = !!data.settings.list_pochven;
      notice('Saved. The bot uses the new alert settings after a restart.', 'info', true);
    } catch (e) { notice(e.message, 'error'); }
  };
}
