import { $, $$ } from '/core/i18n.js';
import { api, dateLang, el, isStale, isk, notice, now, viewApi, viewChanged, when } from '/core/dom.js';
import { openTab } from '/core/roles.js';
import { groupText, img, killName, kpi, systemName } from '/tabs/intel/intel.js';
export { initKills, refreshKills, setKillOpen, setRosterLoaded };

// Killboard: our own zKillboard for Pochven. Names come from the server.
let killView = 'all', killOpen = null;
function setKillOpen(value) { killOpen = value; }
function finalBlow(kill) { return (kill.party || []).find(p => p.final) || (kill.party || [])[0] || null; }

async function refreshKills(selector, limit) {
  const big = selector === '#kills';
  const ours = big && killView !== 'all';
  const data = await viewApi('/api/kills' + (ours ? '?view=' + killView + (iskMonth ? '&month=' + iskMonth : '') : ''));
  const names = data.names || {}, root = $(selector);
  // The list is drawn again every few seconds: a row reached with Tab keeps the focus.
  const focused = root.contains(document.activeElement) ? document.activeElement.dataset.kill : null;
  root.textContent = '';
  const kills = data.kills.slice(0, limit);
  if (big) { renderKillStats(data); renderIsk(ours ? data.isk : null); renderRoster().catch(() => {}); }
  if (!kills.length) {
    root.append(el('p', {class: 'empty', text: big && killView === 'ours'
      ? (data.alliances.length ? 'No kills or losses of the 7.62 alliances in Pochven lately.' : 'No alliances chosen yet. An admin picks them for the Discord alliance feed.')
      : ours ? 'No kills or losses of ' + groupLabel() + ' in Pochven lately.' : 'No recent Pochven kills, or the killfeed is off.'}));
    return;
  }
  const table = el('table', {class: 'kb'});
  for (const kill of kills) {
    const v = kill.victim || {}, fb = finalBlow(kill);
    const row = el('tr', {class: 'km' + (killOpen === kill.id && big ? ' open' : '')},
      el('td', {style: 'width:40px'}, img('icon', v.ship, 64, 36)),
      el('td', {class: 'kw'},
        kill.side ? el('span', {class: 'side s-' + kill.side, text: kill.side.toUpperCase()}) : null,
        el('b', {text: v.ship ? killName(names, v.ship) : 'Ship'}),
        document.createTextNode(' · '),
        el('span', {class: (kill.ours || []).includes(v.character) ? 'ours' : '', text: v.character ? killName(names, v.character) : (v.ship ? '' : 'Kill')}),
        el('div', {class: 'grp', text: groupText(names, v) || ' '})),
      big ? el('td', {class: 'kw hide-sm hide-open'},
        el('span', {class: 'grp', text: 'Final blow '}),
        el('span', {class: fb && (kill.ours || []).includes(fb.character) ? 'ours' : '', text: fb && fb.character ? killName(names, fb.character) : (fb && fb.ship ? killName(names, fb.ship) : '–')}),
        el('div', {class: 'grp', text: fb ? groupText(names, fb) || ' ' : ' '})) : null,
      el('td', {class: 'kw'}, el('span', {text: systemName(kill, names)}),
        el('div', {class: 'grp', text: when(kill.time)})),
      el('td', {class: 'n'},
        el('div', {class: 'isk' + (kill.value >= 1e9 ? ' big1' : ''), text: kill.value !== null && kill.value !== undefined ? isk(kill.value) : '–'}),
        el('div', {class: 'grp', text: kill.attackers ? (kill.solo ? 'solo' : (kill.attackers === 1 ? '1 pilot' : kill.attackers + ' pilots')) : ''})));
    row.onclick = () => {
      if (!big) { killOpen = kill.id; openTab('kills'); return; }
      killOpen = killOpen === kill.id ? null : kill.id;
      $$('#kills tr.km').forEach(r => r.classList.remove('open'));
      if (killOpen) row.classList.add('open');
      renderKillDetail(kill, names);
    };
    // Keyboard too: Tab to a row, Enter or Space opens it.
    row.tabIndex = 0;
    row.dataset.kill = kill.id;
    row.setAttribute('role', 'button');
    row.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); row.onclick(); } };
    table.append(row);
  }
  root.append(table);
  if (focused) [...table.rows].find(r => r.dataset.kill === focused)?.focus({preventScroll: true});
  if (big) renderKillDetail(kills.find(k => k.id === killOpen) || null, names);
}

