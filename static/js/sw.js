/* Service worker for the installable app. Served from /sw.js with scope "/".

   It makes SafePay Shield installable and lets it open even on a weak connection. It caches only the
   app's own pages, styles, scripts and icons, always trying the network first so a new version shows at
   once. It never caches /api/ requests: every risk check and payment always goes to the server. */
const CACHE = "safepay-shield-v1";
const SHELL = [
  "/", "/static/css/app.css", "/static/js/common.js", "/static/js/qr.js", "/static/js/pay.js",
  "/static/pwa/manifest.webmanifest", "/static/pwa/icon-192.png", "/static/pwa/icon-512.png",
  "/static/pwa/icon-maskable-512.png",
];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", e => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || url.pathname.startsWith("/api/")) return;   // network only
  const isPage = req.mode === "navigate";
  if (!isPage && !url.pathname.startsWith("/static/")) return;
  e.respondWith(
    fetch(req).then(res => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(req, copy)); }
      return res;
    }).catch(() => caches.match(req).then(r => r || (isPage ? caches.match("/") : undefined)))
  );
});
