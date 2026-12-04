/* Rouute service worker: offline shell for the citizen form; live data is never cached. */
const VERSION = "rouute-v4";
const SHELL = [
  "/report",
  "/static/css/site.css",
  "/static/js/exif.js",
  "/static/js/report.js",
  "/static/vendor/leaflet/leaflet.css",
  "/static/vendor/leaflet/leaflet.js",
  "/static/img/icon-192.png",
  "/static/fonts/Archivo-Variable.ttf",
  "/static/fonts/IBMPlexMono-Regular.ttf"
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Static assets: network first, so a new stylesheet or script is never hidden behind an old cache.
  // The cached copy is only used when the network is unavailable (offline form).
  if (url.pathname.startsWith("/static/")) {
    event.respondWith(
      fetch(req).then((res) => {
        const copy = res.clone();
        caches.open(VERSION).then((c) => c.put(req, copy));
        return res;
      }).catch(() => caches.match(req))
    );
    return;
  }

  // Pages: network first so tracker pages are always fresh; fall back to the cached form offline.
  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req).catch(() => caches.match("/report"))
    );
  }
});
