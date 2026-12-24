import { run, boot, photoReady, ready, left, stop, hooks, stat } from './engine.js';
import { sigs, rec } from './store.js';
import { $, h, ic, btn, clamp, many, mb, st, toast, long, soft, safe, openSheet, closeSheet, ask } from './ui.js';
import { startScan, addPhotos, scanBack, scanOpen } from './scan.js';

hooks.load = (n, all, text, photo) => {
  const box = $('#load');
  if (!all) { $('#wBar').hidden = true; homeNote(); return; }
  if (!$('#wait').hidden) { $('#wBar').hidden = false; $('#wBar i').style.width = n / all * 100 + '%'; $('#wText').textContent = text || `${photo ? 'Докачиваю часть для фото' : 'Скачиваю программу'}: ${mb(n)} из ${mb(all)}`; }
  let b = $('.bar i', box); if (!b) { box.replaceChildren(h('span'), h('div', 'bar')); b = h('i'); $('.bar', box).append(b); }
  b.style.width = n / all * 100 + '%'; $('span', box).textContent = text ? text + '…' : photo ? `PDF уже можно открывать. Докачиваю часть для фото: ${mb(n)} из ${mb(all)}.` : `Скачиваю программу: ${mb(n)} из ${mb(all)}. Нужно один раз.`;
};
hooks.slow = (f) => ($('#wait').hidden ? long('Докачиваю часть для фото', 'Это один раз.', f) : f());
let reviving = false;
hooks.broken = async () => {                              // память кончилась или движок упал: поднимаем заново вместе с работой
  if (reviving) return; reviving = true; stop();
  try {
    const r = await rec.get().catch(() => null);
    if (st.info) { if (r) await loadRec(r); else { showHome(); toast('Движок перезапущен, откройте документ ещё раз.', true); } }
  } catch (e) { showHome(); toast(e.message, true); } finally { reviving = false; }
};

/** Перед первым делом: движок скачан и запущен. */
export async function need() {
  if (ready()) return boot();
  const q = await left().catch(() => ({ core: 0 }));
  return long(q.core ? 'Скачиваю программу' : 'Запускаю', q.core ? 'Это один раз, дальше работает и без интернета.' : '', boot);
}
const getAll = () => safe(async () => { await need(); photoReady().then(homeNote, (e) => { if (!st.info) toast(e.message, true); }); });      // первая часть под замком, вторая тихо следом

// ---------- начальный экран ----------
async function homeNote() {
  const box = $('#load'); let q; try { q = await left(); } catch { box.replaceChildren(h('span', '', 'Нет связи с сайтом программы.'), btn('btn lite', 'Повторить', homeNote)); return; }
  if (q.left) {
    const all = q.left === q.total, text = !q.core ? `PDF уже можно открывать. Для фото и сканов осталось докачать ${mb(q.left)}.` : all ? `Первый запуск: телефон скачает программу, ${mb(q.left)}, один раз. Лучше через Wi-Fi. Потом она работает без интернета.` : `Осталось докачать ${mb(q.left)} из ${mb(q.total)}. Потом программа работает без интернета.`;
    box.replaceChildren(h('span', '', text), btn('btn lite', all ? 'Скачать сейчас' : 'Докачать', getAll));
    return;
  }
  box.replaceChildren(h('span', '', 'Программа в телефоне, интернет больше не нужен.'));
  if (install) box.append(btn('btn lite', 'Поставить значок на экран', async () => { install.prompt(); install = null; homeNote(); }));
  else if (/iPhone|iPad/.test(navigator.userAgent) && !navigator.standalone) box.append(h('small', '', 'Чтобы был значок на экране: кнопка «Поделиться» внизу Safari, затем «На экран Домой».'));
}
addEventListener('online', () => { if (!st.info && !ready()) homeNote(); });
let install = null;
addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); install = e; if (!st.info) homeNote(); });

async function showHome() {
  st.info = null; st.spans.clear(); $('#doc').hidden = true; $('#home').hidden = false; closeSheet(); $('#sheets').replaceChildren(); st.pages = []; homeNote();
  const r = await rec.get().catch(() => null), box = $('#rescue'); box.hidden = !r;
  if (r) {
    box.replaceChildren(h('span', '', 'Осталась несохранённая работа:'), h('b', '', r.name), h('small', '', new Date(r.when).toLocaleString('ru', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }) + ', ' + many(r.pages, 'страница', 'страницы', 'страниц')));
    const row = h('div', 'row'); row.append(btn('btn', 'Вернуть', () => safe(async () => { await need(); await loadRec(r); })), btn('btn two', 'Стереть', () => ask('Стереть несохранённую работу?', `«${r.name}» больше не вернуть.`, [['btn red', 'Стереть', async () => { await rec.drop(); showHome(); }], ['btn two', 'Оставить']])));
    box.append(row);
  }
}
async function loadRec(r) { const j = await soft('Возвращаю работу', () => run('restore', { data: r.pdf, name: r.name })); showDoc(j.info); toast(j.msg); }

/** Одна аварийная копия на всех: прежде чем её затрёт новый документ, спрашиваем. */
export async function mayReplace() {
  const r = !st.info && await rec.get().catch(() => null);
  if (!r) return !st.info || !st.info.dirty || leaveAsk();
  return new Promise((ok) => ask('Осталась несохранённая работа', `«${r.name}». Если открыть другой документ, она сотрётся.`, [
    ['btn', 'Вернуть её', async () => { ok(false); await safe(async () => { await need(); await loadRec(r); }); }], ['btn red', 'Стереть и открыть новый', async () => { await rec.drop(); ok(true); }]], () => ok(false)));
}