let rosterLoaded = null;
function setRosterLoaded(value) { rosterLoaded = value; }
async function renderRoster() {
  const box = $('#rosterBox');
  box.classList.toggle('hidden', killView !== 'ours');
  if (killView !== 'ours') return;
  if (rosterLoaded && Date.now() - rosterLoaded.at < 60000) return;
  const data = await api('/api/roster');
  rosterLoaded = {at: Date.now()};
  $('#rosterTitle').textContent = '7.62 pilots · ' + data.pilots.length + (data.unknown ? ' · ' + data.unknown + ' not found in EVE' : '');
  const root = $('#roster'); root.textContent = '';
  if (!data.pilots.length) { root.append(el('p', {class: 'empty', text: 'No pilots yet. An admin adds them under Settings.'})); return; }
  for (const pilot of data.pilots) root.append(el('div', {}, img('char', pilot.id, 64, 28), el('span', {text: pilot.now || pilot.name, class: pilot.id ? '' : 'muted', title: pilot.id ? (pilot.now ? 'Listed as ' + pilot.name : '') : 'Not found in EVE'})));
}

function renderKillStats(data) {
  const root = $('#killStats'); root.textContent = '';
  $('#killTitle').textContent = killView === 'all' ? 'Killboard · Pochven only' : 'Killboard · ' + groupLabel() + ' in Pochven';
  // The list stops at 150 kills: the cards use the server's totals, not the list.
  const part = data.isk && data.isk.today && data.isk.today.pochven;
  let cards;
  if (part) {
    cards = [kpi('Pochven · today', String(part.kills + part.losses), part.kills + ' kills · ' + part.losses + ' losses'),
      kpi('ISK in Pochven · today', isk(part.killed + part.lost), 'killed + lost · EVE time')];
  } else {
    const listed = data.kills.filter(k => now() - k.time < 86400);
    const day = data.day && data.day.kills ? data.day : {kills: listed.length, value: listed.reduce((sum, k) => sum + (k.value || 0), 0)};
    cards = [kpi('Kills · 24 h', String(day.kills), data.kills.length + ' on the board'), kpi('ISK destroyed · 24 h', isk(day.value), 'total value')];
  }
  // Biggest kill: over the same 24 h as the cards from the server; in the 7.62, ISEEU and
  // Texas views only their kills (never a loss), and only the board has those.
  const biggest = (list, label) => {
    const top = list.reduce((best, k) => (k.value || 0) > ((best && best.value) || 0) ? k : best, null);
    return top ? kpi(label, isk(top.value || 0), top.victim && top.victim.ship ? killName(data.names, top.victim.ship) : systemName(top, data.names)) : null;
  };
  const dayTop = !part && data.day && data.day.top;
  if (dayTop) {
    const listed = data.kills.find(k => k.id === dayTop.id);
    cards.push(listed ? biggest([listed], 'Biggest kill · 24 h') : kpi('Biggest kill · 24 h', isk(dayTop.value || 0), when(dayTop.time)));
  } else {
    const top = biggest(data.kills.filter(k => part ? k.side === 'kill' : now() - k.time < 86400), part ? 'Biggest kill · on the board' : 'Biggest kill · 24 h');
    if (top) cards.push(top);
  }
  root.append(...cards);
}

