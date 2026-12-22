import { $, me, setClockSkew, tab } from '/core/i18n.js';
import { isStale, q, viewApi } from '/core/dom.js';
import { canSee } from '/core/roles.js';
import { tabFailed, tabLoaded, tabOk } from '/core/tab-errors.js';
import { tabs } from '/core/tabs.js';
import { chat } from '/tabs/chat/chat.js';
import { map } from '/tabs/map/map.js';
export { refreshTab };

// One refresh at a time per tab (2.9.3, 2.12.1): the 5 s timer skips a round while the last
// one still waits for a slow answer; a refresh asked for by hand (server, role, back to the
// page) runs right after it. Another tab and the chat do not wait for it.
const running = {}, again = {};
async function refreshTab(fromTimer) {
  const which = tab;
  // Chat pings (@name, Fight) ring on every tab, even when this tab's data failed to load.
  if (me) chat.refresh().catch(() => {});  // next time
  // A browser tab in the background only keeps the chat (its pings ring) and does not
  // reload the page's tables every 5 s; it catches up the moment it is shown again.
  if (document.hidden && tabLoaded[which] !== undefined) return;
  if (running[which]) { if (fromTimer !== true) again[which] = true; return running[which]; }
  running[which] = (async () => {
    try { do { again[which] = false; await refreshOnce(which); } while (again[which] && which === tab); }
    finally { running[which] = null; }
  })();
  return running[which];
}
async function refreshOnce(which) {
  if (tabLoaded[which] === undefined) $('#tabError').classList.add('hidden');
  // A tab whose module did not load (core/tabs.js) fails here and says so like any other.
  try {
    if (tab === 'home' && canSee('live')) {  // the Live tile says where the site is
      const overview = (await viewApi('/api/overview' + q())).data;
      setClockSkew(Date.now() / 1000 - overview.now);
      const view = tabs.live.siteView(overview.site);
      $('#homeLive').replaceChildren(view.state, view.cls ? '' : ' · ' + view.big);
      await tabs.home.homeKpis(overview);
    }
    // No Live tab (or a preview of such a role): nothing of it stays on Home (1.26.5).
    else if (tab === 'home') { $('#homeKpis').replaceChildren(); $('#homeLive').textContent = ''; }
    else if (tab === 'live') await tabs.live.refreshLive();
    else if (tab === 'map') await map.refresh();
    else if (tab === 'esi') await tabs.esi.refreshEsi();
    else if (tab === 'activity') await tabs.activity.refreshActivity();
    else if (tab === 'ranking') await tabs.ranking.refreshRanking();
    else if (tab === 'history') await tabs.ranking.refreshHistory('#history', 30);
    else if (tab === 'kills') await tabs.kills.refreshKills('#kills', 150);
    else if (tab === 'list762') await tabs.list762.refreshList();
    else if (tab === 'market') await tabs.market.refreshMarket();
    else if (tab === 'intel') await tabs.list762.refreshIntel();
    else if (tab === 'bot') await tabs.log.refreshLog();
    tabOk(which);
  } catch (e) { if (!isStale(e)) tabFailed(e, which); }  // the next refresh tries again
}
