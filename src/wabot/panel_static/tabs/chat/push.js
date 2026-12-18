import '/tabs/chat/sounds.js';  // runs before this file (load order, ADR 0004)
import { me, tr } from '/core/i18n.js';
import { api, notice } from '/core/dom.js';
import { openTab } from '/core/roles.js';
import { setPushOn } from '/tabs/chat/pings.js';
export { disablePush, enablePush };

// Push: the browser wakes the page's worker even when the page is minimized or closed.
function pushKey(text) {
  const raw = atob(text.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - text.length % 4) % 4));
  return Uint8Array.from(raw, c => c.charCodeAt(0));
}
async function enablePush(loud) {
  if (!('serviceWorker' in navigator) || !window.PushManager || !window.isSecureContext || me.preview) {
    if (loud) notice('This browser cannot get notifications while the page is closed. You hear a sound while it is open.');
    return null;
  }
  try {
    const reg = await navigator.serviceWorker.register('/sw.js');
    await navigator.serviceWorker.ready;
    const info = await api('/api/push');
    if (!info.enabled || !info.key) return false;
    let sub = await reg.pushManager.getSubscription();
    const fresh = () => reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: pushKey(info.key)});
    // Made for another server key (the key was replaced): it would never ring, so renew it.
    const was = sub && sub.options && sub.options.applicationServerKey;
    if (was && btoa(String.fromCharCode(...new Uint8Array(was))) !== btoa(String.fromCharCode(...pushKey(info.key)))) { await sub.unsubscribe(); sub = null; }
    if (!sub) {
      try { sub = await fresh(); }
      catch (e) { const old = await reg.pushManager.getSubscription(); if (!old) throw e; await old.unsubscribe(); sub = await fresh(); }
    }
    const json = sub.toJSON();
    await api('/api/push', {method: 'POST', body: {endpoint: sub.endpoint, keys: json.keys || null}});
    setPushOn(true);
    return true;
  } catch (e) {
    if (loud) notice(tr('Notifications while the page is closed could not be turned on: {0}').replace('{0}', e.message), 'error');
    return null;
  }
}
async function disablePush() {
  try {
    const reg = 'serviceWorker' in navigator ? await navigator.serviceWorker.getRegistration() : null;
    const sub = reg && await reg.pushManager.getSubscription();
    if (!sub) return;
    await api('/api/push/remove', {method: 'POST', body: {endpoint: sub.endpoint}}).catch(() => {});
    await sub.unsubscribe();
  } catch { /* nothing to remove */ }
}
if ('serviceWorker' in navigator) navigator.serviceWorker.addEventListener('message', event => { if (event.data && event.data.open === 'map' && me) openTab('map'); });
