'use strict';
/* Беловик, редактор PDF: логика окна. Вся работа с PDF идёт на локальном сервере (server.py). */

const $ = (s) => document.querySelector(s);
const PT = 96 / 72;                       // 100 % = реальный размер листа на экране
const viewer = $('#viewer');

const st = {
  info: null, zoom: 1, fit: false, tool: 'edit',
  pageEls: [], spans: {}, editing: null, adding: null, placer: null,
  fonts: [], sigs: [], sigSel: null, cur: 0,
  props: { family: 'arial', size: 11, bold: false, italic: false, color: '#000000', align: 'left', fit: true },
};
const K = () => st.zoom * PT;

/* ------------------------------------------------------------ сервер ---- */
async function api(path, body) {
  const opt = body === undefined ? {} :
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const r = await fetch('/api/' + path, opt);
  let j = {};
  try { j = await r.json(); } catch (_) { /* пусто */ }
  if (!r.ok || j.error) throw new Error(j.error || ('Ошибка ' + r.status));
  return j;
}

let busyN = 0;
async function busy(fn) {
  busyN++; document.body.classList.add('busy');
  try { return await fn(); }
  finally { if (--busyN === 0) document.body.classList.remove('busy'); }
}
async function safe(fn) { try { return await busy(fn); } catch (e) { toast(e.message, true); } }

let toastT = 0;
function toast(msg, err) {
  const t = $('#toast');
  t.textContent = msg; t.classList.toggle('err', !!err); t.classList.add('show');
  clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove('show'), err ? 6000 : 3200);
  setStatus(msg, err);
}
function setStatus(msg, err) { const s = $('#status'); s.textContent = msg; s.classList.toggle('err', !!err); }

/* ------------------------------------------------------- состояние ---- */
async function applyInfo(info, focus) {
  const prev = st.info;
  st.info = info;
  document.body.classList.toggle('has-doc', !!info.open); slideDock();
  updateChrome();
  reviewSoon();
  if (!info.open) { loadRecent(); $('#pages').innerHTML = ''; $('#thumbs').innerHTML = ''; st.pageEls = []; return; }
  const same = prev && prev.open && prev.doc_id === info.doc_id && prev.struct === info.struct;
  if (!same || (prev && prev.pv && info.pv && prev.pv.join() !== info.pv.join())) { st.hits = []; st.hitQ = ''; $('#findCount').textContent = ''; }
  if (info.signed && !(prev && prev.doc_id === info.doc_id)) {
    setTimeout(() => toast('Внимание: в файле есть электронная подпись. После любой правки она станет недействительной.', true), 400);
  }
  if (!same) {
    const keep = prev && prev.open && prev.doc_id === info.doc_id;
    const top = viewer.scrollTop;
    dropAll();
    buildPages(); buildThumbs();
    if (!keep) { st.toldScan = false; closeReview(); landSheet(); }
    if (st.fit) fitWidth();
    viewer.scrollTop = keep ? top : 0;
    if (typeof focus === 'number' && st.pageEls[focus]) {
      const el = st.pageEls[focus], vr = viewer.getBoundingClientRect(), r = el.getBoundingClientRect();
      if (r.top < vr.top || r.top > vr.bottom - 80) viewer.scrollTop += r.top - vr.top - 16;
    }
    renderVisible();
    return;
  }
  const waits = [];
  info.pv.forEach((v, n) => {
    if (prev.pv[n] !== v) { waits.push(renderPage(n)); refreshThumb(n); }
  });
  await Promise.all(waits);
}

function updateChrome() {
  const i = st.info || {};
  const name = i.open ? i.name : '';
  document.title = (i.dirty ? '● ' : '') + (name ? name + ' — ' : '') + 'Беловик';
  $('#docName').textContent = name || 'Беловик';
  const saved = i.save_path ? 'Сохранено в «' + i.save_path.split(/[\\/]/).pop() + '»' : 'Оригинал не изменён';
  $('#docState').textContent = !i.open ? 'Редактор PDF' : i.dirty ? 'Есть несохранённые правки' : saved;
  document.body.classList.toggle('dirty', !!i.dirty);
  $('#docName').title = i.open ? (i.src_path || i.name) + (i.save_path ? ' | Сохраняется в: ' + i.save_path : '') : '';
  $('#bSave').disabled = $('#bSaveAs').disabled = $('#bRotate').disabled = $('#bInsert').disabled = $('#bExtract').disabled = $('#bExport').disabled = $('#bPrint').disabled = $('#bCheck').disabled = !i.open;
  $('#bUndo').disabled = !i.can_undo;
  $('#bRedo').disabled = !i.can_redo;
  updatePageInfo();
}

/* ---------------------------------------------------------- страницы ---- */
function buildPages() {
  const wrap = $('#pages');
  st.pageEls.forEach((el) => { if (el._ctl) el._ctl.abort(); const u = el.querySelector('img').src; if (u.startsWith('blob:')) URL.revokeObjectURL(u); });
  wrap.innerHTML = ''; st.pageEls = []; st.spans = {};
  st.info.pages.forEach((_, n) => {
    const el = document.createElement('div'); el.className = 'page'; el.dataset.n = n;
    const img = document.createElement('img'); img.alt = ''; img.draggable = false;
    const layer = document.createElement('div'); layer.className = 'layer';
    layer.addEventListener('pointerdown', (e) => onLayerDown(e, n));
    el.append(img, layer); wrap.append(el); st.pageEls.push(el);
  });
  layoutPages();
}

function layoutPages() {
  viewer.style.setProperty('--cm', (72 / 2.54 * K()) + 'px');      // клетка коврика = настоящий сантиметр
  st.pageEls.forEach((el, n) => {
    const [w, h] = st.info.pages[n];
    el.style.width = w * K() + 'px'; el.style.height = h * K() + 'px';
    el.querySelectorAll('.span, .imgbox').forEach((x) => x.remove());
    el.dataset.skey = ''; el.dataset.ikey = '';
  });
  styleEditor(); styleAdder(); posPlacer(); drawHits(); drawMarks(); if (rev.cmp) setCompare(true, true);
  renderVisible();
}

let zoomT = 0;
function zoomSettle() { clearTimeout(zoomT); zoomT = setTimeout(() => { zoomT = 0; renderVisible(); }, 150); }
function renderPage(n) {
  const el = st.pageEls[n]; if (!el) return Promise.resolve();
  const pv = st.info.pv[n];
  const s = Math.min(6, Math.round(K() * (window.devicePixelRatio || 1) * 100) / 100);
  const key = pageKey(n) + '@' + s;
  let p = Promise.resolve();
  if (zoomT && el.dataset.key) return p;             // колёсико ещё крутят: нарисуем один раз, когда остановится
  if (el.dataset.key !== key) {
    el.dataset.key = key;
    if (el._ctl) el._ctl.abort();                    // прежний размер уже не нужен
    const ctl = el._ctl = new AbortController();
    p = fetch(`/api/page?n=${n}&s=${s}&v=${key}`, { signal: ctl.signal }).then((r) => { if (!r.ok) throw new Error('page'); return r.blob(); }).then(async (b) => {
      const u = URL.createObjectURL(b), nu = new Image();
      nu.src = u; await nu.decode().catch(() => {});
      if (el.dataset.key !== key || !el.isConnected) { URL.revokeObjectURL(u); return; }
      const img = el.querySelector('img'), old = img.src; img.src = u;
      if (old.startsWith('blob:')) setTimeout(() => URL.revokeObjectURL(old), 4000);
    }).catch(() => { if (el.dataset.key === key) el.dataset.key = ''; });
  }
  if (st.tool === 'edit') loadSpans(n);
  if (st.tool === 'img') loadImages(n);
  return p;
}

