// Notifications for the panel: @your name, Fight / Need help pings and price alerts,
// also when the page is minimized or closed. A push carries what happened, encrypted for
// this browser; an older subscription without keys asks the panel with the login cookie.
const ANSWERS = {omw: ['🚀', 'On my way'], checking: ['👀', 'Checking'], cant: ['❌', "Can't come"], tackle: ['🎯', 'Sending tackle'],
  taking: ['🏴', 'Taking the site'], helping: ['🛡️', 'Coming to help'], scouting: ['🔭', 'Sending scout'], avoiding: ['↩️', 'Avoiding it'],
  joining: ['➕', 'Joining'], oncomms: ['🎧', 'On comms'], reshipping: ['🔧', 'Reshipping'], ok: ['👍', 'Got it']};
const PINGS = {fight: ['⚔️', 'Fight'], help: ['🆘', 'Need help'], tackled: ['🎯', "I'm tackled"], reinforce: ['➕', 'Reinforcements needed']};

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));

// System names as the EVE client shows them in this language, like sysName() on the page.
// Loaded once per worker.
let systemNames = null;
async function systems(lang) {
  if (!lang || lang === 'en') return name => name;
  if (systemNames === null) {
    try {
      const response = await fetch('/i18n/systems.json', {credentials: 'same-origin'});
      systemNames = response.ok ? await response.json() : {};
    } catch { systemNames = {}; }
  }
  const names = systemNames[lang] || {};
  return name => names[name] || name;
}

async function words(lang) {
  if (!lang || lang === 'en') return {};
  try {
    const response = await fetch('/i18n/' + encodeURIComponent(lang) + '.json', {credentials: 'same-origin'});
    return response.ok ? await response.json() : {};
  } catch { return {}; }
}

async function fetchPending() {
  const subscription = await self.registration.pushManager.getSubscription();
  try {
    const response = await fetch('/api/push/pending', {
      method: 'POST', credentials: 'same-origin', cache: 'no-store',
      headers: {'X-Wabot-Panel': '1', 'Content-Type': 'application/json'},
      body: JSON.stringify({endpoint: subscription ? subscription.endpoint : ''}),
    });
    if (response.ok) return await response.json();
  } catch { /* offline */ }
  return null;
}

// One notification per system and kind (Fight in Kino), so a fight gives one that counts
// up instead of a pile of them.
async function show(data) {
  const items = (data && data.items) || [];
  const tr = await words(data && data.lang);
  const t = text => (typeof tr[text] === 'string' && tr[text]) || text;
  const sys = await systems(data && data.lang);
  for (const item of items) {
    const answer = item.answer && ANSWERS[item.answer];
    if (answer) {  // someone answered your ping
      const where = (item.ping.system ? sys(item.ping.system) : '') + (item.ping.gate ? ' → ' + sys(item.ping.gate) : '');
      await self.registration.showNotification(answer[0] + ' ' + item.name + ': ' + t(answer[1]), {
        body: where, tag: 'wabot-answer-' + item.id + '-' + item.name, icon: '/favicon.svg',
        data: {url: '/#map'},
      });
      continue;
    }
    if (item.alert) {
      const isk = price => price.toLocaleString('en-US', {maximumFractionDigits: 2});
      const text = t(item.alert.side === 'sell' ? 'Best sell is now {0} ISK. Your alert: {1} ISK.' : 'Best buy is now {0} ISK. Your alert: {1} ISK.');
      await self.registration.showNotification('🔔 ' + item.name, {
        body: text.replace('{0}', isk(item.alert.now)).replace('{1}', isk(item.alert.price)),
        tag: 'wabot-alert-' + item.id, icon: '/favicon.svg', renotify: true, requireInteraction: true,
        vibrate: [200, 100, 200], timestamp: item.alert.at * 1000, data: {url: '/#market'},
      });
      continue;
    }
    const ping = item.ping && PINGS[item.ping.kind];
    const tag = ping ? 'wabot-' + item.ping.kind + '-' + (item.ping.system || 'all') + (item.ping.gate ? '-' + item.ping.gate : '') : 'wabot-' + item.room + '-' + item.id;
    const before = await self.registration.getNotifications({tag});
    const times = ping ? ((before[0] && before[0].data && before[0].data.times) || 0) + 1 : 1;
    const title = ping
      ? ping[0] + ' ' + t(ping[1]) + (item.ping.system ? ' · ' + sys(item.ping.system) : '') + (item.ping.gate ? ' → ' + sys(item.ping.gate) : '') + (item.ping.count ? ' ×' + item.ping.count : '')
      : t('{0} mentioned you').replace('{0}', item.name);
    const text = item.text || (item.photo ? '📷 ' + t('photo') : '');
    const body = (times > 1 ? '(' + times + '×) ' : '') + (ping ? item.name + (text ? ': ' + text : '') : text);
    await self.registration.showNotification(title, {
      body,
      tag,
      icon: '/favicon.svg',
      renotify: true,
      requireInteraction: !!ping,
      vibrate: ping ? [500, 200, 500, 200, 500] : [200, 100, 200],
      data: {url: item.room === 'map' ? '/#map' : '/', times},
    });
  }
  return items.length;
}

async function onPush(event) {
  let data;
  try { data = event.data ? event.data.json() : null; } catch { data = null; }
  if (!data) data = await fetchPending();  // a browser that signed up before sends no keys
  if (await show(data)) return;
  // A push must always show something, or the browser may take the permission away.
  const tr = await words((data && data.lang) || (self.navigator.language || '').slice(0, 2));
  await self.registration.showNotification('WaBot', {
    body: (typeof tr['New activity in the chat'] === 'string' && tr['New activity in the chat']) || 'New activity in the chat', tag: 'wabot-sync', icon: '/favicon.svg', data: {url: '/'},
  });
}

self.addEventListener('push', event => event.waitUntil(onPush(event)));

// The browser renewed the subscription by itself: tell the panel the new address.
self.addEventListener('pushsubscriptionchange', event => event.waitUntil((async () => {
  const old = event.oldSubscription;
  const key = old && old.options && old.options.applicationServerKey;
  const sub = event.newSubscription || (key && await self.registration.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: key}));
  if (!sub) return;
  await fetch('/api/push', {
    method: 'POST', credentials: 'same-origin',
    headers: {'X-Wabot-Panel': '1', 'Content-Type': 'application/json'},
    body: JSON.stringify({endpoint: sub.endpoint, keys: sub.toJSON().keys || null}),
  }).catch(() => {});
})()));

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = new URL((event.notification.data && event.notification.data.url) || '/', self.location.origin).href;
  event.waitUntil((async () => {
    const open = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    for (const client of open) {
      if (new URL(client.url).origin === self.location.origin && 'focus' in client) {
        const tab = url.match(/#(map|market)$/);
        if (tab && 'navigate' in client && !client.url.endsWith(tab[0])) client.postMessage({open: tab[1]});
        return client.focus();
      }
    }
    return self.clients.openWindow(url);
  })());
});
