'use strict';
/* Вид: линейки коврика, подсказки, рука, движение в ответ на действия. */

/* ------------------------------------------------------- линейки ---- */
/* Как на настоящем чертёжном коврике: деления напечатаны по краю и считаются от угла листа. */
const rul = { x: null, y: null, raf: 0 };
function drawRulers() { cancelAnimationFrame(rul.raf); rul.raf = requestAnimationFrame(paintRulers); }
function paintRulers() {
  const el = st.pageEls[st.cur];
  if (!el || !st.info || !st.info.open) return;
  const r = el.getBoundingClientRect(), cm = 72 / 2.54 * K();
  one($('#rulT'), r.left, r.width, rul.x, true); one($('#rulL'), r.top, r.height, rul.y, false);
  function one(cv, start, len, mark, flat) {
    const b = cv.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    if (!b.width) return;
    if (cv.width !== Math.round(b.width * dpr) || cv.height !== Math.round(b.height * dpr)) { cv.width = Math.round(b.width * dpr); cv.height = Math.round(b.height * dpr); }
    const g = cv.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, b.width, b.height);
    const size = flat ? b.height : b.width, full = flat ? b.width : b.height, o = start - (flat ? b.left : b.top);
    const box = (a, c, w, h) => (flat ? g.fillRect(a, c, w, h) : g.fillRect(c, a, h, w));
    g.fillStyle = 'rgba(255,255,255,.13)'; box(Math.max(0, o), 0, Math.min(full, o + len) - Math.max(0, o), size);      // где лежит лист
    const step = cm / 10 >= 4.5 ? 1 : cm / 2 >= 7 ? 5 : 10, nums = cm >= 26 ? 1 : cm >= 13 ? 2 : 5;
    g.font = '500 10px Golos, sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle';
    const last = Math.min(full, o + len);
    for (let i = Math.max(0, Math.ceil((-o) / cm * 10 / step)) * step; o + i * cm / 10 <= last + 0.5; i += step) {
      const p = Math.round(o + i * cm / 10), big = i % 10 === 0, h = big ? 7 : i % 5 === 0 ? 5 : 3;
      g.fillStyle = big ? 'rgba(255,255,255,.85)' : 'rgba(255,255,255,.42)'; box(p, size - h, 1, h);
      if (big && i && (i / 10) % nums === 0 && p < last - 6) {
        g.fillStyle = 'rgba(255,255,255,.82)';
        if (flat) g.fillText(i / 10, p, 7.5); else { g.save(); g.translate(7.5, p); g.rotate(-Math.PI / 2); g.fillText(i / 10, 0, 0); g.restore(); }
      }
    }
    if (mark !== null) { g.fillStyle = '#fff'; box(mark - (flat ? b.left : b.top) - 0.5, 0, 1.5, size); }
  }
}
viewer.addEventListener('pointermove', (e) => { rul.x = e.clientX; rul.y = e.clientY; drawRulers(); });
new ResizeObserver(drawRulers).observe($('#pages')); new ResizeObserver(drawRulers).observe(viewer);      // лист переехал вместе с окном или панелью
viewer.addEventListener('pointerleave', () => { rul.x = rul.y = null; drawRulers(); });

