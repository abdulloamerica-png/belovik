'use strict';
/* «Проверить»: сходятся ли суммы и что изменено против исходного файла. */
const rev = { on: false, data: null, t: 0, cmp: false };

function openReview() {
  if (!st.info || !st.info.open) return;
  rev.on = true; document.body.classList.add('reviewing'); drawRulers();
  runReview();
}
function closeReview() {
  rev.on = false; setCompare(false); document.body.classList.remove('reviewing'); drawRulers();
  document.querySelectorAll('.mark').forEach((m) => m.remove());
}
async function runReview() {
  if (!rev.on) return;
  $('#rvBody').classList.add('wait');
  try {
    rev.data = await api('review');
    if (rev.on) paintReview();
  } catch (e) { toast(e.message, true); }
  $('#rvBody').classList.remove('wait');
}
function reviewSoon() { if (rev.on) { clearTimeout(rev.t); rev.t = setTimeout(runReview, 120); } }

const h = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
const many = (n, a, b, c) => { const d = n % 10, t = n % 100; return n + ' ' + (d === 1 && t !== 11 ? a : d >= 2 && d <= 4 && (t < 12 || t > 14) ? b : c); };

function paintReview() {
  const { ok, bad, changes, scans } = rev.data, box = $('#rvBody'); box.innerHTML = '';
  const pageNote = (it) => (st.info.pages.length > 1 && it.page !== null ? `стр. ${it.page + 1}` : '');
  /* суммы */
  const s1 = h('section'); s1.append(h('h3', '', 'Суммы'));
  if (!ok.length && !bad.length) s1.append(h('p', 'phint', 'Таблицы с ценой и суммой в документе не нашлось.'));
  if (!bad.length && ok.length) s1.append(verdict(true, `Всё сходится: ${many(ok.length, 'проверка', 'проверки', 'проверок')}`));
  if (bad.length) s1.append(verdict(false, bad.length === 1 ? 'Не сходится одно место' : `Не сходится: ${many(bad.length, 'место', 'места', 'мест')}`));
  bad.forEach((it) => {
    const d = h('div', 'rv bad'); d.append(h('b', '', it.text)); const nt = pageNote(it); if (nt) d.append(h('small', '', nt));
    d.onclick = () => goTo(it, d);
    if (it.want && it.cell && it.cell.origin) {
      const b = h('button', 'fix', `Поставить ${it.want}`);
      b.onclick = (e) => { e.stopPropagation(); fixSum(it); };
      d.append(b);
    }
    s1.append(d);
  });
  if (ok.length) {
    const det = h('details'); det.append(h('summary', '', 'Что проверено'));
    ok.forEach((it) => { const d = h('div', 'okrow', it.text); d.onclick = () => goTo(it, d); det.append(d); });
    s1.append(det);
  }
  if (scans.length) s1.append(h('p', 'phint', 'Скан ещё не прочитан на страницах: ' + scans.map((n) => n + 1).join(', ') + '. Пролистайте их, и проверка их учтёт.'));
  /* изменения */
  const s2 = h('section'); s2.append(h('h3', '', 'Что изменено'));
  if (!changes.length) s2.append(h('p', 'phint', 'Документ такой же, каким вы его открыли.'));
  else {
    const c = h('button', 'cmpbtn' + (rev.cmp ? ' on' : ''), rev.cmp ? 'Убрать сравнение' : 'Сравнить с исходным');
    c.onclick = () => { setCompare(!rev.cmp); paintReview(); };
    s2.append(c);
  }
  changes.forEach((it) => {
    const d = h('div', 'rv');
    if (it.old || it.new) {
      if (it.old) d.append(h('del', '', it.old));
      if (it.new) d.append(h('ins', '', it.new));
    }
    d.append(h('small', '', [it.title, pageNote(it)].filter(Boolean).join(', ')));
    d.onclick = () => goTo(it, d);
    s2.append(d);
  });
  box.append(s1, s2);
  drawMarks();
}
function verdict(good, text) {
  const v = h('div', 'verdict ' + (good ? 'good' : 'no'));
  v.innerHTML = `<svg class="ic"><use href="#i-${good ? 'ok' : 'warn'}"/></svg>`; v.append(h('span', '', text));
  return v;
}

