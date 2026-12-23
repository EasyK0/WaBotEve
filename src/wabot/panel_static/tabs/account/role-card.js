import { $, TAB_NAMES, roles, tr } from '/core/i18n.js';
import { api, el, keepFocus, notice } from '/core/dom.js';
import { setPreview, takeRoles } from '/core/roles.js';
import { tabs } from '/core/tabs.js';
import { GROUPS, drawRoles, people, roleDot, roleTag, roleWord } from '/tabs/account/role-parts.js';
export { initRoleCard, renderRoleCard, resetRoleCard };

// The Roles card: what each role opens and who has it. An admin makes roles of their own;
// the built-in ones never change (the server refuses it).

let openRole = null, editing = false;  // editing without an openRole: a new role
const having = id => people.filter(user => !user.admin && user.roles.includes(id));

function renderRoleCard() {
  if (!roles) return;
  if (!roles[openRole] && !editing) { openRole = Object.keys(roles)[0]; $('#roleCard').classList.remove('viewing'); }
  drawRoles($('#rolesList'), $('#rolesFind').value, (id, role) => {
    const row = el('button', {type: 'button', class: 'rolerow' + (id === openRole ? ' on' : ''), 'aria-pressed': String(id === openRole), 'data-key': 'role:' + id},
      roleDot(role), el('span', {class: 'g'}, roleWord('b', role), ' ', roleTag(role)), el('span', {class: 'muted', text: String(having(id).length)}));
    row.onclick = () => show(id);
    return row;
  });
  if (!editing) keepFocus($('#roleView'), () => $('#roleView').replaceChildren(...roleDetails(openRole)));
}
function show(id, edit = false) {
  openRole = id; editing = edit;
  $('#roleCard').classList.add('viewing');
  renderRoleCard();
  toTop();
  if (!edit) return;
  $('#roleView').replaceChildren(...roleForm(id));
  $('#roleName').focus();
}
// Picked at the end of a long list, or a long form closed: the card starts above the window.
function toTop() {
  const box = $('#roleCard .twoside');
  if (box.getBoundingClientRect().top < 0) box.scrollIntoView({block: 'start'});
}
function backToList() {
  const back = el('button', {type: 'button', class: 'btn quiet back', text: '‹ All roles'});
  back.onclick = () => { editing = false; $('#roleCard').classList.remove('viewing'); renderRoleCard(); };
  return back;
}
function roleDetails(id) {
  const role = roles[id], who = having(id);
  const look = el('button', {type: 'button', class: 'btn secondary', 'data-key': 'look', text: 'View as', title: 'See the page as somebody with only this role'});
  look.onclick = () => { window.scrollTo(0, 0); setPreview(id); };
  const buttons = [look];
  if (!role.built_in) {
    const change = el('button', {type: 'button', class: 'btn', 'data-key': 'change', text: 'Change'}), drop = el('button', {type: 'button', class: 'btn danger', 'data-key': 'drop', text: 'Delete'});
    change.onclick = () => show(id, true);
    drop.onclick = async () => {
      if (!confirm(tr('Delete the role {0}? People who have it: {1}. They lose what it opens.').replace('{1}', who.length).replace('{0}', () => role.name))) return;
      if (await save('/api/roles/' + id, {method: 'DELETE'})) notice('Role deleted.');
    };
    buttons.push(change, drop);
  }
  return [backToList(), el('h3', {class: 'rolehead'}, roleDot(role), roleWord('span', role), ' ', roleTag(role)), roleWord('p', role, 'text'),
    el('h4', {text: 'It opens'}), el('ul', {class: 'opens'}, ...role.tabs.map(tab => el('li', {text: TAB_NAMES[tab]}))),
    el('div', {class: 'row'}, ...buttons),
    role.built_in ? el('p', {class: 'muted small', text: 'A built-in role never changes. For another mix, make a new role.'}) : null,
    el('h4', {}, el('span', {text: 'People'}), ' ', el('span', {class: 'muted', text: String(who.length)})),
    el('div', {class: 'rolechips'}, ...(who.length ? who.map(user => {
      const chip = el('button', {type: 'button', class: 'rolechip', 'data-key': 'user:' + user.username, text: user.username, translate: 'no'});
      chip.onclick = () => tabs.accounts.openAccount?.(user.username);
      return chip;
    }) : [el('span', {class: 'muted', text: 'Nobody has it yet.'})]))].filter(Boolean);
}
function roleForm(id) {
  const old = id ? roles[id] : {name: '', text: '', tabs: []};
  const name = el('input', {id: 'roleName', type: 'text', maxlength: '32', autocomplete: 'off'}), text = el('input', {id: 'roleText', type: 'text', maxlength: '120', autocomplete: 'off'});
  name.value = old.name; text.value = old.text;
  const boxes = {};
  const groups = Object.entries(GROUPS).map(([group, rights]) => el('fieldset', {}, el('legend', {text: group}), ...rights.map(right => {
    boxes[right] = el('input', {type: 'checkbox'});
    boxes[right].checked = old.tabs.includes(right);
    return el('label', {class: 'check'}, boxes[right], ' ', el('span', {text: TAB_NAMES[right]}));
  })));
  const ok = el('button', {type: 'submit', class: 'btn', text: 'Save role'}), stop = el('button', {type: 'button', class: 'btn secondary', text: 'Cancel'});
  stop.onclick = () => { editing = false; renderRoleCard(); toTop(); };
  const form = el('form', {class: 'roleform'}, el('div', {}, el('label', {for: 'roleName', text: 'Name'}), name),
    el('div', {}, el('label', {for: 'roleText', text: 'What it gives, in one sentence (shown when somebody gives it)'}), text),
    el('div', {class: 'rights'}, ...groups), el('div', {class: 'row'}, ok, stop));
  let busy = false;
  form.onsubmit = async ev => {
    ev.preventDefault();
    if (busy) return;
    busy = true;
    const body = {name: name.value, text: text.value, tabs: Object.keys(boxes).filter(right => boxes[right].checked)};
    const before = new Set(Object.keys(roles));
    const saved = await save(id ? '/api/roles/' + id : '/api/roles', {method: id ? 'PUT' : 'POST', body});
    busy = false;
    // Another admin may have made one too: the new one with this name.
    const made = body.name.trim().replace(/\s+/g, ' ');
    if (saved) { show(id || Object.keys(roles).find(key => !before.has(key) && roles[key].name === made)); notice('Role saved. It applies at once.'); }
  };
  return [backToList(), el('h3', {text: id ? 'Change the role' : 'New role'}), form];
}
async function save(path, options) {
  try {
    takeRoles(await api(path, options));
    editing = false; renderRoleCard();
    tabs.accounts.loadUsers?.(false); tabs.accounts.loadAudit?.();
    return true;
  } catch (e) {
    notice(e.message, 'error');
    if (e.status) tabs.accounts.loadUsers?.(false);  // somebody else deleted it, perhaps
    return false;
  }
}
// Nothing of the last account stays in the page (accounts.js, resetAccounts).
function resetRoleCard() {
  openRole = null; editing = false;
  $('#roleCard').classList.remove('viewing');
  $('#rolesFind').value = $('#rolesList').textContent = $('#roleView').textContent = '';
}

function initRoleCard() {
  $('#rolesFind').oninput = renderRoleCard;
  $('#newRole').onclick = () => show(null, true);
}