let rvT = 0;
function renderVisible() {
  cancelAnimationFrame(rvT);
  rvT = requestAnimationFrame(() => {
    const vr = viewer.getBoundingClientRect();
    const margin = vr.height;
    st.pageEls.forEach((el, n) => {
      const r = el.getBoundingClientRect();
      if (r.bottom > vr.top - margin && r.top < vr.bottom + margin) renderPage(n);
    });
    trackCurrent(); paintRulers();
  });
}

function trackCurrent() {
  const vr = viewer.getBoundingClientRect();
  const mid = vr.top + vr.height * 0.35;
  let cur = 0;
  st.pageEls.forEach((el, n) => { if (el.getBoundingClientRect().top <= mid) cur = n; });
  if (cur !== st.cur) {
    st.cur = cur;
    document.querySelectorAll('.thumb').forEach((t, i) => t.classList.toggle('cur', i === cur));
  }
  updatePageInfo();
}

function updatePageInfo() {
  const i = st.info;
  $('#pageInfo').textContent = i && i.open ? `${st.cur + 1} из ${i.pages.length}` : '';
}

function pageKey(n) { return `${st.info.doc_id}-${st.info.struct}-${st.info.pv[n]}`; }

/* ------------------------------------------------------- миниатюры ---- */
function buildThumbs() {
  const box = $('#thumbs'); box.innerHTML = '';
  st.info.pages.forEach((_, n) => {
    const t = document.createElement('div'); t.className = 'thumb' + (n === 0 ? ' cur' : '');
    const img = document.createElement('img'); img.loading = 'lazy'; img.alt = ''; img.className = 'timg';
    const [w, h] = st.info.pages[n]; img.style.aspectRatio = `${w} / ${h}`;
    const tb = document.createElement('div'); tb.className = 'tb';
    for (const [op, label, title] of [['rotate', 'rotate', 'Повернуть'], ['up', 'up', 'Выше'], ['down', 'dn', 'Ниже'], ['delete', 'trash', 'Удалить страницу']]) {
      const b = document.createElement('button'); b.innerHTML = `<svg class="ic"><use href="#i-${label}"/></svg>`; b.title = title;
      if (op === 'delete') b.className = 'del';
      b.addEventListener('click', (e) => { e.stopPropagation(); pageOp(op, n); });
      tb.append(b);
    }
    t.append(img, tb, document.createTextNode(n + 1));
    t.addEventListener('click', () => st.pageEls[n].scrollIntoView({ block: 'start', behavior: 'smooth' }));
    thumbDrag(t, n);
    box.append(t);
    refreshThumb(n);
  });
  const add = document.createElement('button'); add.className = 'addblank'; add.textContent = '+ страница';
  add.title = 'Добавить пустую страницу в конец';
  add.addEventListener('click', () => pageOp('blank', st.info.pages.length - 1));
  box.append(add);
  st.cur = Math.min(st.cur, st.info.pages.length - 1);
  document.querySelectorAll('.thumb').forEach((t, i) => t.classList.toggle('cur', i === st.cur));
}
function refreshThumb(n) {
  const t = $('#thumbs').children[n]; if (!t) return;
  t.querySelector('.timg').src = `/api/page?n=${n}&s=0.3&v=${pageKey(n)}`;
}

/* -------------------------------------------------------- строки ---- */
async function loadSpans(n) {
  const el = st.pageEls[n];
  const key = pageKey(n);
  const dkey = key + '@' + st.zoom;
  if (el.dataset.skey === dkey) return;
  el.dataset.skey = dkey;
  let s = st.spans[n];
  if (!s || s.key !== key) {
    try { const j = await api(`spans?n=${n}`); s = st.spans[n] = { key, list: j.spans, scan: j.scan }; if (j.scan) wantScan(n); }
    catch (e) { el.dataset.skey = ''; return; }
  }
  if (el.dataset.skey !== dkey) return;
  drawSpans(n);
}

function drawSpans(n) {
  const layer = st.pageEls[n].querySelector('.layer');
  layer.querySelectorAll('.span').forEach((x) => x.remove());
  const k = K();
  for (const sp of st.spans[n].list) {
    const d = document.createElement('div');
    d.className = 'span' + (sp.editable ? '' : ' ro') + (sp.scan ? ' scanline' : '');
    const [x0, y0, x1, y1] = sp.bbox;
    Object.assign(d.style, { left: (x0 * k - 1) + 'px', top: (y0 * k - 1) + 'px', width: ((x1 - x0) * k + 2) + 'px', height: ((y1 - y0) * k + 2) + 'px' });
    if (!sp.editable) d.title = 'Повёрнутый текст пока нельзя править';
    d.addEventListener('pointerdown', (e) => {
      if (st.tool !== 'edit') return;
      e.stopPropagation(); e.preventDefault();
      if (sp.editable) spanDown(e, n, sp);
    });
    d._sp = sp;
    layer.append(d);
  }
}

/* ------------------------------------------------- правка текста ---- */
const measureCtx = document.createElement('canvas').getContext('2d');
function measure(text, font) { measureCtx.font = font; return measureCtx.measureText(text).width; }
function fontCss(id) { const f = st.fonts.find((x) => x.id === id); return f ? f.css : 'Arial, sans-serif'; }
function cssFont(p, k) { return `${p.italic ? 'italic ' : ''}${p.bold ? '700 ' : '400 '}${p.size * k}px ${fontCss(p.family)}`; }

function looksNumeric(t) { return /\d/.test(t) && /^[\s\d.,:\-+−–%()₽$€№/]+$/.test(t); }

async function scanStyled(n, sp) {              // шрифт, размер и цвет строки скана подбираются по точкам, один раз
  if (sp.scan && !sp.styled) { const q = await api(`scan_style?n=${n}&line=${sp.line}`); Object.assign(sp, q, { origin: [sp.bbox[0], q.base], styled: true }); }
}

