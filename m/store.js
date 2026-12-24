// Что лежит в телефоне: файлы движка, подписи и одна аварийная копия несохранённой работы. Больше ничего.
const db = () => new Promise((ok, no) => {
  const r = indexedDB.open('belovik', 1);
  r.onupgradeneeded = () => { r.result.createObjectStore('sigs'); r.result.createObjectStore('rec'); };
  r.onsuccess = () => ok(r.result); r.onerror = () => no(r.error);
});
const act = async (store, mode, f) => {
  const d = await db();
  try { return await new Promise((ok, no) => { const t = d.transaction(store, mode), q = f(t.objectStore(store)); t.oncomplete = () => ok(q && q.result); t.onerror = t.onabort = () => no(t.error); }); }
  finally { d.close(); }
};
export const sigs = { all: () => act('sigs', 'readonly', (s) => s.getAll()), put: (v) => act('sigs', 'readwrite', (s) => s.put(v, v.meta.id)), drop: (id) => act('sigs', 'readwrite', (s) => s.delete(id)) };
export const rec = { get: () => act('rec', 'readonly', (s) => s.get('last')), put: (v) => act('rec', 'readwrite', (s) => s.put(v, 'last')), drop: () => act('rec', 'readwrite', (s) => s.delete('last')) };

const ENGINE = 'belovik-engine', SEG = 2 * 1048576;
let plan = null;
const files = async () => plan || (plan = await (await fetch('files.json')).json());
const key = (f) => f.u + '?v=' + f.h, segKey = (f, i) => `${key(f)}&part=${i}`, path = (u) => { const q = new URL(u, location.href); return q.pathname + q.search; };
const sum = (it) => [...it].reduce((a, b) => a + b, 0), pause = (ms) => new Promise((ok) => setTimeout(ok, ms));

/** Сколько осталось скачать. core: без этого не откроется PDF. photo: нужно только для фото и сканов, докачивается вторым шагом. */
export async function engineLeft() {
  const p = await files(), total = sum(p.files.map((f) => f.n));
  if (!('caches' in self)) return { left: total, core: total, photo: 0, total, wheel: p.wheel, noStore: true };
  const c = await caches.open(ENGINE), have = new Set((await c.keys()).map((r) => path(r.url))), left = [0, 0];
  for (const f of p.files) {
    if (have.has(path(key(f)))) continue;
    let n = f.n; for (let i = 0; have.has(path(segKey(f, i))); i++) n -= SEG;
    left[f.p ? 1 : 0] += Math.max(n, 1);
  }
  return { left: left[0] + left[1], core: left[0], photo: left[1], total, wheel: p.wheel };
}

/** Качает недостающее кусками по 2 МБ, каждый кусок сразу ложится в телефон. Обрыв, закрытая вкладка, севший телефон: следующий раз продолжит с этого места.
 *  onStep(скачано, всего, ждём ли связь). photo: вторая часть, для фото и сканов. */
export async function fetchEngine(onStep, photo = false) {
  const p = await files(), mine = p.files.filter((f) => !!f.p === photo), total = sum(mine.map((f) => f.n)), c = await caches.open(ENGINE), todo = [], part = new Map(), waits = new Set(), stop = new AbortController();
  let done = 0; const step = () => stop.signal.aborted || onStep(Math.min(total, done + sum(part.values())), total, waits.size > 0 && waits.size === part.size);
  for (const f of mine) if (await c.match(key(f))) done += f.n; else todo.push(f);
  step(); todo.sort((a, b) => b.n - a.n);
  const one = async (f) => {
    const segs = []; let tail = [], tn = 0, stuck = 0, spoiled = 0; const got = () => segs.length * SEG + tn, reset = () => { segs.length = 0; tail = []; tn = 0; };
    const forget = async () => { for (let i = 0; i * SEG < f.n; i++) await c.delete(segKey(f, i)); };
    for (let i = 0; (i + 1) * SEG <= f.n; i++) { const r = await c.match(segKey(f, i)); if (!r) break; segs.push(await r.blob()); }
    for (let k = 0; ;) {
      if (stop.signal.aborted) throw new Error('aborted');              // другая дорожка сдалась: не качаем втихую
      const from = got(), ac = new AbortController(), off = () => ac.abort(); let quiet = 0; const alive = () => { clearTimeout(quiet); quiet = setTimeout(off, 20000); };   // молчит 20 секунд: связь только делает вид, что есть
      stop.signal.addEventListener('abort', off); part.set(f.u, from); step();
      try {
        if (from < f.n) {
          alive(); const r = await fetch(key(f), { signal: ac.signal, cache: from || spoiled || stuck ? 'no-store' : 'default', headers: from ? { Range: `bytes=${from}-` } : {} });
          if (!r.ok) { const e = new Error(`Не загрузилось: ${f.u} (${r.status})`); e.gone = r.status === 404; throw e; }
          if (from && r.status !== 206) reset();                // сервер отдал файл с начала
          waits.delete(f); const rd = r.body.getReader();
          for (;;) {
            const { done: end, value } = await rd.read(); if (end) break; alive(); k = stuck = 0; let v = value;
            while (tn + v.length >= SEG) {
              tail.push(v.subarray(0, SEG - tn)); v = v.subarray(SEG - tn); const b = new Blob(tail); tail = []; tn = 0; segs.push(b);
              if (f.n > SEG) await c.put(segKey(f, segs.length - 1), new Response(b, { headers: { 'content-length': b.size } }));
            }
            if (v.length) { tail.push(v); tn += v.length; } part.set(f.u, got()); step();
          }
          if (got() < f.n) throw new Error('Обрыв');
        }
        const b = new Blob([...segs, ...tail], { type: f.u.endsWith('.wasm') ? 'application/wasm' : /\.m?js$/.test(f.u) ? 'text/javascript' : 'application/octet-stream' });
        const hash = [...new Uint8Array(await crypto.subtle.digest('SHA-256', await b.arrayBuffer()))].map((x) => x.toString(16).padStart(2, '0')).join('').slice(0, 16);
        if (hash !== f.h) { reset(); await forget(); if (++spoiled > 2) { const e = new Error('Программа на сайте обновилась. Закройте страницу и откройте снова.'); e.gone = true; throw e; } continue; }
        await c.put(key(f), new Response(b, { headers: { 'content-type': b.type, 'content-length': b.size } })); if (f.n > SEG) await forget();
        part.delete(f.u); waits.delete(f); done += f.n; step(); return;
      } catch (e) {
        if (stop.signal.aborted) throw e;
        if (e.gone || e.name === 'QuotaExceededError' || ++k > 8) { stop.abort(); throw e; }
        if (from && got() === from && ++stuck > 3 && navigator.onLine) { reset(); await forget(); }      // с середины этот браузер не умеет: берём файл целиком
        waits.add(f); step(); await pause(Math.min(1000 * k, 5000));
      } finally { clearTimeout(quiet); stop.signal.removeEventListener('abort', off); }
    }
  };
  const lane = async () => { while (todo.length && !stop.signal.aborted) await one(todo.shift()); };
  await Promise.all([lane(), lane(), lane()]);
}