const isPic = (f) => /^image\//.test(f.type) || /\.(jpe?g|png|webp|heic|heif|bmp|gif)$/i.test(f.name);
export async function takeFiles(files) {
  if (!files.length) return;
  if (isPic(files[0])) return addPhotos([...files].filter(isPic));
  const f = files[0];
  if (/\.(docx?|xlsx?|pptx?)$/i.test(f.name)) return toast('Word и Excel в телефоне пока не открываются. Сохраните файл как PDF или откройте его в Беловике на компьютере.', true);
  if (!await mayReplace()) return;
  await safe(async () => { await need(); await openPdf(new Uint8Array(await f.arrayBuffer()), f.name || 'Документ.pdf'); });
}
async function openPdf(data, name, password) {
  try { const j = await soft('Открываю', () => run('open', { data, name, password })); showDoc(j.info); }
  catch (e) {
    if (!e.password) throw e;
    const inp = Object.assign(h('input', 'field'), { type: 'password', autocomplete: 'off', placeholder: 'Пароль' }), go = btn('btn', 'Открыть', () => { closeSheet(); safe(() => openPdf(data, name, inp.value)); });
    inp.onkeydown = (ev) => { if (ev.key === 'Enter') go.click(); };
    openSheet([h('h2', '', 'Нужен пароль'), h('p', '', e.message), inp, go]); inp.focus();
  }
}

// ---------- документ на экране ----------
const view = $('#view'), key = (n) => `${st.info.doc_id}-${st.info.struct}-${n}-${st.info.pv[n]}`;
export function showDoc(info, focus) {
  $('#home').hidden = true; $('#doc').hidden = false; st.z = 1; st.info = null; st.offer = ''; view.scrollTop = view.scrollLeft = 0; apply(info, focus);
  if (!localStorage.getItem('hint1')) { toast('Коснитесь строки, чтобы исправить её. Крупнее: двумя пальцами.'); try { localStorage.setItem('hint1', '1'); } catch { /* частный режим */ } }
  history.state?.in || history.pushState({ in: 1 }, '');
}
export function apply(info, focus) {
  const was = st.info; st.info = info;
  const fresh = !was || was.doc_id !== info.doc_id || was.struct !== info.struct;
  if (fresh) {
    st.pages = info.pages.map(([w, hh], n) => {
      const el = h('div', 'pg'); el.dataset.n = n; el.append(h('canvas'), h('div', 'layer')); if (info.pages.length > 1) el.append(h('span', 'num', String(n + 1)));
      return { n, w, h: hh, el, cv: el.firstChild, key: '', s: 0 };
    });
    if (focus != null) st.z = 1;
    $('#sheets').replaceChildren(...st.pages.map((p) => p.el)); layout();
    if (focus != null && st.pages[focus]) view.scrollTop = st.pages[focus].el.offsetTop - 10;
  }
  $('#dName').textContent = info.name; $('#bUndo').disabled = !info.can_undo; $('#bRedo').disabled = !info.can_redo;
  note(); paint(); if (info.dirty) keep(); offer();
}
function note() {
  const i = st.info; if (!i) return;
  $('#dNote').textContent = (i.pages.length > 1 ? `Страница ${st.cur + 1} из ${i.pages.length}. ` : '') + (i.dirty ? 'Есть несохранённые правки' : i.signed ? 'Подписан электронной подписью: правка её снимет' : '');
}
const base = () => Math.min(view.clientWidth - 20, 900);
function layout() { const m = Math.max(...st.pages.map((p) => p.w)); for (const p of st.pages) { const w = base() * st.z * p.w / m; p.el.style.width = w + 'px'; p.el.style.height = w * p.h / p.w + 'px'; p.k = w / p.w; } }

let painting = false, again = false, pt = 0;
export function paint(ms = 0) { clearTimeout(pt); pt = setTimeout(draw, ms); }
async function draw() {
  if (!st.info || !st.pages.length) return;
  if (painting) { again = true; return; } painting = true;
  try {
    for (;;) {
      const top = view.scrollTop, H = view.clientHeight, mid = top + H / 2; let best = null, bd = 1e9, cur = 0, cd = 1e9;
      for (const p of st.pages) {
        const y0 = p.el.offsetTop, y1 = y0 + p.el.offsetHeight, d = mid < y0 ? y0 - mid : mid > y1 ? mid - y1 : 0;
        if (d < cd) { cd = d; cur = p.n; }
        if (d > H * 2.5 && p.key) { p.cv.width = p.cv.height = 0; p.key = ''; p.s = 0; }       // далёкие страницы память не держат
        const want = Math.min(p.k * Math.min(devicePixelRatio || 1, 3), Math.sqrt(5.5e6 / (p.w * p.h)));
        if (d < H * 1.2 && d < bd && (p.key !== key(p.n) || p.s < want * .87 || p.s > want * 2.3)) { bd = d; best = [p, want]; }
      }
      if (cur !== st.cur) { st.cur = cur; note(); offer(); }
      if (!best) break;
      const [p, s] = best, k = key(p.n), r = await run('page', { n: p.n, s });
      if (!st.info || st.pages[p.n] !== p) { if (!st.info) return; continue; }
      if (r.key === k || r.key === key(p.n)) { p.cv.width = r.w; p.cv.height = r.h; p.cv.getContext('2d').putImageData(new ImageData(new Uint8ClampedArray(r.raw.buffer, r.raw.byteOffset, r.raw.byteLength), r.w, r.h), 0, 0); p.key = r.key; p.s = s; }
      else p.s = 0;
      if (key(p.n) !== r.key && ++p.miss > 5) { p.miss = 0; break; } p.miss = p.miss || 0;
    }
    getSpans(st.cur).catch(() => 0); warm();
  } catch (e) { if (!e.broken && st.info) toast(e.message, true); }                  // документ уже закрыли: жаловаться не на что
  finally { painting = false; if (again) { again = false; paint(30); } }
}
let warmed = false;
function warm() { if (!warmed) { warmed = true; setTimeout(() => photoReady().catch(() => { warmed = false; }), 900); } }
view.addEventListener('scroll', () => paint(90), { passive: true });
addEventListener('resize', () => { if (st.info) { layout(); paint(120); } });

export async function getSpans(n) {
  const k = key(n); let v = st.spans.get(k);
  if (!v) { v = run('spans', { n }); st.spans.set(k, v); v.then((r) => { v.now = r; offer(); }, () => st.spans.delete(k)); if (st.spans.size > 40) st.spans.delete(st.spans.keys().next().value); }
  return v;
}
const seen = (n) => st.info && st.spans.get(key(n))?.now;

