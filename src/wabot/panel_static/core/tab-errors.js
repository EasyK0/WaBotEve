import '/tabs/skillplans/skillplans.js';  // runs before this file (load order, ADR 0004)
import { $, tab, tr } from '/core/i18n.js';
import { isStale } from '/core/dom.js';
export { tabFailed, tabLoaded, tabOk };

// A tab whose data cannot be loaded says so, with the time of the data it still shows
// (audit 3, M5); before, errors were swallowed and old numbers looked current.
const tabLoaded = {};
function tabFailed(e, which = tab) {
  if (which !== tab || isStale(e)) return;
  const box = $('#tabError');
  const at = tabLoaded[which];
  const msg = (e && e.message) || 'No connection';
  box.textContent = at
    ? tr('Could not refresh this tab: {0} Shown: data from {1}.').replace('{0}', tr(msg)).replace('{1}', at.toLocaleTimeString())
    : tr('Could not load this tab: {0} It tries again in a few seconds.').replace('{0}', tr(msg));
  box.classList.remove('hidden');
}
function tabOk(which = tab) {
  tabLoaded[which] = new Date();
  if (which === tab) $('#tabError').classList.add('hidden');
}
