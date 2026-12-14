// The offline shell. SvelteKit emits this worker at the origin root and the
// client registers it in built pages only.
//
// It keeps the fallback page (which renders every route on the client), the
// build's content-hashed files and the small public files. The game is played
// on the server, so the live routes are never touched: without a connection
// the shell opens and the page says that it cannot reach the server.
//
// Versioned art belongs to its own cache, named by the art set's version and
// warmed in the background; add it beside this one, not into it.
import { self } from '$app/service-worker';
import { assets, immutable } from '$app/manifest';
import { version } from '$app/env';

// Change the prefix to the project's name: caches are shared per origin.
const PREFIX = 'game-shell-';
const cacheName = `${PREFIX}${version}`;
const fallback = '/200.html';
const local = (path: string): string => {
  const url = new URL(path, self.location.origin);
  return url.pathname + url.search;
};

const shell = new Set<string>([
  fallback,
  ...immutable.map((file) => local(file.path)),
  ...assets.map((file) => local(file.path)).filter((path) => !path.startsWith('/art/'))
]);

// The same paths the hosting block proxies to the game server.
const live = (path: string): boolean =>
  path === '/ws' || path === '/health' || path === '/api' || path.startsWith('/api/');

self.addEventListener('install', (event) =>
  event.waitUntil(
    (async () => {
      try {
        const cache = await caches.open(cacheName);
        // All or nothing: a shell with a file missing would half work.
        await cache.addAll([...shell].map((path) => new Request(path, { cache: 'no-cache' })));
      } catch {
        // Storage can be disabled. Requests then go to the network as before.
        await caches.delete(cacheName).catch(() => {});
      }
      await self.skipWaiting();
    })()
  )
);

self.addEventListener('activate', (event) =>
  event.waitUntil(
    (async () => {
      await self.clients.claim();
      try {
        for (const name of await caches.keys()) {
          if (name.startsWith(PREFIX) && name !== cacheName) await caches.delete(name);
        }
      } catch {
        /* Storage can be disabled. */
      }
    })()
  )
);

async function stored(path: string): Promise<Response | undefined> {
  try {
    return await (await caches.open(cacheName)).match(path);
  } catch {
    return undefined;
  }
}

// A page comes from the network whenever it answers, so a new build shows on
// the next load. Only a failed request falls back to the kept shell.
async function page(request: Request): Promise<Response> {
  try {
    return await fetch(request);
  } catch (err) {
    const hit = await stored(fallback);
    if (hit) return hit;
    throw err;
  }
}

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET' || request.headers.has('Range')) return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin || live(url.pathname)) return;
  const path = url.pathname + url.search;
  if (shell.has(path)) event.respondWith(stored(path).then((hit) => hit ?? fetch(request)));
  else if (request.mode === 'navigate') event.respondWith(page(request));
});