async function startEdit(n, sp) {
  hideTip();
  if (st.editing) {
    if (st.editing.sp === sp) return;
    const ok = await commitEdit();
    if (!ok) return;
  }
  try { await scanStyled(n, sp); } catch (e) { toast(e.message, true); return; }
  const p = {
    family: sp.family, size: sp.size, bold: sp.bold, italic: sp.italic, color: sp.color,
    align: sp.align || (looksNumeric(sp.text) ? 'right' : 'left'), fit: $('#pFit').checked,
  };
  setProps(p);
  const inp = document.createElement('input');
  inp.className = 'editor'; inp.value = sp.text; inp.spellcheck = false;
  const grip = makeGrip(n, sp);
  st.pageEls[n].querySelector('.layer').append(inp, grip);
  st.editing = { n, sp, inp, grip, orig: { ...p } };
  styleEditor();
  inp.addEventListener('keydown', (e) => {
    e.stopPropagation();
    if (e.key === 'Enter') { e.preventDefault(); commitEdit(); }
    else if (e.key === 'Escape') { e.preventDefault(); cancelEdit(); }
  });
  inp.addEventListener('input', styleEditor);
  inp.addEventListener('pointerdown', (e) => e.stopPropagation());
  $('#pOrig').textContent = sp.scan ? 'Это скан. Шрифт подобран по виду букв, неизменённые слова останутся как были.' : `В файле: ${sp.font || 'шрифт без имени'}, ${sp.size} pt`;
  setTimeout(() => { inp.focus(); inp.select(); }, 0);
  markEditing();
  setStatus('Правка строки: Enter — применить, Esc — отмена');
}

function styleEditor() {
  const e = st.editing; if (!e) return;
  const k = K(), p = st.props, sp = e.sp;
  const font = cssFont(p, k);
  e.inp.style.font = font; e.inp.style.color = p.color;
  const [x0, y0, x1, y1] = sp.bbox;
  const [ox, oy] = sp.origin;
  const width = Math.max((x1 - x0) * k + 6, measure(e.inp.value || ' ', font) + 8);
  let left;
  if (p.align === 'right') left = x1 * k - width + 3;
  else if (p.align === 'center') left = ((x0 + x1) / 2) * k - width / 2;
  else left = ox * k - 3;
  const fs = p.size * k;
  const top = Math.min(y0 * k - 1, oy * k - fs * 0.98);
  const bottom = Math.max(y1 * k + 1, oy * k + fs * 0.28);
  Object.assign(e.inp.style, { left: left + 'px', top: top + 'px', width: width + 'px', height: (bottom - top) + 'px', lineHeight: (bottom - top) + 'px' });
  Object.assign(e.grip.style, { left: (left > 34 ? left - 32 : left + width + 6) + 'px', top: (top + bottom) / 2 - 13 + 'px' });
}

async function commitEdit() {
  const e = st.editing; if (!e) return true;
  if (e.saving) return false;
  const p = st.props, text = e.inp.value;
  const changed = text !== e.sp.text || ['family', 'size', 'bold', 'italic', 'color'].some((x) => p[x] !== e.orig[x]);
  if (!changed) { cancelEdit(); return true; }
  e.saving = true; e.inp.readOnly = true;
  try {
    await busy(async () => {
      const j = await api(e.sp.scan ? 'edit_scan' : 'edit_text', {
        page: e.n, origin: e.sp.origin, old: e.sp.text, line: e.sp.line, text,
        family: p.family, size: p.size, bold: p.bold, italic: p.italic, color: p.color, align: p.align, fit: p.fit,
      });
      await applyInfo(j.info);
      flash(e.n, e.sp.bbox);
      toast(j.msg);
    });
  } catch (err) {
    toast(err.message, true);
    e.saving = false; e.inp.readOnly = false; e.inp.focus();
    return false;
  }
  e.inp.remove(); e.grip.remove();
  if (st.editing === e) st.editing = null;
  $('#pOrig').textContent = '';
  markEditing();
  return true;
}

function cancelEdit() {
  const e = st.editing; if (!e) return;
  e.inp.remove(); e.grip.remove(); st.editing = null; $('#pOrig').textContent = '';
  markEditing();
  setStatus('Готово');
}

function markEditing() { document.body.classList.toggle('scan-edit', !!(st.editing && st.editing.sp.scan)); document.body.classList.toggle('is-editing', !!(st.editing || st.adding)); }

/* ------------------------------------------------ новый текст ---- */
function startAdd(n, x, y) {
  const ta = document.createElement('textarea');
  ta.className = 'editor'; ta.rows = 1; ta.spellcheck = false; ta.placeholder = 'Текст…';
  st.pageEls[n].querySelector('.layer').append(ta);
  st.adding = { n, x, y, ta };
  styleAdder();
  ta.addEventListener('keydown', (e) => {
    e.stopPropagation();
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); commitAdd(); }
    else if (e.key === 'Escape') { e.preventDefault(); cancelAdd(); }
  });
  ta.addEventListener('input', styleAdder);
  ta.addEventListener('pointerdown', (e) => e.stopPropagation());
  setTimeout(() => ta.focus(), 0);
  markEditing();
  setStatus('Новый текст: Enter — поставить, Shift+Enter — новая строка, Esc — отмена');
}

function styleAdder() {
  const a = st.adding; if (!a) return;
  const k = K(), p = st.props, font = cssFont(p, k);
  const lines = (a.ta.value || 'Текст…').split('\n');
  const w = Math.max(...lines.map((l) => measure(l || ' ', font))) + 14;
  Object.assign(a.ta.style, {
    font, color: p.color, lineHeight: '1.2', left: (a.x * k) + 'px', top: (a.y * k) + 'px',
    width: w + 'px', height: (lines.length * p.size * k * 1.2 + 4) + 'px',
  });
}

async function commitAdd() {
  const a = st.adding; if (!a) return true;
  const text = a.ta.value;
  if (!text.trim()) { cancelAdd(); return true; }
  const p = st.props;
  try {
    await busy(async () => {
      const j = await api('add_text', { page: a.n, x: a.x + 1 / K(), y: a.y + p.size * 0.1, text, family: p.family, size: p.size, bold: p.bold, italic: p.italic, color: p.color });
      await applyInfo(j.info);
      toast(j.msg);
    });
  } catch (err) { toast(err.message, true); a.ta.focus(); return false; }
  a.ta.remove(); if (st.adding === a) st.adding = null;
  markEditing();
  return true;
}
function cancelAdd() { const a = st.adding; if (!a) return; a.ta.remove(); st.adding = null; markEditing(); setStatus('Готово'); }

