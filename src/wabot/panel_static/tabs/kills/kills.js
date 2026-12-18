import '/tabs/ranking/ranking.js';  // runs before this file (load order, ADR 0004)
import { $, $$ } from '/core/i18n.js';
import { api, el, isStale, isk, notice, now, viewApi, viewChanged, when } from '/core/dom.js';
import { openTab } from '/core/roles.js';
import { kpi } from '/tabs/intel/intel.js';
export { groupText, img, killName, refreshKills, setKillOpen, setRosterLoaded, systemName };

// Killboard: our own zKillboard for Pochven. Names come from the server.
let killView = 'all', killOpen = null;
function setKillOpen(value) { killOpen = value; }
const IMG = 'https://images.evetech.net/';
function img(kind, id, size, px) {
  if (!id) return el('span', {style: 'display:inline-block;width:' + px + 'px;height:' + px + 'px'});
  const path = kind === 'char' ? 'characters/' + id + '/portrait' : kind === 'corp' ? 'corporations/' + id + '/logo' :
    kind === 'alli' ? 'alliances/' + id + '/logo' : kind === 'render' ? 'types/' + id + '/render' : 'types/' + id + '/icon';
  return el('img', {src: IMG + path + '?size=' + size, width: px, height: px, alt: '', loading: 'lazy'});
}
function killName(names, id, fallback) { return id ? (names[id] || '#' + id) : (fallback || '–'); }
function groupText(names, p) {
  return [p.corporation ? killName(names, p.corporation) : null, p.alliance ? killName(names, p.alliance) : null].filter(Boolean).join(' / ');
}
function systemName(kill, names) { return kill.system || killName(names, kill.system_id, '?'); }
function finalBlow(kill) { return (kill.party || []).find(p => p.final) || (kill.party || [])[0] || null; }

async function refreshKills(selector, limit) {
  const big = selector === '#kills';
  const data = await viewApi('/api/kills' + (big && killView === 'ours' ? '?view=ours' : ''));
  const names = data.names || {}, root = $(selector); root.textContent = '';
  const kills = data.kills.slice(0, limit);
  if (big) { renderKillStats(data); renderRoster().catch(() => {}); }
  if (!kills.length) {
    root.append(el('p', {class: 'empty', text: big && killView === 'ours'
      ? (data.alliances.length ? 'No kills or losses of the 7.62 alliances in Pochven lately.' : 'No alliances chosen yet. An admin picks them for the Discord alliance feed.')
      : 'No recent Pochven kills, or the killfeed is off.'}));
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
        el('div', {class: 'grp', text: kill.attackers ? (kill.solo ? 'solo' : kill.attackers + ' pilots') : ''})));
    row.onclick = () => {
      if (!big) { killOpen = kill.id; openTab('kills'); return; }
      killOpen = killOpen === kill.id ? null : kill.id;
      $$('#kills tr.km').forEach(r => r.classList.remove('open'));
      if (killOpen) row.classList.add('open');
      renderKillDetail(kill, names);
    };
    table.append(row);
  }
  root.append(table);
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
  $('#rosterTitle').textContent = '7.62 pilots · ' + data.pilots.length;
  const root = $('#roster'); root.textContent = '';
  if (!data.pilots.length) { root.append(el('p', {class: 'empty', text: 'No pilots yet. An admin adds them under Settings.'})); return; }
  for (const pilot of data.pilots) root.append(el('div', {}, img('char', pilot.id, 64, 28), el('span', {text: pilot.now || pilot.name, class: pilot.id ? '' : 'muted', title: pilot.id ? (pilot.now ? 'Listed as ' + pilot.name : '') : 'Not found in EVE'})));
}

function renderKillStats(data) {
  const root = $('#killStats'); root.textContent = '';
  const day = data.kills.filter(k => now() - k.time < 86400);
  const value = day.reduce((sum, k) => sum + (k.value || 0), 0);
  const top = data.kills.reduce((best, k) => (k.value || 0) > ((best && best.value) || 0) ? k : best, null);
  const cards = [kpi('Kills · 24 h', String(day.length), data.kills.length + ' on the board'), kpi('ISK destroyed · 24 h', isk(value), 'total value')];
  if (killView === 'ours') {
    const kills = day.filter(k => k.side === 'kill'), losses = day.filter(k => k.side === 'loss');
    cards.push(kpi('Kills / losses · 24 h', kills.length + ' / ' + losses.length,
      isk(kills.reduce((s, k) => s + (k.value || 0), 0)) + ' killed · ' + isk(losses.reduce((s, k) => s + (k.value || 0), 0)) + ' lost'));
  }
  if (top) cards.push(kpi('Biggest kill', isk(top.value || 0), top.victim && top.victim.ship ? killName(data.names, top.victim.ship) : systemName(top, data.names)));
  root.append(...cards);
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
$('#killShade').onclick = closeKill;
document.addEventListener('keydown', e => { if (e.key === 'Escape' && killOpen && !$('#killDetail').classList.contains('hidden')) closeKill(); });

$$('#killViews button').forEach(b => b.onclick = () => {
  killView = b.dataset.view; killOpen = null; viewChanged();
  $$('#killViews button').forEach(x => x.classList.toggle('active', x === b));
  refreshKills('#kills', 150).catch(e => { if (!isStale(e)) notice(e.message, 'error'); });
});
