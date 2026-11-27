// Service worker : l'appli s'ouvre même sans connexion, avec les dernières données affichées.
const SHELL = "compta-shell-v3";
const DATA = "compta-data-v1";
const ASSETS = ["/", "/static/style.css", "/static/app.js", "/static/vendor/chart.umd.js",
  "/static/manifest.webmanifest", "/static/icons/icon-192.png", "/static/icons/apple-touch-icon.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.addAll(ASSETS)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => ![SHELL, DATA].includes(k)).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  if (url.pathname.startsWith("/callback/") || url.pathname.startsWith("/connexion") || url.pathname.startsWith("/configuration")
      || url.pathname.startsWith("/deconnexion") || url.pathname.startsWith("/api/securite") || url.pathname.endsWith(".csv")) return;
  // Réseau d'abord (données fraîches), cache en secours (hors connexion)
  e.respondWith(fetch(e.request).then((res) => {
    if (res.ok) {
      const copy = res.clone();
      caches.open(url.pathname.startsWith("/api/") ? DATA : SHELL).then((c) => c.put(e.request, copy));
    }
    return res;
  }).catch(() => caches.match(e.request).then((r) => r || (url.pathname.startsWith("/api/")
    ? new Response(JSON.stringify({ detail: "Hors connexion" }), { status: 503, headers: { "Content-Type": "application/json" } })
    : caches.match("/")))));
});
