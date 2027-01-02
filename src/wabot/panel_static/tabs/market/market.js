import { $ } from '/core/i18n.js';
import { el, isk, keepFocus, viewApi, when } from '/core/dom.js';
import { full, img, percentChange, units } from '/core/figures.js';
import { tabs } from '/core/tabs.js';
export { drawItemChart, initMarket, refreshMarket, showItem };

// The opened item ---------------------------------------------------------------

// Chart range -> the days the verdict looks at: a day is too short for one.
const VERDICT_DAYS = {'1D': 7, '1W': 7, '1M': 30, '3M': 90, '6M': 180, '1Y': 365};
const VERDICT_ICONS = {good: '▲', neutral: '■', weak: '▼'};
const BOOK_ROWS = 10;
let shownItem = null, detail = null, range = '1M', taxes = null, loadGen = 0, loadedAt = 0;
const amounts = {};  // type ID -> units typed into the calculator

// Units sold a day over the last 30 days, like the rows of the list, whatever the chart shows.
function soldPerDay(history) {
  if (!history.length) return 0;
  const end = Date.parse(history.at(-1)[0]), age = row => (end - Date.parse(row[0])) / 86400000;
  const month = history.filter(row => age(row) < 30);
  return month.reduce((sum, row) => sum + row[4], 0) / (age(month[0]) + 1);
}

// The watchlist calls this for a tapped item and after every load or save of the list.
function showItem(item, list) {
  // 14 days (a choice before 2.20.0) has no button: it becomes one month.
  if (VERDICT_DAYS[range] !== list.window) range = Object.keys(VERDICT_DAYS).findLast(r => VERDICT_DAYS[r] === list.window) || '1M';
  drawRanges();
  const same = shownItem && shownItem.type_id === item.type_id;
  if (!same || JSON.stringify(taxes) !== JSON.stringify(list.taxes)) {
    taxes = {...list.taxes};
    showTaxes();
    $('#calcUnits').value = amounts[item.type_id] || 1;
    if (same) drawCalc();
  }
  if (same && detail && detail.window === VERDICT_DAYS[range]) return;
  if (!same) {
    shownItem = item; detail = null;
    for (const id of ['#itemVerdict', '#itemChart', '#itemHubs', '#itemBook', '#calcOut']) $(id).replaceChildren();
    drawHead('Loading…');
    tabs.marketAlerts.showAlerts?.(item, null);
  }
  loadItem();
}

function showTaxes() { $('#calcTax').value = taxes.sales_tax; $('#calcFee').value = taxes.broker_fee; }

async function loadItem() {
  const gen = ++loadGen, path = '/api/watch/' + shownItem.type_id, wanted = () => gen === loadGen;
  loadedAt = Date.now();
  try {
    const data = await tabs.watchlist.lookup(path + '/detail?window=' + VERDICT_DAYS[range], wanted);
    if (!wanted()) return;
    detail = data;
    tabs.marketAlerts.showAlerts?.(shownItem, data);
    drawHead(); drawVerdict(); drawItemChart(); drawBook(); drawCalc();
  } catch (e) {
    if (!wanted()) return;
    loadedAt += tabs.watchlist.FAILED_MS - tabs.watchlist.LIVE_MS;  // again in a minute
    if (!detail) drawHead(e.message);
    return;
  }
  const answer = await tabs.watchlist.lookup(path + '/hubs', wanted).catch(e => ({error: e.message}));
  if (wanted()) drawHubs(answer);
}

function drawHead(message) {
  const stop = el('button', {class: 'btn secondary', text: 'Stop following', 'data-key': 'stop'});
  const id = shownItem.type_id;
  stop.onclick = () => tabs.watchlist.unfollow(id);
  const title = el('div', {class: 'itemtitle'}, img('type', id, 64, 40), el('h2', {text: shownItem.name}), stop);
  const draw = (...rest) => keepFocus($('#itemHead'), () => $('#itemHead').replaceChildren(title, ...rest));
  if (!detail) { draw(el('p', {class: 'muted', text: message})); return; }
  const {best_buy: buy, best_sell: sell, changes, history} = detail;
  const fact = (name, value) => el('span', {}, el('span', {class: 'muted', text: name}), value);
  draw(el('div', {class: 'itemprice'}, el('b', {text: full(sell)}), el('span', {class: 'muted', text: sell === null ? 'No sell orders' : 'ISK best sell'})),
    el('div', {class: 'itemfacts'}, el('span', {class: 'muted', text: 'Daily average'}),
      fact('24h', percentChange(changes['1'])), fact('7d', percentChange(changes['7'])), fact('30d', percentChange(changes['30'])), fact('1y', percentChange(changes['365'])),
      fact('Best buy', el('span', {text: isk(buy)})),
      fact('Spread', el('span', {text: buy && sell ? ((sell / buy - 1) * 100).toFixed(1) + '%' : '–'})),
      fact('Volume / day', el('span', {text: units(soldPerDay(history))}))));
  $('#pricesFrom').textContent = 'Prices from ' + when(detail.fetched_at);
}

