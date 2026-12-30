import { $, $$, NAMES, SYSTEMS, clockSkew, live, me, previewRole, setClockSkew, setLive, tab, tr } from '/core/i18n.js';
import { api, countdown, el, hm, notice, now, pad, q, qp, viewApi, when } from '/core/dom.js';
import { canSee, openTab } from '/core/roles.js';
import { tabs } from '/core/tabs.js';
export { refreshLive, setActionKey, siteView, tick };

// Live ----------------------------------------------------------------------

// The overview (the site board) every 5 s. The tables beside it change on the bot's
// schedule: ranking and history when a site is finished, the killfeed as the bot reads
// zKillboard. They are asked for again when the overview shows another finished site or
// the view changed (server, "View as", login), otherwise once a minute, the kills every
// 30 s like the kill marks on the map: about half the requests of an open Live tab.
const SIDE_SECONDS = {week: 60, day: 60, history: 60, kills: 30, loot: 300};
const sideSeen = {};  // part -> {key, at} of its last answer
function sideDue(part, key) {
  const seen = sideSeen[part], age = seen ? Date.now() - seen.at : -1;
  return !seen || seen.key !== key || !(age >= 0 && age < SIDE_SECONDS[part] * 1000);
}
async function refreshLive() {
  const overview = await viewApi('/api/overview' + q());
  setClockSkew(Date.now() / 1000 - overview.data.now);
  setLive(overview.data);
  renderSystems();
  const view = [q(), previewRole, me && me.username].join('|');
  const sites = view + '|' + SYSTEMS.map(s => { const d = overview.data.systems[s]; return d.today + ':' + (d.last && d.last.payout_at); });
  const side = [];
  const load = (part, key, get) => {
    if (!sideDue(part, key)) return;
    // After a change once more 10 s later: the server shares one ranking and history answer
    // for 5 s, so the first one after a finished site may still be the one from before it.
    const again = sideSeen[part] && sideSeen[part].key !== key ? (SIDE_SECONDS[part] - 10) * 1000 : 0;
    side.push(get().then(() => { sideSeen[part] = {key, at: Date.now() - again}; }));
  };
  if (canSee('ranking')) load('week', sites, () => viewApi('/api/ranking' + qp('period=week')).then(rank => tabs.ranking.renderRanking?.($('#liveRanking'), rank.data.slice(0, 5))));
  if (canSee('ranking')) load('day', sites, () => viewApi('/api/ranking' + qp('period=day')).then(rank => tabs.ranking.renderRanking?.($('#liveRankingDay'), rank.data.slice(0, 5))));
  if (canSee('history')) load('history', sites, async () => tabs.ranking.refreshHistory?.('#liveHistory', 5));
  if (canSee('kills')) load('kills', view, async () => tabs.kills.refreshKills?.('#liveKills', 5));
  load('loot', view, async () => tabs.loot?.refreshLoot?.());
  await Promise.all(side);
}

// Kino, Niarja and Archee share ONE site: it is in one of them at a time.
function siteView(site) {
  const active = site.active, last = site.last, t = now();
  if (active && active.status === 'claimed') {
    return {state: 'Site in progress · ' + NAMES[active.system], big: 'Running: ' + (active.runner || '?'), cls: 'hot', here: active.system,
      sub: 'since ' + hm(active.claimed_at) + ' · found by ' + active.finder};
  }
  if (active) return {state: 'Site reported · ' + NAMES[active.system], big: 'Found: ' + active.finder, cls: 'hot', here: active.system,
    sub: 'reported at ' + hm(active.found_at) + ' · waiting for a runner'};
  // A site marked bugged is the news until the next one is reported or finished (the
  // server drops it then, or after 3 hours): not "Up somewhere" (2026-12-18).
  const bug = site.bugged;
  if (bug) return {state: 'Site bugged · ' + NAMES[bug.system], big: 'Bugged', cls: 'calm', here: null, bugged: bug.system,
    sub: 'marked at ' + hm(bug.at) + ' by ' + bug.by + ' · report the next site when it spawns'};
  if (last && last.respawn_at > t) {
    return {state: 'Respawn in', big: countdown(last.respawn_at - t), cls: '', here: null, spot: 'Respawning',
      sub: 'last site: ' + NAMES[last.system] + ' · payout ' + hm(last.payout_at) + ' · done by ' + last.pilot};
  }
  if (last) return {state: 'Respawned · not reported yet', big: 'Up somewhere', cls: 'calm', here: null, spot: 'Maybe here',
    sub: 'respawned at ' + when(last.respawn_at) + ' in Kino, Niarja or Archee · last site: ' + NAMES[last.system]};
  return {state: 'No data yet', big: '—', cls: 'calm', here: null, spot: 'No data yet', sub: ''};
}

