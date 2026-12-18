// A fresh page keeps nothing of the account (audit 4, C-2), but only once the server ended the
// session (audit 5, 5C-3): after a 502 the cookie still works, so the page says so and stays.
$('#logout').onclick = async () => { await disablePush(); pushChecked = false; try { await api('/api/logout', {method: 'POST'}); } catch (e) { notice(tr('Could not log out: {0} Try again.').replace('{0}', tr(e.message)), 'error'); return; } location.reload(); };

// Tabs and servers ----------------------------------------------------------

// Roles and the admin's "View as" preview -------------------------------------

function canSee(name) { return !ROLE_CHOICES.includes(name) || me.tabs.includes(name); }
function applyAccess() {
  $('#me').textContent = '';
  // The name stays as written; only " · admin" and " · viewing as" are page words (audit 5, 5C-4).
  $('#me').append(avatarImg(me.avatar), el('span', {text: me.username, translate: 'no'}),
    document.createTextNode(me.preview ? ' · viewing as ' + me.preview : me.admin ? ' · admin' : me.role !== 'trusted' ? ' · ' + me.role : ''));
  $('#appVersion').textContent = me.version ? 'v' + me.version : '';
  $('#homeHello').replaceChildren('Welcome back, ', el('em', {text: me.username, translate: 'no'}));
  $$('.admin-only').forEach(node => node.classList.toggle('hidden', !(me.admin || (me.moderator && node.classList.contains('mod-ok')))));
  $$('button[data-tab]').forEach(b => { if (ROLE_TABS.includes(b.dataset.tab)) b.classList.toggle('hidden', !canSee(b.dataset.tab)); });
  $$('[data-needs]').forEach(node => node.classList.toggle('hidden', !canSee(node.dataset.needs)));
  $('#previewBar').classList.toggle('hidden', !me.preview);
  $('#previewText').textContent = me.preview ? 'Preview: you see the page as the role "' + me.preview + '" sees it. Nothing you could not do as that role works here.' : '';
  $('#viewAs').classList.toggle('hidden', !realAdmin);
}
async function setPreview(role) {
  previewRole = role || null; viewGen++;
  try { me = await api('/api/me'); } catch (e) { previewRole = null; viewGen++; me = await api('/api/me'); notice(e.message, 'error'); }
  applyAccess();
  $('#viewAs').value = previewRole || '';
  live = null; actionKey = null; resetChats();
  openTab(tab);
}
function renderViewAs() {
  const select = $('#viewAs'); select.textContent = '';
  select.append(el('option', {value: '', text: 'View as: admin (you)'}));
  for (const name of Object.keys(roles || {})) select.append(el('option', {value: name, text: 'View as: ' + name}));
  select.value = previewRole || '';
}
$('#viewAs').onchange = () => setPreview($('#viewAs').value);
$('#previewExit').onclick = () => setPreview(null);

