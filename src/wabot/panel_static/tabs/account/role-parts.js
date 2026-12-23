import { $, me, roles, tr } from '/core/i18n.js';
import { el, keepFocus } from '/core/dom.js';
export { GROUPS, drawRoles, people, renderMyRoles, roleDot, roleField, roleTag, roleWord, setPeople };

// Roles on the account page: what the profile, the invite codes and the Roles card share.
// They add up, as on Discord (docs/adr/0010).

let people = [];  // the accounts as the server last sent them
function setPeople(value) { people = value; }

// The parts of the site a role can open, in the order they are listed.
const GROUPS = {Map: ['mapnotes', 'approved', 'fc'], Sites: ['live', 'bug', 'nolink'],
  Statistics: ['ranking', 'history', 'intel', 'market'], Staff: ['roster', 'users']};
const opens = (role, group) => role.tabs.some(tab => GROUPS[group].includes(tab));
const roleGroup = role => opens(role, 'Staff') ? 'Staff' : Object.keys(GROUPS).find(group => opens(role, group)) || 'Map';
const roleDot = role => el('span', {class: 'roledot ' + roleGroup(role).toLowerCase(), 'aria-hidden': 'true'});
// The built-in names and texts are words of the page; the admin's own stay as written.
const roleWord = (tag, role, part = 'name') => el(tag, {text: role[part], ...(role.built_in ? {} : {translate: 'no'})});
const roleTag = role => role.admin_only ? el('span', {class: 'roletag', text: 'admin only'}) : null;
const matches = (role, wanted) => [role.name, role.text, ...(role.built_in ? [tr(role.name), tr(role.text)] : [])]
  .some(text => text.toLowerCase().includes(wanted));

// The roles that match `wanted`, under the part of the site they open; `row` makes one line.
function drawRoles(box, wanted, row) {
  const found = Object.entries(roles || {}).filter(([, role]) => matches(role, wanted.trim().toLowerCase()));
  const lines = Object.keys(GROUPS).flatMap(group => {
    const inside = found.filter(([, role]) => roleGroup(role) === group);
    return inside.length ? [el('p', {class: 'rolegroup', text: group}), ...inside.map(([id, role]) => row(id, role))] : [];
  });
  keepFocus(box, () => box.replaceChildren(...(lines.length ? lines : [el('p', {class: 'empty', text: 'No role matches.'})])));
}

// Roles as chips with "+ Add role". held(): the ids; change(id, on): gives or takes one;
// locked(role): this person may not. Returns the function that draws it again.
function roleField(box, {held, change, locked = () => false, none}) {
  const chips = el('div', {class: 'rolechips'}), list = el('div', {class: 'rolelist'});
  const find = el('input', {type: 'text', placeholder: 'Find a role', 'aria-label': 'Find a role', autocomplete: 'off'});
  const pop = el('div', {class: 'rolepop hidden'}, find, list);
  const add = el('button', {type: 'button', class: 'rolechip add', 'data-key': 'add', 'aria-expanded': 'false', text: '+ Add role'});
  let last = Promise.resolve();  // quick clicks wait for each other, none is lost
  const flip = (id, on) => { last = last.then(() => change(id, on)).then(draw); };
  const open = on => {
    pop.classList.toggle('hidden', !on); add.setAttribute('aria-expanded', String(on));
    if (on) { find.value = ''; draw(); find.focus(); } else add.focus();
  };
  add.onclick = () => open(pop.classList.contains('hidden'));
  find.oninput = () => draw();
  pop.onkeydown = e => { if (e.key === 'Escape') { e.stopPropagation(); open(false); } };
  function draw() {
    const has = held().filter(id => roles && roles[id]);
    keepFocus(chips, () => chips.replaceChildren(...has.map(id => {
      const role = roles[id], fixed = locked(role);
      if (fixed) return el('span', {class: 'rolechip', title: 'Only an admin gives or takes this role.'}, roleDot(role), roleWord('span', role));
      const chip = el('button', {type: 'button', class: 'rolechip', 'data-key': 'chip:' + id, title: 'Take this role away'},
        roleDot(role), roleWord('span', role), el('span', {class: 'x', text: '×', 'aria-hidden': 'true'}));
      // Not the second half of a double click: by then the next role may be under the pointer.
      chip.onclick = e => { if (e.detail < 2) flip(id, false); };
      return chip;
    }), ...(has.length || !none ? [] : [el('span', {class: 'muted', text: none})]), add));
    if (pop.classList.contains('hidden')) return;
    drawRoles(list, find.value, (id, role) => {
      const on = has.includes(id);
      const row = el('button', {type: 'button', class: 'rolerow', role: 'checkbox', 'aria-checked': String(on), 'data-key': 'role:' + id},
        roleDot(role), el('span', {class: 'g'}, roleWord('b', role), ' ', roleTag(role), roleWord('small', role, 'text')), el('span', {class: 'tickbox', text: on ? '✓' : '', 'aria-hidden': 'true'}));
      if (locked(role)) row.disabled = true;
      row.onclick = () => flip(id, !on);
      return row;
    });
  }
  box.replaceChildren(chips, pop);
  draw();
  return draw;
}

// The own roles, for everybody.
function renderMyRoles() {
  $('#myRoles').replaceChildren(...(me.admin ? [el('p', {text: 'You are an admin: the whole site is open to you.'})]
    : me.roles.length ? me.roles.map(role => el('p', {class: 'myrole'}, roleDot(role), el('span', {class: 'g'}, roleWord('b', role), roleWord('small', role, 'text'))))
      : [el('p', {text: 'You have no roles yet. Moderators and admins give them.'})]));
}
