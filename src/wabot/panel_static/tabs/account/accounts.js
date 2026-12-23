import { $, LANGS, me, roles, tr, useLang } from '/core/i18n.js';
import { api, clearNotice, dateOnly, el, hm, keepFocus, notice, stamp, when } from '/core/dom.js';
import { langOptions } from '/core/login.js';
import { STATUS_WORDS, statusIcon } from '/core/player-status.js';
import { applyAccess, takeRoles } from '/core/roles.js';
import { tabs } from '/core/tabs.js';
import {
  drawRoles, people, roleDot, roleField, roleTag, roleWord, setPeople
} from '/tabs/account/role-parts.js';
import { avatarImg } from '/tabs/chat/chat.js';
export { initAccounts, loadAudit, loadUsers, openAccount, resetAccounts };

// Accounts ----------------------------------------------------------------------

// The list on the left, the open profile on the right; ticking people turns the right side
// into "give one role to all of them". On a phone it is one or the other.
// `fresh`: the password just made for somebody, on show until it is closed.
let fresh = null, shownCode = null, esiFilter = 'all', openUser = null, bulkRole = null, drawField = null, fieldOf = null, picked = new Set();
// The roles an invite code and the shared code will give, and what draws them again.
const codeRoles = {invite: new Set(), shared: new Set()}, drawCodes = [];

const opensFor = (user, tab) => user.roles.some(id => roles && roles[id] && roles[id].tabs.includes(tab));
// Nobody gives an admin a role (they have every right), and only an admin changes a
// moderator, the moderator's own account included (the server refuses it).
const canChange = user => me.admin || !(user.admin || opensFor(user, 'users'));
const canPick = user => !user.admin && canChange(user);
const lockedRole = role => role.admin_only && !me.admin;
// The name people see; the login where the account is gone.
const shownName = login => people.find(u => u.username === login)?.name || login;
const roleNames = user => user.roles.filter(id => roles && roles[id]).map(id => roles[id]);

// The state of a player's EVE logins: a broken one counts before the working ones.
const esiState = user => !(user.characters || []).length ? 'none' : user.characters.some(c => c.needs_login) ? 'broken' : 'ok';
// A new account, or a character of someone who does not see the others on the map yet.
const waits = user => user.pending || (!user.admin && !opensFor(user, 'approved') && esiState(user) !== 'none');

