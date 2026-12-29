'use strict';
/* Сдвиг строк: мышкой (с подсказкой в миллиметрах и линиями соседей) и стрелками. */

const MM = 72 / 25.4;                         // пунктов в миллиметре
const mm = (v) => (Math.abs(v) / MM).toFixed(1).replace('.', ',');
st.sel = null;                                // { n, items: [строки] }
let nudge = null;                             // накопленный сдвиг стрелками

function spanEl(n, sp) { return [...st.pageEls[n].querySelectorAll('.span')].find((d) => d._sp === sp); }
function paintSel() {
  document.querySelectorAll('.span.sel').forEach((d) => d.classList.remove('sel'));
  if (st.sel) st.sel.items.forEach((sp) => { const d = spanEl(st.sel.n, sp); if (d) d.classList.add('sel'); });
  document.body.classList.toggle('has-sel', !!st.sel);
}
function clearSel() { if (nudge) flushNudge(); st.sel = null; paintSel(); }
function selText() { return st.sel.items.length > 1 ? `Выбрано строк: ${st.sel.items.length}. ` : ''; }

/* те же строки в новом списке после правки или сдвига: по тексту рядом с прежним местом, иначе точно по месту */
const plain = (t) => t.replace(/\s+/g, ' ').trim();
function refind(n, wants) {
  const list = (st.spans[n] || { list: [] }).list;
  return wants.map(([[x, y], text]) => {
    const near = (s) => Math.abs(s.origin[0] - x) + Math.abs(s.origin[1] - y);
    const same = list.filter((s) => text !== undefined && plain(s.text) === plain(text) && Math.abs(s.origin[1] - y) < 4).sort((a, b) => near(a) - near(b))[0];
    return same || list.find((s) => Math.abs(s.origin[0] - x) < 0.6 && Math.abs(s.origin[1] - y) < 0.6);
  }).filter(Boolean);
}

/* потянули: строка едет за мышкой. Если открыта правка, она сначала сохраняется, и едет уже исправленная строка */
function grab(e, n, pick, click) {
  const sx = e.clientX, sy = e.clientY;
  let drag = null, ready = null, last = null, off = false;
  const start = async () => {
    let items = pick();
    if (st.editing) {
      const { sp, inp } = st.editing, wants = items.map((s) => [s.origin, s === sp ? inp.value : s.text]);
      if (!(await commitEdit())) return;
      await loadSpans(n);
      await drawn(n);
      items = refind(n, wants);
    }
    if (!items.length || off) return;
    st.sel = { n, items }; paintSel();
    drag = startGhost(n, items);
    follow(last);
  };
  const follow = (ev) => { if (drag) drag.to((ev.clientX - sx) / K(), (ev.clientY - sy) / K(), ev.altKey, ready && !gone ? ev : null); };
  let gone = false;                            // кнопку мыши уже отпустили
  const move = (ev) => {
    last = ev;
    if (!ready) {
      if (Math.hypot(ev.clientX - sx, ev.clientY - sy) <= 4 || nudge) return;
      document.body.classList.add('moving');
      ready = start();
    }
    follow(ev);
  };
  const stop = () => {
    gone = true;
    window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); window.removeEventListener('keydown', esc, true);
    document.body.classList.remove('moving'); $('#bubble').classList.remove('show');
  };
  const up = async () => {
    stop();
    if (!ready) { if (click) click(); return; }
    await ready;
    if (!drag || off) return;
    if (Math.abs(drag.dx) + Math.abs(drag.dy) < 0.05) { drag.end(); return; }
    await sendMove(drag);
  };
  const esc = (ev) => { if (ev.key === 'Escape') { ev.stopPropagation(); off = true; stop(); if (drag) drag.end(); } };
  window.addEventListener('pointermove', move); window.addEventListener('pointerup', up); window.addEventListener('keydown', esc, true);
}