/* два пальца: крупнее и мельче */
let pin = null; const dist = (t) => Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY);
view.addEventListener('touchstart', (e) => {
  if (e.touches.length !== 2) return; const r = view.getBoundingClientRect(), t = e.touches;
  pin = { d: dist(t), x: (t[0].clientX + t[1].clientX) / 2 - r.left, y: (t[0].clientY + t[1].clientY) / 2 - r.top, q: 1 }; tap = null;
}, { passive: true });
view.addEventListener('touchmove', (e) => {
  if (!pin || e.touches.length !== 2) return; e.preventDefault();
  pin.q = clamp(dist(e.touches) / pin.d, 1 / st.z * .8, 6 / st.z); $('#sheets').style.transform = `translate(${(view.scrollLeft + pin.x) * (1 - pin.q)}px,${(view.scrollTop + pin.y) * (1 - pin.q)}px) scale(${pin.q})`;
}, { passive: false });
view.addEventListener('touchend', (e) => { if (pin && e.touches.length < 2) { const p = pin; pin = null; $('#sheets').style.transform = ''; zoom(st.z * p.q, p.x, p.y); } });
view.addEventListener('wheel', (e) => { if (e.ctrlKey) { e.preventDefault(); const r = view.getBoundingClientRect(); zoom(st.z * Math.exp(-e.deltaY / 300), e.clientX - r.left, e.clientY - r.top); } }, { passive: false });
for (const g of ['gesturestart', 'gesturechange']) document.addEventListener(g, (e) => e.preventDefault());
export function zoom(z, x = view.clientWidth / 2, y = view.clientHeight / 2) {
  z = clamp(z, 1, 6); if (z < 1.06) z = 1;
  const yy = view.scrollTop + y, p = st.pages.reduce((a, b) => (b.el.offsetTop <= yy ? b : a), st.pages[0]); if (!p) return;
  const u = (view.scrollLeft + x - p.el.offsetLeft) / p.el.offsetWidth, v = (yy - p.el.offsetTop) / p.el.offsetHeight;
  st.z = z; layout(); view.scrollLeft = p.el.offsetLeft + u * p.el.offsetWidth - x; view.scrollTop = p.el.offsetTop + v * p.el.offsetHeight - y; paint(60);
}

/* касание: строка, пустое место или двойное для крупности */
let tap = null, tapT = 0;
view.addEventListener('pointerdown', (e) => { tap = e.isPrimary && !e.target.closest('.ph') ? { x: e.clientX, y: e.clientY, t: Date.now(), sx: view.scrollLeft, sy: view.scrollTop } : null; });
view.addEventListener('pointerup', (e) => {
  const q = tap; tap = null; if (!q || !e.isPrimary || Math.hypot(e.clientX - q.x, e.clientY - q.y) > 12 || Date.now() - q.t > 600 || Math.abs(view.scrollTop - q.sy) > 4) return;
  const pg = e.target.closest('.pg'); if (!pg) return;
  if (tapT) { clearTimeout(tapT); tapT = 0; const r = view.getBoundingClientRect(); zoom(st.z > 1.4 ? 1 : 2.4, e.clientX - r.left, e.clientY - r.top); return; }
  const r = pg.getBoundingClientRect(), p = st.pages[+pg.dataset.n], x = (e.clientX - r.left) / p.k, y = (e.clientY - r.top) / p.k;
  tapT = setTimeout(() => { tapT = 0; safe(() => touchAt(p, x, y)); }, 230);
});
view.addEventListener('pointercancel', () => { tap = null; });
export const nearest = (list, x, y, tol) => {
  let best = null, bd = tol;
  for (const s of list) { if (!s.text.trim()) continue; const [x0, y0, x1, y1] = s.bbox, dx = Math.max(x0 - x, 0, x - x1), dy = Math.max(y0 - y, 0, y - y1), d = Math.hypot(dx, dy * 1.4); if (d < bd) { bd = d; best = s; } }
  return best;
};
async function touchAt(p, x, y) {
  if (st.placing) return;
  if (st.writing) { st.writing = false; $('#tText').classList.remove('on'); return write(p, x, y); }
  let v = seen(p.n) || await soft('Смотрю страницу', () => getSpans(p.n));
  let s = nearest(v.spans, x, y, 14 / p.k + 2);
  if (!s && v.scan && !v.read) { v = await readPage(p.n); s = nearest(v.spans, x, y, 22 / p.k + 3); if (!s) return toast('Здесь текста не нашлось. Коснитесь самой строки.'); }
  if (!s) return toast(v.spans.length ? 'Здесь пусто. Чтобы добавить текст, нажмите «Вписать» внизу.' : 'На этой странице нет текста, который можно править.');
  if (s.editable === false) return toast(s.why || 'Эту строку править нельзя: она написана боком или спрятана.', true);
  edit(p, s);
}
export async function readPage(n) {
  await long('Читаю текст листа', 'Обычно до минуты.', (say) => run('read', { n }, { onRead: (k) => k > 1 && say('Читаю текст листа, ещё часть') }));
  st.spans.delete(key(n)); return getSpans(n);
}
const pos = (el, p, [x0, y0, x1, y1]) => Object.assign(el.style, { left: x0 / p.w * 100 + '%', top: y0 / p.h * 100 + '%', width: (x1 - x0) / p.w * 100 + '%', height: (y1 - y0) / p.h * 100 + '%' });
export function mark(n, box, cls) { const p = st.pages[n]; if (!p || !box) return null; const m = h('div', 'mark ' + cls); pos(m, p, box); $('.layer', p.el).append(m); if (cls === 'flash') setTimeout(() => m.remove(), 1500); return m; }
/** Показать место на странице выше листка снизу. */
export function reveal(n, box, z) {
  const p = st.pages[n]; if (!p) return; if (z && p.k * 10 < 13) { st.z = clamp(st.z * 14 / (p.k * 10), 1, 4); layout(); }
  const room = view.clientHeight - ($('#sheet').hidden ? 0 : Math.max(0, view.getBoundingClientRect().bottom - $('#sheet').getBoundingClientRect().top)), y = p.el.offsetTop + (box ? (box[1] + box[3]) / 2 * p.k : 0);
  $('#sheets').style.paddingBottom = $('#sheet').hidden ? '' : $('#sheet').offsetHeight + 40 + 'px';
  view.scrollTop = y - Math.max(40, room * .45); if (box) view.scrollLeft = p.el.offsetLeft + Math.min(box[0] * p.k - 24, (box[0] + box[2]) / 2 * p.k - view.clientWidth / 2 + 0); paint(60);
}