function renderSystems() {
  if (!live) return;
  const view = siteView(live.site);
  const card = $('#site'); card.textContent = '';
  card.append(
    el('h2', {text: 'World Ark Sites'}),
    el('div', {class: 'state', text: view.state}),
    el('div', {class: 'big ' + view.cls, text: view.big, 'data-big': 'site'}),
    el('div', {class: 'sub', text: view.sub}),
    el('div', {class: 'sub', text: 'One site for Kino, Niarja and Archee together · ' + live.site.today + ' done today'}));
  renderSiteActions();
  const root = $('#systems'); root.textContent = '';
  for (const name of SYSTEMS) {
    const data = live.systems[name], last = data.last;
    const here = view.here === name;
    root.append(el('div', {class: 'sys', style: '--c:var(--' + name + ')'},
      el('h2', {text: NAMES[name]}),
      // Where the shared site is not known yet, each card says so instead of a bare dash.
      el('div', {class: 'state', text: here ? 'The site is here' : view.bugged === name ? 'Bugged here' : view.spot || 'No site here'}),
      el('dl', {},
        el('dt', {text: 'Last done here'}), el('dd', {text: last ? last.pilot + ' · ' + when(last.payout_at) : '–'}),
        el('dt', {text: 'Done today'}), el('dd', {text: String(data.today)}))));
  }
}

// Site buttons on the web page (after linking Discord under Account).
let actionKey = null, payoutValue = '';
function setActionKey(value) { actionKey = value; }
function eveNow() { const d = new Date(Date.now() - clockSkew * 1000); return pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes()); }
// HH:MM moved by some minutes, past midnight too (00:02 - 5 = 23:57); an unreadable value starts from now.
function shiftTime(value, minutes) {
  const read = text => { const m = /^(\d{1,2}):(\d{2})$/.exec(text.trim()); return m ? Number(m[1]) * 60 + Number(m[2]) : null; };
  const start = read(value) ?? read(eveNow());
  const t = (((start + minutes) % 1440) + 1440) % 1440;
  return pad(Math.floor(t / 60)) + ':' + pad(t % 60);
}
// The payout time: until the pilot changes it, it follows the EVE clock (tick), so at Done it says
// now. ▲ ▼ change it by a minute (held: again and again), the wheel and ↑ ↓ only on the selected
// field, so scrolling the page never changes it (since 2026-12-20).
function payoutField() {
  const input = el('input', {type: 'text', inputmode: 'numeric', maxlength: '5', placeholder: 'HH:MM', id: 'payoutTime',
    'aria-label': 'Payout time in EVE time'});
  input.value = payoutValue || eveNow();
  const step = n => { input.value = payoutValue = shiftTime(input.value, n); };
  input.oninput = () => { payoutValue = input.value; };
  input.onkeydown = e => { if (e.key === 'ArrowUp' || e.key === 'ArrowDown') { e.preventDefault(); step(e.key === 'ArrowUp' ? 1 : -1); } };
  // One mouse wheel notch is about 100 px (or a line in Firefox): one minute. A touchpad's many
  // small moves add up the same way, so a light swipe does not race through the hour.
  let wheel = 0;
  input.addEventListener('wheel', e => {
    if (document.activeElement !== input || !e.deltaY) return;
    e.preventDefault();
    const move = e.deltaMode ? Math.sign(e.deltaY) * 100 : e.deltaY;
    if (Math.sign(move) !== Math.sign(wheel)) wheel = 0;
    wheel += move;
    while (Math.abs(wheel) >= 100) { step(wheel < 0 ? 1 : -1); wheel -= Math.sign(wheel) * 100; }
  }, {passive: false});
  const arrow = (text, label, n) => {
    const b = el('button', {type: 'button', class: 'btn secondary', text, tabindex: '-1', title: label, 'aria-label': label});
    let timer = null;
    const stop = () => { clearTimeout(timer); timer = null; };
    // Stops too once Live redraws the buttons mid-hold: a removed button gets no pointerup.
    const repeat = delay => { timer = setTimeout(() => { if (!b.isConnected) return stop(); step(n); repeat(80); }, delay); };
    b.onpointerdown = e => {
      if (e.button !== 0) return;
      e.preventDefault(); stop(); b.setPointerCapture?.(e.pointerId); step(n); repeat(400);
    };
    b.onpointerup = b.onpointerleave = b.onpointercancel = stop;
    b.onclick = e => { if (e.detail === 0) step(n); };  // Enter or a screen reader, no pointer
    return b;
  };
  return el('div', {class: 'payoutfield'}, input,
    el('div', {class: 'spin'}, arrow('▲', '1 minute later', 1), arrow('▼', '1 minute earlier', -1)));
}
function renderSiteActions() {
  const root = $('#siteActions');
  const active = live.site.active;
  const undo = active && active.status === 'open' && (live.admin || (active.found_mine && now() - active.found_at < 600));
  const key = [live.board, live.linked, live.admin, live.can_bug, active && active.id, active && active.status, active && active.mine, undo].join('|');
  if (key === actionKey) return;
  actionKey = key; root.textContent = '';
  if (!(active && active.mine)) payoutValue = '';  // a new run starts from the clock again
  if (!live.board) return;
  if (!live.linked) {
    const link = el('a', {href: '#', text: 'Link your Discord account'});
    link.onclick = e => { e.preventDefault(); openTab('account'); };
    root.append(el('div', {class: 'siteacts'}, el('span', {class: 'hint'},
      document.createTextNode('Want to report sites from here? '), link,
      document.createTextNode(' under Account.'))));
    return;
  }
  const box = el('div', {class: 'siteacts'});
  const button = (text, body, cls) => { const b = el('button', {class: 'btn' + (cls ? ' ' + cls : ''), text}); b.onclick = () => siteAction(body); return b; };
  if (!active) {
    box.append(el('span', {class: 'hint', text: 'Found the site?'}), ...SYSTEMS.map(n => button(NAMES[n], {action: 'report', system: n})));
  } else if (active.status === 'open') {
    box.append(button("I'm running it", {action: 'claim', site_id: active.id}));
    // Your own report, first 10 minutes: Release takes the misclick back (ping removed).
    if (undo) { const b = button('Release', {action: 'release', site_id: active.id}, 'secondary'); b.title = 'Clicked the wrong system? Take your report back, as if never sent.'; box.append(b); }
    box.append(button('Gone', {action: 'gone', site_id: active.id}, 'secondary'));
  } else if (active.mine) {
    const field = payoutField(), input = field.querySelector('input');
    const done = el('button', {class: 'btn', text: 'Done'});
    done.onclick = () => siteAction({action: 'done', site_id: active.id, payout: input.value.trim()});
    box.append(el('div', {}, el('label', {text: 'Payout (EVE time)', for: 'payoutTime'}), field), done,
      button('Release', {action: 'release', site_id: active.id}, 'secondary'));
  } else if (live.admin) {
    // Admin: give someone else's run back to the board, or clear the site.
    box.append(el('span', {class: 'hint', text: 'Admin:'}),
      button('Release', {action: 'release', site_id: active.id}, 'secondary'),
      button('Gone', {action: 'gone', site_id: active.id}, 'secondary'));
  } else {
    box.append(el('span', {class: 'hint', text: 'Someone else is running it.'}));
  }
  root.append(box);
  // Same rules as Gone: an open site anyone, a run only its pilot or an admin.
  // Only for roles with that right (can_bug).
  if (live.can_bug && active && (active.status === 'open' || active.mine || live.admin)) root.append(bugZone(active));
  if (siteBusy) $$('#siteActions button').forEach(b => b.disabled = true);
}

