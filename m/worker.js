// Отдельный поток: здесь живёт движок, поэтому экран не замирает.
import { loadPyodide } from './py/pyodide.mjs';
let py, P;
const FILES = ['server.py', 'surgeon.py', 'scanner.py', 'scantext.py', 'ocr.py', 'alive.py', 'check.py', 'bridge.py'];
const FONTS = ['arial', 'arialbd', 'ariali', 'arialbi', 'times', 'timesbd', 'timesi', 'timesbi', 'calibri', 'calibrib', 'calibrii', 'calibriz', 'cour', 'courbd', 'couri', 'courbi'];
const at = (p) => new URL(p, import.meta.url).href;
const get = async (u) => { const r = await fetch(at(u)); if (!r.ok) throw new Error(`Не загрузилось: ${u} (${r.status})`); return new Uint8Array(await r.arrayBuffer()); };
const quiet = { messageCallback() {}, checkIntegrity: false };

const own = {
  async boot({ wheel }) {
    py = await loadPyodide({ indexURL: at('./py/'), env: { PDFED_TEST: '1', WINDIR: '/win', HOME: '/tmp', PDFED_SIGS: '/tmp/sigs' } });
    await py.loadPackage(['numpy', 'pillow'], quiet);
    await py.loadPackage(at('./py/' + wheel), quiet);
    py.FS.mkdirTree('/app'); py.FS.mkdirTree('/win/Fonts');
    await Promise.all([...FILES.map(async (f) => py.FS.writeFile('/app/' + f, await get('./app/' + f))),
      ...FONTS.map(async (f) => py.FS.writeFile(`/win/Fonts/${f}.ttf`, await get(`./fonts/${f}.ttf`)))]);
    py.runPython("import sys; sys.path.insert(0, '/app')");
    P = py.pyimport('bridge');
    return {};
  },
  async cv() {                                    // работа с фото: грузится сразу после запуска, пока человек выбирает файл
    await py.loadPackage(['opencv-python', 'fonttools'], quiet);
    py.runPython('import cv2, ocr, scanner');
    return {};
  },
};

onmessage = async ({ data: { id, cmd, req, tess } }) => {
  let r;
  try {
    for (const t of tess || []) P.answer(t.key, t.pdf);
    if (own[cmd]) r = { ok: await own[cmd](req) };
    else {
      const arg = py.toPy(req || {}), p = P.call(cmd, arg);
      r = p.toJs({ dict_converter: Object.fromEntries }); p.destroy(); arg.destroy && arg.destroy();
    }
  } catch (e) {
    r = { error: String(e && e.message || e).trim().split('\n').slice(-2).join(' ').slice(0, 300), broken: true };
  }
  const box = r.ok || r, move = ['raw', 'pdf', 'jpg', 'png', 'ask'].map((k) => box[k]).filter((v) => v && v.buffer && v.byteLength === v.buffer.byteLength).map((v) => v.buffer);
  postMessage({ id, ...r, mem: py ? Math.round(py._module.HEAPU8.length / 1048576) : 0 }, [...new Set(move)]);
};
