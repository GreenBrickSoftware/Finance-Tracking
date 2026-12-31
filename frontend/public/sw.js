const CACHE_NAME = "dct-shell-v1";
const SHELL_URL = "/index.html";
const PRECACHE_URLS = [
  "/",
  SHELL_URL,
  "/manifest.webmanifest",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/apple-touch-icon.png",
];

const NEVER_CACHE_SEGMENTS = new Set([
  "api",
  "health",
  "openapi.json",
  "docs",
  "redoc",
  "sw.js",
]);

function isNeverCachePath(pathname) {
  let decoded;
  try {
    decoded = decodeURIComponent(pathname);
  } catch {
    return true;
  }
  const normalized = decoded.replace(/^\/+|\/+$/g, "").toLowerCase();
  if (!normalized) {
    return false;
  }
  const firstSegment = normalized.split("/")[0];
  return NEVER_CACHE_SEGMENTS.has(firstSegment);
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then((cache) =>
        Promise.allSettled(
          PRECACHE_URLS.map((url) =>
            cache.add(new Request(url, { cache: "reload" }))
          )
        )
      )
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key !== CACHE_NAME)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const { request } = event;

  // Never cache non-GET requests
  if (request.method !== "GET") {
    return;
  }

  const url = new URL(request.url);

  // Never cache cross-origin requests or backend/API/docs/SW paths
  if (url.origin !== self.location.origin || isNeverCachePath(url.pathname)) {
    return;
  }

  // Network-first for HTML navigations, falling back to cached app shell offline
  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response && response.ok && response.type === "basic") {
            const contentType = response.headers.get("content-type") || "";
            if (contentType.includes("text/html")) {
              const copy = response.clone();
              caches
                .open(CACHE_NAME)
                .then((cache) => cache.put(SHELL_URL, copy))
                .catch(() => {});
            }
          }
          return response;
        })
        .catch(async () => {
          const cached =
            (await caches.match(SHELL_URL)) || (await caches.match("/"));
          return cached || Response.error();
        })
    );
    return;
  }

  // Cache-first for hashed Vite assets and icon files
  if (url.pathname.startsWith("/assets/") || url.pathname.startsWith("/icons/")) {
    event.respondWith(
      caches.match(request).then((cached) => {
        if (cached) {
          return cached;
        }
        return fetch(request).then((response) => {
          if (response && response.ok && response.type === "basic") {
            const copy = response.clone();
            caches
              .open(CACHE_NAME)
              .then((cache) => cache.put(request, copy))
              .catch(() => {});
          }
          return response;
        });
      })
    );
    return;
  }

  // Network-first for manifest so updates propagate while staying available offline
  if (url.pathname === "/manifest.webmanifest") {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response && response.ok && response.type === "basic") {
            const copy = response.clone();
            caches
              .open(CACHE_NAME)
              .then((cache) => cache.put(request, copy))
              .catch(() => {});
          }
          return response;
        })
        .catch(async () => (await caches.match(request)) || Response.error())
    );
  }
});