// "Site bugged" sits on its own, away from the other buttons, and asks first (2026-12-03):
// the first click only opens the question, which closes by itself after 15 seconds.
function bugZone(active) {
  const zone = el('div', {class: 'sitebug'});
  let timer = null;
  const closed = () => {
    clearTimeout(timer);
    zone.textContent = '';
    const open = el('button', {class: 'btn secondary bugbtn', type: 'button', text: '⚠️ Site bugged'});
    open.disabled = siteBusy;  // closed by the timer while another action is on its way (audit 6, 6B-1)
    open.title = 'The site broke in the game and cannot be finished? Take it off the board and tell Discord.';
    open.onclick = asking;
    zone.append(open);
  };
  const asking = () => {
    zone.textContent = '';
    const yes = el('button', {class: 'btn danger', type: 'button', text: 'Yes, it is bugged'});
    yes.onclick = () => { clearTimeout(timer); siteAction({action: 'bugged', site_id: active.id}); };
    const no = el('button', {class: 'btn secondary', type: 'button', text: 'Cancel'});
    no.onclick = closed;
    yes.disabled = siteBusy;
    zone.append(el('p', {class: 'bugask', text: 'Is the ' + NAMES[active.system] + ' site bugged? It is taken off the board, nothing is recorded, and Discord is told.'}), yes, no);
    timer = setTimeout(closed, 15000);
  };
  closed();
  return zone;
}

// One site action at a time (audit 6, 6B-1): buttons drawn again while one is on its way
// (the bugged question closing by itself after 15 s, a refresh) must not send a second one.
let siteBusy = false;
async function siteAction(body) {
  if (siteBusy) return;
  siteBusy = true;
  $$('#siteActions button').forEach(b => b.disabled = true);
  try {
    const {id} = await api('/api/site' + q(), {method: 'POST', body});
    let result = {done: false};
    for (let i = 0; i < 20 && !result.done; i++) {
      await new Promise(r => setTimeout(r, 1000));
      result = await api('/api/site/' + id);
    }
    if (!result.done) notice('The bot has not answered yet. Check Discord in a moment.', 'error');
    else notice(result.message, result.ok ? undefined : 'error');
    if (result.ok) payoutValue = '';
  } catch (e) { notice(e.message, 'error'); }
  finally { siteBusy = false; }
  actionKey = null;
  await refreshLive().catch(() => {});
}

function tick() {
  if (tab !== 'live' || !live) return;
  const payout = $('#payoutTime');
  if (payout && !payoutValue && document.activeElement !== payout && payout.value !== eveNow()) payout.value = eveNow();
  const view = siteView(live.site), big = $('[data-big="site"]');
  if (big && big.textContent !== tr(view.big)) renderSystems();
}