async function loadRoles() {
  const saved = previewRole; previewRole = null;
  try { roles = (await api('/api/roles')).roles; } catch (e) { roles = roles || {trusted: {tabs: ROLE_TABS}}; }
  previewRole = saved;
  renderViewAs(); renderRoles();
}
function renderRoles() {
  const table = $('#roles'); if (!table || !roles) return; table.textContent = '';
  table.append(el('tr', {}, el('th', {text: 'Role'}), ...ROLE_CHOICES.map(t => el('th', {text: TAB_NAMES[t]})), el('th')));
  for (const [name, role] of Object.entries(roles)) {
    const fixed = name === 'trusted';
    const cells = ROLE_CHOICES.map(t => {
      const box = el('input', {type: 'checkbox', 'aria-label': name + ' sees ' + TAB_NAMES[t]});
      box.checked = role.tabs.includes(t); box.disabled = fixed;
      box.onchange = () => { role.tabs = ROLE_CHOICES.filter(x => x === t ? box.checked : role.tabs.includes(x)); };
      return el('td', {}, box);
    });
    const actions = el('td', {class: 'n'});
    if (me.admin) {
      const look = el('button', {class: 'btn secondary', text: 'View as'});
      look.onclick = () => { window.scrollTo(0, 0); setPreview(name); };
      actions.append(look);
    }
    if (!fixed && !['user', 'user+', 'editor', 'trusted+'].includes(name)) {  // built in: their tabs can change, they stay
      const drop = el('button', {class: 'btn danger', text: 'Remove', style: 'margin-left:6px'});
      drop.onclick = () => { delete roles[name]; renderRoles(); notice('Press Save roles to keep it. Accounts with this role become trusted.'); };
      actions.append(drop);
    }
    table.append(el('tr', {}, el('td', {text: name + (fixed ? ' (default)' : '')}), ...cells, actions));
  }
}
$('#addRole').onclick = () => {
  const name = $('#newRole').value.trim().toLowerCase();
  if (!name) return;
  if (roles[name]) { notice('That role already exists.', 'error'); return; }
  roles[name] = {tabs: ['live']}; $('#newRole').value = '';
  renderRoles(); notice('Tick what "' + name + '" sees, then press Save roles.');
};
$('#saveRoles').onclick = async () => {
  try {
    const custom = Object.fromEntries(Object.entries(roles).filter(([n]) => n !== 'trusted'));
    roles = (await api('/api/roles', {method: 'PUT', body: {roles: custom}})).roles;
    renderRoles(); renderViewAs(); loadUsers(); loadAudit();
    notice('Roles saved. They apply at once.');
  } catch (e) { notice(e.message, 'error'); }
};

function openTab(name) {
  if (!$('[data-panel="' + name + '"]') || (!me.admin && (name === 'bot' || name === 'settings'))) name = 'home';
  const seenBefore = {live: storeGet(CHAT_SEEN_KEY), map: storeGet(roomKey(CHAT_SEEN_KEY, 'map'))};
  if (!canSee(name)) name = ROLE_TABS.find(t => me.tabs.includes(t)) || 'account';
  tab = name; clearNotice();
  $('#tabError').classList.toggle('hidden', true);
  if (!/invite=/.test(location.hash) && location.hash !== '#' + name) history.replaceState(null, '', name === 'home' ? location.pathname : '#' + name);
  $$('[data-panel]').forEach(p => p.classList.toggle('hidden', p.dataset.panel !== name));
  $$('#topnav button, #dock button').forEach(b => b.classList.toggle('on', b.dataset.tab === name));
  const current = $('#topnav button.on'); if (current) current.scrollIntoView({block: 'nearest'});
  if (name === 'bot') { logGen++; logBusy = false; logOffset = null; logFile = null; $('#log').textContent = ''; }
  if (name === 'settings') loadSettings();
  if (name === 'account' && canSee('live')) loadDiscord().catch(e => notice(e.message, 'error'));
  if (name === 'account' && me.admin) { loadUsers(); loadAudit(); }
  else if (name === 'account' && me.moderator) loadUsers();
  if (name === 'market') loadWatch().catch(e => notice(e.message, 'error'));
  if (name === 'skillplans') openPlanner();
  document.body.classList.toggle('widemain', name === 'map');
  if (name === 'map') sizeMapToPage();
  if (name === 'map') requestAnimationFrame(() => { if (!map.moved) fitMap(false); });
  if (name === 'map' && roomAllowed('map')) setChatRoom('map');
  if (name === 'map' && innerWidth <= 860 && !location.hash) setTimeout(() => { $('#mapWrap').scrollIntoView({block: 'start'}); if (!map.moved) fitMap(false); }, 150);
  else if (name === 'live') setChatRoom('live');
  if (name === roomTab(chatRoom)) { placeChat(seenBefore[chatRoom]); updateUnread(); }
  refreshTab();
}
$$('button[data-tab]').forEach(b => b.onclick = () => openTab(b.dataset.tab));
$('#me').onclick = () => openTab('account');
$('#themeBtn').onclick = () => { try { localStorage.setItem(THEME_KEY, document.documentElement.classList.contains('light') ? 'dark' : 'light'); } catch (e) { /* private mode */ } applyTheme(); };
$('#homeLogo').onclick = ev => { ev.preventDefault(); openTab('home'); };