function renderUsers(users = people) {
  setPeople(users);
  const names = new Map(users.map(u => [u.username, u]));
  for (const name of picked) if (!names.has(name) || !canPick(names.get(name))) picked.delete(name);
  if (!names.has(openUser)) { openUser = null; $('#accounts').classList.remove('viewing'); }
  const connected = users.filter(u => esiState(u) !== 'none'), waiting = users.filter(waits).length;
  $('#usersCount').classList.toggle('hidden', !me.admin);
  $('#usersCount').replaceChildren(el('span', {text: tr('{0} of {1} have a character connected.').replace('{0}', connected.length).replace('{1}', users.length)}), ' ',
    waiting ? el('b', {class: 'todo', text: tr(waiting === 1 ? '{0} waits for your approval.' : '{0} wait for your approval.').replace('{0}', waiting)}) : '');
  keepFocus($('#usersFilter'), () => $('#usersFilter').replaceChildren(...(me.admin ? [['all', 'All'], ['ok', 'Connected'], ['broken', 'Needs a new login'], ['none', 'Not connected']] : []).map(([key, text]) => {
    const b = el('button', {type: 'button', class: esiFilter === key ? 'active' : '', 'aria-pressed': String(esiFilter === key), text});
    b.onclick = () => { esiFilter = key; renderUsers(); };
    return b;
  })));
  const rows = shownUsers(), first = rows.filter(waits), rest = rows.filter(u => !first.includes(u));
  if (!openUser && rows.length) openUser = (first[0] || rest[0]).username;
  const title = text => el('p', {class: 'rolegroup', text});
  keepFocus($('#users'), () => $('#users').replaceChildren(
    ...(first.length ? [title('Waiting for approval'), ...first.map(userRow), ...(rest.length ? [title('Everyone else')] : [])] : []), ...rest.map(userRow),
    ...(rows.length ? [] : [el('p', {class: 'empty', text: 'Nobody matches.'})])));
  const free = rows.filter(canPick), all = free.length > 0 && free.every(u => picked.has(u.username));
  $('#usersPick').textContent = all ? 'Untick everyone' : 'Tick everyone shown';
  $('#usersPick').disabled = !free.length;
  $('#usersPick').onclick = () => { if (all) picked.clear(); else for (const u of free) picked.add(u.username); renderUsers(); };
  $('#usersGive').classList.toggle('hidden', !picked.size);
  $('#usersGive').textContent = tr('Give a role to {0}').replace('{0}', picked.size);
  $('#accountView').classList.toggle('hidden', !!picked.size || !openUser);
  $('#bulkView').classList.toggle('hidden', !picked.size);
  if (picked.size) renderBulk(); else renderProfile(names.get(openUser));
  tabs.roleCard.renderRoleCard?.();
}
// The search finds a name, a login, a character or a role.
function shownUsers() {
  const wanted = $('#usersFind').value.trim().toLowerCase();
  const words = u => [u.name, u.username, ...(u.characters || []).map(c => c.name), ...roleNames(u).flatMap(r => r.built_in ? [r.name, tr(r.name)] : [r.name])];
  return people.filter(u => (!me.admin || esiFilter === 'all' || esiState(u) === esiFilter) && (!wanted || words(u).some(n => n.toLowerCase().includes(wanted))));
}
function userRow(user) {
  const count = roleNames(user).length, broken = esiState(user) === 'broken';
  const note = user.pending ? el('small', {class: 'todo', text: 'waiting for approval'}) : waits(user) ? el('small', {class: 'todo', text: 'no Fleet map role yet'})
    : el('small', {text: user.admin ? 'Admin' : count ? tr(count === 1 ? '{0} role' : '{0} roles').replace('{0}', count) : 'No roles'});
  const tick = el('input', {type: 'checkbox', 'data-key': 'pick:' + user.username, 'aria-label': tr('Pick {0}').replace('{0}', () => user.name)});
  tick.checked = picked.has(user.username); tick.disabled = !canPick(user);
  tick.onchange = () => { if (tick.checked) picked.add(user.username); else picked.delete(user.username); renderUsers(); };
  const on = !picked.size && user.username === openUser;
  const open = el('button', {type: 'button', class: 'rolerow', 'data-key': 'user:' + user.username, 'aria-pressed': String(on)}, avatarImg(user.avatar),
    el('span', {class: 'g'}, el('b', {text: user.name, translate: 'no'}), note), broken ? el('span', {class: 'needslogin', role: 'img', title: STATUS_WORDS.warn}, statusIcon('warn')) : '');
  open.onclick = () => openAccount(user.username);
  return el('div', {class: 'userrow' + (on || tick.checked ? ' on' : '')}, el('label', {class: 'pick'}, tick), open);
}
function openAccount(name) {
  if (fresh?.login !== name) fresh = null;
  picked = new Set(); openUser = name;
  $('#accounts').classList.add('viewing');
  renderUsers();
  showAccounts();
}
// From the Roles card, or on a phone, the profile (or what is given to many) may be out of sight.
function showAccounts() {
  const top = $('#accounts').getBoundingClientRect().top;
  if (top < 0 || top > innerHeight / 2) $('#accounts').scrollIntoView({block: 'start'});
}