function drawVerdict() {
  const a = detail.analysis, box = $('#itemVerdict');
  box.className = 'card verdict ' + (a ? a.verdict : '');
  if (!a) { box.replaceChildren(el('b', {text: 'Not enough history'})); return; }
  const reasons = [`Price at ${a.position.toFixed(0)}% between the low and the high of ${detail.window} days`,
    `Last ${a.recent_days} days against the whole period: ${(a.trend < 0 ? '−' : '+') + Math.abs(a.trend).toFixed(1)}%`];
  if (a.notes.includes('low volume')) reasons.push(`Only ${units(a.volume)} sold per day`);
  if (a.best_weekday) reasons.push('Best day: ' + a.best_weekday);
  box.replaceChildren(el('div', {class: 'verdictname'}, el('i', {text: VERDICT_ICONS[a.verdict], 'aria-hidden': 'true'}), el('b', {text: a.label})),
    el('ul', {}, ...reasons.map(text => el('li', {text}))));
}

function drawRanges() {
  const buttons = Object.keys(VERDICT_DAYS).map(name => {
    const button = el('button', {class: name === range ? 'active' : '', text: name, 'aria-pressed': name === range, 'data-key': 'range' + name});
    button.onclick = () => chooseRange(name);
    return button;
  });
  keepFocus($('#ranges'), () => $('#ranges').replaceChildren(...buttons));
}
// The whole history is here already, so the chart changes at once; the verdict needs the
// server, and the period is saved to the account.
function chooseRange(name) {
  range = name;
  drawRanges();
  drawItemChart();
  tabs.watchlist.saveWatch(w => (w.window === VERDICT_DAYS[name] ? null : {items: w.items.map(i => i.type_id), window: VERDICT_DAYS[name]}));
}
function drawItemChart() {
  if (!detail) return;
  const key = (side, text) => el('span', {class: 'key ' + side, text});
  $('#chartNote').replaceChildren(...(range === '1D' || range === '1W' ? [key('down', 'Best sell'), key('up', 'Best buy')]
    : [el('span', {text: (VERDICT_DAYS[range] < 180 ? 'One bar per day: low to high, the tick is the average.' : 'One bar per week: low to high, the tick is the average.')}),
      el('span', {text: 'Grey: units sold.'})]));
  tabs.marketChart.priceChart?.($('#itemChart'), detail, range, tabs.marketAlerts.chartAlerts?.());
}

function drawBook() {
  const {buy, sell} = detail.book, sides = [buy, sell].map(side => side.slice(0, BOOK_ROWS));
  const totals = sides.map(side => { let sum = 0; return side.map(level => sum += level[1]); });
  const most = Math.max(1, ...totals.map(t => t.at(-1) || 0));
  const column = (n, title, cls) => el('div', {class: 'bookside ' + cls}, el('div', {class: 'level muted'}, el('span', {text: title}), el('span', {text: 'Units'})),
    ...sides[n].map((level, k) => el('div', {class: 'level'}, el('i', {style: 'width:' + (totals[n][k] / most * 100).toFixed(1) + '%'}), el('span', {text: full(level[0])}), el('span', {text: units(level[1])}))),
    sides[n].length ? null : el('p', {class: 'muted', text: 'No orders'}));
  const best = detail.best_buy && detail.best_sell;
  $('#bookPlace').textContent = shownItem.type_id === 44992 ? 'one market for all of EVE' : 'Jita 4-4 + Perimeter';
  $('#itemBook').replaceChildren(el('div', {class: 'sides'}, column(0, 'Buy', 'up'), column(1, 'Sell', 'down')),
    best ? el('div', {class: 'level spreadline'}, el('span', {text: 'Spread'}), el('span', {text: isk(detail.best_sell - detail.best_buy) + ' · ' + ((detail.best_sell / detail.best_buy - 1) * 100).toFixed(1) + '%'})) : '');
}

