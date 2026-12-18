import '/tabs/home/home.js';  // runs before this file (load order, ADR 0004)
import { $, me, setClockSkew, tab } from '/core/i18n.js';
import { isStale, q, viewApi } from '/core/dom.js';
import { canSee } from '/core/roles.js';
import { tabFailed, tabLoaded, tabOk } from '/core/tab-errors.js';
import { homeKpis } from '/tabs/home/home.js';
import { refreshLog } from '/tabs/bot/log.js';
import { refreshLive, siteView } from '/tabs/live/live.js';
import { refreshHistory, refreshRanking } from '/tabs/ranking/ranking.js';
import { refreshKills } from '/tabs/kills/kills.js';
import { refreshChat } from '/tabs/chat/chat.js';
import { refreshIntel, refreshList } from '/tabs/list762/list762.js';
import { refreshMarket } from '/tabs/market/market.js';
import { refreshMap } from '/tabs/map/map.js';
export { refreshTab };

async function refreshTab() {
  const which = tab;
  if (tabLoaded[which] === undefined) $('#tabError').classList.add('hidden');
  // A browser tab in the background only keeps the chat (its pings ring) and does not
  // reload the page's tables every 5 s; it catches up the moment it is shown again.
  if (document.hidden && tabLoaded[which] !== undefined) {
    try { if (me) await refreshChat(); } catch { /* next time */ }
    return;
  }
  try {
    if (tab === 'home' && canSee('live')) {  // the Live tile says where the site is
      const overview = (await viewApi('/api/overview' + q())).data;
      setClockSkew(Date.now() / 1000 - overview.now);
      const view = siteView(overview.site);
      $('#homeLive').replaceChildren(view.state, view.cls ? '' : ' · ' + view.big);
      await homeKpis(overview);
    }
    // No Live tab (or a preview of such a role): nothing of it stays on Home (1.26.5).
    else if (tab === 'home') { $('#homeKpis').replaceChildren(); $('#homeLive').textContent = ''; }
    else if (tab === 'live') await refreshLive();
    else if (tab === 'map') await refreshMap();
    else if (tab === 'ranking') await refreshRanking();
    else if (tab === 'history') await refreshHistory('#history', 30);
    else if (tab === 'kills') await refreshKills('#kills', 150);
    else if (tab === 'list762') await refreshList();
    else if (tab === 'market') await refreshMarket();
    else if (tab === 'intel') await refreshIntel();
    else if (tab === 'bot') await refreshLog();
    tabOk(which);
  } catch (e) { if (!isStale(e)) tabFailed(e, which); }  // the next refresh tries again
  // Chat pings (@name, Fight) ring on every tab, even when this tab's data failed to load.
  try { if (me) await refreshChat(); } catch { /* next time */ }
}