/* значок у открытой строки: за него её можно взять и сдвинуть */
function makeGrip(n, sp) {
  const g = document.createElement('button'); g.className = 'grip'; g.type = 'button'; g.tabIndex = -1; g.title = 'Потяните, чтобы сдвинуть строку';
  g.innerHTML = '<svg class="ic"><use href="#i-move"/></svg>';
  g.addEventListener('pointerdown', (e) => { e.stopPropagation(); e.preventDefault(); if (e.button === 0) grab(e, n, () => [sp]); });
  return g;
}

/* нажали на строку: щелчок правит, движение двигает, Ctrl или Shift добавляет к выбору */
function spanDown(e, n, sp) {
  if (e.button !== 0) return;
  if (e.ctrlKey || e.shiftKey) {
    if (!st.sel || st.sel.n !== n) st.sel = { n, items: [] };
    const i = st.sel.items.indexOf(sp);
    if (i >= 0) st.sel.items.splice(i, 1); else st.sel.items.push(sp);
    if (!st.sel.items.length) st.sel = null;
    paintSel();
    if (st.sel) setStatus(selText() + 'Потяните или нажимайте стрелки');
    return;
  }
  grab(e, n, () => (st.sel && st.sel.n === n && st.sel.items.includes(sp) ? st.sel.items : [sp]), () => { clearSel(); startEdit(n, sp); });
}

/* «призрак»: настоящая картинка этих строк, которая едет за мышкой */
function startGhost(n, items) {
  const el = st.pageEls[n], layer = el.querySelector('.layer'), k = K(), src = el.querySelector('img').src;
  const [pw, ph] = st.info.pages[n];
  const parts = items.map((sp) => {
    const [x0, y0, x1, y1] = sp.bbox;
    const g = document.createElement('div'); g.className = 'mghost';
    Object.assign(g.style, { left: (x0 - 1) * k + 'px', top: (y0 - 1) * k + 'px', width: (x1 - x0 + 2) * k + 'px', height: (y1 - y0 + 2) * k + 'px',
      backgroundImage: `url("${src}")`, backgroundSize: `${pw * k}px ${ph * k}px`, backgroundPosition: `${-(x0 - 1) * k}px ${-(y0 - 1) * k}px` });
    layer.append(g);
    const d = spanEl(n, sp); if (d) d.classList.add('away');
    return { g, d };
  });
  const gh = document.createElement('div'); gh.className = 'guide h'; const gv = document.createElement('div'); gv.className = 'guide v';
  const others = st.spans[n].list.filter((s) => !items.includes(s));
  const a = items[0];
  const box = [Math.min(...items.map((s) => s.bbox[0])), Math.min(...items.map((s) => s.bbox[1])), Math.max(...items.map((s) => s.bbox[2])), Math.max(...items.map((s) => s.bbox[3]))];
  const o = {
    n, items, dx: 0, dy: 0,
    to(dx, dy, free, ev) {
      let hy = null, vx = null;
      if (!free) {                             // прилипание: своя линия, базовые линии и края соседей (Alt выключает)
        const lim = 5 / k;
        const near = (v, list) => list.reduce((b, t) => (Math.abs(t - v) < Math.abs(b - v) ? t : b), Infinity);
        if (Math.abs(dy) < lim) dy = 0;
        else { const t = near(a.origin[1] + dy, others.map((s) => s.origin[1])); if (Math.abs(t - a.origin[1] - dy) < lim) { dy = t - a.origin[1]; hy = t; } }
        if (Math.abs(dx) < lim) dx = 0;
        else {
          const l = near(box[0] + dx, others.map((s) => s.bbox[0])), r = near(box[2] + dx, others.map((s) => s.bbox[2]));
          if (Math.abs(l - box[0] - dx) < lim) { dx = l - box[0]; vx = l; } else if (Math.abs(r - box[2] - dx) < lim) { dx = r - box[2]; vx = r; }
        }
      }
      o.dx = clamp(dx, -box[0], pw - box[2]); o.dy = clamp(dy, -box[1], ph - box[3]);
      parts.forEach((p) => { p.g.style.transform = `translate(${o.dx * k}px, ${o.dy * k}px)`; });
      gh.remove(); gv.remove();
      if (hy !== null) { gh.style.top = hy * k + 'px'; layer.append(gh); }
      if (vx !== null) { gv.style.left = vx * k + 'px'; layer.append(gv); }
      if (ev) {
        const b = $('#bubble');
        const t = [];
        if (Math.abs(o.dy) >= 0.05) t.push(mm(o.dy) + (o.dy > 0 ? ' мм ниже' : ' мм выше'));
        if (Math.abs(o.dx) >= 0.05) t.push(mm(o.dx) + (o.dx > 0 ? ' мм правее' : ' мм левее'));
        b.textContent = t.join(', ') || 'на месте'; b.classList.add('show');
        b.style.left = Math.min(ev.clientX + 18, innerWidth - b.offsetWidth - 8) + 'px'; b.style.top = ev.clientY + 20 + 'px';
      }
    },
    end() { parts.forEach((p) => { p.g.remove(); if (p.d) p.d.classList.remove('away'); }); gh.remove(); gv.remove(); },
  };
  return o;
}