/* ----------------------------------------------------- подсказки ---- */
/* Берём обычный title и показываем его по-своему: название и клавиши отдельно. */
const tip = { t: 0, el: null, warm: 0 };
function tipOf(el) {
  if (el.title) { el.dataset.tip = el.title; if (!el.textContent.trim() && !el.getAttribute('aria-label')) el.setAttribute('aria-label', el.title); el.removeAttribute('title'); }
  return el.dataset.tip;
}
/* Навели на строку: какой это шрифт и размер. На скане размер подбирается по точкам, один раз на строку. */
async function sizeTip(el) {
  const sp = el._sp, n = st.pageEls.findIndex((p) => p.contains(el));
  try { await scanStyled(n, sp); } catch { return; }
  if (tip.el !== el || !el.isConnected || st.editing || document.body.classList.contains('moving')) return;
  const f = st.fonts.find((x) => x.id === sp.family), num = (v) => String(Math.round(v * 10) / 10).replace('.', ',');
  measureCtx.font = cssFont(sp, 20); const mm = measureCtx.measureText('0').actualBoundingBoxAscent / 20 * 25.4 / 72;
  el.dataset.tip = `${sp.scan ? (f ? f.name : '') : /BelovikSkan/.test(sp.font) ? 'Буквы этого листа' : sp.font || (f ? f.name : '')}${sp.bold ? ', жирный' : ''}${sp.italic ? ', курсив' : ''}, размер ${num(sp.size)}, высота цифр ${num(mm)} мм`;
  showTip(el);
}
function showTip(el) {
  const text = tipOf(el), box = $('#tip'); if (!text || !el.isConnected) return;
  const m = text.match(/^(.*?)\s*\(((?:Ctrl|Shift|Esc|Enter|[A-Z]$)[^)]*|[A-Z])\)$/);
  box.textContent = m ? m[1] : text;
  if (m) { const k = document.createElement('kbd'); k.textContent = m[2]; box.append(k); }
  box.classList.add('show');
  if (el.closest('.dock')) $('#toast').classList.remove('show');
  const r = el.getBoundingClientRect(), w = box.offsetWidth, h = box.offsetHeight;
  const under = r.bottom + 8 + h < innerHeight && !el.closest('.dock, .view, .scdock');
  box.style.left = clamp(r.left + r.width / 2 - w / 2, 8, innerWidth - w - 8) + 'px';
  box.style.top = (under ? r.bottom + 8 : r.top - h - 8) + 'px';
}
function hideTip() { clearTimeout(tip.t); if (tip.el) tip.warm = Date.now(); tip.el = null; $('#tip').classList.remove('show'); }
document.addEventListener('pointerover', (e) => {
  const line = st.tool === 'edit' && !st.editing && !st.adding && !e.buttons && e.target.closest && e.target.closest('.span:not(.ro)');
  const el = line || (e.target.closest && e.target.closest('[title], [data-tip]'));
  if (el === tip.el) return;
  hideTip();
  if (!el || e.pointerType === 'touch') return;
  tip.el = el;
  if (line) { tip.t = setTimeout(() => sizeTip(el), Date.now() - tip.warm < 400 ? 60 : 180); return; }
  tipOf(el);
  tip.t = setTimeout(() => showTip(el), Date.now() - tip.warm < 400 ? 60 : 450);
});
document.addEventListener('pointerdown', hideTip, true);
document.addEventListener('keydown', hideTip, true);

/* --------------------------------------- рука: пробел или колёсико ---- */
let space = false;
const typingNow = () => /INPUT|TEXTAREA|SELECT/.test(document.activeElement && document.activeElement.tagName);
window.addEventListener('keydown', (e) => {
  if (e.code !== 'Space' || typingNow() || $('#scan').classList.contains('show') || !st.info || !st.info.open) return;
  if (document.activeElement && document.activeElement.tagName === 'BUTTON') document.activeElement.blur();
  e.preventDefault(); if (!space) { space = true; document.body.classList.add('hand'); }
});
window.addEventListener('keyup', (e) => { if (e.code === 'Space') { space = false; document.body.classList.remove('hand'); } });
window.addEventListener('blur', () => { space = false; document.body.classList.remove('hand'); });
viewer.addEventListener('pointerdown', (e) => {
  if (!(e.button === 1 || (space && e.button === 0))) return;
  e.preventDefault(); e.stopPropagation();
  let x = e.clientX, y = e.clientY;
  document.body.classList.add('hand', 'grab');
  const move = (ev) => { viewer.scrollLeft -= ev.clientX - x; viewer.scrollTop -= ev.clientY - y; x = ev.clientX; y = ev.clientY; };
  const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); document.body.classList.remove('grab'); if (!space) document.body.classList.remove('hand'); };
  window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
}, true);

/* ------------------------------------------- движение в ответ ---- */
const calm = matchMedia('(prefers-reduced-motion: reduce)');
/* на листе коротко светится место, где только что поправили */
function flash(n, bbox, cls) {
  const el = st.pageEls[n]; if (!el || !bbox || calm.matches) return;
  const f = document.createElement('div'); f.className = 'flash' + (cls ? ' ' + cls : '');
  const k = K(), [x0, y0, x1, y1] = bbox;
  Object.assign(f.style, { left: (x0 - 3) * k + 'px', top: (y0 - 2) * k + 'px', width: (x1 - x0 + 6) * k + 'px', height: (y1 - y0 + 4) * k + 'px' });
  el.querySelector('.layer').append(f);
  f.addEventListener('animationend', () => f.remove()); setTimeout(() => f.remove(), 2500);
}
/* печать опускается на лист */
function pressStamp(pl) {
  if (calm.matches) return Promise.resolve();
  pl.el.classList.add('press');
  return new Promise((r) => setTimeout(r, 190));
}
/* новый документ ложится на коврик */
function landSheet() {
  if (calm.matches) return;
  st.pageEls.slice(0, 2).forEach((el) => { el.classList.add('land'); el.addEventListener('animationend', () => el.classList.remove('land'), { once: true }); });
}
/* активный инструмент: синяя плашка переезжает */
function slideDock() {
  const a = $('.tool.active'), p = $('#pill'); if (!a || !p) return;
  p.style.transform = `translateX(${a.offsetLeft}px)`; p.style.width = a.offsetWidth + 'px';
}