function renderProfile(user) {
  if (!user) return;
  const state = esiState(user), chars = user.characters || [], fetched = Math.max(0, ...chars.map(c => c.fetched || 0));
  const line = user.pending ? el('span', {class: 'todo', text: 'waiting for approval'}) : user.username === me.username ? el('span', {class: 'muted', text: 'you'}) : null;
  $('#userHead').replaceChildren(avatarImg(user.avatar), el('div', {}, el('h3', {text: user.name, translate: 'no'}),
    user.name === user.username ? '' : el('div', {class: 'muted', text: tr('Login: {0}').replace('{0}', () => user.username), translate: 'no'}), line || ''));
  if (user.admin || !canChange(user)) {
    fieldOf = drawField = null;
    $('#userRoles').replaceChildren(user.admin ? el('p', {text: 'An admin has every right. Roles change nothing for them.'})
      : el('div', {class: 'rolechips'}, ...roleNames(user).map(role => el('span', {class: 'rolechip'}, roleDot(role), roleWord('span', role)))));
  } else if (fieldOf !== user.username) {
    // One field for as long as this profile is open: its search and its place stay.
    fieldOf = user.username;
    drawField = roleField($('#userRoles'), {none: 'No roles yet.', locked: lockedRole,
      held: () => people.find(u => u.username === openUser)?.roles || [], change: (id, on) => giveRole(id, on, [user.username])});
  } else drawField();
  const buttons = canChange(user) ? accountButtons(user) : [];
  keepFocus($('#userMore'), () => $('#userMore').replaceChildren(
    ...(me.admin ? [el('h4', {text: 'Characters'}), ...(chars.length ? chars.map(c => el('p', {class: 'char'}, statusIcon(c.needs_login ? 'warn' : 'online'),
      el('span', {}, el('b', {text: c.name, translate: 'no'}), el('small', {text: (c.needs_login ? tr(STATUS_WORDS.warn) + ' · ' : '') + tr('Map, since {0}').replace('{0}', dateOnly(c.connected))})))) : [el('p', {class: 'muted', text: 'None'})]),
    state !== 'none' && fetched ? el('p', {class: 'muted small', text: tr('Updated {0}').replace('{0}', when(fetched))}) : ''] : []),
    el('h4', {text: 'Language'}), canChange(user) ? accountLang(user) : el('p', {text: LANGS[user.lang] || user.lang, translate: 'no'}),
    ...(buttons.length ? [el('div', {class: 'row'}, ...buttons)] : [el('p', {class: 'muted', text: 'Only an admin can change this account.'})]),
    fresh?.login === user.username ? freshPassword(user) : ''));
}

