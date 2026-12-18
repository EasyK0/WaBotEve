import '/core/roles.js';  // runs before this file (load order, ADR 0004)
import { $, guild, setGuild } from '/core/i18n.js';
import { api, el, viewChanged } from '/core/dom.js';
import { refreshTab } from '/core/refresh.js';
export { loadGuilds, openPlanner };

// Skill plans: the EVE Remap Planner page, loaded only when this tab is first opened.
const PLANNER_URL = 'https://easyk0.github.io/EveRemapPlanner/';
function openPlanner() {
  const box = $('#plannerBox');
  if (box.firstChild) return;  // stays loaded, so a plan survives switching tabs
  box.append(el('iframe', {src: PLANNER_URL, title: 'EVE Remap Planner', loading: 'lazy',
    referrerpolicy: 'no-referrer', allow: 'clipboard-write',
    sandbox: 'allow-scripts allow-same-origin allow-forms allow-popups allow-downloads allow-modals',
    style: 'width:100%;height:100%;border:0;display:block'}));
}

async function loadGuilds() {
  const {servers} = await api('/api/guilds');
  const select = $('#guild'); select.textContent = '';
  for (const server of servers) select.append(el('option', {value: server.id, text: server.name}));
  if (!servers.some(s => s.id === guild)) setGuild(servers.length ? servers[0].id : null);
  select.value = guild || '';
  select.classList.toggle('hidden', servers.length < 2);
}
$('#guild').onchange = () => { setGuild($('#guild').value); viewChanged(); refreshTab(); };
