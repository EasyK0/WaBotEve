import { initI18n } from '/core/i18n.js';
import { api, initDom } from '/core/dom.js';
import { initLogin, showApp, showLogin } from '/core/login.js';
import { initAvatar } from '/tabs/account/avatar.js';
import { initRoles } from '/core/roles.js';
import { initSkillplans } from '/tabs/skillplans/skillplans.js';
import { initStatus } from '/core/status.js';
import { initRanking } from '/tabs/ranking/ranking.js';
import { initKills } from '/tabs/kills/kills.js';
import { chat } from '/tabs/chat/chat.js';
import { sounds } from '/tabs/chat/sounds.js';
import { initPush } from '/tabs/chat/push.js';
import { initPings } from '/tabs/chat/pings.js';
import { initChatView } from '/tabs/chat/chat-view.js';
import { initGifs } from '/tabs/chat/gifs.js';
import { initDiscord } from '/tabs/account/discord.js';
import { initList762 } from '/tabs/list762/list762.js';
import { initWatchlist } from '/tabs/watchlist/watchlist.js';
import { initSettings } from '/tabs/settings/settings.js';
import { initAccounts } from '/tabs/account/accounts.js';
import { initUi, map } from '/tabs/map/map.js';
import { initMapWindows } from '/tabs/map/map-windows.js';
import { initMapKills } from '/tabs/map/kills.js';
import { initPage } from '/core/page.js';

// Start-up (ADR 0007). No module does anything when it loads; here each one wires its buttons
// and reads its saved settings, in this order: the look and the language first, the map's
// windows after the map, the password eyes and the map's keys last.
initI18n();
initDom();
initLogin();
initAvatar();
initRoles();
initSkillplans();
initStatus();
initRanking();
initKills();
chat.init();
sounds.init();
initPush();
initPings();
initChatView();
initGifs();
initDiscord();
initList762();
initWatchlist();
initSettings();
initAccounts();
map.init();
initUi();
initMapWindows();
initMapKills();
initPage();

// Then the account is asked for and the page is drawn with all its tabs ready.
api('/api/me').then(showApp).catch(() => showLogin());
