// Service Worker — excel-mail-kpi-dashboard
const CACHE = "dashboard-v1";
const STATIC = [
  "/static/manifest.json",
  "/static/icon-192.png",
  "/static/icon-512.png",
  "/static/logo.png",
];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(STATIC)));
  self.skipWaiting();
});

self.addEventListener("activate", e => {
  e.waitUntil(
    caches.keys().then(keys =>
      Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);

  // API requests: always go to the network for fresh data.
  // On 401 → trigger a login redirect.
  if (url.pathname.startsWith("/api/")) {
    e.respondWith(
      fetch(e.request).then(res => {
        if (res.status === 401) {
          self.clients.matchAll().then(clients =>
            clients.forEach(c => c.navigate("/login"))
          );
        }
        return res;
      })
    );
    return;
  }

  // Static assets: cache-first.
  e.respondWith(
    caches.match(e.request).then(cached => cached || fetch(e.request))
  );
});
