import '/tabs/watchlist/watchlist.js';  // runs before this file (load order, ADR 0004)
import { $ } from '/core/i18n.js';
import { el, isk, viewApi, when } from '/core/dom.js';
export { refreshMarket };

// Market ----------------------------------------------------------------------

async function refreshMarket() {
  const {market} = await viewApi('/api/market');
  const root = $('#market'); root.textContent = '';
  if (!market) {
    $('#marketUpdated').textContent = '';
    root.append(el('p', {class: 'empty', text: 'No market report yet. It appears after the next report the bot sends to Discord.'}));
    return;
  }
  $('#marketUpdated').textContent = 'Last report: ' + when(market.updated_at);
  const table = el('table');
  table.append(el('tr', {}, el('th', {text: 'Item'}), el('th', {class: 'n', text: 'Best buy'}), el('th', {class: 'n', text: 'Best sell'}),
    el('th', {class: 'n hide-sm', text: 'Spread'}), el('th', {class: 'n', text: 'Status'})));
  for (const item of market.items) {
    const nameCell = el('td', {}, el('div', {text: item.name}));
    if (item.locations && item.locations.length) {
      nameCell.append(el('div', {class: 'locations', text: item.locations.map(l => l.name + ': ' + isk(l.best_buy) + ' / ' + isk(l.best_sell)).join(' · ')}));
    }
    let status = '';
    if (item.state === 'Error') status = el('span', {class: 'status ERR', text: 'NO DATA'});
    else if (item.status) status = el('span', {class: 'status ' + item.status.split(' ')[0], text: item.status});
    table.append(el('tr', {}, nameCell,
      el('td', {class: 'n', text: item.state === 'Error' ? '–' : isk(item.best_buy)}),
      el('td', {class: 'n', text: item.state === 'Error' ? '–' : isk(item.best_sell)}),
      el('td', {class: 'n hide-sm', text: item.spread_percent === null || item.spread_percent === undefined ? '–' : item.spread_percent.toFixed(1) + ' %'}),
      el('td', {class: 'n'}, status)));
  }
  root.append(table);
  root.append(el('p', {class: 'muted small', text: 'Prices in ISK. Buy / sell per location. Do not trade on data marked NO DATA.'}));
}
