import { $, LANGS, me, roles, tr, useLang } from '/core/i18n.js';
import { api, dateOnly, el, hm, keepFocus, notice, stamp, when } from '/core/dom.js';
import { langOptions } from '/core/login.js';
import { STATUS_WORDS, statusIcon } from '/core/player-status.js';
import { avatarImg } from '/tabs/chat/chat.js';
export { initAccounts, loadAudit, loadUsers };

// Accounts ----------------------------------------------------------------------

let knownUsers = [], shownCode = null, esiFilter = 'all', openUser = null;
// A role with the Moderator right: only an admin gives it, takes it, or changes such an
// account, the moderator's own included (the server refuses it, tester report 2026-12-21).
const modRole = name => !!(roles && roles[name || 'trusted'] && roles[name || 'trusted'].tabs.includes('users'));

// The state of a player's EVE logins: a broken one counts before the working ones.
const esiState = user => !(user.characters || []).length ? 'none' : user.characters.some(c => c.needs_login) ? 'broken' : 'ok';
// A new account, or a character of someone who does not see the others on the map yet.
const waits = user => user.pending || (!user.admin && !user.map_approved && esiState(user) !== 'none');

function renderUsers(users) {
  knownUsers = users;
  const connected = users.filter(u => esiState(u) !== 'none'), waiting = users.filter(waits).length;
  $('#usersCount').classList.toggle('hidden', !me.admin);
  $('#usersCount').replaceChildren(el('span', {text: tr('{0} of {1} have a character connected.').replace('{0}', connected.length).replace('{1}', users.length)}), ' ',
    waiting ? el('b', {class: 'todo', text: tr(waiting === 1 ? '{0} waits for your approval.' : '{0} wait for your approval.').replace('{0}', waiting)}) : '');
  keepFocus($('#usersFilter'), () => $('#usersFilter').replaceChildren(...(me.admin ? [['all', 'All'], ['ok', 'Connected'], ['broken', 'Needs a new login'], ['none', 'Not connected']] : []).map(([key, text]) => {
    const b = el('button', {type: 'button', class: esiFilter === key ? 'active' : '', 'aria-pressed': String(esiFilter === key), text});
    b.onclick = () => { esiFilter = key; renderUsers(knownUsers); };
    return b;
  })));
  const wanted = $('#usersFind').value.trim().toLowerCase();
  const rows = users.filter(u => (!me.admin || esiFilter === 'all' || esiState(u) === esiFilter) &&
    (!wanted || [u.username, ...(u.characters || []).map(c => c.name)].some(n => n.toLowerCase().includes(wanted))));
  const head = (text, hint) => el('th', {}, el('span', {text}), hint ? el('small', {text: hint}) : null);
  const cols = me.admin ? 6 : 4, title = text => el('tr', {class: 'part'}, el('td', {colspan: String(cols)}, el('span', {text})));
  const first = rows.filter(waits), rest = rows.filter(u => !first.includes(u));
  keepFocus($('#users'), () => $('#users').replaceChildren(
    me.admin ? el('tr', {}, head('Player'), head('Character'), head('ESI'), head('Approved', 'sees other players'), head('FC', 'sees everyone, map only'), el('th'))
      : el('tr', {}, head('Player'), head('Role'), head('Language'), el('th')),
    ...(first.length ? [title('Waiting for approval'), ...first.flatMap(userRow), title('Everyone else')] : []), ...rest.flatMap(userRow),
    ...(rows.length ? [] : [el('tr', {}, el('td', {colspan: String(cols), class: 'empty', text: 'Nobody matches.'}))])));
}