/* ---------------------------------- недавние: настоящие листы ---- */
async function loadRecent() {
  let items = [];
  try { items = await api('recent'); } catch (_) { /* пусто */ }
  const box = $('#recent'); box.innerHTML = '';
  $('#welcome').classList.toggle('has-recent', !!items.length);
  if (!items.length) return;
  const t = document.createElement('div'); t.className = 'rt'; t.textContent = 'Недавние файлы'; box.append(t);
  const row = document.createElement('div'); row.className = 'desk'; box.append(row);
  items.slice(0, 5).forEach((it, i) => {
    const b = document.createElement('button'); b.className = 'mini'; b.title = it.path; b.style.setProperty('--turn', [-2.2, 1.4, -0.8, 2, -1.6][i] + 'deg');
    const sh = document.createElement('span'); sh.className = 'msheet';
    const ext = (it.name.match(/\.(\w+)$/) || [])[1] || '';
    const im = new Image(); im.alt = ''; im.draggable = false;
    im.onerror = () => { im.remove(); sh.classList.add('blank'); sh.textContent = ext.toUpperCase().slice(0, 4); };
    im.src = '/api/recent_thumb?path=' + encodeURIComponent(it.path);
    sh.append(im);
    const nm = document.createElement('span'); nm.className = 'mname'; nm.textContent = it.name.replace(/\.pdf$/i, '');
    b.append(sh, nm); b.onclick = () => openPath(it.path);
    row.append(b);
  });
}

/* ------------------------------- страницы: перетащить миниатюру ---- */
function thumbDrag(t, n) {
  t.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || e.target.closest('.tb')) return;
    const box = $('#thumbs'), all = [...box.querySelectorAll('.thumb')]; if (all.length < 2) return;
    const sy = e.clientY, st0 = box.scrollTop, tops = all.map((x) => x.offsetTop), hs = all.map((x) => x.offsetHeight);
    let on = false, to = n;
    const move = (ev) => {
      const dy = ev.clientY - sy + box.scrollTop - st0;
      if (!on && Math.abs(dy) < 6) return;
      if (!on) { on = true; t.classList.add('lift'); document.body.classList.add('moving'); }
      t.style.transform = `translateY(${dy}px)`;
      const mid = tops[n] + hs[n] / 2 + dy;
      to = all.reduce((b, _, i) => (i !== n && ((i < n && mid < tops[i] + hs[i] / 2 && i < b) || (i > n && mid > tops[i] + hs[i] / 2 && i > b)) ? i : b), n);
      const gap = hs[n] + 14;
      all.forEach((x, i) => { if (i !== n) x.style.transform = i > n && i <= to ? `translateY(${-gap}px)` : i < n && i >= to ? `translateY(${gap}px)` : ''; });
      const r = box.getBoundingClientRect();
      if (ev.clientY < r.top + 40) box.scrollTop -= 10; else if (ev.clientY > r.bottom - 40) box.scrollTop += 10;
    };
    const up = async () => {
      window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up);
      document.body.classList.remove('moving');
      if (!on) return;
      t.addEventListener('click', (c) => { c.stopImmediatePropagation(); }, { capture: true, once: true });
      if (to !== n) await safe(async () => { const j = await api('page_op', { op: 'move', page: n, to }); await applyInfo(j.info, j.focus); toast(j.msg); });
      all.forEach((x) => { x.style.transform = ''; x.classList.remove('lift'); });
    };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
  });
}

/* ------------------------------------------ чтение скана ---- */
const ocrQ = new Set(), ocrFail = new Set();      // ocrFail: страницы, которые прочитать не вышло (второй раз не пробуем)
let ocrBusy = false;
async function readScans() {
  if (ocrBusy) return;
  ocrBusy = true;
  while (ocrQ.size) {
    const n = [...ocrQ].sort((a, b) => Math.abs(a - st.cur) - Math.abs(b - st.cur))[0]; ocrQ.delete(n);
    const el = st.pageEls[n], doc = st.info && st.info.doc_id; if (!el) continue;
    el.classList.add('reading'); $('#ocrState').textContent = 'Читаю текст на скане…'; $('#ocrState').classList.add('show');
    try {
      const j = await api(`ocr?n=${n}`);
      if (st.info && st.info.doc_id === doc && st.pageEls[n] === el) {
        delete st.spans[n]; el.dataset.skey = '';
        if (st.tool === 'edit') await loadSpans(n);
        if (j.lines && !st.toldScan) { st.toldScan = true; toast('Скан прочитан. Щёлкните по строке, чтобы исправить её.'); }
      }
    } catch (e) { ocrFail.add(doc + ':' + n); toast(e.message, true); }
    el.classList.remove('reading');
  }
  $('#ocrState').classList.remove('show');
  ocrBusy = false;
}
function wantScan(n) { if (st.info && ocrFail.has(st.info.doc_id + ':' + n)) return; ocrQ.add(n); readScans(); }