async function sendMove(drag) {
  const { n, items, dx, dy } = drag;
  try {
    await busy(async () => {
      const j = await api('move_text', { page: n, dx, dy, items: items.map((s) => ({ origin: s.origin, text: s.text, line: s.scan ? s.line : undefined })) });
      await applyInfo(j.info);
      await loadSpans(n);
      toast(j.msg);
      await reselect(n, items.map((s) => [[s.origin[0] + dx, s.origin[1] + dy], s.text]));
    });
  } catch (e) { toast(e.message, true); }
  drag.end();
}

/* после сдвига или правки те же строки снова выбраны: можно подвинуть ещё */
async function drawn(n) {
  for (let i = 0; i < 20 && !(st.spans[n] && st.spans[n].key === pageKey(n) && st.pageEls[n].querySelector('.span')); i++) await new Promise((r) => setTimeout(r, 40));
}
async function reselect(n, wants) {
  await drawn(n);
  const items = refind(n, wants);
  st.sel = items.length ? { n, items } : null;
  paintSel();
  if (st.sel) setStatus(selText() + 'Стрелки двигают на 0,2 мм, Enter правит');
}

function nudgeBy(x, y, big) {
  if (!st.sel) return;
  if (!nudge) nudge = { g: startGhost(st.sel.n, st.sel.items), dx: 0, dy: 0, t: 0 };
  const step = (big ? 2 : 0.2) * MM;
  nudge.dx += x * step; nudge.dy += y * step;
  nudge.g.to(nudge.dx, nudge.dy, true);
  clearTimeout(nudge.t); nudge.t = setTimeout(flushNudge, 450);
}
function flushNudge() {
  const q = nudge; nudge = null;
  if (!q) return;
  clearTimeout(q.t);
  if (Math.abs(q.g.dx) + Math.abs(q.g.dy) < 0.05) q.g.end(); else sendMove(q.g);
}

function moveKeys(e) {
  if (!st.sel || st.tool !== 'edit') return false;
  const d = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0] }[e.key];
  if (d) { e.preventDefault(); nudgeBy(d[0], d[1], e.shiftKey); return true; }
  if (e.key === 'Enter' && st.sel.items.length === 1) { e.preventDefault(); const { n, items } = st.sel; clearSel(); startEdit(n, items[0]); return true; }
  return false;
}

document.querySelectorAll('.pad button').forEach((b) => {
  b.addEventListener('click', async (e) => {
    const [x, y] = b.dataset.m.split(',').map(Number);
    if (st.editing) {                          // сначала принять текст, потом двигать эту же строку
      const { n, sp, inp } = st.editing, text = inp.value;
      if (!(await commitEdit())) return;
      await loadSpans(n);
      await reselect(n, [[sp.origin, text]]);
    }
    nudgeBy(x, y, e.shiftKey);
  });
});