/* --------------------------------------------- подписи и печати ---- */
async function loadSigs() {
  try { st.sigs = await api('sigs'); } catch (_) { st.sigs = []; }
  drawSigs();
}
function drawSigs() {
  const box = $('#sigList'); box.innerHTML = '';
  if (!st.sigs.length) { box.innerHTML = '<div class="empty">Пока пусто. Добавьте фото подписи или печати.</div>'; return; }
  for (const s of st.sigs) {
    const d = document.createElement('div'); d.className = 'sig' + (s.id === st.sigSel ? ' on' : '');
    d.title = s.name;
    const img = document.createElement('img'); img.src = `/api/sig?id=${s.id}`; img.alt = s.name;
    const kd = document.createElement('span'); kd.className = 'k'; kd.textContent = s.kind === 'stamp' ? 'печать' : s.kind === 'photo' ? 'фото' : 'подпись';
    const x = document.createElement('button'); x.className = 'x'; x.textContent = '✕'; x.title = 'Убрать из списка';
    x.addEventListener('click', async (e) => {
      e.stopPropagation();
      if (!confirm('Убрать эту картинку из списка?')) return;
      await safe(async () => { await api('sig_remove', { id: s.id }); if (st.sigSel === s.id) st.sigSel = null; await loadSigs(); });
    });
    d.addEventListener('click', () => {
      st.sigSel = st.sigSel === s.id ? null : s.id;
      $('#pOpacity').value = s.kind === 'stamp' ? 90 : 100;
      drawSigs();
      if (st.sigSel) setStatus('Теперь щёлкните на странице, где поставить');
    });
    d.append(img, kd, x); box.append(d);
  }
}
async function addSig(kind) {
  await safe(async () => {
    const j = await api('sig_add', { kind });
    if (j.cancel) return;
    await loadSigs();
    st.sigSel = j.sig.id; drawSigs();
    toast(kind === 'photo' ? 'Картинка добавлена. Щёлкните на странице, где поставить.' : 'Добавлено. Белый фон убран. Щёлкните на странице, где поставить.');
  });
}

function createPlacer(n, x, y) {
  const s = st.sigs.find((q) => q.id === st.sigSel); if (!s) return;
  removePlacer();
  const ratio = s.h / s.w;
  let w = s.kind === 'stamp' ? 115 : 130, h = w * ratio;
  if (h > 110) { h = 110; w = h / ratio; }
  const [pw, ph] = st.info.pages[n];
  const el = document.createElement('div'); el.className = 'placer';
  const img = document.createElement('img'); img.src = `/api/sig?id=${s.id}`;
  const hd = document.createElement('div'); hd.className = 'h';
  const bar = document.createElement('div'); bar.className = 'pbar';
  const ok = document.createElement('button'); ok.className = 'ok'; ok.textContent = '✓ Поставить';
  const no = document.createElement('button'); no.textContent = '✕';
  bar.append(ok, no); el.append(img, hd, bar);
  st.pageEls[n].querySelector('.layer').append(el);
  const pl = st.placer = { n, el, img, s, ratio, w, h, x: clamp(x - w / 2, 0, pw - w), y: clamp(y - h / 2, 0, ph - h) };
  posPlacer();
  ok.addEventListener('pointerdown', (e) => e.stopPropagation());
  no.addEventListener('pointerdown', (e) => e.stopPropagation());
  ok.addEventListener('click', confirmPlacer);
  no.addEventListener('click', removePlacer);
  const drag = (mode) => (e) => {
    e.stopPropagation(); e.preventDefault();
    const sx = e.clientX, sy = e.clientY, ox = pl.x, oy = pl.y, ow = pl.w;
    const move = (ev) => {
      const dx = (ev.clientX - sx) / K(), dy = (ev.clientY - sy) / K();
      if (mode === 'move') { pl.x = clamp(ox + dx, -pl.w * 0.5, pw - pl.w * 0.5); pl.y = clamp(oy + dy, -pl.h * 0.5, ph - pl.h * 0.5); }
      else { pl.w = clamp(ow + Math.max(dx, dy / pl.ratio), 12, pw); pl.h = pl.w * pl.ratio; }
      posPlacer();
    };
    const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
  };
  el.addEventListener('pointerdown', drag('move'));
  hd.addEventListener('pointerdown', drag('size'));
  applyOpacity();
  setStatus('Двигайте мышкой, тяните за уголок. Enter — поставить, Esc — отмена');
}
function applyOpacity() { if (st.placer) st.placer.img.style.opacity = $('#pOpacity').value / 100; }
function posPlacer() {
  const pl = st.placer; if (!pl) return;
  const k = K();
  Object.assign(pl.el.style, { left: pl.x * k + 'px', top: pl.y * k + 'px', width: pl.w * k + 'px', height: pl.h * k + 'px' });
}
async function confirmPlacer() {
  const pl = st.placer; if (!pl) return;
  await safe(async () => {
    await pressStamp(pl);
    const j = await api('add_image', { page: pl.n, rect: [pl.x, pl.y, pl.x + pl.w, pl.y + pl.h], sig: pl.s.id, opacity: $('#pOpacity').value / 100 });
    await applyInfo(j.info);
    removePlacer();
    toast(j.msg);
  });
}
function removePlacer() { if (st.placer) { st.placer.el.remove(); st.placer = null; } }

/* ------------------------------------------------- щелчок по листу ---- */
function onLayerDown(e, n) {
  if (e.button !== 0) return;
  const r = st.pageEls[n].getBoundingClientRect();
  const x = (e.clientX - r.left) / K(), y = (e.clientY - r.top) / K();
  if (st.tool === 'edit') {
    if (st.editing) { commitEdit(); return; }
    clearSel();
    const sp = st.spans[n];
    if (st.pageEls[n].classList.contains('reading') || (sp && sp.scan && ocrBusy)) toast('Ещё читаю текст на этом листе. Через несколько секунд строки можно будет править.');
    else if (sp && !sp.list.length && !sp.scan && !ocrBusy) {
      toast('На этой странице текст не нашёлся. Заменить надпись можно так: «Стереть», включите «вписать новый текст» и обведите надпись.', false);
    }
    return;
  }
  if (st.tool === 'img') { selectImg(null); return; }
  e.preventDefault();
  if (st.tool === 'erase') { startErase(e, n, x, y); return; }
  if (st.tool === 'add') {
    if (st.adding) { commitAdd(); return; }
    startAdd(n, x, y);
  } else if (st.tool === 'sign') {
    if (!st.sigSel) { toast('Сначала выберите подпись или печать справа (или добавьте новую).'); return; }
    if (st.placer) { st.placer.x = x - st.placer.w / 2; st.placer.y = y - st.placer.h / 2; if (st.placer.n !== n) createPlacer(n, x, y); else posPlacer(); return; }
    createPlacer(n, x, y);
  }
}

/* ------------------------------------------------- свойства текста ---- */
function setProps(p) {
  Object.assign(st.props, p);
  const q = st.props;
  $('#pFamily').value = q.family; $('#pSize').value = Math.round(q.size * 10) / 10; $('#pColor').value = q.color;
  $('#pBold').classList.toggle('on', q.bold); $('#pItalic').classList.toggle('on', q.italic);
  document.querySelectorAll('#pAlign button').forEach((b) => b.classList.toggle('on', b.dataset.a === q.align));
  $('#pFit').checked = q.fit;
}
function propsChanged(p) {
  setProps(p); styleEditor(); styleAdder();
  const f = st.editing ? st.editing.inp : st.adding ? st.adding.ta : null;
  if (f) f.focus();
}

/* Буквы, которых нет на русской клавиатуре. С Shift большая; в слове из больших букв тоже большая. */
function typeLetter(ch, big) {
  const f = st.editing ? st.editing.inp : st.adding ? st.adding.ta : null; if (!f) return;
  const a = f.selectionStart, w = (f.value.slice(0, a).match(/\p{L}+$/u) || [''])[0];
  const caps = w.length > 1 && w === w.toUpperCase();
  f.setRangeText(big || caps ? ch.toUpperCase() : ch, a, f.selectionEnd, 'end');
  f.dispatchEvent(new Event('input')); f.focus();
}