// ---------- правка строки ----------
const NUM = /^[-+−]?[\d\s\u00a0.,]+(?:\s?(?:%|сом|смн|TJS|с\.))?$/;
const tajik = (inp) => { const k = h('div', 'keys'); for (const c of 'ғӣқӯҳҷ') { const b = btn('', c, () => { inp.setRangeText(c, inp.selectionStart, inp.selectionEnd, 'end'); inp.focus(); inp.oninput && inp.oninput(); }); b.onpointerdown = (e) => e.preventDefault(); k.append(b); } return k; };
const grow = (t) => { t.style.height = 'auto'; t.style.height = Math.min(t.scrollHeight + 3, 150) + 'px'; };
function styleBar(q) {
  const c = h('div', 'chips'), size = h('span', 'val'), show = () => { size.textContent = String(q.size).replace('.', ',') + ' пт'; };
  const tog = (t, k, css) => { const b = btn(q[k] ? 'on' : '', t, () => { q[k] = !q[k]; b.classList.toggle('on', q[k]); }); b.style.cssText = css; b.setAttribute('aria-label', k === 'bold' ? 'Жирный' : 'Курсив'); return b; };
  c.append(btn('', '−', () => { q.size = Math.max(4, Math.round((q.size - .5) * 10) / 10); show(); }), size, btn('', '+', () => { q.size = Math.min(200, Math.round((q.size + .5) * 10) / 10); show(); }), tog('Ж', 'bold', 'font-weight:700'), tog('К', 'italic', 'font-style:italic')); show();
  return c;
}
function edit(p, s) {
  const m = mark(p.n, s.bbox, 'on'), q = { size: s.size, bold: s.bold, italic: s.italic, align: s.align || (NUM.test(s.text.trim()) ? 'right' : 'left') };
  const inp = Object.assign(h('textarea', 'field'), { value: s.text, rows: 1, spellcheck: false, enterKeyHint: 'done' }); inp.setAttribute('aria-label', 'Новый текст строки'); inp.autocapitalize = 'off';
  const was = JSON.stringify([s.text, q]), more = h('div'), row = h('div', 'row'); more.hidden = true;
  const save = async () => {
    const text = inp.value.replace(/\s*\n\s*/g, ' '); if (JSON.stringify([text, q]) === was) return closeSheet();
    go.disabled = true;
    const ok = await safe(() => soft('Правлю', () => run('edit', s.scan ? { page: p.n, scan: true, line: s.line, text } : { page: p.n, origin: [...s.origin], old: s.text, text, ...q })));
    go.disabled = false; if (!ok) return;
    closeSheet(); apply(ok.info); mark(p.n, s.bbox, 'flash'); toast(ok.msg);
  };
  const go = btn('btn', 'Заменить', save);
  if (!s.scan) {
    more.append(styleBar(q)); const al = h('div', 'chips'); al.style.marginTop = '8px';
    for (const [k, t] of [['left', 'Начало на месте'], ['right', 'Конец на месте'], ['center', 'По центру']]) { const b = btn(q.align === k ? 'on' : '', t, () => { q.align = k; [...al.children].forEach((x) => x.classList.toggle('on', x === b)); }); al.append(b); } more.append(al);
  }
  const old = h('div', 'old', 'Было: ' + s.text), opt = btn('btn two', 'Вид', () => { more.hidden = !more.hidden; });
  row.append(...(s.scan ? [] : [opt]), go); opt.style.flex = '0 0 auto';
  inp.oninput = () => grow(inp); inp.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); save(); } };
  openSheet([h('h2', '', 'Исправить строку'), inp, tajik(inp), old, more, row], { clear: true, shut: () => { m && m.remove(); $('#sheets').style.paddingBottom = ''; } });
  grow(inp); inp.focus({ preventScroll: true }); inp.setSelectionRange(inp.value.length, inp.value.length); reveal(p.n, s.bbox, true); setTimeout(() => $('#sheet').hidden || reveal(p.n, s.bbox), 420);
}

/* новый текст на пустом месте: вид берём у ближайшей строки */
$('#tText').onclick = () => { st.writing = !st.writing; $('#tText').classList.toggle('on', st.writing); if (st.writing) toast('Коснитесь места, куда вписать текст.'); };
async function write(p, x, y) {
  const v = await getSpans(p.n), near = nearest(v.spans.filter((s) => !s.scan), x, y, 90), q = { size: near ? near.size : 11, bold: false, italic: false, family: near ? near.family : 'arial', color: near ? near.color : '#000000' };
  if (near && Math.abs((near.bbox[1] + near.bbox[3]) / 2 - y) < near.size * .8) y = near.origin[1] - (near.asc || .9) * near.size; else y -= q.size * .6;     // рядом есть строка: встаём на её линию
  const box = [x, y, Math.min(p.w, x + 90), y + q.size * 1.2], m = mark(p.n, box, 'on'), inp = Object.assign(h('textarea', 'field'), { rows: 1, spellcheck: false, placeholder: 'Текст' }); inp.setAttribute('aria-label', 'Новый текст');
  const go = btn('btn', 'Вписать', async () => {
    if (!inp.value.trim()) return inp.focus(); go.disabled = true;
    const ok = await safe(() => soft('Вписываю', () => run('add_text', { page: p.n, x, y, text: inp.value, ...q }))); go.disabled = false; if (!ok) return;
    closeSheet(); apply(ok.info); toast(ok.msg);
  });
  inp.oninput = () => grow(inp); openSheet([h('h2', '', 'Вписать текст'), inp, tajik(inp), styleBar(q), go], { clear: true, shut: () => { m && m.remove(); $('#sheets').style.paddingBottom = ''; } }); inp.focus({ preventScroll: true }); reveal(p.n, box, true);
}

