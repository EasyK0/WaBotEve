import { initI18n } from '/core/i18n.js';
import { api, initDom } from '/core/dom.js';
import { initLogin, showApp, showLogin } from '/core/login.js';
import { initAvatar } from '/tabs/account/avatar.js';
import { initRoles } from '/core/roles.js';
import { initStatusMenu } from '/core/player-status.js';
import { initGuilds } from '/core/guilds.js';
import { initStatus } from '/core/status.js';
import { loadTabs, tabs } from '/core/tabs.js';
import { chat } from '/tabs/chat/chat.js';
import { sounds } from '/tabs/chat/sounds.js';
import { initPush } from '/tabs/chat/push.js';
import { initPings } from '/tabs/chat/pings.js';
import { initChatView } from '/tabs/chat/chat-view.js';
import { initUi, map } from '/tabs/map/map.js';
import { initMapWindows } from '/tabs/map/map-windows.js';
import { initPage } from '/core/page.js';

// Start-up (ADR 0007). No module does anything when it loads; here each one wires its buttons
// and reads its saved settings, in this order: the look and the language first, the map's
// windows after the map, the password eyes and the map's keys last. The tabs' own modules
// load first, each on its own (core/tabs.js). A step that fails, or whose module did not load,
// is left out and the others still run, so the login form always comes up.
function start(step) {
  if (!step) return;  // its module did not load; tabs.js said so
  try { step(); } catch (e) { console.error('Start-up step failed', e); }
}
await loadTabs();
start(initI18n);
start(initDom);
start(initLogin);
start(initAvatar);
start(initRoles);
start(initStatusMenu);
start(initGuilds);
start(initStatus);
start(tabs.ranking.initRanking);
start(tabs.kills.initKills);
start(tabs.loot.initLoot);
start(() => chat.init());
start(() => sounds.init());
start(initPush);
start(initPings);
start(initChatView);
start(tabs.gifs.initGifs);
start(tabs.discord.initDiscord);
start(tabs.list762.initList762);
start(tabs.intel.initIntel);
start(tabs.market.initMarket);
start(tabs.marketAlerts.initAlerts);
start(tabs.watchlist.initWatchlist);
start(tabs.settings.initSettings);
start(tabs.accounts.initAccounts);
start(tabs.roleCard.initRoleCard);
start(tabs.esi.initEsi);
start(tabs.activity.initActivity);
start(() => map.init());
start(initUi);
start(initMapWindows);
start(tabs.mapPlayers.initMapPlayers);
start(initPage);

// Then the account is asked for and the page is drawn with all its tabs ready.
api('/api/me').then(showApp).catch(() => showLogin());