// ISK killed and lost by the 7.62 alliances anywhere in EVE (2.1.0). Days and weeks are
// EVE time (UTC), weeks Monday to Sunday; the server sums them, this only draws them.
let iskPeriod = 'today', iskMonth = '';
// The killboard button's text: 7.62, ISEEU, ARK.
const groupLabel = () => ($(`#killViews button[data-view="${killView}"]`) || {}).textContent || killView;
const DAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const utcDate = (stamp, options) => new Date(stamp * 1000).toLocaleDateString(dateLang(), {timeZone: 'UTC', ...options});
const iskSign = v => (v < 0 ? '−' : '+') + isk(Math.abs(v));
const iskEff = (killed, lost) => killed + lost > 0 ? Math.round(100 * killed / (killed + lost)) : null;
function iskTotal(part) {
  return {killed: part.pochven.killed + part.other.killed, kills: part.pochven.kills + part.other.kills,
    lost: part.pochven.lost + part.other.lost, losses: part.pochven.losses + part.other.losses};
}
function shiftMonth(key, step) {
  const [y, m] = key.split('-').map(Number), d = new Date(Date.UTC(y, m - 1 + step, 1));
  return d.getUTCFullYear() + '-' + String(d.getUTCMonth() + 1).padStart(2, '0');
}
function reloadIsk() {
  viewChanged();
  refreshKills('#kills', 150).catch(e => { if (!isStale(e)) notice(e.message, 'error'); });
}
function renderIsk(data) {
  const box = $('#iskBox');
  box.classList.toggle('hidden', !data);
  if (!data) return;
  box.textContent = '';
  const part = data[iskPeriod], all = iskTotal(part);
  const title = {
    today: 'Today · EVE time · ' + utcDate(part.start, {weekday: 'short', day: 'numeric', month: 'short'}),
    week: 'This week · ' + utcDate(part.start, {day: 'numeric', month: 'short'}) + ' – ' + utcDate(part.start + 6 * 86400, {day: 'numeric', month: 'short'}),
    last: 'Last week · ' + utcDate(part.start, {day: 'numeric', month: 'short'}) + ' – ' + utcDate(part.start + 6 * 86400, {day: 'numeric', month: 'short'}),
    month: 'Month · ' + utcDate(part.start, {month: 'long', year: 'numeric'})}[iskPeriod];
  const chips = el('div', {class: 'chips'});
  for (const [value, text] of [['today', 'Today'], ['week', 'This week'], ['last', 'Last week'], ['month', 'Month']]) {
    const b = el('button', {type: 'button', class: value === iskPeriod ? 'active' : '', text});
    b.onclick = () => { iskPeriod = value; renderIsk(data); };
    chips.append(b);
  }
  const top = el('div', {class: 'top'}, el('p', {class: 'label', text: 'ISK · ' + groupLabel() + ' · ' + title}), chips);
  if (iskPeriod === 'month') {
    const current = new Date(data.now * 1000).getUTCFullYear() + '-' + String(new Date(data.now * 1000).getUTCMonth() + 1).padStart(2, '0');
    const prev = el('button', {type: 'button', class: 'btn secondary', title: 'Month before', text: '‹'});
    const next = el('button', {type: 'button', class: 'btn secondary', title: 'Month after', text: '›'});
    prev.disabled = !!data.first && part.key <= data.first;
    next.disabled = part.key >= current;
    prev.onclick = () => { iskMonth = shiftMonth(part.key, -1); reloadIsk(); };
    next.onclick = () => { iskMonth = shiftMonth(part.key, 1); reloadIsk(); };
    top.append(el('div', {class: 'iskmonth'}, prev, next));
  }
  const eff = iskEff(all.killed, all.lost);
  const effBar = el('div', {class: 'effbar'}, el('i', {style: 'width:' + (eff === null ? 0 : eff) + '%'}));
  if (eff === null) effBar.classList.add('none');
  const kpis = el('div', {class: 'iskk'},
    kpi('ISK killed', isk(all.killed), all.kills + ' kills · Pochven ' + isk(part.pochven.killed)),
    kpi('ISK lost', isk(all.lost), all.losses + ' losses · Pochven ' + isk(part.pochven.lost)),
    kpi('Balance', iskSign(all.killed - all.lost), 'killed − lost'),
    kpi('ISK efficiency', eff === null ? '–' : eff + '%'));
  const [killedV, lostV, balanceV, effCard] = kpis.querySelectorAll('.kpi');
  killedV.querySelector('.v').classList.add('up');
  lostV.querySelector('.v').classList.add('down');
  balanceV.querySelector('.v').classList.add(all.killed >= all.lost ? 'up' : 'down');
  effCard.append(effBar);
  const table = el('table', {}, el('tr', {}, ...['Where', 'Killed', 'Lost', 'Balance', 'Eff.'].map(t => el('th', {text: t}))));
  const row = (name, x, cls) => {
    const e = iskEff(x.killed, x.lost);
    table.append(el('tr', {class: cls || ''}, el('td', {text: name}),
      el('td', {class: 'up'}, document.createTextNode(isk(x.killed)), el('div', {class: 'grp', text: x.kills + ' kills'})),
      el('td', {class: 'down'}, document.createTextNode(isk(x.lost)), el('div', {class: 'grp', text: x.losses + ' losses'})),
      el('td', {text: iskSign(x.killed - x.lost)}),
      el('td', {text: e === null ? '–' : e + '%'})));
  };
  row('Pochven', part.pochven); row('Rest of EVE', part.other); row('Whole EVE', all, 'tot');
  const month = iskPeriod === 'month';
  const bars = part.days || data.days;  // month and last week carry their own days
  const max = Math.max(1, ...bars.map(b => Math.max(b.killed, b.lost)));
  const today = Math.floor(data.now / 86400) * 86400;
  const chart = el('div', {class: 'iskdays' + (month ? ' month' : '')});
  for (const b of bars) {
    const name = month ? String(new Date(b.start * 1000).getUTCDate()) : DAY_NAMES[(new Date(b.start * 1000).getUTCDay() + 6) % 7];
    chart.append(el('div', {class: 'd' + (b.start === today ? ' today' : '') + (b.start > today ? ' future' : ''),
      title: utcDate(b.start, {weekday: 'short', day: 'numeric', month: 'short'}) + ': ' + isk(b.killed) + ' killed, ' + isk(b.lost) + ' lost'},
      el('div', {class: 'pair'}, el('i', {class: 'k', style: 'height:' + (b.killed / max * 100) + '%'}), el('i', {class: 'l', style: 'height:' + (b.lost / max * 100) + '%'})),
      el('span', {text: name})));
  }
  const legend = el('div', {class: 'legend'}, el('span', {}, el('b', {class: 'k'}), document.createTextNode('killed')), el('span', {}, el('b', {class: 'l'}), document.createTextNode('lost')));
  const loading = data.loading || [];
  const wait = loading.length ? el('p', {class: 'isknote iskwait', text: 'Loading the history from zKillboard: ' + loading.length +
    (loading.length === 1 ? ' month' : ' months') + ' left (' + loading[0] + (loading.length > 1 ? ' – ' + loading[loading.length - 1] : '') + '). Numbers still grow until it is done.'}) : null;
  box.append(top, ...(wait ? [wait] : []), kpis,
    el('div', {class: 'isksplit'}, table, el('div', {}, el('p', {class: 'label', text: month ? 'Day by day' : iskPeriod === 'last' ? 'Last week day by day' : 'This week day by day'}), chart, legend)),
    el('p', {class: 'isknote', text: 'Kills and losses of ' + (killView === 'ours' ? 'the 7.62 alliances' : groupLabel()) + ' anywhere in EVE. Days and weeks in EVE time (UTC), week Monday–Sunday. Full killmail value as on zKillboard. Pods count only when worth over 10k ISK (implants).'}));
}

