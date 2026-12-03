const CACHE_NAME = "xingye-shell-v20261202b";
const SHELL_ASSETS = [
  "/static/styles.css?v=20261202b",
  "/static/app.js?v=20261202b",
  "/static/vendor/swiper/swiper-bundle.min.css",
  "/static/vendor/swiper/swiper-bundle.min.js",
  "/static/assets/lake.jpg",
  "/static/assets/temple.jpg",
  "/static/assets/icons/icon-192.png",
  "/static/assets/icons/icon-512.png",
  "/static/offline.html"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then((cache) => cache.addAll(SHELL_ASSETS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request).catch(async () => {
        const cached = await caches.match("/static/offline.html");
        if (cached) return cached;
        return new Response("<!doctype html><h1>网络暂时不可用</h1>", {
          status: 503,
          headers: { "Content-Type": "text/html; charset=utf-8" }
        });
      })
    );
    return;
  }

  if (url.pathname.startsWith("/static/")) {
    event.respondWith(
      caches.match(request).then((cached) => {
        if (cached) return cached;
        return fetch(request).then((response) => {
          if (!response || response.status !== 200 || response.type !== "basic") {
            return response;
          }
          const copy = response.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
          return response;
        });
      })
    );
  }
});
