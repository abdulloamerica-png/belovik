// Отдельный поток: здесь живёт движок, чтобы экран не замирал.
import { loadPyodide } from './py/pyodide.mjs';
let py, P;
const say = (m, t) => postMessage(m, t || []);
const FILES = ['server.py', 'surgeon.py', 'scanner.py', 'scantext.py', 'ocr.py', 'alive.py', 'check.py', 'proba.py', 'invoice.pdf', 'scan_invoice.pdf'];
const FONTS = ['arial', 'arialbd', 'ariali', 'arialbi', 'times', 'timesbd', 'timesi', 'timesbi', 'calibri', 'calibrib', 'calibrii', 'calibriz'];
const get = async (u, o) => { const r = await fetch(u, o); if (!r.ok) throw new Error(`Не загрузилось: ${u} (${r.status})`); return new Uint8Array(await r.arrayBuffer()); };
const mem = () => Math.round(py._module.HEAPU8.length / 1048576);

const jobs = {
  async boot() {
    const t = performance.now();
    say({ note: 'Загружаю Python' });
    py = await loadPyodide({ indexURL: new URL('./py/', import.meta.url).href, env: { PDFED_TEST: '1', WINDIR: '/win', HOME: '/tmp', PDFED_SIGS: '/tmp/sigs' } });
    say({ note: 'Загружаю движок PDF' });
    await py.loadPackage(['numpy', 'pillow'], { messageCallback() {} });
    await py.loadPackage(new URL('./py/pymupdf-1.27.2.2-cp314-abi3-pyemscripten_2026_0_wasm32.whl', import.meta.url).href, { messageCallback() {}, checkIntegrity: false });
    say({ note: 'Загружаю Беловик и шрифты' });
    py.FS.mkdirTree('/app'); py.FS.mkdirTree('/win/Fonts');
    await Promise.all([...FILES.map(async (f) => py.FS.writeFile('/app/' + f, await get('./app/' + f, { cache: 'no-cache' }))),
      ...FONTS.map(async (f) => py.FS.writeFile(`/win/Fonts/${f}.ttf`, await get(`./fonts/${f}.ttf`)))]);
    say({ note: 'Запускаю' });
    py.runPython("import sys; sys.path.insert(0, '/app')");
    P = py.pyimport('proba');
    return { sec: (performance.now() - t) / 1000 };
  },
  async cv() {
    const t = performance.now();
    say({ note: 'Загружаю работу с фото' });
    await py.loadPackage(['opencv-python', 'fonttools'], { messageCallback() {} });
    py.runPython('import cv2');
    return { sec: (performance.now() - t) / 1000 };
  },
};

onmessage = async ({ data: { id, cmd, args = [], tess } }) => {
  try {
    if (tess) P.answer(tess.key, tess.pdf);
    let r;
    if (jobs[cmd]) r = { ok: await jobs[cmd]() };
    else {
      const p = P.call(cmd, ...args);
      r = p.toJs({ dict_converter: Object.fromEntries }); p.destroy();
    }
    say({ id, ...r, mem: py ? mem() : 0 });
  } catch (e) {
    say({ id, error: String(e && e.message || e).trim().split('\n').slice(-2).join(' ').slice(0, 300), mem: py ? mem() : 0 });
  }
};
