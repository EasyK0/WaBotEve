import { $, guild, setGuild } from '/core/i18n.js';
import { api, el, viewChanged } from '/core/dom.js';
import { refreshTab } from '/core/refresh.js';
export { initGuilds, loadGuilds };

// The Discord server picker in the header: shown only when the bot is on more than one server.
async function loadGuilds() {
  const {servers} = await api('/api/guilds');
  const select = $('#guild'); select.textContent = '';
  for (const server of servers) select.append(el('option', {value: server.id, text: server.name}));
  if (!servers.some(s => s.id === guild)) setGuild(servers.length ? servers[0].id : null);
  select.value = guild || '';
  select.classList.toggle('hidden', servers.length < 2);
}

function initGuilds() {
  $('#guild').onchange = () => { setGuild($('#guild').value); viewChanged(); refreshTab(); };
}
