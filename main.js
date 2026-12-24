const $ = (q, r = document) => r.querySelector(q);
const KEY = 'belovik-proba', NAMES = { boot: 'Загрузка движка', edit: 'Правка суммы', cv: 'Загрузка работы с фото', photo: 'Чистый скан из фото', read: 'Чтение текста', live: '«Живой скан»', share: 'Отправка файла' };
const load = () => { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch { return {}; } };
let log = load(), made = null, urls = {};
const save = () => { try { localStorage.setItem(KEY, JSON.stringify(log)); } catch { /* частный режим: просто не запомним */ } };
const sec = (v) => v < 10 ? v.toFixed(1).replace('.', ',') + ' с' : Math.round(v) + ' с';

// Телефон закрыл страницу посреди задания: пометка осталась, значит, до конца не дошли.
if (log.now) { log[log.now] = 'телефон закрыл страницу'; delete log.now; save(); }

function phone() {
  const u = navigator.userAgent, ios = /iPhone|iPad/.test(u) && /OS (\d+[_.]\d+)/.exec(u), an = /Android (\d+(?:\.\d+)?)/.exec(u), br = /(CriOS|EdgA?|SamsungBrowser|YaBrowser|Firefox|Chrome|Version)\/(\d+)/.exec(u);
  const name = { Version: 'Safari', CriOS: 'Chrome' };
  return [ios ? 'iPhone, iOS ' + ios[1].replace('_', '.') : an ? 'Android ' + an[1] : 'компьютер', br ? (name[br[1]] || br[1]) + ' ' + br[2] : ''].filter(Boolean).join(', ');
}
function rows() {
  const r = [['Телефон', phone()], ['Ядер, память', `${navigator.hardwareConcurrency || '?'}, ${navigator.deviceMemory ? navigator.deviceMemory + ' ГБ' : 'не сообщает'}`]];
  for (const k in NAMES) if (log[k]) r.push([NAMES[k], log[k]]);
  if (log.mem) r.push(['Память движка', log.mem + ' МБ']);
  return r;
}
function draw() {
  $('#tb').replaceChildren(...rows().map((r) => { const tr = document.createElement('tr'); tr.append(...r.map((t) => { const d = document.createElement('td'); d.textContent = t; return d; })); return tr; }));
}
draw();

// ---------- движок в отдельном потоке ----------
let w, seq = 0, wait = new Map(), box = null, reader = null;
function start() {
  w = new Worker('worker.js?v=2', { type: 'module' });
  w.onmessage = ({ data }) => {
    if (data.note) return void (box && ($('.go span', box).dataset.t = data.note));
    if (data.mem) { log.mem = Math.max(log.mem || 0, data.mem); }
    const f = wait.get(data.id); wait.delete(data.id); f && f(data);
  };
  w.onerror = (e) => { for (const f of wait.values()) f({ error: 'Движок не запустился: ' + (e.message || 'браузер слишком старый') }); wait.clear(); };
}
const ask = (cmd, args, tess) => new Promise((ok) => { const id = ++seq; wait.set(id, ok); w.postMessage({ id, cmd, args, tess }); });

async function read(png) {
  if (!reader) {
    const { createWorker } = (await import('./tess/tesseract.esm.min.js')).default;
    const at = (p) => new URL(p, location.href).href;
    reader = await createWorker(['tgk', 'rus', 'eng'], 1, { workerPath: at('tess/worker.min.js'), corePath: at('tess/core'), langPath: at('tess/lang'), gzip: true, cacheMethod: 'none', workerBlobURL: false });
    await reader.setParameters({ user_defined_dpi: '300', tessedit_pageseg_mode: '6' });
  }
  const r = await reader.recognize(new Blob([png], { type: 'image/png' }), {}, { pdf: true, text: true, blocks: false });
  return new Uint8Array(r.data.pdf);
}
async function run(cmd, args = []) {
  let r = await ask(cmd, args), spent = 0;
  const seen = new Set();
  while (r.ask) {                                   // Python просит прочитать картинку
    if (seen.has(r.key)) throw new Error('чтение листа пошло по кругу');
    seen.add(r.key);
    const t = performance.now();
    const pdf = await read(r.ask);
    spent += (performance.now() - t) / 1000;
    r = await ask(cmd, args, { key: r.key, pdf });
  }
  if (spent) log.read = sec(spent);
  if (r.error) throw new Error(r.error);
  return r.ok;
}

// ---------- одно задание ----------
async function job(id, key, text, fn) {
  const s = $(id), go = $('.go', s), res = $('.res', s), lab = $('.go span', s), t = performance.now();
  box = s; go.hidden = false; res.hidden = true; lab.dataset.t = text; busy(true);
  const tick = () => { lab.textContent = `${lab.dataset.t}, ${Math.round((performance.now() - t) / 1000)} с`; };
  tick(); const h = setInterval(tick, 500);
  if (key !== 'share') { made = null; $('#b4').textContent = 'Подготовить PDF'; $('#s4 .pic').hidden = $('#s4 .res').hidden = true; }   // лист сменился: прежний файл больше не отправляем
  log.now = key; delete log[key]; save();
  let lock; try { lock = await navigator.wakeLock?.request('screen'); } catch { /* не страшно */ }
  try {
    const [line, note] = await fn(() => (performance.now() - t) / 1000);
    log[key] = line; res.textContent = note; res.className = 'res good';
    return true;
  } catch (e) {
    log[key] = 'не вышло: ' + e.message; res.textContent = 'Не вышло: ' + e.message; res.className = 'res bad';
    return false;
  } finally {
    clearInterval(h); go.hidden = true; res.hidden = false; delete log.now; save(); draw(); busy(false); lock?.release?.(); box = null;
  }
}
let on = { s0: true };
function busy(v) {
  for (const s of document.querySelectorAll('section[id^=s]')) {
    const off = v || !on[s.id];
    s.toggleAttribute('data-off', !on[s.id]);
    for (const b of s.querySelectorAll('button, input')) b.disabled = off;
    const l = $('label.btn', s); if (l) l.setAttribute('aria-disabled', off);
  }
}
function show(id, png) {
  const im = $(id + ' .pic');
  if (urls[id]) URL.revokeObjectURL(urls[id]);
  im.src = urls[id] = URL.createObjectURL(new Blob([png], { type: 'image/png' })); im.hidden = false;
}
let cv = false;
async function needCv() { if (!cv) { const r = await run('cv'); log.cv = sec(r.sec); cv = true; } }