// One role for everybody who is ticked, or away from them all.
function renderBulk() {
  if (!roles || !roles[bulkRole] || lockedRole(roles[bulkRole])) bulkRole = null;
  const names = [...picked], chosen = people.filter(u => picked.has(u.username));
  $('#bulkHead').replaceChildren(el('h3', {text: tr('Ticked: {0}').replace('{0}', names.length)}), el('p', {class: 'muted', text: names.map(shownName).join(', '), translate: 'no'}));
  const have = id => chosen.filter(u => u.roles.includes(id)).length;
  drawRoles($('#bulkList'), $('#bulkFind').value, (id, role) => {
    const row = el('button', {type: 'button', class: 'rolerow' + (id === bulkRole ? ' on' : ''), 'aria-pressed': String(id === bulkRole), 'data-key': 'role:' + id},
      roleDot(role), el('span', {class: 'g'}, roleWord('b', role), ' ', roleTag(role), roleWord('small', role, 'text')), el('span', {class: 'muted', text: have(id) + ' / ' + names.length, title: 'How many of them have it'}));
    if (lockedRole(role)) row.disabled = true;
    row.onclick = () => { bulkRole = id; renderBulk(); };
    return row;
  });
  const count = bulkRole ? have(bulkRole) : 0;
  $('#bulkGive').disabled = !bulkRole || count === names.length; $('#bulkTake').disabled = !count;
  $('#bulkGive').textContent = tr('Give to {0}').replace('{0}', names.length - count);
  $('#bulkTake').textContent = tr('Take from {0}').replace('{0}', count);
}
async function giveRole(role, on, names) {
  try {
    const data = await api('/api/users-roles', {method: 'PUT', body: {role, on, users: names}});
    renderUsers(data.users); loadAudit();
    if (data.users.some(u => u.roles.some(id => !roles[id]))) loadUsers(false);  // a role made meanwhile
    if (me.admin) renderRightsLog(data.map_rights_log);
    return true;
  } catch (e) { refused(e); return false; }
}
// Somebody else may have changed the account or the role meanwhile: the page catches up.
function refused(e) {
  notice(e.message, 'error');
  if (e.status) loadUsers(false);
}
async function giveBulk(on) {
  const role = roles[bulkRole], names = [...picked].filter(name => people.find(u => u.username === name).roles.includes(bulkRole) !== on);
  const word = role.built_in ? tr(role.name) : role.name;
  if (names.length && await giveRole(bulkRole, on, names))
    notice((names.length > 10 ? tr(on ? 'Role {0} given to {1} accounts' : 'Role {0} taken from {1} accounts') : tr(on ? 'Role {0} given to: {1}' : 'Role {0} taken from: {1}'))
      .replace('{0}', () => word).replace('{1}', () => names.length > 10 ? names.length : names.map(shownName).join(', ')));
}
function renderRightsLog(lines) {
  const words = {approved: ['{0} gave {1} the Fleet map', '{0} took the Fleet map from {1}'], fc: ['{0} made {1} an FC', '{0} took FC from {1}']};
  const who = l => l.admin.includes(' ') ? tr(l.admin) : shownName(l.admin);  // "sign-up code": no login has a space
  $('#mapRightsLog').replaceChildren(...(lines.length ? lines.map(l => el('p', {}, el('span', {translate: 'no', text: tr((words[l.what] || ['{0} · {1}', '{0} · {1}'])[l.given ? 0 : 1]).replace('{0}', () => who(l)).replace('{1}', () => shownName(l.account))}), ' ', el('span', {class: 'muted', text: stamp(l.at)})))
    : [el('p', {class: 'empty', text: 'No changes yet.'})]));
}
function accountButtons(user) {
  const cell = el('div');
  const rename = el('button', {class: 'btn secondary', text: 'Rename', title: 'Change the name people see. The login stays the same.'});
  rename.onclick = async () => {
    const name = prompt('New name for ' + user.name + ' (letters, digits, spaces, . - _). The login and the password stay the same.', user.name);
    if (name === null || name.trim() === user.name) return;
    try {
      const data = await api('/api/users/' + encodeURIComponent(user.username) + '/name', {method: 'PUT', body: {name}});
      renderUsers(data.users); loadAudit(); notice(user.name + ' is now ' + shownName(user.username) + '.');
      if (user.username === me.username) { me.name = shownName(me.username); applyAccess(); }
    } catch (e) { refused(e); }
  };
  cell.append(rename);
  if (me.admin && user.username !== me.username) {
    const reset = el('button', {class: 'btn secondary', text: 'Reset password', title: 'Make a new password for this account'});
    reset.onclick = async () => {
      if (!confirm('Reset the password of ' + user.name + '? The old one stops working and they are logged out everywhere.')) return;
      try {
        const {password} = await api('/api/users/' + encodeURIComponent(user.username) + '/password', {method: 'POST'});
        fresh = {login: user.username, password};
        clearNotice(); renderUsers(); loadBlocks(); loadAudit();
      } catch (e) { refused(e); }
    };
    cell.append(reset);
  }
  if (user.own_avatar) {
    const reset = el('button', {class: 'btn secondary', text: 'Reset avatar', title: 'Remove the picture this account uploaded'});
    reset.onclick = async () => {
      if (!confirm('Remove the picture ' + user.name + ' uploaded? They get their Discord avatar or the default one.')) return;
      try { renderUsers((await api('/api/users/' + encodeURIComponent(user.username) + '/avatar', {method: 'DELETE'})).users); notice('Avatar reset.'); }
      catch (e) { refused(e); }
    };
    cell.append(reset);
  }
  if (user.pending) {
    const ok = el('button', {class: 'btn', text: 'Approve', style: 'margin-right:6px'});
    ok.onclick = async () => {
      try { renderUsers((await api('/api/users/' + encodeURIComponent(user.username) + '/approve', {method: 'POST'})).users); loadAudit(); }
      catch (e) { refused(e); }
    };
    cell.prepend(ok);
  }
  if (user.username !== me.username) {
    const del = el('button', {class: 'btn danger', text: user.pending ? 'Reject' : 'Remove'});
    del.onclick = async () => {
      if (!confirm('Remove the account ' + user.name + '? It is logged out at once.')) return;
      try {
        const data = await api('/api/users/' + encodeURIComponent(user.username), {method: 'DELETE'});
        renderUsers(data.users); loadAudit();
        if (me.admin) renderInvites(data.invites);  // an admin's codes stop with the account
      }
      catch (e) { refused(e); }
    };
    cell.append(del);
  } else cell.append(el('span', {class: 'muted', text: 'you'}));
  return [...cell.childNodes];
}
// Shown once: the server keeps only the hash.
function freshPassword(user) {
  const lines = [tr('Login: {0}').replace('{0}', () => fresh.login), tr('Password: {0}').replace('{0}', () => fresh.password)];
  const copy = el('button', {type: 'button', class: 'btn', text: 'Copy login and password'}), close = el('button', {type: 'button', class: 'btn quiet', text: 'Close'});
  copy.onclick = () => copyText(lines.join('\n'), copy);
  close.onclick = () => { fresh = null; renderUsers(); };
  return el('div', {class: 'rolepop', role: 'status'}, el('p', {class: 'label', text: tr('New password for {0}').replace('{0}', () => user.name), translate: 'no'}),
    ...lines.map(text => el('p', {class: 'mono', text, translate: 'no'})), el('div', {class: 'row'}, copy, close),
    el('p', {class: 'muted small', text: 'You see it only now. Send it to them; they can change it under Account.'}));
}
function accountLang(user) {
  const lang = el('select', {'aria-label': 'Page language of ' + user.name, translate: 'no'});
  langOptions(lang, user.lang);
  lang.onchange = async () => {
    try {
      renderUsers((await api('/api/users/' + encodeURIComponent(user.username) + '/lang', {method: 'PUT', body: {lang: lang.value}})).users); loadAudit();
      if (user.username === me.username) { me.lang = lang.value; langOptions($('#myLang'), lang.value); useLang(lang.value); }
    } catch (e) { lang.value = user.lang; refused(e); }
  };
  return lang;
}

