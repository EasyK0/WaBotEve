import { $, $$, tr } from '/core/i18n.js';
import { api, dateOnly, el, keepFocus, notice, viewApi, when } from '/core/dom.js';
import { statusIcon } from '/core/player-status.js';
export { finishEsi, initEsi, refreshEsi };

// My characters (2.13.0): connect, change and disconnect the own EVE characters. EVE asks only
// for what is ticked here; the features come from the server (panel_esi.FEATURES).
let own = null;

async function refreshEsi() {
  const data = await viewApi('/api/esi');
  // An empty box: a login that ended emptied it (core/login.js).
  if (JSON.stringify(data) !== JSON.stringify(own) || !$('#esiCharacters').firstChild) renderEsi(data);
}
function renderEsi(data) {
  own = data;
  const names = Object.fromEntries(data.features.map(f => [f.key, f.name]));
  const box = $('#esiCharacters');
  keepFocus(box, () => box.replaceChildren(...data.characters.map(c => {
    const again = el('button', {type: 'button', 'data-key': 'again:' + c.id, class: 'btn secondary', text: c.needs_login ? 'Log in again' : 'Change'});
    again.onclick = () => c.needs_login ? startLogin(c.features) : changeCharacter(c);
    const drop = el('button', {type: 'button', 'data-key': 'drop:' + c.id, class: 'btn quiet', text: 'Disconnect'});
    drop.onclick = () => { if (confirm(tr('Disconnect {0}? Its login, position and ship are deleted here at once.').replace('{0}', () => c.name))) disconnect(c); };
    const state = c.needs_login ? 'Needs a new login, last updated {0}' : 'Connected, updated {0}';
    return el('div', {class: 'esichar'},
      el('img', {class: 'av', width: '44', height: '44', alt: '', src: 'https://images.evetech.net/characters/' + c.id + '/portrait?size=64'}),
      el('div', {class: 'g'}, el('b', {text: c.name, translate: 'no'}),
        el('div', {class: c.needs_login ? 'ps-warn' : ''}, statusIcon(c.needs_login ? 'warn' : 'online'), ' ', el('span', {text: tr(state).replace('{0}', when(c.fetched))})),
        el('div', {class: 'muted'}, el('span', {text: 'Used for'}), ': ', ...c.features.flatMap((f, i) => [i ? ', ' : '', el('span', {text: names[f] || f})]), ' · ', el('span', {text: tr('since {0}').replace('{0}', dateOnly(c.connected))}))),
      again, drop);
  })));
  box.append(el('p', {class: data.characters.length ? 'muted' : 'empty', text: data.characters.length ? 'Disconnecting deletes the login, position and ship here at once.' : 'No character connected yet.'}));
  const ticked = $$('#esiFeatures input').filter(i => i.checked).map(i => i.value), first = !$('#esiFeatures').children.length;
  keepFocus($('#esiFeatures'), () => $('#esiFeatures').replaceChildren(...data.features.map(f => {
    const tick = el('input', {type: 'checkbox', 'data-key': f.key, value: f.key});
    tick.checked = first || ticked.includes(f.key); tick.onchange = loginButton;
    return el('label', {class: 'esifeature'}, tick, el('span', {}, el('b', {text: f.name}), el('span', {class: 'muted', text: f.text})));
  })));
  loginButton();
}
function loginButton() {
  const button = $('#esiLogin'), full = own.characters.length >= own.max;
  button.disabled = !own.ready || full || !$$('#esiFeatures input').some(i => i.checked);
  button.textContent = !own.ready ? 'EVE login is not set up yet. An admin does it in Settings.' : full ? 'You have 5 characters. Disconnect one first.' : 'Log in with EVE Online';
}
async function startLogin(features) {
  try { location.href = (await api('/api/esi/login', {method: 'POST', body: {features}})).url; }
  catch (e) { notice(e.message, 'error'); }
}
async function disconnect(c) {
  try { renderEsi(await api('/api/esi/' + c.id, {method: 'DELETE'})); notice(tr('{0} is disconnected.').replace('{0}', () => c.name)); return true; }
  catch (e) { notice(e.message, 'error'); return false; }
}
async function changeCharacter(c) {
  if (confirm(tr('Disconnect {0} and log in with another character?').replace('{0}', () => c.name)) && await disconnect(c)) startLogin(c.features);
}
// Back from EVE's own login page: the address holds "#esi=<code>&<state>" (panel_routes_esi.py).
async function finishEsi(answer) {
  if (answer === 'none') { notice('EVE did not log you in. Try again.', 'error'); return; }
  const [code, state] = answer.split('&').map(decodeURIComponent);
  try { renderEsi(await api('/api/esi/finish', {method: 'POST', body: {code, state}})); notice('Your character is connected.'); }
  catch (e) { notice(e.message, 'error'); }
}
function initEsi() { $('#esiLogin').onclick = () => startLogin($$('#esiFeatures input').filter(i => i.checked).map(i => i.value)); }
