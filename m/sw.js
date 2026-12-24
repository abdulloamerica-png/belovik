/* Работа без интернета. Хранятся только файлы самой программы, документы сюда не попадают никогда. */
const VERSION = '1.0 от 24.12.2026, daed90', SHELL = 'belovik-shell-' + VERSION, ENGINE = 'belovik-engine';
const PAGES = ['index.html', 'app.css', 'early.js', 'app.js', 'ui.js', 'scan.js', 'engine.js', 'store.js', 'worker.js', 'fonts/GolosText.ttf', 'files.json', 'manifest.webmanifest', 'icons/icon.svg', 'icons/192.png', 'icons/512.png', 'icons/mask.png', 'icons/apple.png', 'demo/invoice.pdf', 'demo/photo.jpg', 'licenses.html'];
const root = new URL('./', self.location).pathname;
let list = null, shared = null;
const engine = async () => list || (list = new Map((await (await (await caches.open(SHELL)).match('files.json')).json()).files.map((f) => [f.u, f.u + '?v=' + f.h])));

self.addEventListener('install', (e) => e.waitUntil((async () => {
  const c = await caches.open(SHELL);
  await c.addAll(PAGES.map((p) => new Request(p, { cache: 'reload' })));
  if (await caches.has(ENGINE)) {                 // движок уже в телефоне: сразу докачиваем то, что изменилось, иначе без интернета новая версия не запустится
    const store = await caches.open(ENGINE);
    const had = new Set((await store.keys()).map((r) => new URL(r.url).pathname.slice(root.length)));
    for (const [u, key] of await engine()) if (had.has(u) && !await store.match(key)) await store.put(key, await good(u));      // чего ещё не было, докачает сама программа, с показом хода
  }
})()));
const good = async (u) => { const r = await fetch(u, { cache: 'reload' }); if (!r.ok) throw new Error(u); return r; };

self.addEventListener('activate', (e) => e.waitUntil((async () => {
  for (const k of await caches.keys()) if (k.startsWith('belovik-shell-') && k !== SHELL) await caches.delete(k);
  if (await caches.has(ENGINE)) {
    const store = await caches.open(ENGINE), need = new Set([...(await engine()).values()].map((k) => new URL(k, self.location).href));
    for (const r of await store.keys()) if (!need.has(r.url.replace(/&part=\d+$/, ''))) await store.delete(r);
  }
  await self.clients.claim();
})()));

self.addEventListener('message', (e) => {
  if (e.data === 'update') self.skipWaiting();
  if (e.data === 'shared') { e.source.postMessage({ shared }); shared = null; }   // файл из «Поделиться» отдаём один раз и забываем
});

self.addEventListener('fetch', (e) => {
  const u = new URL(e.request.url);
  if (u.origin !== location.origin || !u.pathname.startsWith(root)) return;
  const rel = u.pathname.slice(root.length);
  if (e.request.method === 'POST' && rel === 'share') return e.respondWith(take(e));
  if (e.request.method !== 'GET') return;
  e.respondWith((async () => {
    const page = rel === '' ? 'index.html' : rel;
    const hit = PAGES.includes(page) ? await (await caches.open(SHELL)).match(page) : await fromEngine(rel);
    return hit || fetch(e.request);
  })());
});
async function fromEngine(rel) {
  const key = (await engine().catch(() => new Map())).get(rel);
  return key && (await caches.open(ENGINE)).match(key);
}
/* Android: «Поделиться», «Беловик». Файл живёт только в памяти, пока страница его не заберёт. */
async function take(e) {
  try {
    const f = (await e.request.formData()).getAll('file').filter((x) => x && x.size);
    if (f.length) shared = f;
    e.waitUntil(new Promise((ok) => setTimeout(ok, 25000)));
  } catch { /* не файл: просто откроем программу */ }
  return Response.redirect('./?shared', 303);
}