/* ------------------------------------------------------ инструменты ---- */
const HINTS = {
  edit: ['Править текст', 'Щёлкните по строке, чтобы исправить. Потяните, чтобы сдвинуть.'],
  add: ['Добавить текст', 'Щёлкните на листе, где нужен текст, напечатайте и нажмите Enter. Новая строка: Shift+Enter.'],
  img: ['Картинки', 'Герб, логотип, фото или поставленная подпись. Удалённое возвращает Ctrl+Z.'],
  erase: ['Стереть', 'Обведите мышкой то, что нужно убрать: надпись, пятно, кусок скана.'],
  sign: ['Подпись и печать', 'Выберите оттиск и щёлкните на листе. Размер меняется за уголок, Enter ставит.'],
};
async function setTool(t) {
  if (st.editing && !(await commitEdit())) return;
  if (st.adding && !(await commitAdd())) return;
  removePlacer(); clearSel();
  st.tool = t;
  document.body.classList.remove('t-edit', 't-add', 't-sign', 't-img', 't-erase');
  selectImg(null);
  document.body.classList.add('t-' + t);
  document.querySelectorAll('.tool').forEach((b) => b.classList.toggle('active', b.dataset.tool === t));
  slideDock();
  if (t !== 'edit' && rev.on) closeReview();
  $('#hintTitle').textContent = HINTS[t][0]; $('#hintText').textContent = HINTS[t][1];
  if ((t === 'edit' || t === 'img') && st.info && st.info.open) renderVisible();
  setStatus('Готово');
}

/* ----------------------------------------------------------- масштаб ---- */
function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
function setZoom(z, keepFit, at) {
  if (!keepFit) st.fit = false;
  const old = st.zoom;
  st.zoom = clamp(Math.round(z * 100) / 100, 0.25, 6);
  if (st.zoom === old && st.pageEls.length && !keepFit) return;
  const ax = at ? at[0] : 0, ay = at ? at[1] : 0;      // точка под курсором остаётся на месте
  const pel = at && st.pageEls.find((el) => { const q = el.getBoundingClientRect(); return ay >= q.top - 13 && ay <= q.bottom + 13; }), pr = pel && pel.getBoundingClientRect();
  const fx = pr && (ax - pr.left) / pr.width, fy = pr && (ay - pr.top) / pr.height;
  const rel = viewer.scrollHeight ? (viewer.scrollTop + viewer.clientHeight / 2) / viewer.scrollHeight : 0;
  const sel = $('#zoomSel');
  sel.value = st.fit ? 'fit' : String(st.zoom);
  if (sel.value !== (st.fit ? 'fit' : String(st.zoom))) {
    let o = sel.querySelector('option.custom');
    if (!o) { o = document.createElement('option'); o.className = 'custom'; sel.prepend(o); }
    o.value = String(st.zoom); o.textContent = Math.round(st.zoom * 100) + ' %'; sel.value = o.value;
  }
  if (st.info && st.info.open) {
    layoutPages(); zoomSettle();
    if (pel) { const q = pel.getBoundingClientRect(); viewer.scrollTop += q.top + fy * q.height - ay; viewer.scrollLeft += q.left + fx * q.width - ax; }
    else viewer.scrollTop = rel * viewer.scrollHeight - viewer.clientHeight / 2;
  }
  updatePageInfo();
}
function fitWidth() {
  st.fit = true;
  if (!st.info || !st.info.open) return;
  const maxW = Math.max(...st.info.pages.map((p) => p[0]));
  const cs = getComputedStyle(viewer);
  setZoom((viewer.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight) - 40) / (maxW * PT), true);
}
const STEPS = [0.25, 0.33, 0.5, 0.67, 0.75, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4, 5, 6];
function zoomStep(dir) {
  const z = st.zoom;
  const next = dir > 0 ? STEPS.find((s) => s > z + 0.001) : [...STEPS].reverse().find((s) => s < z - 0.001);
  if (next) setZoom(next);
}

/* ----------------------------------------------------- картинки ---- */
async function loadImages(n) {
  const el = st.pageEls[n];
  const key = pageKey(n) + '@' + st.zoom;
  if (el.dataset.ikey === key) return;
  el.dataset.ikey = key;
  let j;
  try { j = await api(`images?n=${n}`); } catch (_) { el.dataset.ikey = ''; return; }
  if (el.dataset.ikey !== key) return;
  const layer = el.querySelector('.layer');
  layer.querySelectorAll('.imgbox').forEach((x) => x.remove());
  const k = K();
  for (const im of j.images) {
    const d = document.createElement('div');
    d.className = 'imgbox' + (im.full ? ' full' : '');
    const [x0, y0, x1, y1] = im.bbox;
    Object.assign(d.style, { left: x0 * k + 'px', top: y0 * k + 'px', width: (x1 - x0) * k + 'px', height: (y1 - y0) * k + 'px' });
    d.title = 'Щёлкните, чтобы выделить';
    d.addEventListener('pointerdown', (e) => { e.stopPropagation(); e.preventDefault(); selectImg({ n, bbox: im.bbox, el: d, im }); });
    layer.append(d);
  }
  if (!j.images.some((i) => !i.full) && st.tool === 'img' && n === st.cur) {
    $('#imgInfo').textContent = j.images.length ? 'На этой странице только картинка во весь лист (скан). Её части стирайте инструментом «Стереть».' : 'На этой странице нет картинок.';
  }
}
function selectImg(sel) {
  if (st.imgSel && st.imgSel.el) st.imgSel.el.classList.remove('on');
  st.imgSel = sel;
  if (sel) {
    sel.el.classList.add('on');
    const [x0, y0, x1, y1] = sel.bbox;
    $('#imgInfo').textContent = `Выделена картинка ${Math.round((x1 - x0) / 72 * 25.4)}×${Math.round((y1 - y0) / 72 * 25.4)} мм на странице ${sel.n + 1}.`;
  } else {
    $('#imgInfo').textContent = 'Щёлкните по картинке на странице, чтобы выделить её.';
  }
  $('#bDelImg').disabled = !sel;
}
async function deleteImg() {
  const s = st.imgSel; if (!s) return;
  await safe(async () => {
    const j = await api('delete_image', { page: s.n, bbox: s.bbox });
    selectImg(null);
    await applyInfo(j.info);
    toast(j.msg);
  });
}