function renderBlocks(blocks) {
  const box = $('#blocks'); box.textContent = '';
  if (!blocks.length) { box.append(el('p', {class: 'muted small', text: 'Nothing is blocked.'})); return; }
  const table = el('table', {class: 'kb'});
  for (const b of blocks) {
    const who = b.key.split(':').slice(1).join(':');
    // The cell keeps the name as written (translate=no), so the words are translated here
    // (audit 6, 6B-5); a function, so a "$" in the name is not read as a replace pattern.
    // A made-up login waits like a real one (the login form must not tell them apart); here
    // the admin sees that no such account exists (tester report 2026-12-21).
    const what = tr(b.key.startsWith('ip:') ? 'address {0}' : b.unknown ? 'login {0} (no such account)' : b.key.startsWith('pw:') ? 'account {0} (changing its password)' : 'account {0}')
      .replace('{0}', () => who);
    const when = b.at ? stamp(b.at) : '';
    const lift = el('button', {class: 'btn', text: b.until ? 'End the wait' : 'Unblock'});
    lift.onclick = async () => {
      try { renderBlocks((await api('/api/users-blocks/' + encodeURIComponent(b.key), {method: 'DELETE'})).blocks); loadAudit(); notice('Unblocked.'); }
      catch (e) { notice(e.message, 'error'); }
    };
    table.append(el('tr', {}, el('td', {text: what, translate: 'no'}), el('td', {class: 'muted', text: when}), el('td', {class: 'muted', text: (b.until ? tr('new browsers wait until {0}').replace('{0}', hm(b.until)) + ' · ' : '') + tr('{0} wrong passwords').replace('{0}', b.wrong || '?')}), el('td', {class: 'n'}, lift)));
  }
  box.append(table);
}
async function loadBlocks() {
  try { renderBlocks((await api('/api/users-blocks')).blocks); } catch { /* admins only */ }
}

