import { $, I18N, me, useLang } from '/core/i18n.js';
import { api, el, notice, send } from '/core/dom.js';
import { showApp } from '/core/login.js';
import { applyAccess, canSee } from '/core/roles.js';
export { initAvatar, renderAvatar, renderSignupSwitch, setSigningUp, setSignupMode };

// Avatar (Account tab) -----------------------------------------------------------
function renderAvatar(info) {
  Object.assign(me, info);
  $('#avatarNow').src = me.avatar;
  $('#avatarState').textContent = me.avatar_mode === 'upload' ? 'You use your own picture.'
    : me.avatar_mode === 'auto' ? 'You use the default avatar.'
    : me.discord_avatar ? 'You use your Discord avatar.'
    : me.linked ? 'You use the default avatar. Your Discord account has no picture of its own (or the bot has not fetched it yet).'
    : !canSee('live') ? 'You use the default avatar. You can upload a picture.'
    : 'You use the default avatar. Link Discord below to use your Discord avatar, or upload a picture.';
  $('#avatarDiscord').classList.toggle('hidden', !(me.discord_avatar && me.avatar_mode));
  $('#avatarAuto').classList.toggle('hidden', me.avatar_mode === 'auto' || (!me.avatar_mode && !me.discord_avatar));
  applyAccess();
}
async function squareAvatar(file) {
  if (!/^image\/(png|jpeg|webp)$/.test(file.type)) throw new Error('Only pictures can be used (PNG, JPEG or WebP).');
  let bitmap;
  try { bitmap = await createImageBitmap(file); }
  catch (e) { throw new Error('This picture cannot be read. Try a JPEG or PNG.', {cause: e}); }
  const side = Math.min(bitmap.width, bitmap.height);
  const canvas = document.createElement('canvas'); canvas.width = canvas.height = 256;
  canvas.getContext('2d').drawImage(bitmap, (bitmap.width - side) / 2, (bitmap.height - side) / 2, side, side, 0, 0, 256, 256);
  bitmap.close && bitmap.close();
  let blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/webp', 0.9));
  if (!blob || blob.type !== 'image/webp') blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
  return blob;
}

let signupMode = 'off', signingUp = false;
function setSignupMode(value) { signupMode = value; }
function setSigningUp(value) { signingUp = value; }
function renderSignupSwitch() {
  const box = $('#signupSwitch'); box.textContent = '';
  $('#signupFields').classList.toggle('hidden', !signingUp);
  $('#codeField').classList.toggle('hidden', !signingUp);
  $('#inviteLabel').textContent = signupMode === 'code' || signupMode === 'off' ? 'Invite code' : 'Invite code (optional)';
  $('#loginButton').textContent = signingUp ? 'Create account' : 'Log in';
  $('#password').autocomplete = signingUp ? 'new-password' : 'current-password';
  const link = el('a', {href: '#', text: signingUp ? 'I already have an account' : (signupMode === 'off' ? 'I have an invite code' : 'Create an account')});
  link.onclick = e => { e.preventDefault(); signingUp = !signingUp; $('#loginError').textContent = ''; $('#loginInfo').textContent = ''; renderSignupSwitch(); };
  box.append(link);
  if (signingUp && signupMode === 'approval') box.append(document.createTextNode(' · an admin approves new accounts, or use an invite code'));
}

async function submitLogin() {
  $('#loginError').textContent = ''; $('#loginInfo').textContent = '';
  const body = {username: $('#username').value, password: $('#password').value, remember: $('#remember').checked};
  try {
    if (signingUp) {
      if (body.password !== $('#password2').value) throw new Error('The passwords are different.');
      body.code = $('#inviteCode').value;
      body.lang = I18N.lang;  // without a code the account keeps the language it signed up in
      const result = await api('/api/register', {method: 'POST', body});
      $('#password').value = ''; $('#password2').value = '';
      if (result.pending) {
        signingUp = false; renderSignupSwitch();
        $('#loginInfo').textContent = 'Account created. You can log in after an admin approves it.';
        return;
      }
    } else {
      await api('/api/login', {method: 'POST', body});
      // Back to the page that sent here (/ops): a path on this site only, never another site.
      const next = new URLSearchParams(location.search).get('next');
      if (next && /^\/(?![/\\])[A-Za-z0-9/_.-]*$/.test(next)) { $('#password').value = ''; location.assign(next); return; }
    }
    $('#password').value = '';
    await showApp();
  } catch (e) { $('#loginError').textContent = e.message; }
}

function initAvatar() {
  $('#avatarUpload').onclick = () => $('#avatarFile').click();
  $('#avatarFile').onchange = async () => {
    const file = $('#avatarFile').files[0]; $('#avatarFile').value = '';
    if (!file) return;
    try {
      const blob = await squareAvatar(file);
      const response = await send('/api/me/avatar', {method: 'POST', body: blob, credentials: 'same-origin', headers: {'X-Wabot-Panel': '1', 'Content-Type': 'application/octet-stream'}});
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || ('Error ' + response.status));
      renderAvatar(data); notice('Avatar saved.');
    } catch (e) { notice(e.message, 'error'); }
  };
  for (const [id, use] of [['#avatarDiscord', 'discord'], ['#avatarAuto', 'auto']]) {
    $(id).onclick = async () => {
      try { renderAvatar(await api('/api/me/avatar', {method: 'PUT', body: {use}})); notice('Avatar saved.'); }
      catch (e) { notice(e.message, 'error'); }
    };
  }
  $('#myLang').onchange = async () => {
    const lang = $('#myLang').value;
    try { await api('/api/me/lang', {method: 'PUT', body: {lang}}); me.lang = lang; useLang(lang); }
    catch (e) { notice(e.message, 'error'); $('#myLang').value = me.lang || 'en'; }
  };
  $('#loginForm').addEventListener('submit', async (event) => {
    event.preventDefault();
    if ($('#loginButton').disabled) return;  // a double click logs in once
    $('#loginButton').disabled = true;
    try { await submitLogin(); } finally { $('#loginButton').disabled = false; }
  });
}