// Sell `amount` units to the buy orders [price, units, smallest sale], best price first.
function sellNow(book, amount) {
  let left = amount, total = 0, last = null;
  for (const [price, wanted, least] of book) {
    if (!left) break;
    if (least > left) continue;
    const sold = Math.min(wanted, left);
    left -= sold; total += sold * price; last = price;
  }
  return {sold: amount - left, total, last};
}

function drawCalc() {
  if (!detail) return;
  const amount = Number($('#calcUnits').value.replace(/\D/g, '')), box = $('#calcOut');
  amounts[shownItem.type_id] = amount;
  const now = sellNow(detail.book.buy, amount), sold = soldPerDay(detail.history);
  const instant = now.total * (1 - taxes.sales_tax / 100);
  const listed = (detail.best_sell || 0) * amount * (1 - (taxes.sales_tax + taxes.broker_fee) / 100);
  const way = (title, sum, text, best) => el('div', {class: 'way' + (best ? ' best' : '')}, el('span', {class: 'muted', text: title}), el('b', {text: sum ? isk(sum) : '–'}), el('span', {class: 'muted small', text}));
  const days = sold ? amount / sold : null;
  box.replaceChildren(el('div', {class: 'ways'},
    way('Sell now', instant, now.sold ? 'average ' + isk(now.total / now.sold) : 'No buy orders', instant > listed),
    way('List at best sell', listed, days === null ? '' : days < 1 ? 'less than a day of trade' : units(days) + ' days of trade', listed > instant)));
  if (amount && now.sold && now.sold < amount) box.append(el('p', {class: 'warn small', text: `Buyers take only ${now.sold.toLocaleString('en-US')} of ${amount.toLocaleString('en-US')} units.`}));
  box.append(el('p', {class: 'muted small', text: 'After tax and fees. Buy orders below half of the best price are left out.'}));
}

function drawHubs({hubs, error}) {
  const box = $('#itemHubs');
  if (error) { box.replaceChildren(el('p', {class: 'muted', text: error})); return; }
  if (!hubs.length) { box.replaceChildren(el('p', {class: 'muted', text: 'PLEX has one market for all of EVE, so there is nothing to compare.'})); return; }
  const jita = hubs[0].best_sell;
  box.replaceChildren(el('div', {class: 'hubs'}, ...hubs.map((hub, n) => el('div', {class: 'hub'}, el('span', {class: 'muted', text: hub.hub, translate: 'no'}), el('b', {text: isk(hub.best_sell)}),
    hub.failed ? el('span', {class: 'muted small', text: 'No answer'}) : hub.best_sell === null ? el('span', {class: 'muted small', text: 'No sell orders'})
      : n && jita ? percentChange((hub.best_sell / jita - 1) * 100) : el('span', {class: 'muted small', text: n ? '' : 'Best sell'})))));
}

function initMarket() {
  $('#calcUnits').addEventListener('input', drawCalc);
  for (const [id, name] of [['#calcTax', 'sales_tax'], ['#calcFee', 'broker_fee']]) {
    const read = () => { const text = $(id).value.trim().replace(',', '.'); return text === '' ? NaN : Number(text); };
    $(id).addEventListener('input', () => { const value = read(); if (value >= 0 && value < 100) { taxes[name] = value; drawCalc(); } });
    // The server checks the numbers; a refused one is said and the saved ones come back.
    $(id).addEventListener('change', () => {
      const sent = {...taxes, [name]: $(id).value};
      tabs.watchlist.saveWatch(w => ({items: w.items.map(i => i.type_id), window: w.window, taxes: sent})).then(showTaxes);
    });
  }
}

// The bot's report --------------------------------------------------------------

async function refreshMarket() {
  tabs.watchlist.refreshWatch?.();
  await tabs.marketAlerts.loadAlerts?.();
  if (shownItem && Date.now() - loadedAt > tabs.watchlist.LIVE_MS) loadItem();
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