// ---------- предложение для скана ----------
export function offer() {
  const box = $('#offer'), v = st.info && seen(st.cur), k = st.info ? `${st.info.doc_id}-${st.info.struct}-${st.cur}` : '';
  if (!v || !v.scan || v.read || st.offer === k || st.placing) { if (!v || !v.spans.some((s) => s.scan) || st.offer === k || st.placing) { box.hidden = true; return; } }
  if (!v.scan && !v.spans.some((s) => s.scan)) { box.hidden = true; return; }
  if (box.dataset.k === k + !!v.read && !box.hidden) return; box.dataset.k = k + !!v.read;
  const row = h('div', 'row'), n = st.cur;
  if (!v.read) row.append(btn('btn two', 'Править строки', () => safe(async () => { await readPage(n); toast('Готово: коснитесь строки и правьте.'); })));
  row.append(btn('btn', 'Живой скан', () => live(n)));
  box.replaceChildren(h('p', '', v.read ? 'Текст прочитан, строки правятся. Можно собрать весь лист заново живым текстом.' : 'Это фото листа. Его можно править или собрать заново настоящим документом.'), row, btn('sq', '', () => { st.offer = k; box.hidden = true; }, 'x')); $('.sq', box).setAttribute('aria-label', 'Не сейчас'); box.hidden = false;
}

// ---------- «Живой скан» ----------
async function live(n, said) {
  const r = await safe(() => long(said ? 'Собираю лист с вашими ответами' : 'Собираю лист заново', 'Каждое слово сверяется с фото. Обычно 1–2 минуты, не закрывайте программу.', (say) => run(said ? 'alive_say' : 'alive', said ? { page: n, said } : { page: n }, { onRead: () => say('Читаю текст листа') })));
  if (!r) return; apply(r.info, r.focus); liveSheet(n, r.report);
}
function liveSheet(n, rep) {
  const num = (v) => String(Math.round(v * 10) / 10).replace('.', ','), ok = h('div', 'verdict good'); ok.append(ic('ok'), h('span', '', `Живых слов: ${rep.alive} из ${rep.words}`));
  const nodes = [h('h2', '', 'Лист собран заново'), ok, h('p', '', `Рисунок совпал с фото на ${num(100 - rep.lost - rep.extra)} %.` + (rep.stamps ? ' Печати и подписи остались как на фото.' : ''))];
  if (!rep.doubt.length) { openSheet([...nodes, h('p', '', 'Сомнений нет. Коснитесь любой строки и правьте.'), btn('btn', 'Понятно', closeSheet)]); return; }
  const said = new Map(), go = btn('btn', '', () => { closeSheet(); live(n, [...said.values()]); }), name = () => { go.textContent = said.size ? `Оживить ${many(said.size, 'слово', 'слова', 'слов')}` : 'Сначала проверьте слова'; go.disabled = !said.size; }; name();
  nodes.push(h('h3', '', `Проверьте глазами: ${many(rep.doubt.length, 'слово', 'слова', 'слов')}`), h('p', '', 'Сравните с кусочком фото. Что пропустите, останется точками фото, ничего не испортится.'));
  for (const q of rep.doubt) {
    const d = h('div', 'li'), im = Object.assign(h('img'), { src: q.img, alt: 'Кусочек фото' }), inp = Object.assign(h('input', 'field'), { value: q.text, spellcheck: false }), row = h('div', 'row'); inp.setAttribute('aria-label', 'Что здесь написано'); inp.autocapitalize = 'off';
    const say = (t) => { said.set(q.id, { id: q.id, text: t, px: [...q.px] }); d.classList.add('done'); name(); d.nextElementSibling?.scrollIntoView({ block: 'center', behavior: 'smooth' }); };
    row.append(btn('btn two', 'Не слово', () => say('')), btn('btn', 'Верно', () => inp.value.trim() && say(inp.value.trim()))); inp.oninput = () => { said.delete(q.id); d.classList.remove('done'); name(); };
    d.append(im, h('small', '', q.why), inp, row); nodes.push(d);
  }
  const foot = h('div', 'foot'); foot.append(go); openSheet([...nodes, foot], { full: true });
}

