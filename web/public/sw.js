// App shell only. API, MCP and cross-origin requests are never intercepted, so never cached.
const CACHE = 'saidkeep-shell-v1';
const SHELL = [
  '/',
  '/favicon.svg',
  '/manifest.webmanifest',
  '/pcm-worklet.js',
  '/icon-192.png',
  '/icon-512.png',
];
// '/' is written only by storeShell().
const BACKEND = /^\/(api|mcp|docs|redoc|openapi\.json)(\/|$)/;

self.addEventListener('install', (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(CACHE);
      await cache.addAll(SHELL.filter((path) => path !== '/'));
      // The first page load is not controlled yet, so fetch its hashed bundles now.
      await storeShell(await fetch('/'));
      await self.skipWaiting();
    })(),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      for (const name of await caches.keys()) {
        if (name.startsWith('saidkeep-shell-') && name !== CACHE) await caches.delete(name);
      }
      await self.clients.claim();
    })(),
  );
});

// The shell is the same for every request; without ignoreVary a 'Vary: Origin' header hides it
// from the page's crossorigin script tags.
const MATCH = { ignoreVary: true };
const isHtml = (response) => response.headers.get('content-type')?.includes('text/html');

/** The HTML replaces the cached shell only once every bundle it names is cached. */
async function storeShell(response) {
  if (!response.ok || !isHtml(response)) throw new TypeError('No app shell to cache');
  const cache = await caches.open(CACHE);
  const html = await response.clone().text();
  const missing = [];
  for (const path of html.match(/\/assets\/[^"']+/g) ?? []) {
    if (!(await cache.match(path, MATCH))) missing.push(path);
  }
  await cache.addAll(missing);
  await cache.put('/', response);
}

function navigation(event) {
  return fetch(event.request).then(
    (response) => {
      if (response.ok && isHtml(response)) {
        event.waitUntil(
          storeShell(response.clone()).catch((error) => console.warn('Shell not updated', error)),
        );
      }
      return response;
    },
    async (error) => {
      const cached = await caches.match('/', MATCH);
      if (cached) return cached;
      throw error;
    },
  );
}

async function fromNetwork(request, key) {
  const cache = await caches.open(CACHE);
  try {
    const response = await fetch(request);
    // The SPA fallback answers unknown files with index.html; do not store that as the file.
    if (response.ok && !isHtml(response)) await cache.put(key, response.clone());
    return response;
  } catch (error) {
    const cached = await cache.match(key, MATCH);
    if (cached) return cached;
    throw error;
  }
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin) return;
  if (BACKEND.test(url.pathname)) return;

  if (request.mode === 'navigate') {
    event.respondWith(navigation(event));
  } else if (url.pathname.startsWith('/assets/')) {
    // Content-hashed, so a cached copy is never stale.
    // shortcut: old bundles stay until CACHE is bumped; prune by manifest if it grows.
    event.respondWith(
      caches.match(request, MATCH).then((cached) => cached ?? fromNetwork(request, request)),
    );
  } else if (url.pathname !== '/' && (url.pathname.startsWith('/fonts/') || SHELL.includes(url.pathname))) {
    event.respondWith(fromNetwork(request, request));
  }
});
