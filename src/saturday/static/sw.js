// Network first, so a plan is never stale. The cache only covers a dropped signal in the car:
// the last household page that loaded is shown if the network is gone.
const BASE = self.location.pathname.replace(/\/sw\.js$/, "");
const CACHE = "saturday-v1";

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin || !url.pathname.startsWith(BASE + "/")) return;
  const isHome = url.pathname === BASE + "/";
  // A launch without a connection can still show the household itinerary. Never cache Today.
  if (url.pathname === BASE + "/today" && request.mode === "navigate") {
    event.respondWith(fetch(request).catch(() => caches.match(BASE + "/")));
    return;
  }
  const isStatic = url.pathname.startsWith(BASE + "/static/");
  if (!isHome && !isStatic) return;
  event.respondWith(
    fetch(request)
      .then((response) => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(CACHE).then((cache) => cache.put(request, copy));
        }
        return response;
      })
      .catch(() => caches.match(request, { ignoreSearch: isStatic }))
  );
});