// ---------- подписи ----------
const KIND = { sign: 'Подпись', stamp: 'Печать' }; let sigKind = 'sign';
async function sigSheet() {
  const list = await sigs.all().catch(() => []), g = h('div', 'sigs'); list.sort((a, b) => b.meta.created - a.meta.created);
  for (const s of list) {
    const d = h('div'), im = h('img'); im.src = URL.createObjectURL(new Blob([s.png], { type: 'image/png' })); im.onload = () => URL.revokeObjectURL(im.src); im.alt = KIND[s.meta.kind] || 'Подпись';
    const b = btn('pick', '', () => { closeSheet(); place(s); }); b.append(im); const x = btn('sq', '', () => ask('Убрать из телефона?', 'В документах, где она уже стоит, ничего не изменится.', [['btn red', 'Убрать', async () => { await sigs.drop(s.meta.id); await run('sig_drop', { id: s.meta.id }).catch(() => 0); sigSheet(); }], ['btn two', 'Оставить', sigSheet]]), 'x'); x.setAttribute('aria-label', 'Убрать');
    d.append(b, x); g.append(d);
  }
  const pick = (k, cam) => { sigKind = k; const f = $('#fSig'); if (cam) f.setAttribute('capture', 'environment'); else f.removeAttribute('capture'); f.click(); };
  openSheet([h('h2', '', 'Подпись и печать'), ...(list.length ? [h('p', '', 'Выберите, что поставить.'), g] : [h('p', '', 'Нарисуйте подпись пальцем или снимите её с белого листа. Белый фон уберётся сам. Подписи хранятся только в этом телефоне.')]),
    btn('btn', 'Нарисовать пальцем', drawSheet), btn('btn two', 'Снять подпись с бумаги', () => pick('sign', true)), btn('btn two', 'Снять печать с бумаги', () => pick('stamp', true)), btn('btn two', 'Взять готовое фото', () => pick('sign'))]);
}
async function saveSig(data, name, kind) {
  const r = await soft('Убираю белый фон', () => run('sig_add', { data, name, kind }));
  if (r.meta.w < 8 || r.meta.h < 8) throw new Error('На фото не видно подписи. Снимите ближе, на белом листе.');
  const s = { meta: r.meta, png: new Uint8Array(r.png) }; await sigs.put(s); return s;
}
$('#fSig').onchange = (e) => { const f = e.target.files[0]; e.target.value = ''; if (f) safe(async () => { const b = await calm(f, 4e6), s = await saveSig(new Uint8Array(await b.arrayBuffer()), 'Подпись.jpg', sigKind); closeSheet(); place(s); }); };
function drawSheet() {
  const c = h('canvas'); c.id = 'pad'; let line = null, dirty = false; const go = btn('btn', 'Готово', () => safe(async () => {
    if (!dirty) return toast('Сначала распишитесь.'); const b = await new Promise((ok) => c.toBlob(ok, 'image/png')), s = await saveSig(new Uint8Array(await b.arrayBuffer()), 'Подпись.png', 'sign'); closeSheet(); place(s);
  }));
  const row = h('div', 'row'); row.append(btn('btn two', 'Стереть', () => { c.getContext('2d').clearRect(0, 0, c.width, c.height); dirty = false; }), go);
  openSheet([h('h2', '', 'Распишитесь пальцем'), c, row]); const k = Math.max(2, devicePixelRatio || 1); c.width = c.clientWidth * k; c.height = c.clientHeight * k;
  const x = c.getContext('2d'); x.scale(k, k); x.strokeStyle = x.fillStyle = '#1B2F8F'; x.lineCap = x.lineJoin = 'round';
  const at = (e) => { const r = c.getBoundingClientRect(); return [e.clientX - r.left - 1.5, e.clientY - r.top - 1.5, e.timeStamp]; };
  c.onpointerdown = (e) => { c.setPointerCapture(e.pointerId); line = { p: at(e), m: null, w: 2.6 }; x.beginPath(); x.arc(line.p[0], line.p[1], 1.4, 0, 7); x.fill(); dirty = true; };
  c.onpointermove = (e) => { if (!line) return; for (const q of e.getCoalescedEvents?.().length ? e.getCoalescedEvents() : [e]) {      // быстрее ведёшь, тоньше линия: как ручкой
    const n = at(q), a = line.p, d = Math.hypot(n[0] - a[0], n[1] - a[1]); if (d < .8) continue; const v = d / Math.max(1, n[2] - a[2]), mid = [(a[0] + n[0]) / 2, (a[1] + n[1]) / 2]; line.w += (clamp(3.4 - v * 1.1, 1.5, 3.4) - line.w) * .3;
    x.lineWidth = line.w; x.beginPath(); x.moveTo(...(line.m || a).slice(0, 2)); x.quadraticCurveTo(a[0], a[1], mid[0], mid[1]); x.stroke(); line.p = n; line.m = mid; } };
  c.onpointerup = c.onpointercancel = () => { line = null; };
}
function place(s) {
  dropPlace(); const p = st.pages[st.cur], ratio = s.meta.h / s.meta.w, r = view.getBoundingClientRect(), q = p.el.getBoundingClientRect(), stamp = s.meta.kind === 'stamp';
  let w = Math.min(stamp ? 115 : 130, p.w * .5), hh = w * ratio; if (hh > p.h * .3) { hh = p.h * .3; w = hh / ratio; }
  const b = { x: clamp((r.left + r.width / 2 - q.left) / p.k - w / 2, 0, p.w - w), y: clamp((r.top + r.height * .45 - q.top) / p.k - hh / 2, 0, p.h - hh), w, h: hh }, el = h('div', 'ph'), im = h('img'), grip = h('i');
  im.src = URL.createObjectURL(new Blob([s.png], { type: 'image/png' })); im.alt = ''; el.append(im, grip); $('.layer', p.el).append(el); const put = () => pos(el, p, [b.x, b.y, b.x + b.w, b.y + b.h]); put();
  const drag = (size) => (e) => {
    e.stopPropagation(); e.preventDefault(); const t = e.currentTarget, sx = e.clientX, sy = e.clientY, o = { ...b }; t.setPointerCapture(e.pointerId);
    t.onpointermove = (m) => { const dx = (m.clientX - sx) / p.k, dy = (m.clientY - sy) / p.k; if (size) { b.w = clamp(o.w + Math.max(dx, dy / ratio), 14, p.w); b.h = b.w * ratio; } else { b.x = clamp(o.x + dx, -b.w / 2, p.w - b.w / 2); b.y = clamp(o.y + dy, -b.h / 2, p.h - b.h / 2); } put(); };
    t.onpointerup = t.onpointercancel = () => { t.onpointermove = null; };
  };
  el.onpointerdown = drag(false); grip.onpointerdown = drag(true); st.placing = { el, url: im.src };
  const box = $('#offer'), row = h('div', 'row'); row.append(btn('btn two', 'Отмена', dropPlace), btn('btn', 'Поставить', () => safe(async () => { const j = await soft('Ставлю', () => run('sig_place', { page: p.n, sig: s.meta.id, rect: [b.x, b.y, b.x + b.w, b.y + b.h], opacity: stamp ? .9 : 1 })); dropPlace(); apply(j.info); toast(j.msg); })));
  box.dataset.k = ''; box.replaceChildren(h('p', '', 'Подвиньте пальцем. За кружок меняется размер.'), row); box.hidden = false;
}
function dropPlace() { if (st.placing) { st.placing.el.remove(); URL.revokeObjectURL(st.placing.url); st.placing = null; $('#offer').hidden = true; offer(); } }
$('#tSign').onclick = () => safe(sigSheet);

