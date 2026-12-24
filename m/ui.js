// Мелкие помощники экрана: элементы, сообщения, лист снизу.
export const $ = (q, r = document) => r.querySelector(q);
export const h = (tag, cls = '', text = '') => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== '') e.textContent = text; return e; };
export const ic = (n) => { const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), u = document.createElementNS('http://www.w3.org/2000/svg', 'use'); s.setAttribute('class', 'ic'); u.setAttribute('href', '#i-' + n); s.append(u); return s; };
export const btn = (cls, text, f, icon) => { const b = h('button', cls); if (icon) b.append(ic(icon)); if (text) b.append(text); b.onclick = f; return b; };
export const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
export const many = (n, a, b, c) => `${n} ${n % 10 === 1 && n % 100 !== 11 ? a : n % 10 >= 2 && n % 10 <= 4 && !(n % 100 >= 12 && n % 100 <= 14) ? b : c}`;
export const mb = (n) => (n / 1048576 < 1 ? Math.max(1, Math.round(n / 1024)) + '\u00a0КБ' : (n / 1048576).toFixed(n < 1e7 ? 1 : 0).replace('.', ',') + '\u00a0МБ');
export const st = { info: null, z: 1, pages: [], spans: new Map(), cur: 0, sigs: [], canRead: new Set() };

// ---------- сообщения ----------
let tt = 0;
export function toast(text, bad) { const s = h('span', bad ? 'no' : '', text); $('#toast').replaceChildren(s); clearTimeout(tt); tt = setTimeout(() => s.remove(), bad ? 6500 : 3800); }
let wt = 0, wake = null;
/** Долгое дело: карточка поверх экрана, секунды идут, телефон не засыпает. */
export async function long(text, note, f) {
  const t0 = Date.now(), say = (t) => { $('#wText').textContent = t; };
  say(text); $('#wBar').hidden = true; $('#wait').hidden = false;
  const tick = () => { $('#wNote').textContent = `${note ? note + ' ' : ''}Прошло ${Math.round((Date.now() - t0) / 1000)} с.`; }; tick();
  clearInterval(wt); wt = setInterval(tick, 1000);
  try { wake = await navigator.wakeLock?.request('screen'); } catch { /* не страшно: просто экран может погаснуть */ }
  try { return await f(say); } finally { clearInterval(wt); $('#wait').hidden = true; try { await wake?.release(); } catch { /* уже отпущен */ } wake = null; }
}
let pills = 0;
export async function soft(text, f) {                          // короткое дело: плашка, только если затянулось
  const t = setTimeout(() => { $('#pill').textContent = text; $('#pill').hidden = false; }, 260); pills++;
  try { return await f(); } finally { clearTimeout(t); if (!--pills) $('#pill').hidden = true; }
}
export async function safe(f) { try { return await f(); } catch (e) { if (!e.quiet) toast(e.message || String(e), true); return undefined; } }

// ---------- лист снизу ----------
let onShut = null;
export function openSheet(nodes, { full, clear, shut } = {}) {
  closeSheet(); const s = $('#sheet'); onShut = shut || null; history.state?.in || history.pushState({ in: 1 }, '');      // «назад» закроет листок, а не программу
  s.className = full ? 'full' : ''; s.replaceChildren(...nodes, btn('sq x', '', () => closeSheet(), 'x')); $('.x', s).setAttribute('aria-label', 'Закрыть');
  s.hidden = false; s.scrollTop = 0; $('#shade').hidden = !!clear; return s;
}
export function closeSheet() { const f = onShut; onShut = null; $('#sheet').hidden = $('#shade').hidden = true; $('#sheet').replaceChildren(); f && f(); }
export function ask(title, text, acts, shut) {
  const row = acts.map(([c, t, f]) => btn(c, t, () => { onShut = null; closeSheet(); f && f(); }));
  openSheet([h('h2', '', title), h('p', '', text), ...row], { shut });
}
$('#shade').onclick = () => closeSheet();
const vv = window.visualViewport;
if (vv) vv.onresize = vv.onscroll = () => { const k = Math.max(0, innerHeight - vv.height - vv.offsetTop); document.documentElement.style.setProperty('--kb', (k > 60 ? k : 0) + 'px'); };