function drawMarks() {
  document.querySelectorAll('.mark').forEach((m) => m.remove());
  if (!rev.on || !rev.data) return;
  const k = K();
  const put = (it, cls) => {
    const el = st.pageEls[it.page]; if (!el || !it.bbox) return;
    const m = h('div', 'mark ' + cls), [x0, y0, x1, y1] = it.bbox;
    Object.assign(m.style, { left: (x0 - 2) * k + 'px', top: (y0 - 1.5) * k + 'px', width: (x1 - x0 + 4) * k + 'px', height: (y1 - y0 + 3) * k + 'px' });
    el.append(m); it._m = m;
  };
  rev.data.changes.forEach((it) => put(it, 'chg')); rev.data.bad.forEach((it) => put(it, 'err'));
}
function goTo(it, row) {
  document.querySelectorAll('#rvBody .cur').forEach((x) => x.classList.remove('cur')); if (row) row.classList.add('cur');
  const el = st.pageEls[it.page]; if (!el) return;
  const vr = viewer.getBoundingClientRect(), r = el.getBoundingClientRect(), y = it.bbox ? it.bbox[1] * K() : 0;
  viewer.scrollTo({ top: viewer.scrollTop + r.top - vr.top + y - vr.height * 0.38, behavior: calm.matches ? 'auto' : 'smooth' });
  if (it.bbox) flash(it.page, it.bbox, 'long');
}
async function fixSum(it) {
  const c = it.cell;
  await safe(async () => {
    const j = c.scan ? await api('edit_scan', { page: it.page, line: c.line, text: it.want, align: 'right' })
      : await api('edit_text', { page: it.page, origin: c.origin, old: c.text, text: it.want, align: 'right', fit: true });
    await applyInfo(j.info); flash(it.page, it.bbox); toast(`Поставлено ${it.want} вместо ${c.text}. Вернуть: Ctrl+Z.`);
  });
}

/* шторка «было и стало» поверх листа */
const shown = (c) => c.bbox || c.kind === 'live';      // что можно сравнить: место на листе или весь лист, собранный «Живым сканом»
function setCompare(on, keep) {      // keep: листы перерисованы (масштаб), шторка и место остаются
  rev.cmp = on; document.body.classList.toggle('comparing', on);
  document.querySelectorAll('.was').forEach((w) => w.remove());
  if (!on || !rev.data) return;
  if (!keep) $('#pages').style.setProperty('--cmp', '50%');
  const pages = [...new Set(rev.data.changes.filter(shown).map((c) => c.page))];
  pages.forEach((n) => {
    const el = st.pageEls[n]; if (!el) return;
    const w = h('div', 'was'), im = new Image(), bar = h('div', 'cmpbar');
    const s = Math.min(6, Math.round(K() * (window.devicePixelRatio || 1) * 100) / 100);
    im.src = `/api/page?n=${n}&s=${s}&was=1&v=was-${pageKey(n)}`; im.alt = ''; im.draggable = false;
    bar.append(h('i', 'l', 'Было'), h('i', 'r', 'Стало'));
    bar.addEventListener('pointerdown', (e) => {
      e.preventDefault(); e.stopPropagation();
      const move = (ev) => { const r = el.getBoundingClientRect(); $('#pages').style.setProperty('--cmp', clamp((ev.clientX - r.left) / r.width * 100, 0, 100) + '%'); };
      const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); };
      window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
    });
    w.append(im, bar); el.append(w);
  });
  const first = !keep && rev.data.changes.find(shown); if (first) goTo(first);
}
$('#bCheck').onclick = () => (rev.on ? closeReview() : openReview());
$('#rvClose').onclick = closeReview;