// ---------- страницы ----------
$('#tPages').onclick = () => pagesSheet(st.cur);
function pagesSheet(sel) {
  const g = h('div', 'pgs'), bar = h('div', 'pbar'), cards = st.info.pages.map(([w, hh], n) => { const b = btn(n === sel ? 'on' : '', '', () => { sel = n; cards.forEach((c, i) => c.classList.toggle('on', i === n)); lock(); }), c = h('canvas'); c.style.aspectRatio = `${w}/${hh}`; b.append(c, h('span', '', String(n + 1))); return b; });
  const op = (o) => safe(async () => { const j = await soft('Меняю страницы', () => run('page_op', { page: sel, ...o })); apply(j.info, j.focus); pagesSheet(clamp(j.focus ?? sel, 0, j.info.pages.length - 1)); toast(j.msg); });
  const b = [['Повернуть', () => op({ op: 'rotate', angle: 90 })], ['Раньше', () => op({ op: 'up' })], ['Позже', () => op({ op: 'down' })], ['Удалить', () => op({ op: 'delete' })]].map(([t, f]) => btn('', t, f)); bar.append(...b);
  const lock = () => { b[1].disabled = sel === 0; b[2].disabled = sel >= cards.length - 1; b[3].disabled = cards.length < 2; }; lock(); g.append(...cards);
  const row = h('div', 'row'); row.append(btn('btn two', 'Добавить PDF', () => { st.cur = sel; $('#fIns').click(); }), btn('btn', 'Перейти', () => { closeSheet(); reveal(sel); view.scrollTop = st.pages[sel].el.offsetTop - 10; }));
  openSheet([h('h2', '', many(cards.length, 'страница', 'страницы', 'страниц')), g, bar, row], { full: true }); cards[sel]?.scrollIntoView({ block: 'nearest' });
  (async () => { for (let i = 0; i < cards.length; i++) { const n = (sel + i) % cards.length, c = $('canvas', cards[n]); if (!c.isConnected) return; const [w] = st.info.pages[n], r = await run('page', { n, s: 200 / w }); if (!c.isConnected) return; c.width = r.w; c.height = r.h; c.getContext('2d').putImageData(new ImageData(new Uint8ClampedArray(r.raw.buffer, r.raw.byteOffset, r.raw.byteLength), r.w, r.h), 0, 0); } })().catch(() => 0);
}
$('#fIns').onchange = (e) => { const f = e.target.files[0]; e.target.value = ''; if (f) safe(async () => { const j = await soft('Добавляю', async () => run('insert', { page: st.cur, name: f.name, data: new Uint8Array(await f.arrayBuffer()) })); apply(j.info, j.focus); pagesSheet(j.focus); toast(j.msg); }); };

// ---------- проверка ----------
$('#tCheck').onclick = () => safe(checkSheet);
async function checkSheet() {
  const r = await soft('Сверяю', () => run('review')), v = h('div', 'verdict ' + (r.bad.length ? 'no' : 'good'));
  v.append(ic(r.bad.length ? 'warn' : 'ok'), h('span', '', r.bad.length ? `Не сходится: ${many(r.bad.length, 'место', 'места', 'мест')}` : r.ok.length ? `Суммы сходятся, сверено: ${r.ok.length}` : 'Сумм для сверки не нашлось'));
  const nodes = [h('h2', '', 'Проверка перед отправкой'), v], goTo = (it) => { closeSheet(); reveal(it.page, it.bbox, true); mark(it.page, it.bbox, 'flash'); };
  for (const it of r.bad) {
    const d = h('div', 'li bad'), row = h('div', 'row'), c = it.cell; d.append(h('span', '', it.text)); row.append(btn('btn two', 'Показать', () => goTo(it)));
    if (it.want && c) row.append(btn('btn', 'Поставить ' + it.want, () => safe(async () => { const j = await soft('Правлю', () => run('edit', c.scan ? { page: it.page, scan: true, line: c.line, text: it.want, align: 'right' } : { page: it.page, origin: [...c.origin], old: c.text, text: it.want, align: 'right' })); apply(j.info); await checkSheet(); toast(`Поставлено ${it.want} вместо ${c.text}.`); })));
    d.append(row); nodes.push(d);
  }
  if (r.scans?.length) nodes.push(h('p', '', 'Лист-фото ещё не прочитан, его суммы не сверены. Сначала нажмите «Править строки».'));
  nodes.push(h('h3', '', r.changes.length ? `Что изменено: ${r.changes.length}` : 'Изменений нет'));
  for (const it of r.changes.slice(0, 60)) { const d = btn('li', '', () => it.page != null && goTo(it)); if (it.old) d.append(h('del', '', it.old)); if (it.new) d.append(h('ins', '', it.new)); d.append(h('small', '', it.title + (it.page != null && st.pages.length > 1 ? `, страница ${it.page + 1}` : ''))); nodes.push(d); }
  openSheet(nodes);
}

