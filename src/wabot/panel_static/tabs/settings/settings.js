import { $, $$, NAMES, SYSTEMS, tr } from '/core/i18n.js';
import { api, el, notice, when } from '/core/dom.js';
import { tabs } from '/core/tabs.js';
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
        tabs.skillplans.loadGuilds?.();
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
    $('#alertLogChannel').value = settings.log_channel_id || '';
    $('#alertListChannel').value = settings.list_channel_id || '';
    $('#alertListPochven').checked = !!settings.list_pochven;
  } catch (e) { notice(e.message, 'error'); }
}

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

function initSettings() {
  $('#saveRosterForum').onclick = async () => {
    try {
      await api('/api/admin-roster-forum', {method: 'PUT', body: {channel_id: $('#rosterForum').value}});
      tabs.kills.setRosterLoaded?.(null);
      notice('Saved. The bot reads the forum within a few seconds; open Settings again to see the result.');
    } catch (e) { notice(e.message, 'error'); }
  };
  $('#saveRoster').onclick = async () => {
    try {
      const result = await api('/api/admin-roster', {method: 'PUT', body: {text: $('#rosterText').value}});
      $('#rosterCount').textContent = ' ' + result.count + ' pilots';
      tabs.kills.setRosterLoaded?.(null);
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