function closeKill() {
  killOpen = null;
  $$('#kills tr.km').forEach(r => r.classList.remove('open'));
  renderKillDetail(null, {});
}
function renderKillDetail(kill, names) {
  const root = $('#killDetail');
  // The list is drawn again every few seconds: stay where the reader was.
  const top = kill && root.dataset.kill === String(kill.id) ? root.scrollTop : 0;
  root.textContent = '';
  root.dataset.kill = kill ? String(kill.id) : '';
  root.classList.toggle('hidden', !kill);
  $('#killGrid').classList.toggle('open', !!kill);
  $('#killShade').classList.toggle('hidden', !kill);
  if (!kill) return;
  root.style.setProperty('--hh', document.querySelector('header').offsetHeight + 'px');
  const close = el('button', {class: 'kclose', type: 'button', title: 'Close (Esc)', 'aria-label': 'Close', text: '×'});
  close.onclick = closeKill; root.append(close);
  const v = kill.victim || {};
  const head = el('div', {class: 'head'},
    img('render', v.ship, 128, 96), img('char', v.character, 128, 96),
    el('div', {},
      el('p', {class: 'label', text: 'Killmail · ' + systemName(kill, names) + ' · ' + when(kill.time)}),
      el('h3', {}, kill.side ? el('span', {class: 'side s-' + kill.side, text: kill.side.toUpperCase()}) : null,
        document.createTextNode(v.character ? killName(names, v.character) : 'Unknown pilot')),
      el('div', {text: v.ship ? killName(names, v.ship) : (kill.victim ? 'Ship' : 'Details were not recorded for this older kill.')}),
      el('div', {class: 'grp muted', text: groupText(names, v)}),
      el('div', {class: 'row', style: 'gap:6px;margin-top:6px'}, img('corp', v.corporation, 64, 32), img('alli', v.alliance, 64, 32))));
  const money = x => x === null || x === undefined ? '–' : isk(x);
  const vals = el('div', {class: 'vals'},
    el('div', {}, el('span', {class: 'grp', text: 'Total value'}), el('b', {text: money(kill.value)})),
    el('div', {}, el('span', {class: 'grp', text: 'Destroyed'}), el('b', {text: money(kill.destroyed)})),
    el('div', {}, el('span', {class: 'grp', text: 'Dropped'}), el('b', {text: money(kill.dropped)})),
    el('div', {}, el('span', {class: 'grp', text: 'Damage taken'}), el('b', {text: v.damage ? v.damage.toLocaleString('en-US') : '–'})),
    el('div', {}, el('span', {class: 'grp', text: 'Attackers'}), el('b', {text: kill.attackers ? String(kill.attackers) + (kill.solo ? ' · solo' : '') : '–'})));
  const party = kill.party || [];
  const table = el('table', {class: 'kb'});
  table.append(el('tr', {}, el('th'), el('th', {text: 'Pilot · ship'}), el('th', {}), el('th', {class: 'n', text: 'Damage'})));
  const total = v.damage || party.reduce((s, p) => s + p.damage, 0) || 1;
  for (const p of party) {
    const share = Math.round(100 * p.damage / total);
    table.append(el('tr', {},
      el('td', {style: 'width:40px'}, img('char', p.character, 64, 36)),
      el('td', {class: 'kw'},
        el('b', {class: (kill.ours || []).includes(p.character) ? 'ours' : '', text: p.character ? killName(names, p.character) : (p.ship ? killName(names, p.ship) : 'NPC')}),
        p.final ? el('span', {class: 'fb', text: 'FINAL BLOW'}) : null,
        el('div', {class: 'grp', text: groupText(names, p) || ' '}),
        p.character && p.ship ? el('div', {class: 'grp', text: killName(names, p.ship) + (p.weapon && p.weapon !== p.ship ? ' · ' + killName(names, p.weapon) : '')}) : null),
      el('td', {style: 'width:40px'}, img('icon', p.ship, 64, 36)),
      el('td', {class: 'n'}, el('span', {text: p.damage.toLocaleString('en-US') + ' · ' + share + '%'}),
        el('div', {class: 'dmg'}, el('i', {style: 'width:' + Math.min(100, share) + '%'})))));
  }
  const more = kill.attackers && kill.attackers > party.length ? el('p', {class: 'muted small', text: 'Showing the ' + party.length + ' attackers with the most damage of ' + kill.attackers + '.'}) : null;
  const link = el('p', {class: 'small'}, el('a', {href: 'https://zkillboard.com/kill/' + encodeURIComponent(kill.id) + '/', target: '_blank', rel: 'noopener noreferrer', text: 'Full killmail on zKillboard ↗'}));
  root.append(el('div', {class: 'kd'}, head, vals, party.length ? table : null, more, link));
  root.scrollTop = top;
}

function initKills() {
  $('#killShade').onclick = closeKill;
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !e.defaultPrevented && killOpen && !$('#killDetail').classList.contains('hidden')) closeKill(); });
  $$('#killViews button').forEach(b => b.onclick = () => {
    killView = b.dataset.view; killOpen = null; viewChanged(); iskMonth = '';
    $$('#killViews button').forEach(x => x.classList.toggle('active', x === b));
    refreshKills('#kills', 150).catch(e => { if (!isStale(e)) notice(e.message, 'error'); });
  });
}