/* ----------------------------------------------------- стирание ---- */
function startErase(e, n, x, y) {
  const layer = st.pageEls[n].querySelector('.layer');
  const box = document.createElement('div'); box.className = 'erasebox'; layer.append(box);
  const [pw, ph] = st.info.pages[n];
  let x2 = x, y2 = y;
  const draw = () => {
    const k = K();
    Object.assign(box.style, { left: Math.min(x, x2) * k + 'px', top: Math.min(y, y2) * k + 'px', width: Math.abs(x2 - x) * k + 'px', height: Math.abs(y2 - y) * k + 'px' });
  };
  draw();
  const r0 = layer.getBoundingClientRect();
  const move = (ev) => { x2 = clamp((ev.clientX - r0.left) / K(), 0, pw); y2 = clamp((ev.clientY - r0.top) / K(), 0, ph); draw(); };
  const up = async () => {
    window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up);
    const rect = [Math.min(x, x2), Math.min(y, y2), Math.max(x, x2), Math.max(y, y2)];
    if (rect[2] - rect[0] < 3 || rect[3] - rect[1] < 3) { box.remove(); setStatus('Зажмите мышку и обведите область'); return; }
    await safe(async () => {
      const j = await api('erase', { page: n, rect, fill: $('#eFill').checked });
      await applyInfo(j.info);
      toast(j.msg);
      if ($('#eWrite').checked) {
        box.remove();
        const text = await askPassword('Этот текст встанет точно на место стёртого (по высоте и ширине).', { title: 'Новая надпись', type: 'text', placeholder: 'Например: САДБАРГ', ok: 'Вписать' });
        if (text && text.trim()) {
          const p = st.props;
          const j2 = await api('fit_text', { page: n, rect: j.rect, text, family: p.family, bold: p.bold, italic: p.italic, color: $('#eSameColor').checked ? j.ink : p.color });
          await applyInfo(j2.info);
          toast(j2.msg);
        }
      }
    });
    box.remove();
  };
  window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
}

/* --------------------------------------------------------- поиск ---- */
function openFind() {
  if (!st.info || !st.info.open) return;
  $('#findbar').classList.add('show');
  const i = $('#findInput'); i.focus(); i.select();
}
function closeFind() {
  $('#findbar').classList.remove('show');
  st.hits = []; st.hitQ = ''; drawHits(); $('#findCount').textContent = '';
}
async function runFind(dir) {
  const q = $('#findInput').value.trim();
  if (!q) { closeFind(); $('#findbar').classList.add('show'); return; }
  if (q !== st.hitQ) {
    try { st.hits = (await api('search?q=' + encodeURIComponent(q))).hits; } catch (e) { toast(e.message, true); return; }
    st.hitQ = q; st.hitIdx = -1;
  }
  if (!st.hits.length) { $('#findCount').textContent = 'не найдено'; drawHits(); return; }
  st.hitIdx = (st.hitIdx + (dir || 1) + st.hits.length) % st.hits.length;
  $('#findCount').textContent = `${st.hitIdx + 1} из ${st.hits.length}${st.hits.length >= 600 ? '+' : ''}`;
  drawHits();
  const h = st.hits[st.hitIdx], el = st.pageEls[h.page];
  if (el) {
    const vr = viewer.getBoundingClientRect(), r = el.getBoundingClientRect();
    viewer.scrollTop += r.top - vr.top + h.bbox[1] * K() - vr.height * 0.35;
    viewer.scrollLeft += r.left - vr.left + h.bbox[0] * K() - vr.width * 0.4;
  }
}
function drawHits() {
  document.querySelectorAll('.hit').forEach((x) => x.remove());
  if (!st.hits || !st.hits.length) return;
  const k = K();
  st.hits.forEach((h, i) => {
    const el = st.pageEls[h.page]; if (!el) return;
    const d = document.createElement('div'); d.className = 'hit' + (i === st.hitIdx ? ' cur' : '');
    const [x0, y0, x1, y1] = h.bbox;
    Object.assign(d.style, { left: x0 * k - 1 + 'px', top: y0 * k - 1 + 'px', width: (x1 - x0) * k + 2 + 'px', height: (y1 - y0) * k + 2 + 'px' });
    el.querySelector('.layer').append(d);
  });
}

/* ------------------------------------------------- пароль, справка ---- */
function askPassword(msg, opt) {
  opt = opt || {};
  return new Promise((resolve) => {
    const m = $('#pwModal'), inp = $('#pwInput');
    m.querySelector('.mhead').firstChild.textContent = opt.title || 'Пароль к файлу';
    inp.type = opt.type || 'password'; inp.placeholder = opt.placeholder || 'Пароль';
    $('#pwOk').textContent = opt.ok || 'Открыть';
    $('#pwMsg').textContent = msg || 'Файл защищён паролем.';
    inp.value = ''; m.classList.add('show'); setTimeout(() => inp.focus(), 30);
    const done = (v) => { m.classList.remove('show'); inp.onkeydown = null; $('#pwOk').onclick = null; m.querySelectorAll('[data-close]').forEach((b) => { b.onclick = null; }); resolve(v); };
    $('#pwOk').onclick = () => done(inp.value);
    inp.onkeydown = (e) => { e.stopPropagation(); if (e.key === 'Enter') done(inp.value); if (e.key === 'Escape') done(null); };
    m.querySelectorAll('[data-close]').forEach((b) => { b.onclick = () => done(null); });
  });
}
async function withPassword(first, retry) {
  let j = await first();
  while (j && j.need_password) {
    const pw = await askPassword(j.msg);
    if (!pw) return { cancel: true };
    j = await retry(pw, j);
  }
  return j;
}
async function openPath(path) {
  if (!askDiscard()) return;
  await safe(async () => {
    setStatus('Открываю…');
    const j = await withPassword(() => api('open_path', { path, force: true }), (pw) => api('open_path', { path, password: pw, force: true }));
    if (j.cancel) { setStatus('Готово'); return; }
    await applyInfo(j.info);
    toast('Открыто: ' + j.info.name + (j.info.protected ? '. Файл был с паролем: сохранённая копия будет без пароля.' : ''));
  });
}

/* -------------------------------------------------------- печать ---- */
async function printDoc() {
  if (!st.info || !st.info.open) return;
  if (st.editing && !(await commitEdit())) return;
  if (st.adding && !(await commitAdd())) return;
  removePlacer();
  setStatus('Готовлю к печати…');
  const old = document.getElementById('printFrame');
  if (old) old.remove();
  const url = '/api/print.pdf?t=' + Date.now();
  const fr = document.createElement('iframe');
  fr.id = 'printFrame';
  Object.assign(fr.style, { position: 'fixed', right: '0', bottom: '0', width: '2px', height: '2px', border: '0', opacity: '0' });
  fr.src = url;
  fr.onload = () => setTimeout(() => {
    try {
      fr.contentWindow.focus();
      fr.contentWindow.print();
      setStatus('Окно печати открыто: выберите принтер и нажмите «Печать»');
    } catch (_) {
      // запасной путь: открыть документ отдельно, там Ctrl+P
      window.open(url, '_blank');
      toast('Документ открыт в отдельном окне. Нажмите там Ctrl+P.');
    }
  }, 700);
  document.body.append(fr);
}

