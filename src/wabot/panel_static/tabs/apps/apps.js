import { $, I18N } from '/core/i18n.js';
import { api, el, notice } from '/core/dom.js';
export { loadApps };

// EVE apps: the same cards as the public page /apps, in the page's language. The texts come
// from the server already translated, so the box is marked translate="no".
async function loadApps() {
  let data;
  try { data = await api('/api/apps?lang=' + encodeURIComponent(I18N.lang)); }
  catch (e) { notice(e.message, 'error'); return; }
  const {words} = data, link = (href, text, cls) => el('a', {href, class: cls, rel: 'noopener noreferrer', text});
  const box = $('#appsBox'); box.textContent = '';
  box.append(el('div', {class: 'card'}, el('p', {class: 'label', text: words.title}), el('p', {class: 'muted apps-intro', text: words.intro})));
  for (const app of data.apps) {
    box.append(el('article', {class: 'card app', id: 'app-' + app.id},
      el('img', {src: app.picture, alt: app.name, loading: 'lazy'}),
      el('div', {class: 'body'},
        el('h3', {text: app.name}),
        el('p', {class: 'tagline', text: app.tagline}),
        el('p', {class: 'label', text: words.how}),
        el('ul', {}, ...app.how.map(line => el('li', {text: line}))),
        el('div', {class: 'links'}, ...app.links.map((l, i) => link(l.url, l.label, i ? 'btn secondary' : 'btn'))),
        el('p', {class: 'muted small'}, app.note + ' · ', link(app.source, words.source)))));
  }
  if (!data.apps.length) box.append(el('p', {class: 'muted', text: words.empty}));
  box.append(el('p', {class: 'muted small apps-footer', text: words.footer}));
}
