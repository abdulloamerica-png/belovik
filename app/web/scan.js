'use strict';
/* Сканер: фото документа -> чистый лист. Углы находит программа, человек может поправить мышкой. */

const sc = { list: [], cur: null, corners: [], ver: 0, t: 0 };
const scan = $('#scan');
const photoWord = (n) => (n % 10 === 1 && n % 100 !== 11 ? 'лист' : n % 10 >= 2 && n % 10 <= 4 && !(n % 100 >= 12 && n % 100 <= 14) ? 'листа' : 'листов');

function openScan() {
  scan.classList.add('show');
  paintScan();
}
function closeScan() { scan.classList.remove('show'); }

function paintScan() {
  const has = sc.list.length > 0, docOpen = !!(st.info && st.info.open);
  scan.classList.toggle('has', has);
  $('#scanState').textContent = !has ? 'Фото превращается в чистый лист'
    : `${sc.list.length} ${photoWord(sc.list.length)}. ` + (sc.cur.ready ? 'Это готовая картинка, беру её целиком' : sc.cur.conf ? 'Лист найден, углы можно поправить' : 'Лист не найден, поставьте углы сами');
  $('#scNew').style.display = has && docOpen ? '' : 'none';
  $('#scDone').textContent = docOpen ? 'Добавить в документ' : 'Создать PDF';
  const strip = $('#scStrip'); strip.innerHTML = '';
  sc.list.forEach((s, i) => {
    const b = document.createElement('button');
    b.className = s === sc.cur ? 'on' : ''; b.title = `Лист ${i + 1}: ${s.name}`; b.setAttribute('aria-label', b.title);
    b.style.backgroundImage = `url("/api/scan_photo?id=${s.id}")`;
    b.onclick = () => pickScan(s);
    strip.append(b);
  });
  if (sc.cur) document.querySelectorAll('#scMode button').forEach((b) => b.classList.toggle('on', b.dataset.m === sc.cur.mode));
}

function pickScan(s) {
  sc.cur = s; paintScan();
  if (!s) return;
  const img = $('#phImg');
  img.onload = placeQuad;
  img.src = `/api/scan_photo?id=${s.id}`;
  refreshScan(0);
}

function sizePhoto() {
  const s = sc.cur; if (!s) return;
  const box = $('#scPhoto'), cs = getComputedStyle(box);
  const w = box.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight), h = box.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom);
  const k = Math.min(w / s.w, h / s.h);
  const img = $('#phImg'); img.style.width = s.w * k + 'px'; img.style.height = s.h * k + 'px';
}

/* готовый лист показываем в настоящих пропорциях, целиком */
function sizeResult() {
  if (!sc.res) return;
  const box = $('.scres'), cs = getComputedStyle(box), [w, h] = sc.res;
  const k = Math.min((box.clientWidth - parseFloat(cs.paddingLeft) * 2) / w, (box.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom)) / h);
  Object.assign($('#resImg').style, { width: w * k + 'px', height: h * k + 'px' });
}

function placeQuad() {
  const s = sc.cur; if (!s) return;
  sizePhoto();
  const wrap = $('#phWrap'), img = $('#phImg'), w = img.clientWidth, h = img.clientHeight;
  if (!sc.corners.length) {
    for (let i = 0; i < 4; i++) {
      const c = document.createElement('div'); c.className = 'corner'; c.title = 'Потяните угол листа';
      c.addEventListener('pointerdown', (e) => dragCorner(e, i));
      wrap.append(c); sc.corners.push(c);
    }
  }
  s.quad.forEach(([x, y], i) => { sc.corners[i].style.left = x * w + 'px'; sc.corners[i].style.top = y * h + 'px'; });
  const pts = s.quad.map(([x, y]) => `${x * w},${y * h}`);
  $('#phPoly').setAttribute('points', pts.join(' '));
  $('#phShade').setAttribute('d', `M0 0H${w}V${h}H0Z M${pts.join(' L')}Z`);
}

function dragCorner(e, i) {
  e.preventDefault();
  const s = sc.cur, img = $('#phImg'), r = img.getBoundingClientRect(), lp = $('#loupe');
  const [ox, oy] = s.quad[i], sx = e.clientX, sy = e.clientY;
  const show = () => {                         // лупа: угол виден крупно, палец или курсор не мешает
    const [x, y] = s.quad[i], z = 3;
    lp.style.display = 'block';
    lp.style.backgroundImage = `url("${img.src}")`; lp.style.backgroundSize = `${r.width * z}px ${r.height * z}px`;
    lp.style.backgroundPosition = `${63 - x * r.width * z}px ${63 - y * r.height * z}px`;
    lp.style.left = (x < 0.5 ? x * r.width + 34 : x * r.width - 166) + 'px'; lp.style.top = clamp(y * r.height - 66, 0, r.height - 132) + 'px';
  };
  const move = (ev) => {
    s.quad[i] = [clamp(ox + (ev.clientX - sx) / r.width, 0, 1), clamp(oy + (ev.clientY - sy) / r.height, 0, 1)];
    placeQuad(); show();
  };
  const up = () => {
    window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up);
    lp.style.display = 'none'; s.conf = s.conf || 0.5; setScan({ quad: s.quad });
  };
  show();
  window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
}