/* ------------------------------------------------------- экспорт ---- */
async function exportDoc(kind) {
  $('#expMenu').classList.remove('show');
  if (!st.info || !st.info.open) return;
  if (st.editing && !(await commitEdit())) return;
  if (st.adding && !(await commitAdd())) return;
  await safe(async () => {
    setStatus(kind === 'docx' ? 'Выберите, куда сохранить. Перевод в Word занимает несколько секунд…' : 'Выберите, куда сохранить…');
    const j = await api('export', { kind, ranges: $('#expPages').value, dpi: parseInt($('#expDpi').value, 10) });
    if (j.cancel) { setStatus('Готово'); return; }
    toast(j.msg);
  });
}

/* ------------------------------------------------------ страницы ---- */
async function pageOp(op, n) {
  if (!st.info || !st.info.open) return;
  if (op === 'delete' && !confirm(`Удалить страницу ${n + 1}? Вернуть можно через «Отменить» (Ctrl+Z).`)) return;
  if (st.editing && !(await commitEdit())) return;
  if (st.adding && !(await commitAdd())) return;
  removePlacer();
  await safe(async () => {
    if (op === 'insert') setStatus('Выберите PDF или картинку для вставки…');
    const j = await api('page_op', { op, page: n });
    if (j.cancel) { setStatus('Готово'); return; }
    await applyInfo(j.info, j.focus);
    toast(j.msg);
  });
}
async function extractPages() {
  if (!st.info || !st.info.open) return;
  const N = st.info.pages.length;
  const r = prompt(`Какие страницы сохранить отдельным файлом? Всего страниц: ${N}.
Примеры: 2   или   1-3   или   1, 4-6`, String(st.cur + 1));
  if (!r) return;
  await safe(async () => {
    setStatus('Выберите, куда сохранить…');
    const j = await api('extract', { ranges: r });
    if (j.cancel) { setStatus('Готово'); return; }
    toast(j.msg);
  });
}

/* --------------------------------------------------------- файлы ---- */
function dropAll() { clearSel(); cancelEdit(); cancelAdd(); removePlacer(); }
function askDiscard() { return !(st.info && st.info.dirty) || confirm('Есть несохранённые изменения. Продолжить без сохранения?'); }

async function openDialog() {
  if (!askDiscard()) return;
  await safe(async () => {
    setStatus('Выберите файл в окне… (Word и Excel открываются несколько секунд)');
    const j = await withPassword(() => api('open_dialog', { force: true }), (pw, prev) => api('open_path', { path: prev.path, password: pw, force: true }));
    if (j.cancel) { setStatus('Готово'); return; }
    await applyInfo(j.info);
    toast('Открыто: ' + j.info.name + (j.info.protected ? '. Файл был с паролем: сохранённая копия будет без пароля.' : ''));
  });
}
async function openUpload(file) {
  if (!askDiscard()) return;
  await safe(async () => {
    const send = async (pw) => {
      const h = { 'X-Filename': encodeURIComponent(file.name), 'X-Force': '1' };
      if (pw) h['X-Password'] = encodeURIComponent(pw);
      const r = await fetch('/api/open_upload', { method: 'POST', headers: h, body: file });
      const j = await r.json();
      if (!r.ok || j.error) throw new Error(j.error || 'Не удалось открыть');
      return j;
    };
    const j = await withPassword(() => send(null), (pw) => send(pw));
    if (j.cancel) { setStatus('Готово'); return; }
    await applyInfo(j.info);
    toast('Открыто: ' + j.info.name);
  });
}
async function save(as) {
  if (!st.info || !st.info.open) return;
  if (st.editing && !(await commitEdit())) return;
  if (st.adding && !(await commitAdd())) return;
  await safe(async () => {
    if (as) setStatus('Выберите, куда сохранить…');
    const j = await api('save', { as });
    if (j.cancel) { setStatus('Готово'); return; }
    await applyInfo(j.info);
    toast(j.msg);
  });
}
async function doUndo(redo) {
  if (st.adding) cancelAdd();
  if (st.editing) cancelEdit();
  removePlacer();
  await safe(async () => {
    const j = await api(redo ? 'redo' : 'undo', {});
    await applyInfo(j.info);
    setStatus(redo ? 'Повторено' : 'Отменено');
  });
}

