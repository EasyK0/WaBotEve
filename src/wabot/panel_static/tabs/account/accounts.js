import { $, LANGS, me, roles, tr, useLang } from '/core/i18n.js';
import { api, el, hm, notice, stamp } from '/core/dom.js';
import { langOptions } from '/core/login.js';
import { avatarImg } from '/tabs/chat/chat.js';
export { initAccounts, loadAudit, loadUsers };

// Accounts ----------------------------------------------------------------------

let knownUsers = [], shownCode = null;
// A role with the Moderator right: only an admin gives it, takes it, or changes such an
// account, the moderator's own included (the server refuses it, tester report 2026-12-21).
const modRole = name => !!(roles && roles[name || 'trusted'] && roles[name || 'trusted'].tabs.includes('users'));

function renderUsers(users) {
  const table = $('#users'); table.textContent = '';
  knownUsers = users;
  for (const user of users) {
    const cell = el('td', {class: 'n'});
    if (!me.admin && (user.admin || modRole(user.role))) {
      cell.textContent = user.username === me.username ? 'you' : 'admin only'; cell.className = 'n muted';
      table.append(el('tr', {}, el('td', {translate: 'no'}, avatarImg(user.avatar), document.createTextNode(user.username)), el('td', {class: 'muted', text: user.admin ? 'admin' : user.role, translate: 'no'}), el('td', {class: 'muted', text: (LANGS[user.lang] || user.lang), translate: 'no'}), cell));
      continue;
    }
    if (user.username !== me.username) {
      const del = el('button', {class: 'btn danger', text: user.pending ? 'Reject' : 'Remove'});
      del.onclick = async () => {
        if (!confirm('Remove the account ' + user.username + '? It is logged out at once.')) return;
        try { renderUsers((await api('/api/users/' + encodeURIComponent(user.username), {method: 'DELETE'})).users); loadAudit(); }
        catch (e) { notice(e.message, 'error'); }
      };
      cell.append(del);
    } else { cell.textContent = 'you'; cell.className = 'n muted'; }
    if (user.pending) {
      const ok = el('button', {class: 'btn', text: 'Approve', style: 'margin-right:6px'});
      ok.onclick = async () => {
        try { renderUsers((await api('/api/users/' + encodeURIComponent(user.username) + '/approve', {method: 'POST'})).users); loadAudit(); }
        catch (e) { notice(e.message, 'error'); }
      };
      cell.prepend(ok);
    }
    if (user.own_avatar) {
      const reset = el('button', {class: 'btn secondary', text: 'Reset avatar', style: 'margin-right:6px', title: 'Remove the picture this account uploaded'});
      reset.onclick = async () => {
        if (!confirm('Remove the picture ' + user.username + ' uploaded? They get their Discord avatar or the default one.')) return;
        try { renderUsers((await api('/api/users/' + encodeURIComponent(user.username) + '/avatar', {method: 'DELETE'})).users); notice('Avatar reset.'); }
        catch (e) { notice(e.message, 'error'); }
      };
      cell.prepend(reset);
    }
    const rename = el('button', {class: 'btn secondary', text: 'Rename', style: 'margin-right:6px', title: 'Change the login name'});
    rename.onclick = async () => {
      const name = prompt('New login name for ' + user.username + ' (letters, digits, . - _). Their role, Discord link, watchlist and chat move along.', user.username);
      if (name === null || name.trim() === user.username) return;
      try {
        const data = await api('/api/users/' + encodeURIComponent(user.username) + '/name', {method: 'PUT', body: {username: name}});
        if (user.username === me.username) { location.reload(); return; }
        renderUsers(data.users); loadAudit(); notice(user.username + ' is now ' + name.trim() + '.');
      } catch (e) { notice(e.message, 'error'); }
    };
    cell.prepend(rename);
    let kind;
    if (user.pending) kind = el('td', {style: 'color:var(--amber)', text: 'waiting for approval'});
    else if (user.admin) kind = el('td', {class: 'muted', text: 'admin'});
    else {
      const select = el('select', {'aria-label': 'Role of ' + user.username});
      for (const name of Object.keys(roles || {trusted: 1})) if (me.admin || !modRole(name)) select.append(el('option', {value: name, text: name}));
      select.value = user.role || 'trusted';
      select.onchange = async () => {
        try { renderUsers((await api('/api/users/' + encodeURIComponent(user.username) + '/role', {method: 'PUT', body: {role: select.value}})).users); loadAudit(); notice(user.username + ' is now ' + select.value + '.'); }
        catch (e) { select.value = user.role || 'trusted'; notice(e.message, 'error'); }
      };
      kind = el('td', {}, select);
    }
    const lang = el('select', {'aria-label': 'Page language of ' + user.username, translate: 'no'});
    langOptions(lang, user.lang);
    lang.onchange = async () => {
      try {
        renderUsers((await api('/api/users/' + encodeURIComponent(user.username) + '/lang', {method: 'PUT', body: {lang: lang.value}})).users); loadAudit();
        if (user.username === me.username) { me.lang = lang.value; langOptions($('#myLang'), lang.value); useLang(lang.value); }
      } catch (e) { lang.value = user.lang; notice(e.message, 'error'); }
    };
    table.append(el('tr', {}, el('td', {text: user.username, translate: 'no'}), kind, el('td', {}, lang), cell));
  }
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
