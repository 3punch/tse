/* همراه سرمایه — minimal PWA shell cache.
   API responses are never cached: stale market data is worse than no data. */

const VERSION = 'tse-shell-f63847b459b3';
const SHELL = [
  '/',
  '/login',
  '/static/app.css',
  '/static/dashboard.css',
  '/static/i18n.js',
  '/static/app.js',
  '/static/themes.css',
  '/static/vendor/lightweight-charts.umd.min.js',
  '/static/fonts/vazirmatn-arabic-400.woff2',
  '/static/fonts/vazirmatn-arabic-600.woff2',
  '/static/fonts/vazirmatn-arabic-700.woff2',
  '/static/fonts/vazirmatn-latin-400.woff2',
  '/static/manifest.webmanifest',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
];

self.addEventListener('install', event => {
  event.waitUntil(caches.open(VERSION).then(cache => cache.addAll(SHELL))
    .then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(
    keys.filter(k => k !== VERSION).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.startsWith('/api/')) {
    event.respondWith(fetch(req));       // live data only
    return;
  }

  if (req.mode === 'navigate') {
    event.respondWith(fetch(req).then(res => {
      const copy = res.clone();
      caches.open(VERSION).then(c => c.put('/', copy));
      return res;
    }).catch(() => caches.match('/')));
    return;
  }

  event.respondWith(caches.match(req).then(hit => {
    const network = fetch(req).then(res => {
      if (res.ok) {
        const copy = res.clone();
        caches.open(VERSION).then(c => c.put(req, copy));
      }
      return res;
    }).catch(() => hit);
    return hit || network;
  }));
});