/* ------------------------------------------------------- события ---- */
function bind() {
  $('#bOpen').onclick = openDialog; $('#bOpenBig').onclick = openDialog;
  $('#bSave').onclick = () => save(false); $('#bSaveAs').onclick = () => save(true);
  $('#bUndo').onclick = () => doUndo(false); $('#bRedo').onclick = () => doUndo(true);
  document.querySelectorAll('.tool').forEach((b) => { b.onclick = () => setTool(b.dataset.tool); });
  $('#bZoomIn').onclick = () => zoomStep(1); $('#bZoomOut').onclick = () => zoomStep(-1);
  $('#zoomSel').onchange = (e) => { if (e.target.value === 'fit') fitWidth(); else setZoom(parseFloat(e.target.value)); };
  $('#bApply').onclick = () => (st.editing ? commitEdit() : st.adding ? commitAdd() : null);
  $('#bCancel').onclick = () => { cancelEdit(); cancelAdd(); };
  $('#bAddSign').onclick = () => addSig('sign'); $('#bAddStamp').onclick = () => addSig('stamp');
  $('#pOpacity').oninput = applyOpacity;
  $('#bRotate').onclick = () => pageOp('rotate', st.cur);
  $('#bInsert').onclick = () => pageOp('insert', st.cur);
  $('#bExtract').onclick = extractPages;
  $('#bExport').onclick = (e) => { e.stopPropagation(); if (st.info && st.info.open) $('#expMenu').classList.toggle('show'); };
  $('#expMenu').addEventListener('click', (e) => e.stopPropagation());
  document.querySelectorAll('#expMenu button[data-k]').forEach((b) => { b.onclick = () => exportDoc(b.dataset.k); });
  document.addEventListener('click', () => $('#expMenu').classList.remove('show'));
  $('#bDelImg').onclick = deleteImg;
  for (const b of document.querySelectorAll('#pLetters button')) { b.onpointerdown = (e) => e.preventDefault(); b.onclick = (e) => typeLetter(b.textContent, e.shiftKey); }
  $('#eWrite').onchange = (e) => document.body.classList.toggle('e-write', e.target.checked);
  $('#bPrint').onclick = printDoc;
  $('#bFind').onclick = openFind;
  $('#findNext').onclick = () => runFind(1);
  $('#findPrev').onclick = () => runFind(-1);
  $('#findClose').onclick = closeFind;
  $('#findInput').addEventListener('keydown', (e) => {
    e.stopPropagation();
    if (e.key === 'Enter') { e.preventDefault(); runFind(e.shiftKey ? -1 : 1); }
    else if (e.key === 'Escape') closeFind();
  });
  $('#bHelp').onclick = () => { $('#toast').classList.remove('show'); $('#helpModal').classList.add('show'); };
  $('#helpModal').addEventListener('click', (e) => { if (e.target.id === 'helpModal' || e.target.hasAttribute('data-close')) $('#helpModal').classList.remove('show'); });
  $('#bAddPhoto').onclick = () => addSig('photo');

  $('#pFamily').onchange = (e) => propsChanged({ family: e.target.value });
  $('#pSize').oninput = (e) => { const v = parseFloat(e.target.value); if (v > 0) { st.props.size = v; styleEditor(); styleAdder(); } };
  $('#pColor').oninput = (e) => propsChanged({ color: e.target.value });
  $('#pBold').onclick = () => propsChanged({ bold: !st.props.bold });
  $('#pItalic').onclick = () => propsChanged({ italic: !st.props.italic });
  $('#pFit').onchange = (e) => propsChanged({ fit: e.target.checked });
  document.querySelectorAll('#pAlign button').forEach((b) => { b.onclick = () => propsChanged({ align: b.dataset.a }); });
  $('#panel').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && e.target.tagName !== 'BUTTON') { e.preventDefault(); if (st.editing) commitEdit(); else if (st.adding) commitAdd(); }
    if (e.key === 'Escape') { cancelEdit(); cancelAdd(); }
  });

  viewer.addEventListener('scroll', renderVisible, { passive: true });
  window.addEventListener('resize', () => { if (st.fit) fitWidth(); else renderVisible(); });
  viewer.addEventListener('wheel', (e) => {
    if (!e.ctrlKey) return;
    e.preventDefault();
    setZoom(st.zoom * (e.deltaY < 0 ? 1.1 : 1 / 1.1), false, [e.clientX, e.clientY]);
  }, { passive: false });

  window.addEventListener('keydown', (e) => {
    const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement && document.activeElement.tagName);
    const c = e.ctrlKey || e.metaKey, key = e.key.toLowerCase();
    if (c && (key === 'o' || key === 'щ')) { e.preventDefault(); openDialog(); }
    else if (c && (key === 'p' || key === 'з')) { e.preventDefault(); printDoc(); }
    else if (c && (key === 'f' || key === 'а')) { e.preventDefault(); openFind(); }
    else if (c && (key === 's' || key === 'ы')) { e.preventDefault(); save(e.shiftKey); }
    else if (c && ['=', '+'].includes(e.key)) { e.preventDefault(); zoomStep(1); }
    else if (c && e.key === '-') { e.preventDefault(); zoomStep(-1); }
    else if (c && e.key === '0') { e.preventDefault(); setZoom(1); }
    else if (typing || $('#scan').classList.contains('show')) return;
    else if (moveKeys(e)) return;
    else if (c && (key === 'z' || key === 'я')) { e.preventDefault(); doUndo(e.shiftKey); }
    else if (c && (key === 'y' || key === 'н')) { e.preventDefault(); doUndo(true); }
    else if (st.placer && e.key === 'Enter') { e.preventDefault(); confirmPlacer(); }
    else if (st.imgSel && (e.key === 'Delete' || e.key === 'Backspace')) { e.preventDefault(); deleteImg(); }
    else if (e.key === 'Escape') { if (rev.on && !st.editing && !st.sel) closeReview(); removePlacer(); cancelEdit(); cancelAdd(); clearSel(); selectImg(null); $('#expMenu').classList.remove('show'); $('#helpModal').classList.remove('show'); if ($('#findbar').classList.contains('show')) closeFind(); }
    else if (!c && (key === 'c' || key === 'с')) $('#bCheck').click();
    else if (!c && (key === 'e' || key === 'у')) setTool('edit');
    else if (!c && (key === 't' || key === 'е')) setTool('add');
    else if (!c && (key === 'p' || key === 'з')) setTool('sign');
    else if (!c && (key === 'i' || key === 'ш')) setTool('img');
    else if (!c && (key === 'r' || key === 'к')) setTool('erase');
  });

  let dragN = 0;
  window.addEventListener('dragenter', (e) => { e.preventDefault(); dragN++; $('#drop').classList.add('show'); });
  window.addEventListener('dragleave', () => { if (--dragN <= 0) { dragN = 0; $('#drop').classList.remove('show'); } });
  window.addEventListener('dragover', (e) => e.preventDefault());
  window.addEventListener('drop', (e) => {
    e.preventDefault(); dragN = 0; $('#drop').classList.remove('show');
    dropFiles([...e.dataTransfer.files]);
  });

  window.addEventListener('beforeunload', (e) => { if (st.info && st.info.dirty) { e.preventDefault(); e.returnValue = ''; } });
  window.addEventListener('pagehide', () => { try { navigator.sendBeacon('/api/bye', JSON.stringify({ page: PAGE_ID })); } catch (_) { /* пусто */ } });
}

const PAGE_ID = Math.random().toString(36).slice(2);   // по нему сервер отличает закрытое окно от живого
let deadN = 0;
async function ping() {
  try {
    const j = await api('ping', { page: PAGE_ID });
    deadN = 0; $('#deadBar').classList.remove('show');
    if (st.info && j.doc_id !== st.info.doc_id) await applyInfo(await api('state'));
  } catch (_) {
    if (++deadN >= 2) $('#deadBar').classList.add('show');
  }
}

/* ----------------------------------- возврат несохранённой работы ---- */
async function showRecovery() {
  let items = [];
  try { items = await api('recovery'); } catch (_) { return; }
  const box = $('#recList'); box.innerHTML = '';
  if (!items.length) { $('#recModal').classList.remove('show'); return; }
  for (const it of items) {
    const row = document.createElement('div'); row.className = 'recrow';
    const t = document.createElement('div');
    const b = document.createElement('b'); b.textContent = it.name;
    const sm = document.createElement('small');
    sm.textContent = new Date(it.time * 1000).toLocaleString('ru-RU', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }) + (it.folder ? ' · ' + it.folder : '');
    t.append(b, sm);
    const yes = document.createElement('button'); yes.className = 'primary'; yes.textContent = 'Вернуть';
    yes.onclick = async () => {
      if (!askDiscard()) return;
      await safe(async () => {
        const j = await api('recover', { id: it.id, force: true });
        $('#recModal').classList.remove('show');
        await applyInfo(j.info); toast(j.msg);
      });
    };
    const no = document.createElement('button'); no.textContent = 'Не нужно';
    no.onclick = async () => { await safe(() => api('recovery_drop', { id: it.id })); showRecovery(); };
    row.append(t, yes, no); box.append(row);
  }
  $('#recModal').classList.add('show');
}

async function init() {
  bind();
  try { st.fonts = await api('fonts'); } catch (_) { st.fonts = []; }
  $('#pFamily').innerHTML = st.fonts.map((f) => `<option value="${f.id}">${f.name}</option>`).join('');
  setProps({});
  await setTool('edit');
  setZoom(1);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => { slideDock(); drawRulers(); });
  await loadSigs();
  loadRecent();
  await ping();
  setInterval(ping, 15000);
  $('#recModal').addEventListener('click', (e) => { if (e.target.hasAttribute('data-close')) $('#recModal').classList.remove('show'); });
  try {
    const s0 = await api('state');
    await applyInfo(s0);
    if (s0.pending) await openPath(s0.pending);
    showRecovery();
  } catch (e) { toast('Нет связи с программой: ' + e.message, true); }
  const h = location.hash.slice(1);
  if (HINTS[h]) await setTool(h);
  if (h === 'print-test') setTimeout(printDoc, 800);
}