function userRow(user) {
  const kindText = user.pending ? el('span', {class: 'todo', text: 'waiting for approval'}) : el('span', {text: user.admin ? 'admin' : user.role || 'trusted', translate: 'no'});
  const name = el('td', {}, el('div', {class: 'who3'}, avatarImg(user.avatar), el('div', {}, el('b', {text: user.username, translate: 'no'}), me.admin ? el('small', {}, kindText) : null)));
  if (!me.admin && (user.admin || modRole(user.role)))
    return [el('tr', {}, name, el('td', {class: 'muted'}, kindText), el('td', {class: 'muted', text: LANGS[user.lang] || user.lang, translate: 'no'}), el('td', {class: 'n muted', text: user.username === me.username ? 'you' : 'admin only'}))];
  const buttons = accountButtons(user), langPick = accountLang(user), rolePick = user.pending || user.admin ? kindText : accountRole(user);
  if (!me.admin) return [el('tr', {}, name, el('td', {}, rolePick), el('td', {}, langPick), el('td', {class: 'n'}, el('div', {class: 'row end'}, ...buttons)))];
  const state = esiState(user), chars = user.characters || [], fetched = Math.max(0, ...chars.map(c => c.fetched || 0));
  const cell = (label, ...kids) => el('td', {'data-label': tr(label)}, el('div', {}, ...kids));
  const more = el('button', {type: 'button', 'data-key': 'more:' + user.username, class: 'mwx', 'aria-expanded': String(openUser === user.username), title: 'More', 'aria-label': tr('More about {0}').replace('{0}', () => user.username), text: '⋯'});
  more.onclick = () => { openUser = openUser === user.username ? null : user.username; renderUsers(knownUsers); };
  const row = el('tr', {}, name,
    cell('Character', ...(chars.length ? chars.map(c => el('div', {}, el('span', {text: c.name, translate: 'no'}), el('small', {text: tr('Map, since {0}').replace('{0}', dateOnly(c.connected))}))) : [el('span', {class: 'muted', text: 'None'})])),
    cell('ESI', statusIcon({ok: 'online', broken: 'warn', none: 'offline'}[state]), ' ', el('span', {text: {ok: 'Connected', broken: STATUS_WORDS.warn, none: 'Not connected'}[state]}), fetched ? el('small', {text: tr('Updated {0}').replace('{0}', when(fetched))}) : null),
    cell('Approved', mapSwitch(user, 'approved', user.map_approved)), cell('FC', mapSwitch(user, 'fc', user.fc)), el('td', {class: 'n'}, more));
  if (openUser !== user.username && !user.pending) return [row];
  return [row, el('tr', {class: 'more'}, el('td', {colspan: '6'}, el('div', {class: 'row'},
    el('label', {}, el('span', {text: 'Role'}), rolePick), el('label', {}, el('span', {text: 'Language'}), langPick), el('span', {class: 'gap'}), ...buttons)))];
}
// Approved and FC: only an admin gives them, one person at a time (the server checks it).
function mapSwitch(user, what, on) {
  if (user.admin) return el('span', {class: 'muted', text: 'Always'});
  const b = el('button', {type: 'button', 'data-key': what + ':' + user.username, class: 'switch' + (on ? ' on' : ''), role: 'switch', 'aria-checked': String(!!on), 'aria-label': user.username + ': ' + tr(what === 'fc' ? 'FC' : 'Approved')}, el('i'), el('span', {text: on ? 'On' : 'Off'}));
  let busy = false;  // not b.disabled: that takes the keyboard away from it
  b.onclick = async () => {
    if (busy) return;
    busy = true;
    try { const data = await api('/api/users/' + encodeURIComponent(user.username) + '/map', {method: 'PUT', body: {[what]: !on}}); renderUsers(data.users); renderRightsLog(data.map_rights_log); loadAudit(); }
    catch (e) { busy = false; notice(e.message, 'error'); }
  };
  return b;
}
function renderRightsLog(lines) {
  const words = {approved: ['{0} approved {1}', '{0} removed the approval of {1}'], fc: ['{0} made {1} an FC', '{0} took FC from {1}']};
  $('#mapRightsLog').replaceChildren(...(lines.length ? lines.map(l => el('p', {}, el('span', {translate: 'no', text: tr((words[l.what] || ['{0} · {1}', '{0} · {1}'])[l.given ? 0 : 1]).replace('{0}', () => l.admin).replace('{1}', () => l.account)}), ' ', el('span', {class: 'muted', text: stamp(l.at)})))
    : [el('p', {class: 'empty', text: 'No changes yet.'})]));
}
function accountButtons(user) {
  const cell = el('div');
  const rename = el('button', {class: 'btn secondary', text: 'Rename', title: 'Change the login name'});
  rename.onclick = async () => {
    const name = prompt('New login name for ' + user.username + ' (letters, digits, . - _). Their role, Discord link, watchlist and chat move along.', user.username);
    if (name === null || name.trim() === user.username) return;
    try {
      const data = await api('/api/users/' + encodeURIComponent(user.username) + '/name', {method: 'PUT', body: {username: name}});
      if (user.username === me.username) { location.reload(); return; }
      renderUsers(data.users); loadAudit(); notice(user.username + ' is now ' + name.trim() + '.');
    } catch (e) { notice(e.message, 'error'); }
  };
  cell.append(rename);
  if (user.own_avatar) {
    const reset = el('button', {class: 'btn secondary', text: 'Reset avatar', title: 'Remove the picture this account uploaded'});
    reset.onclick = async () => {
      if (!confirm('Remove the picture ' + user.username + ' uploaded? They get their Discord avatar or the default one.')) return;
      try { renderUsers((await api('/api/users/' + encodeURIComponent(user.username) + '/avatar', {method: 'DELETE'})).users); notice('Avatar reset.'); }
      catch (e) { notice(e.message, 'error'); }
    };
    cell.append(reset);
  }
  if (user.pending) {
    const ok = el('button', {class: 'btn', text: 'Approve', style: 'margin-right:6px'});
    ok.onclick = async () => {
      try { renderUsers((await api('/api/users/' + encodeURIComponent(user.username) + '/approve', {method: 'POST'})).users); loadAudit(); }
      catch (e) { notice(e.message, 'error'); }
    };
    cell.prepend(ok);
  }
  if (user.username !== me.username) {
    const del = el('button', {class: 'btn danger', text: user.pending ? 'Reject' : 'Remove'});
    del.onclick = async () => {
      if (!confirm('Remove the account ' + user.username + '? It is logged out at once.')) return;
      try { renderUsers((await api('/api/users/' + encodeURIComponent(user.username), {method: 'DELETE'})).users); loadAudit(); }
      catch (e) { notice(e.message, 'error'); }
    };
    cell.append(del);
  } else cell.append(el('span', {class: 'muted', text: 'you'}));
  return [...cell.childNodes];
}
function accountRole(user) {
  const select = el('select', {'aria-label': 'Role of ' + user.username});
  for (const name of Object.keys(roles || {trusted: 1})) if (me.admin || !modRole(name)) select.append(el('option', {value: name, text: name}));
  select.value = user.role || 'trusted';
  select.onchange = async () => {
    try { renderUsers((await api('/api/users/' + encodeURIComponent(user.username) + '/role', {method: 'PUT', body: {role: select.value}})).users); loadAudit(); notice(user.username + ' is now ' + select.value + '.'); }
    catch (e) { select.value = user.role || 'trusted'; notice(e.message, 'error'); }
  };
  return select;
}
function accountLang(user) {
  const lang = el('select', {'aria-label': 'Page language of ' + user.username, translate: 'no'});
  langOptions(lang, user.lang);
  lang.onchange = async () => {
    try {
      renderUsers((await api('/api/users/' + encodeURIComponent(user.username) + '/lang', {method: 'PUT', body: {lang: lang.value}})).users); loadAudit();
      if (user.username === me.username) { me.lang = lang.value; langOptions($('#myLang'), lang.value); useLang(lang.value); }
    } catch (e) { lang.value = user.lang; notice(e.message, 'error'); }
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

async function loadUsers() {
  try {
    const data = await api('/api/users');
    renderUsers(data.users);
    if (!me.admin) return;
    renderRightsLog(data.map_rights_log || []);
    loadBlocks();
    $('#signupMode').value = data.signup; $('#signupCode').value = data.signup_code;
    langOptions($('#signupCodeLang'), data.signup_code_lang || 'en');
    if (!$('#inviteLang').options.length) langOptions($('#inviteLang'), 'en');
    const codeRole = data.signup_code_role || 'trusted';
    renderInvites(data.invites || []);
    try {
      const roles = Object.keys((await api('/api/roles')).roles);
      const select = $('#inviteRole'), keep = select.value;
      select.textContent = '';
      select.append(...roles.map(r => el('option', {value: r, text: r === 'trusted' ? 'trusted (default)' : r})));
      select.value = roles.includes(keep) ? keep : 'trusted';
      const shared = $('#signupCodeRole'); shared.textContent = '';
      shared.append(...roles.map(r => el('option', {value: r, text: r === 'trusted' ? 'trusted (default)' : r})));
      shared.value = roles.includes(codeRole) ? codeRole : 'trusted';
    } catch { /* roles stay as they are */ }
  } catch (e) { notice(e.message, 'error'); }
}
function renderInvites(invites) {
  const root = $('#inviteList'); root.textContent = '';
  if (!invites.length) { root.append(el('p', {class: 'muted small', text: 'No codes waiting.'})); return; }
  const table = el('table');
  table.append(el('tr', {}, el('th', {text: 'Code'}), el('th', {text: 'Role'}), el('th', {text: 'Language'}), el('th', {text: 'Used'}), el('th', {text: 'For'}), el('th', {text: 'Expires'}), el('th')));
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
    table.append(el('tr', {}, codeCell, el('td', {text: inv.role}), el('td', {text: LANGS[inv.lang] || 'English', translate: 'no'}), el('td', {class: 'mono', text: inv.used + ' / ' + (inv.uses ? inv.uses : '∞')}),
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
  $('#usersFind').oninput = () => renderUsers(knownUsers);
  $('#makeInvite').onclick = async () => {
    try {
      const lang = $('#inviteLang').value || 'en';
      const data = await api('/api/users-invites', {method: 'POST', body: {role: $('#inviteRole').value, lang, note: $('#inviteNote').value, uses: +$('#inviteUses').value, days: +$('#inviteDays').value}});
      const link = inviteLink(data.code, lang);
      const box = $('#inviteNew'); box.textContent = ''; box.classList.remove('hidden'); shownCode = data.code;
      const b1 = el('button', {class: 'btn', text: 'Copy code'}); b1.onclick = () => copyText(data.code, b1);
      const b2 = el('button', {class: 'btn', text: 'Copy link'}); b2.onclick = () => copyText(link, b2);
      box.append(el('p', {class: 'label', text: 'New code · role ' + $('#inviteRole').value + ' · ' + ($('#inviteUses').value === '0' ? 'no limit' : $('#inviteUses').value + (($('#inviteUses').value === '1') ? ' account' : ' accounts')) + ' · ' + $('#inviteDays').selectedOptions[0].textContent + ' · ' + LANGS[lang]}),
        el('p', {class: 'mono', style: 'font-size:22px;letter-spacing:.12em;margin:4px 0', text: data.code}),
        el('p', {class: 'small muted mono', style: 'overflow-wrap:anywhere', text: link}),
        el('div', {class: 'row'}, b1, b2));
      $('#inviteNote').value = '';
      renderInvites(data.invites); loadAudit();
    } catch (e) { notice(e.message, 'error'); }
  };
  $('#saveSignup').onclick = async () => {
    try {
      await api('/api/users-signup', {method: 'PUT', body: {mode: $('#signupMode').value, code: $('#signupCode').value, code_role: $('#signupCodeRole').value || 'trusted', code_lang: $('#signupCodeLang').value || 'en'}});
      notice('Sign-up saved.'); loadAudit();
    } catch (e) { notice(e.message, 'error'); }
  };
  // A typed login of an existing account shows its admin right: a new password alone keeps
  // it (tester report 2026-12-21: a reset without the box ticked took admin away).
  const existing = () => knownUsers.find(u => u.username.toLowerCase() === $('#newUser').value.trim().toLowerCase());
  $('#newUser').oninput = () => { const old = existing(); if (old) $('#newUserAdmin').checked = old.admin; };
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
      renderUsers(data.users);
      notice('Account ' + $('#newUser').value.trim() + ' saved. Give the login and password to that person.');
      $('#newUser').value = ''; $('#newUserPassword').value = ''; $('#newUserAdmin').checked = false;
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
