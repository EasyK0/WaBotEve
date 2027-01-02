import { $ } from '/core/i18n.js';
import { api, el, keepFocus, notice, viewApi, when } from '/core/dom.js';
import { full } from '/core/figures.js';
import { tabs } from '/core/tabs.js';
import { chat } from '/tabs/chat/chat.js';
import { enablePush } from '/tabs/chat/push.js';
export { chartAlerts, hasAlert, initAlerts, loadAlerts, showAlerts };

// Price alerts: lines on the chart. The server watches the prices, also with the page closed.

let alerts = [], alertItem = null, bestNow = {}, changes = 0, pushAsked = false, pushBusy = false;
let draft = null;  // {price} while a new line is being set, null otherwise

// "1.25b", "450m", "1,250,000", "1 250 000" or "0,15"; NaN for anything else.
function parsePrice(text) {
  let plain = text.replace(/\s/g, '');
  plain = /^\d{1,3}(,\d{3})+(\.\d+)?$/.test(plain) ? plain.replace(/,/g, '') : plain.replace(',', '.');
  const found = plain.match(/^(\d+(?:\.\d+)?)([kmb]?)$/i);
  return found ? Math.round(found[1] * {'': 1, k: 1e3, m: 1e6, b: 1e9}[found[2].toLowerCase()] * 100) / 100 : NaN;
}
function directionOf(price, now) { return now ? (price > now ? 'above' : 'below') : null; }

const ofItem = id => alerts.filter(a => a.type_id === id);
const hasAlert = id => ofItem(id).some(a => a.on);

function take(list) {
  if (JSON.stringify(list) === JSON.stringify(alerts)) return;
  alerts = list;
  drawAlerts(); tabs.market.drawItemChart?.(); tabs.watchlist.drawRows?.();
}
async function loadAlerts() {
  const before = changes, data = await viewApi('/api/alerts');
  if (before === changes) take(data.alerts);  // else asked before a change of ours
}
async function changeAlerts(method, path, body) {
  const mine = ++changes;
  try {
    const data = await api('/api/alerts' + path, {method, body});
    if (mine === changes) take(data.alerts);
    return true;
  } catch (e) { notice(e.message, 'error'); return false; }
}

// The market tab calls this when another item opens and when its prices arrive.
function showAlerts(item, detail) {
  if (!alertItem || alertItem.type_id !== item.type_id) { alertItem = item; draft = null; }
  bestNow = detail ? {sell: detail.best_sell, buy: detail.best_buy} : {};
  drawAlerts();
}
// What the chart draws, and what a click on it does while a line is being set.
function chartAlerts() {
  const lines = ofItem(alertItem.type_id).map(({price, on}) => ({price, on}));
  if (draft && draft.price) lines.push({price: draft.price, on: true});
  return {lines, pick: draft ? price => { $('#alertPrice').value = full(price); priceTyped(); } : null};
}

function drawAlerts() {
  if (!alertItem) return;
  const mine = ofItem(alertItem.type_id);
  $('#alertAdd').classList.toggle('hidden', !!draft);
  $('#alertForm').classList.toggle('hidden', !draft);
  keepFocus($('#alertList'), () => $('#alertList').replaceChildren(...mine.map(alertRow)));
  drawPushState(mine.length || draft);
}
function alertRow(alert) {
  const button = (text, method) => {
    const b = el('button', {class: 'btn secondary', text, 'data-key': method + alert.id});
    b.onclick = async () => { b.disabled = true; await changeAlerts(method, '/' + alert.id); b.disabled = false; };
    return b;
  };
  const price = full(alert.price);
  const wanted = alert.side === 'sell' ? (alert.above ? `Best sell rises to ${price}` : `Best sell falls to ${price}`)
    : (alert.above ? `Best buy rises to ${price}` : `Best buy falls to ${price}`);
  return el('div', {class: 'alertrow' + (alert.on ? '' : ' rang')}, el('b', {text: wanted}),
    el('span', {class: 'muted small', text: alert.on ? 'Waiting' : `Rang ${when(alert.rang_at)} at ${full(alert.rang_price)}`}),
    alert.on ? null : button('Turn on again', 'PUT'), button('Remove', 'DELETE'));
}

// A new browser waits up to half a minute for its push service.
async function turnPushOn(loud) {
  pushAsked = pushBusy = true;
  drawAlerts();
  await enablePush(loud);
  pushBusy = false;
  drawAlerts();
}

// Does this browser ring while the page is closed? If not, say so where the alert is set.
function drawPushState(wanted) {
  const box = $('#alertPush'), perm = window.Notification ? Notification.permission : 'none';
  if (!wanted) { box.replaceChildren(); return; }
  if (chat.pushOn) { box.replaceChildren('This device rings also when the page is closed.'); return; }
  if (pushBusy) { box.replaceChildren('Turning on notifications…'); return; }
  if (perm === 'granted' && !pushAsked) { turnPushOn(false); return; }
  if (perm === 'denied') { box.replaceChildren('Notifications are blocked for this site. Allow them in the browser (the lock icon next to the address), then reload.'); return; }
  if (perm === 'none') { box.replaceChildren('This browser cannot show notifications.'); return; }
  const on = el('button', {class: 'btn secondary', text: 'Turn on notifications', 'data-key': 'push'});
  on.onclick = async () => {
    if (await Notification.requestPermission() === 'granted') turnPushOn(true); else drawAlerts();
  };
  keepFocus(box, () => box.replaceChildren(el('span', {text: 'This device does not ring: the alert shows only on this page.'}), on));
}

function priceTyped() {
  const price = parsePrice($('#alertPrice').value);
  draft.price = price > 0 ? price : null;
  const direction = draft.price && directionOf(price, bestNow[$('#alertSide').value]);
  if (direction) $('#alertWhen').value = direction;
  tabs.market.drawItemChart?.();
}
function closeForm() { draft = null; drawAlerts(); tabs.market.drawItemChart?.(); }

function initAlerts() {
  $('#alertAdd').onclick = () => { draft = {price: null}; $('#alertPrice').value = ''; drawAlerts(); tabs.market.drawItemChart?.(); $('#alertPrice').focus(); };
  $('#alertCancel').onclick = () => { closeForm(); $('#alertAdd').focus(); };
  $('#alertPrice').addEventListener('input', priceTyped);
  $('#alertSide').addEventListener('change', priceTyped);
  $('#alertForm').addEventListener('submit', async e => {
    e.preventDefault();
    const set = draft, save = $('#alertSave');
    save.disabled = true;
    const saved = await changeAlerts('POST', '', {type_id: alertItem.type_id, side: $('#alertSide').value, above: $('#alertWhen').value === 'above', price: set.price});
    save.disabled = false;
    // Another item may have been opened meanwhile: its form stays as it is.
    if (saved && draft === set) closeForm();
  });
}