async function setScan(change) {
  const s = sc.cur; if (!s) return;
  Object.assign(s, change);
  try { await api('scan_set', { id: s.id, ...change }); } catch (e) { toast(e.message, true); return; }
  paintScan(); placeQuad(); refreshScan(0);
}

function refreshScan(delay) {
  clearTimeout(sc.t);
  sc.t = setTimeout(() => {
    const v = ++sc.ver, s = sc.cur; if (!s) return;
    const box = $('.scres'); box.classList.add('wait');
    const im = new Image();
    im.onload = () => { if (v === sc.ver) { $('#resImg').src = im.src; sc.res = [im.naturalWidth, im.naturalHeight]; sizeResult(); box.classList.remove('wait'); const q = $('#resImg'); q.classList.remove('reveal'); if (sc.seen !== s.id) { sc.seen = s.id; void q.offsetWidth; q.classList.add('reveal'); } } };
    im.onerror = () => { if (v === sc.ver) { box.classList.remove('wait'); toast('Не получилось обработать это фото. Проверьте углы.', true); } };
    im.src = `/api/scan_result?id=${s.id}&v=${v}`;
  }, delay);
}

function takeScans(items, errors) {
  sc.list.push(...items);
  if (errors && errors.length) toast(errors[0], true);
  if (items.length) pickScan(items[0]); else paintScan();
}
async function addScanDialog() {
  await safe(async () => { const j = await api('scan_dialog', {}); takeScans(j.scans, j.errors); });
}
async function addScanFiles(files) {
  openScan();
  await safe(async () => {
    const got = [], bad = [];
    for (const f of files) {
      const r = await fetch('/api/scan_upload', { method: 'POST', headers: { 'X-Filename': encodeURIComponent(f.name) }, body: f });
      const j = await r.json();
      if (r.ok && !j.error) got.push(j); else bad.push(j.error || 'Не удалось прочитать ' + f.name);
    }
    takeScans(got, bad);
  });
}
async function dropScan() {
  const s = sc.cur; if (!s) return;
  const i = sc.list.indexOf(s);
  sc.list.splice(i, 1);
  await safe(() => api('scan_drop', { id: s.id }));
  sc.cur = null;
  if (sc.list.length) pickScan(sc.list[Math.min(i, sc.list.length - 1)]); else paintScan();
}
async function finishScan(asNew) {
  const docOpen = !!(st.info && st.info.open), to = docOpen && !asNew ? 'append' : 'new';
  if (to === 'new' && !askDiscard()) return;
  await safe(async () => {
    const j = await api('scan_finish', { ids: sc.list.map((s) => s.id), to, page: st.cur, force: true });
    sc.list = []; sc.cur = null; closeScan();
    await applyInfo(j.info, j.focus);
    await setTool('edit');                       // дальше работаем в документе: текст листа читается сам
    toast(`${j.msg} Читаю текст, через несколько секунд его можно править.`);
  });
}

/* файлы, которые перетащили в окно */
const IS_IMG = /\.(jpe?g|png|webp|bmp|tiff?|heic|heif)$/i;
function dropFiles(files) {
  if (!files.length) return;
  const imgs = files.filter((f) => IS_IMG.test(f.name));
  if (scan.classList.contains('show')) {
    if (imgs.length) addScanFiles(imgs); else toast('В сканер добавляются только фото.', true);
    return;
  }
  if (!imgs.length) { openUpload(files[0]); return; }
  const m = $('#imgModal'); m.classList.add('show');
  $('#imScan').onclick = () => { m.classList.remove('show'); addScanFiles(imgs); };
  $('#imOpen').onclick = () => { m.classList.remove('show'); openUpload(files[0]); };
  m.querySelector('[data-close]').onclick = () => m.classList.remove('show');
}

$('#bScan').onclick = openScan; $('#bScanBig').onclick = openScan;
$('#scClose').onclick = closeScan;
$('#scAdd').onclick = addScanDialog; $('#scAddBig').onclick = addScanDialog;
$('#scNew').onclick = () => finishScan(true); $('#scDone').onclick = () => finishScan(false);
$('#scRot').onclick = () => sc.cur && setScan({ rot: (sc.cur.rot + 90) % 360 });
$('#scAuto').onclick = () => sc.cur && setScan({ quad: sc.cur.auto.map((p) => [...p]) });
$('#scDel').onclick = dropScan;
document.querySelectorAll('#scMode button').forEach((b) => { b.onclick = () => setScan({ mode: b.dataset.m }); });
window.addEventListener('resize', () => { if (scan.classList.contains('show')) { placeQuad(); sizeResult(); } });
window.addEventListener('keydown', (e) => { if (e.key === 'Escape' && scan.classList.contains('show')) closeScan(); });
