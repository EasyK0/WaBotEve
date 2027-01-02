export { loadTabs, tabs };

// The tabs' own modules (ADR 0007, note). main.js loads each one with import(), so one that
// fails to load leaves its tab out instead of the whole page. No module imports them: the
// others call them through tabs.<name>, which is empty when its module did not load.
const TAB_MODULES = {
  accounts: '/tabs/account/accounts.js',
  activity: '/tabs/activity/activity.js',
  apps: '/tabs/apps/apps.js',
  discord: '/tabs/account/discord.js',
  log: '/tabs/bot/log.js',
  loot: '/tabs/loot/loot.js',
  esi: '/tabs/esi/esi.js',
  gifs: '/tabs/chat/gifs.js',
  home: '/tabs/home/home.js',
  intel: '/tabs/intel/intel.js',
  kills: '/tabs/kills/kills.js',
  list762: '/tabs/list762/list762.js',
  live: '/tabs/live/live.js',
  mapKills: '/tabs/map/kills.js',
  mapPlayers: '/tabs/map/players.js',
  market: '/tabs/market/market.js',
  marketAlerts: '/tabs/market/alerts.js',
  marketChart: '/tabs/market/chart.js',
  ranking: '/tabs/ranking/ranking.js',
  roleCard: '/tabs/account/role-card.js',
  settings: '/tabs/settings/settings.js',
  watchlist: '/tabs/watchlist/watchlist.js',
};
const tabs = {};

function loadTabs() {
  return Promise.all(Object.entries(TAB_MODULES).map(([name, path]) => import(path).then(
    module => { tabs[name] = module; },
    e => { tabs[name] = {}; console.error('Could not load ' + path, e); })));
}