// signup: also the sign-up form, which may hold something not saved yet.
async function loadUsers(signup = true) {
  try {
    const [data, known] = await Promise.all([api('/api/users'), api('/api/roles')]);
    if (!me) return;
    takeRoles(known);
    renderUsers(data.users);
    if (!me.admin) return;
    renderRightsLog(data.map_rights_log || []);
    loadBlocks();
    if (signup) {
      $('#signupMode').value = data.signup; $('#signupCode').value = data.signup_code;
      langOptions($('#signupCodeLang'), data.signup_code_lang || 'en');
      codeRoles.shared = new Set(data.signup_code_roles);
    }
    if (!$('#inviteLang').options.length) langOptions($('#inviteLang'), 'en');
    for (const ids of Object.values(codeRoles)) for (const id of ids) if (!roles[id]) ids.delete(id);  // a deleted role
    drawCodes.forEach(draw => draw());
    renderInvites(data.invites || []);
  } catch (e) { notice(e.message, 'error'); }
}
// Nothing of the last account stays in the page (core/login.js, showLogin).
function resetAccounts() {
  setPeople([]); picked = new Set(); openUser = bulkRole = fieldOf = drawField = fresh = null; esiFilter = 'all';
  codeRoles.invite = new Set(); codeRoles.shared = new Set();
  $('#accounts').classList.remove('viewing'); $('#usersFind').value = $('#bulkFind').value = '';
  for (const id of ['#users', '#usersCount', '#userHead', '#userRoles', '#userMore', '#bulkHead', '#bulkList']) $(id).textContent = '';
  tabs.roleCard.resetRoleCard?.();
}
const rolesInWords = ids => ids.filter(id => roles && roles[id]).map(id => roles[id].built_in ? tr(roles[id].name) : roles[id].name).join(', ') || tr('no roles');
function renderInvites(invites) {
  const root = $('#inviteList'); root.textContent = '';
  if (!invites.length) { root.append(el('p', {class: 'muted small', text: 'No codes waiting.'})); return; }
  const table = el('table');
  table.append(el('tr', {}, el('th', {text: 'Code'}), el('th', {text: 'Roles'}), el('th', {text: 'Language'}), el('th', {text: 'Used'}), el('th', {text: 'For'}), el('th', {text: 'Expires'}), el('th')));
  for (const inv of invites) {
    const codeCell = el('td');
    if (inv.code) {
      const c1 = el('button', {class: 'btn secondary', text: 'Copy code', style: 'margin-left:8px'}); c1.onclick = () => copyText(inv.code, c1);
      const c2 = el('button', {class: 'btn secondary', text: 'Copy link', style: 'margin-left:6px'}); c2.onclick = () => copyText(inviteLink(inv.code, inv.lang), c2);
      codeCell.append(el('span', {class: 'mono', style: 'font-size:16px;letter-spacing:.08em;user-select:all', text: inv.code}), c1, c2);
    } else codeCell.append(el('span', {class: 'mono muted', text: inv.hint + '-···· (old code, make a new one)'}));
    const del = el('button', {class: 'btn', text: 'Delete'});
    del.onclick = async () => {
      if (!confirm('Delete the invite code ' + (inv.code || inv.hint + '-…') + '? Nobody can sign up with it any more.')) return;
      try {
        renderInvites((await api('/api/users-invites/' + encodeURIComponent(inv.id), {method: 'DELETE'})).invites); loadAudit();
        if (inv.code && inv.code === shownCode) { shownCode = null; $('#inviteNew').textContent = ''; $('#inviteNew').classList.add('hidden'); }
      }
      catch (e) { notice(e.message, 'error'); }
    };
    table.append(el('tr', {}, codeCell, el('td', {text: rolesInWords(inv.roles), translate: 'no'}), el('td', {text: LANGS[inv.lang] || 'English', translate: 'no'}), el('td', {class: 'mono', text: inv.used + ' / ' + (inv.uses ? inv.uses : '∞')}),
      el('td', {text: inv.note || '–'}), el('td', {text: stamp(inv.expires)}), el('td', {}, del)));
  }
  root.append(table);
}
function inviteLink(code, lang) { return location.origin + '/#invite=' + code + (lang && lang !== 'en' ? '&lang=' + lang : ''); }
function copyText(text, button) {
  const done = () => { const old = button.textContent; button.textContent = 'Copied ✓'; setTimeout(() => { button.textContent = old; }, 1500); };
  const fallback = () => {
    const area = el('textarea', {style: 'position:fixed;top:0;left:0;opacity:0'}); area.value = text;
    document.body.append(area); area.select();
    try { document.execCommand('copy'); done(); } catch { prompt('Copy this:', text); }
    area.remove();
  };
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, fallback); else fallback();
}
// An audit line starts with "2026-12-19 16:28:45Z" (UTC); it is shown like every other time on the page.
const auditLine = line => line.replace(/^(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)Z/, (_, y, mo, d, h, mi, s) => stamp(Date.UTC(+y, mo - 1, +d, +h, +mi) / 1000) + ':' + s);
async function loadAudit() { if (!me || !me.admin) return; try { $('#audit').textContent = (await api('/api/audit')).lines.map(auditLine).join('\n'); } catch { /* admins only */ } }