// ---------- отправка ----------
$('#bSend').onclick = () => safe(sendSheet);
async function sendSheet() {
  const f = await soft('Собираю файл', () => run('make_pdf', { n: st.cur })), im = Object.assign(h('img', 'prev'), { alt: 'Страница из готового файла' }); im.src = URL.createObjectURL(new Blob([f.jpg], { type: 'image/jpeg' }));
  const inp = Object.assign(h('input', 'field'), { value: f.name.replace(/\.pdf$/i, ''), spellcheck: false }); inp.setAttribute('aria-label', 'Имя файла');
  const file = () => new File([f.pdf], (inp.value.replace(/[\\/:*?"<>|]+/g, ' ').trim() || 'Документ') + '.pdf', { type: 'application/pdf' });
  const done = async (t) => { const j = await run('saved', { ver: f.ver, doc_id: f.doc_id }); st.info.dirty = j.info.dirty; if (!j.info.dirty) await rec.drop(); closeSheet(); note(); toast(t); };
  const can = !!navigator.canShare && navigator.canShare({ files: [file()] });
  const share = btn('btn', 'Поделиться', async () => { try { await navigator.share({ files: [file()] }); await done('Отправлено.'); } catch (e) { if (e.name !== 'AbortError') toast('Телефон не дал поделиться. Нажмите «Сохранить в телефон».', true); } });
  const down = btn(can ? 'btn two' : 'btn', 'Сохранить в телефон', () => safe(async () => { const a = h('a'), u = URL.createObjectURL(file()); a.href = u; a.download = file().name; document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(u), 60000); await done('Файл сохраняется в «Загрузки».'); }));
  openSheet([h('h2', '', 'Так увидит получатель'), im, h('p', '', `${f.pages > 1 ? `Страница ${f.shown + 1} из ${f.pages}, ` : ''}${mb(f.pdf.length)}. Рисунок взят из самого файла.`), inp, ...(can ? [share] : []), down], { shut: () => URL.revokeObjectURL(im.src) });
}

// ---------- отмена, выход, аварийная копия ----------
for (const [b, c] of [['#bUndo', 'undo'], ['#bRedo', 'redo']]) $(b).onclick = () => safe(async () => { const j = await soft('Секунду', () => run(c)); apply(j.info); toast(j.msg); });
let kt = 0, keeping = null;
function keep(ms = 1500) { clearTimeout(kt); kt = setTimeout(() => { keeping = saveCopy(); }, ms); }
async function saveCopy() {
  if (!st.info || !st.info.dirty) return;
  try { const r = await run('backup'); if (!r.pdf) return; await rec.put({ pdf: r.pdf, name: r.name, pages: r.pages, when: Date.now() }); if (st.info && !st.info.dirty) await rec.drop(); }
  catch (e) { if (!e.broken) console.error('copy', e); }
}
document.addEventListener('visibilitychange', () => { if (document.hidden && st.info?.dirty) keep(0); });
addEventListener('beforeunload', (e) => { if (st.info?.dirty) e.preventDefault(); });
const leaveAsk = () => new Promise((ok) => ask('Есть несохранённые правки', st.info.protected ? 'Документ под паролем, поэтому копию я не оставляю.' : 'Можно выйти и вернуться к ним позже: копия останется в телефоне.', [
  ['btn', 'Отправить или сохранить', () => { ok(false); safe(sendSheet); }], ...(st.info.protected ? [] : [['btn two', 'Выйти, копию оставить', async () => { await saveCopy(); ok(true); }]]), ['btn red', 'Выйти без сохранения', async () => { clearTimeout(kt); await keeping; st.info.dirty = false; await rec.drop(); ok(true); }]], () => ok(false)));
async function leave() { if (st.info.dirty && !await leaveAsk()) return false; clearTimeout(kt); await run('close').catch(() => 0); showHome(); return true; }
$('#bBack').onclick = () => history.back();
/* кнопка «назад» телефона закрывает верхний слой, а не программу */
addEventListener('popstate', async () => {
  const again = () => history.pushState({ in: 1 }, '');
  if (!$('#wait').hidden) return again();
  if (!$('#sheet').hidden) { closeSheet(); if (st.info || scanOpen()) again(); return; }
  if (scanOpen()) { scanBack(); if (st.info) again(); return; }
  if (st.placing) { dropPlace(); return again(); }
  if (st.info) { again(); if (await safe(leave)) { /* уже на начальном экране */ } }
});

/** Огромные снимки уменьшаем средствами телефона, HEIC переводим в JPG, если телефон умеет. */
export async function calm(f, max = 12.2e6) {
  try {
    const b = await createImageBitmap(f), k = Math.min(1, Math.sqrt(max / (b.width * b.height))), odd = !/^image\/(jpeg|png)$/.test(f.type); if (k >= 1 && !odd) { b.close(); return f; }
    const c = h('canvas'); c.width = Math.round(b.width * k); c.height = Math.round(b.height * k); const x = c.getContext('2d'); x.fillStyle = '#fff'; x.fillRect(0, 0, c.width, c.height); x.imageSmoothingQuality = 'high'; x.drawImage(b, 0, 0, c.width, c.height); b.close();
    const r = await new Promise((ok) => c.toBlob(ok, 'image/jpeg', .93)); c.width = c.height = 0; return r || f;
  } catch { return f; }
}

// ---------- кнопки начального экрана ----------
$('#aScan').onclick = () => startScan(); $('#tCam').onclick = () => startScan();
$('#aOpen').onclick = () => $('#fOpen').click();
$('#fOpen').onchange = (e) => { const f = [...e.target.files]; e.target.value = ''; takeFiles(f); };
$('#aDemo').onclick = () => ask('Что попробовать?', 'Оба документа придуманы для примера.', [['btn', 'Счёт: исправить сумму', () => demo('demo/invoice.pdf', 'Пример, счёт.pdf')], ['btn two', 'Фото бумаги: чистый лист и «Живой скан»', () => demo('demo/photo.jpg', 'Пример, фото.jpg', 'image/jpeg')]]);
const demo = (u, name, type = 'application/pdf') => safe(async () => { const r = await fetch(u); if (!r.ok) throw new Error('Пример не загрузился. Проверьте связь.'); await takeFiles([new File([await r.blob()], name, { type })]); });
$('#bAbout').onclick = () => {
  const a = (t, u) => { const e = Object.assign(h('a', '', t), { href: u, target: '_blank', rel: 'noopener' }); return e; }, p = h('p'); p.append('Свободная программа. ', a('Исходный код', 'https://github.com/abdulloamerica-png/belovik'), ', ', a('лицензии', 'licenses.html'), '.');
  openSheet([h('h2', '', 'О программе'), h('p', '', 'Беловик правит PDF и бумаги прямо в телефоне. Документы никуда не отправляются. В телефоне хранятся сама программа, ваши подписи и одна копия несохранённой работы, она стирается после сохранения.'), h('p', '', 'Правьте свои документы и черновики. Подделка чужих документов наказывается по закону.'), h('p', '', 'Чего пока нет: перевода в Word, открытия Word и Excel, чтения рукописного текста. Цифры на сканах сверяйте глазами.'), p, h('small', '', `Версия 1.0 от 24.12.2026, daed90${stat.mem ? `, память движка ${stat.mem} МБ` : ''}`)]);
};

// ---------- запуск ----------
if ('serviceWorker' in navigator) {
  const had = !!navigator.serviceWorker.controller;
  navigator.serviceWorker.register('sw.js').then((r) => { r.addEventListener('updatefound', () => { const n = r.installing; n && n.addEventListener('statechange', () => { if (n.state === 'installed' && had && !st.info && !scanOpen()) { n.postMessage('update'); navigator.serviceWorker.addEventListener('controllerchange', () => { if (!st.info && !scanOpen() && $('#wait').hidden) location.reload(); }, { once: true }); } }); }); }).catch(() => 0);
  if (new URLSearchParams(location.search).has('shared')) {
    history.replaceState(null, '', './'); navigator.serviceWorker.addEventListener('message', (e) => { if (e.data?.shared?.length) takeFiles([...e.data.shared]); }, { once: true });
    navigator.serviceWorker.ready.then((r) => (navigator.serviceWorker.controller || r.active).postMessage('shared'));
  }
}
navigator.storage?.persist?.().catch(() => 0);
showHome().then(async () => { const q = await left().catch(() => ({ core: 1 })); if (!q.core) boot().then(() => q.photo && photoReady().then(homeNote)).catch(() => 0); });     // уже скачано: запускаемся заранее, пока человек выбирает
window.belovikUp = 1;
