// Съёмка бумаги: фото, углы, чистый лист. Углы находит программа, человек поправляет пальцем.
import { run, photoReady } from './engine.js';
import { $, h, btn, clamp, many, st, toast, long, safe, ask, ic } from './ui.js';
import { need, mayReplace, showDoc, apply, calm } from './app.js';
const sc = { list: [], cur: null, tab: 'res', url: new Map(), ver: 0, corners: [] };
export const scanOpen = () => !$('#scan').hidden;

export async function startScan() { if (!st.info && !await mayReplace()) return; $('#fCam').click(); }
$('#fCam').onchange = $('#fGal').onchange = (e) => { const f = [...e.target.files], cam = e.target.id === 'fCam'; e.target.value = ''; if (f.length) addPhotos(f, true, cam); };

export async function addPhotos(files, asked, camera = false) {
  if (!asked && !st.info && !await mayReplace()) return;
  await safe(async () => {
    await need();
    await long(files.length > 1 ? 'Готовлю листы' : 'Готовлю лист', '', async (say) => {
      await photoReady();
      for (const [i, f] of files.entries()) {
        say(files.length > 1 ? `Лист ${i + 1} из ${files.length}` : 'Готовлю лист');
        const b = await calm(f), data = new Uint8Array(await b.arrayBuffer());
        try { const { scan } = await run('scan_add', { data, name: f.name || 'photo.jpg', camera }, { move: [data.buffer] }); const old = sc.redo && sc.list.indexOf(sc.redo); if (sc.redo && old >= 0) { await drop(sc.redo); sc.list.splice(old, 0, scan); } else sc.list.push(scan); sc.redo = null; sc.cur = scan; } catch (e) { if (e.broken) throw e; toast(e.message, true); }
      }
      if (sc.cur) { $('#scan').hidden = false; $('#home').inert = $('#doc').inert = true; history.state?.in || history.pushState({ in: 1 }, ''); await pick(sc.cur, sc.cur.conf || sc.cur.ready ? 'res' : 'quad'); }
    });
  });
}
async function shot(s, photo) {                               // картинка одного листа: фото для углов или готовый лист
  const k = s.id + (photo ? 'p' : `${s.quad}${s.mode}${s.rot}`); if (sc.url.has(k)) return sc.url.get(k);
  const r = await run('scan_view', { id: s.id, photo }), v = { u: URL.createObjectURL(new Blob([r.jpg], { type: 'image/jpeg' })), w: r.w, h: r.h, id: s.id }; sc.url.set(k, v);
  if (!photo) for (const [q, o] of sc.url) if (o.id === s.id && q !== k && !q.endsWith('p')) { URL.revokeObjectURL(o.u); sc.url.delete(q); }
  return v;
}
async function pick(s, tab = sc.tab) { sc.cur = s; sc.tab = tab; frame(); await show(); }
function frame() {
  const s = sc.cur, n = sc.list.length; if (!s) return;
  $('#sName').textContent = n > 1 ? `Лист ${sc.list.indexOf(s) + 1} из ${n}` : 'Новый лист'; $('#sNote').textContent = s.ready ? 'Готовая картинка, беру целиком' : s.conf ? 'Лист найден сам' : 'Поставьте углы пальцем';
  $('#sDone').textContent = n > 1 ? `Готово, ${many(n, 'лист', 'листа', 'листов')}` : 'Готово';
  document.querySelectorAll('#sTabs button').forEach((b) => { b.classList.toggle('on', b.dataset.t === sc.tab); b.setAttribute('aria-selected', b.dataset.t === sc.tab); }); document.querySelectorAll('#sMode button').forEach((b) => b.classList.toggle('on', b.dataset.m === s.mode));
  const w = $('#sWarn'); w.hidden = !s.note && (s.conf || s.ready); if (!w.hidden) { w.replaceChildren(ic('warn'), h('span', '', s.note || 'Края листа не нашлись. Потяните кружки к углам листа.')); if (s.note) w.append(btn('btn', 'Переснять', () => { sc.redo = s; $('#fCam').click(); })); }
  $('#strip').replaceChildren(...sc.list.map((q, i) => { const b = btn(q === s ? 'on' : '', '', () => safe(() => pick(q))); b.setAttribute('aria-label', `Лист ${i + 1}`); shot(q, true).then((v) => { b.style.backgroundImage = `url(${v.u})`; }, () => 0); return b; }), btn('add', 'Ещё лист', () => $('#fCam').click(), 'plus'), btn('add', 'Из галереи', () => $('#fGal').click()));
}
async function show() {
  const v = ++sc.ver, s = sc.cur; $('#ph').classList.add('wait');
  try { const r = await shot(s, sc.tab === 'quad'); if (v !== sc.ver) return; const im = $('#phImg'); im.src = r.u; await im.decode().catch(() => 0); if (v !== sc.ver) return; sc.pic = r; size(); } finally { if (v === sc.ver) $('#ph').classList.remove('wait'); }
}
function size() {
  const r = sc.pic; if (!r) return; const b = $('#stage'), k = Math.min((b.clientWidth - 28) / r.w, (b.clientHeight - 28) / r.h), im = $('#phImg'), q = sc.tab === 'quad';
  im.style.width = r.w * k + 'px'; im.style.height = r.h * k + 'px'; $('#phSvg').style.display = q ? '' : 'none';
  if (!sc.corners.length) for (let i = 0; i < 4; i++) { const c = h('div', 'corner'); c.onpointerdown = (e) => drag(e, i); $('#ph').append(c); sc.corners.push(c); }
  sc.corners.forEach((c) => { c.style.display = q ? '' : 'none'; }); if (q) quad();
}
function quad() {
  const im = $('#phImg'), w = im.clientWidth, H = im.clientHeight, p = sc.cur.quad.map(([x, y]) => `${x * w},${y * H}`);
  sc.cur.quad.forEach(([x, y], i) => { sc.corners[i].style.left = x * w + 'px'; sc.corners[i].style.top = y * H + 'px'; });
  $('#phPoly').setAttribute('points', p.join(' ')); $('#phShade').setAttribute('d', `M0 0H${w}V${H}H0Z M${p.join(' L')}Z`);
}
function drag(e, i) {
  e.preventDefault(); const s = sc.cur, im = $('#phImg'), r = im.getBoundingClientRect(), lp = $('#loupe'), c = e.currentTarget, [ox, oy] = s.quad[i], sx = e.clientX, sy = e.clientY, z = 2.6; c.setPointerCapture(e.pointerId);
  const lens = () => { const [x, y] = s.quad[i]; Object.assign(lp.style, { display: 'block', backgroundImage: `url(${im.src})`, backgroundSize: `${r.width * z}px ${r.height * z}px`, backgroundPosition: `${57 - x * r.width * z}px ${57 - y * r.height * z}px`, left: (x < .5 ? r.width - 124 : 4) + 'px', top: '4px' }); };   // лупа в стороне, палец её не закрывает
  c.onpointermove = (m) => { s.quad[i] = [clamp(ox + (m.clientX - sx) / r.width, 0, 1), clamp(oy + (m.clientY - sy) / r.height, 0, 1)]; quad(); lens(); };
  c.onpointerup = c.onpointercancel = () => { c.onpointermove = c.onpointerup = c.onpointercancel = null; lp.style.display = 'none'; s.conf = s.conf || .5; set({ quad: s.quad.map((p) => [...p]) }); }; lens();
}
const set = (o) => safe(async () => { const s = sc.cur; if (!s) return; const { scan } = await run('scan_set', { id: s.id, ...o }); Object.assign(s, scan, { conf: s.conf }); frame(); if (sc.tab === 'res') await show(); });
document.querySelectorAll('#sTabs button').forEach((b) => { b.onclick = () => safe(() => pick(sc.cur, b.dataset.t)); });
document.querySelectorAll('#sMode button').forEach((b) => { b.onclick = () => { sc.tab = 'res'; set({ mode: b.dataset.m }); }; });
$('#sRot').onclick = () => { sc.tab = 'res'; set({ rot: (sc.cur.rot + 90) % 360 }); };
async function drop(s) { sc.list.splice(sc.list.indexOf(s), 1); for (const [k, o] of sc.url) if (o.id === s.id) { URL.revokeObjectURL(o.u); sc.url.delete(k); } await run('scan_drop', { id: s.id }).catch(() => 0); }
$('#sDel').onclick = () => safe(async () => { const s = sc.cur, i = sc.list.indexOf(s); await drop(s); if (sc.list.length) await pick(sc.list[Math.min(i, sc.list.length - 1)]); else shut(); });
function shut() { $('#scan').hidden = true; $('#home').inert = $('#doc').inert = false; for (const o of sc.url.values()) URL.revokeObjectURL(o.u); sc.url.clear(); sc.list = []; sc.cur = sc.pic = sc.redo = null; $('#phImg').removeAttribute('src'); }
export function scanBack() {
  if (!sc.list.length) return shut();
  ask('Убрать снятые листы?', `${many(sc.list.length, 'лист', 'листа', 'листов')} ещё не ${sc.list.length > 1 ? 'сохранены' : 'сохранён'}.`, [['btn red', 'Убрать', async () => { for (const s of [...sc.list]) await drop(s); shut(); }], ['btn two', 'Остаться', () => history.state?.in || history.pushState({ in: 1 }, '')]]);
}
$('#sClose').onclick = scanBack;
$('#sDone').onclick = () => safe(async () => {
  const add = !!st.info, j = await long('Делаю чистый лист', '', () => run('scan_finish', { ids: sc.list.map((s) => s.id), to: add ? 'append' : 'new', page: st.cur, force: true })); shut();
  if (add) apply(j.info, j.focus); else showDoc(j.info, 0); toast(add ? j.msg : 'Скан готов. Можно отправлять или править.');
});
addEventListener('resize', () => scanOpen() && size());