function initAccounts() {
  // The second half of a double click lands on what the first one has just drawn there: the next
  // role, a right in the role form, Rename where Approve was. It does nothing.
  for (const box of document.querySelectorAll('.twocard, #inviteRoles, #signupCodeRoles'))
    box.addEventListener('click', e => { if (e.detail > 1) { e.preventDefault(); e.stopPropagation(); } }, true);
  $('#usersFind').oninput = () => renderUsers();
  $('#bulkFind').oninput = () => { bulkRole = null; renderBulk(); };  // never give a role the search hides
  $('#bulkGive').onclick = () => giveBulk(true);
  $('#bulkTake').onclick = () => giveBulk(false);
  $('#bulkClear').onclick = () => { picked = new Set(); $('#accounts').classList.remove('viewing'); renderUsers(); showAccounts(); };
  $('#usersGive').onclick = () => { $('#accounts').classList.add('viewing'); showAccounts(); };
  $('#userBack').onclick = $('#bulkBack').onclick = () => $('#accounts').classList.remove('viewing');
  for (const [key, box] of [['invite', $('#inviteRoles')], ['shared', $('#signupCodeRoles')]]) {
    drawCodes.push(roleField(box, {none: 'No roles', held: () => [...codeRoles[key]],
      change: (id, on) => { if (on) codeRoles[key].add(id); else codeRoles[key].delete(id); }}));
  }
  $('#makeInvite').onclick = async () => {
    try {
      const lang = $('#inviteLang').value || 'en';
      const data = await api('/api/users-invites', {method: 'POST', body: {roles: [...codeRoles.invite], lang, note: $('#inviteNote').value, uses: +$('#inviteUses').value, days: +$('#inviteDays').value}});
      const link = inviteLink(data.code, lang);
      const box = $('#inviteNew'); box.textContent = ''; box.classList.remove('hidden'); shownCode = data.code;
      const b1 = el('button', {class: 'btn', text: 'Copy code'}); b1.onclick = () => copyText(data.code, b1);
      const b2 = el('button', {class: 'btn', text: 'Copy link'}); b2.onclick = () => copyText(link, b2);
      const uses = $('#inviteUses').value, many = uses === '0' ? tr('no limit') : tr(uses === '1' ? '{0} account' : '{0} accounts').replace('{0}', uses);
      box.append(el('p', {class: 'label', translate: 'no', text: tr('New code · {0} · {1} · {2}').replace('{0}', many).replace('{1}', $('#inviteDays').selectedOptions[0].textContent).replace('{2}', LANGS[lang])}),
        el('p', {class: 'small', text: tr('Roles: {0}').replace('{0}', () => rolesInWords([...codeRoles.invite])), translate: 'no'}),
        el('p', {class: 'mono', style: 'font-size:22px;letter-spacing:.12em;margin:4px 0', text: data.code}),
        el('p', {class: 'small muted mono', style: 'overflow-wrap:anywhere', text: link}),
        el('div', {class: 'row'}, b1, b2));
      $('#inviteNote').value = '';
      renderInvites(data.invites); loadAudit();
    } catch (e) { refused(e); }
  };
  $('#saveSignup').onclick = async () => {
    try {
      await api('/api/users-signup', {method: 'PUT', body: {mode: $('#signupMode').value, code: $('#signupCode').value, code_roles: [...codeRoles.shared], code_lang: $('#signupCodeLang').value || 'en'}});
      notice('Sign-up saved.'); loadAudit();
    } catch (e) { refused(e); }
  };
  // A typed login of an existing account shows its admin right: a new password alone keeps
  // it (tester report 2026-12-21: a reset without the box ticked took admin away).
  const existing = () => people.find(u => u.username.toLowerCase() === $('#newUser').value.trim().toLowerCase());
  let filled = false;  // the box was set by a login that is being typed on ("boss", then "boss2")
  $('#newUser').oninput = () => { const old = existing(); if (old || filled) $('#newUserAdmin').checked = !!old?.admin; filled = !!old; };
  $('#saveUser').onclick = async () => {
    const old = existing(), admin = $('#newUserAdmin').checked;
    const body = {username: $('#newUser').value, password: $('#newUserPassword').value};
    if (!old) body.admin = admin;
    else if (old.admin !== admin) {
      if (old.username === me.username) { notice('You cannot take admin rights from yourself.', 'error'); return; }
      if (!confirm(admin ? 'Make ' + old.username + ' an admin? They get every right, the bot and settings too.' : 'Take the admin right from ' + old.username + '? They are logged out at once.')) return;
      body.admin = admin;
    }
    try {
      const data = await api('/api/users', {method: 'POST', body});
      renderUsers(data.users); renderInvites(data.invites);
      notice('Account ' + $('#newUser').value.trim() + ' saved. Give the login and password to that person.');
      $('#newUser').value = ''; $('#newUserPassword').value = ''; $('#newUserAdmin').checked = filled = false;
      loadAudit();
    } catch (e) { notice(e.message, 'error'); }
  };
  $('#changePassword').onclick = async () => {
    try {
      await api('/api/me/password', {method: 'PUT', body: {old_password: $('#oldPassword').value, new_password: $('#newPassword').value}});
      $('#oldPassword').value = ''; $('#newPassword').value = '';
      notice('Password changed. Your other logins were ended.');
    } catch (e) { notice(e.message, 'error'); }
  };
}
