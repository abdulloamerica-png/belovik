// Связь экрана с движком: запуск, скачивание, чтение картинок, повтор после сбоя.
import { engineLeft, fetchEngine, sigs } from './store.js';
const at = (p) => new URL(p, import.meta.url).href;
let w = null, seq = 0, waitFor = new Map(), up = null, cv = null, reader = null, readerIdle = 0;
export const hooks = { load() {}, broken() {} };          // экран показывает ход загрузки и поднимает работу после сбоя
export const stat = { mem: 0 };

/** Английские ошибки браузера человеку ни о чём не говорят. */
export const plain = (t) => /memory|allocat/i.test(t) ? 'Телефону не хватает памяти. Закройте другие программы и вкладки и попробуйте ещё раз.'
  : /CompileError|WebAssembly|doesn't (parse|validate)|opcode|import statement|SyntaxError|Unexpected token/i.test(t) ? 'Браузер в этом телефоне слишком старый. Обновите Chrome (на iPhone саму систему) и откройте страницу снова.' : t;

const post = (cmd, req, tess, move) => new Promise((ok) => { const id = ++seq; waitFor.set(id, ok); w.postMessage({ id, cmd, req, tess }, move || []); });
function die(text) {
  const all = [...waitFor.values()]; waitFor.clear(); w && w.terminate(); w = up = cv = null;
  for (const f of all) f({ error: text, broken: true });
}
export const stop = () => die('Движок перезапущен.');

export const left = engineLeft;
export const ready = () => !!up;
export function boot() {
  return up || (up = (async () => {
    const need = await engineLeft();
    if (need.left && !need.noStore) await fetchEngine((n, all, wait) => hooks.load(n, all, wait ? 'Связь пропала, жду' : ''));
    hooks.load(1, 1, 'Запускаю');
    if (navigator.serviceWorker) await Promise.race([navigator.serviceWorker.ready, new Promise((ok) => setTimeout(ok, 4000))]).catch(() => 0);
    w = new Worker(at('worker.js'), { type: 'module' });
    w.onmessage = ({ data }) => { stat.mem = Math.max(stat.mem, data.mem || 0); const f = waitFor.get(data.id); waitFor.delete(data.id); f && f(data); };
    w.onerror = (e) => { e.preventDefault && e.preventDefault(); die(plain(e.message || 'SyntaxError')); };
    const r = await post('boot', { wheel: need.wheel });
    if (r.error) throw new Error(plain(r.error));
    for (const s of await sigs.all().catch(() => [])) await post('sig_put', s);
    hooks.load(0, 0);
  })().catch((e) => { up = null; hooks.load(0, 0); throw e; }));
}
export const photoReady = () => cv || (cv = boot().then(() => post('cv')).then((r) => { if (r.error) { cv = null; throw new Error(r.error); } }));

const PHOTO = new Set(['scan_add', 'scan_view', 'scan_finish', 'read', 'alive', 'alive_say']);
/** Команда движку. onRead(номер чтения) зовём, когда движок просит прочитать картинку. */
export async function run(cmd, req = {}, { onRead, move } = {}) {
  await boot();
  if (PHOTO.has(cmd) || req.scan) await photoReady();
  const read = []; let r = await post(cmd, req, null, move);
  if (r.error && /No module named '(cv2|fontTools)/.test(r.error + r.trace)) { await photoReady(); r = await post(cmd, req); }
  while (r.ask) {                                         // прочитать, вернуть все ответы разом и повторить действие целиком
    if (read.some((x) => x.key === r.key)) { r = { error: 'Не получилось прочитать этот лист.' }; break; }
    onRead && onRead(read.length + 1);
    try { read.push({ key: r.key, pdf: await recognize(r.ask) }); } catch (e) { r = { error: 'Чтение текста не запустилось: ' + (e && e.message || e) }; break; }
    r = await post(cmd, req, read);
  }
  if (r.trace) console.error(cmd, r.trace);
  if (r.broken) hooks.broken(r.error);
  if (r.error) { const e = new Error(r.broken ? 'Движку не хватило памяти. Возвращаю вашу работу.' : r.error); e.broken = r.broken; throw e; }
  if (r.password) { const e = new Error(r.password); e.password = true; throw e; }
  return r.ok;
}

async function recognize(png) {
  clearTimeout(readerIdle);
  if (!reader) {
    const { createWorker } = (await import('./tess/tesseract.esm.min.js')).default;
    reader = await createWorker(['tgk', 'rus', 'eng'], 1, { workerPath: at('tess/worker.min.js'), corePath: at('tess/core/tesseract-core-simd-lstm.wasm.js'), langPath: at('tess/lang'), gzip: true, cacheMethod: 'none', workerBlobURL: false });
    await reader.setParameters({ user_defined_dpi: '300', tessedit_pageseg_mode: '6' });
  }
  try { return new Uint8Array((await reader.recognize(new Blob([png], { type: 'image/png' }), {}, { pdf: true, text: false })).data.pdf); }
  catch (e) { const q = reader; reader = null; q.terminate().catch(() => 0); throw e; }
  finally { readerIdle = setTimeout(() => { if (reader) { reader.terminate().catch(() => 0); reader = null; } }, 45000); }   // читалка занимает память, без дела не держим
}