$('#b0').onclick = async () => {
  start();
  const ok = await job('#s0', 'boot', 'Загружаю', async () => { const r = await run('boot'); const d = await run('show_invoice'); show('#s1', d.png); return [sec(r.sec), `Готово за ${sec(r.sec)}. Переходите к первому заданию.`]; });
  if (ok) { on = { s1: true, s2: true, s3: true, s4: true }; } else w.terminate();
  busy(false);
};
$('#b1').onclick = () => job('#s1', 'edit', 'Правлю', async () => {
  const r = await run('edit', [$('#sum').value.trim() || '1 280,00']); show('#s1', r.png);
  const m = r.moved ? `сдвинулось строк: ${r.moved}` : 'соседи на месте';
  return [`${sec(r.sec)}, ${m}`, `Готово за ${sec(r.sec)}, ${m}.`];
});
const photo = (data, name, example = false) => job('#s2', 'photo', 'Готовлю скан', async () => {
  await needCv(); $('.go span', $('#s2')).dataset.t = 'Ищу лист и чищу';
  const r = await run('photo', [data, name, example]); show('#s2', r.png);
  return [`${sec(r.sec)}, ${r.size}${example ? ', пример' : ', своё фото'} (поиск ${sec(r.find)}, чистка ${sec(r.clean)})`, `Готово за ${sec(r.sec)}. ${r.conf ? 'Лист найден.' : 'Лист не нашёл, взял весь кадр.'}`];
});
// Камеры на 50 и 200 Мп съели бы всю память: такие снимки уменьшаем до 12 Мп, буквам на листе А4 этого хватает.
async function calm(f) {
  try {
    const b = await createImageBitmap(f), k = Math.sqrt(12.2e6 / (b.width * b.height));
    if (k >= 1) return f;
    const c = document.createElement('canvas'); c.width = Math.round(b.width * k); c.height = Math.round(b.height * k);
    const x = c.getContext('2d'); x.imageSmoothingQuality = 'high'; x.drawImage(b, 0, 0, c.width, c.height); b.close();
    return await new Promise((ok) => c.toBlob((r) => ok(r || f), 'image/jpeg', .93));
  } catch { return f; }
}
$('#cam').onchange = async (e) => { const f = e.target.files[0]; if (f) await photo(new Uint8Array(await (await calm(f)).arrayBuffer()), f.name); e.target.value = ''; };
$('#b2x').onclick = async () => photo(new Uint8Array(await (await fetch('app/photo.jpg')).arrayBuffer()), 'photo.jpg', true);
$('#b3').onclick = () => job('#s3', 'live', 'Собираю', async (t) => {
  await needCv(); $('.go span', $('#s3')).dataset.t = 'Собираю лист';
  const r = await run('live'), all = t(); show('#s3', r.png);
  return [`${sec(all)}, живых слов ${r.alive} из ${r.words}, ${r.src}`, `Готово за ${sec(all)}. Взято: ${r.src}. Живых слов ${r.alive} из ${r.words}, вопросов ${r.doubt}.`];
});
// Отправка открывается только прямо от нажатия, поэтому сначала готовим файл, потом отдельная кнопка.
$('#b4').onclick = async () => {
  if (made) {
    try { await navigator.share({ files: [made] }); log.share = 'меню открылось'; }
    catch (e) { log.share = e.name === 'AbortError' ? 'меню открылось, закрыто' : 'не вышло: ' + e.name; }
    const r = $('#s4 .res'); r.textContent = 'Отправка: ' + log.share + '.'; r.className = 'res ' + (/не вышло/.test(log.share) ? 'bad' : 'good'); r.hidden = false;
    made = null; $('#b4').textContent = 'Подготовить PDF'; save(); draw(); return;
  }
  await job('#s4', 'share', 'Готовлю PDF', async () => {
    const r = await run('pdf'); show('#s4', r.png);
    const f = new File([r.pdf], 'Беловик.pdf', { type: 'application/pdf' });
    if (!navigator.canShare?.({ files: [f] })) return ['телефон не умеет отправлять файлы со страницы', 'Этот браузер не умеет отправлять файлы. Так и запишем.'];
    made = f; $('#b4').textContent = 'Открыть меню отправки';
    return ['файл готов, меню не открывали', `PDF готов, ${r.kb} КБ. В нём ${r.name}, лист показан ниже. Нажмите кнопку ещё раз.`];
  });
};
$('#copy').onclick = async (e) => {
  const t = rows().map((r) => r.join(': ')).join('\n');
  try { await navigator.clipboard.writeText(t); e.target.textContent = 'Скопировано'; } catch { e.target.textContent = 'Не вышло, сделайте снимок экрана'; }
  setTimeout(() => { e.target.textContent = 'Скопировать результат'; }, 2500);
};
$('#wipe').onclick = () => { localStorage.removeItem(KEY); location.reload(); };
busy(false);
