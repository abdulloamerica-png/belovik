'use strict';
/* Живой скан: лист собирается заново буквами этого же листа, каждое слово сверено с фото. В чём программа не уверена, спрашивает у человека. */
const live = { busy: false, page: -1, doubt: [], said: new Map(), rep: null };

const liveKey = () => st.info && st.info.open ? st.info.doc_id + '-' + st.cur : '';
// предлагаем только на листах с настоящим текстом: ноты, макеты и рисунки читаются обрывками
const textual = (list) => { const q = list.filter((x) => x.scan), good = q.filter((x) => /[\p{L}\d]{3}/u.test(x.text)).length; return good >= 4 && good >= .6 * q.length; };

function liveBar() {
  const bar = $('#liveBar'), s = st.info && st.info.open && st.spans[st.cur];
  bar.classList.toggle('busy', live.busy);
  bar.classList.toggle('show', live.busy || !!(s && st.tool === 'edit' && !st.editing && !ocrBusy && live.off !== liveKey() && textual(s.list)));
  document.body.classList.toggle('haslive', bar.classList.contains('show'));
  if (!live.busy) $('#liveText').textContent = 'Это скан. Можно собрать его заново настоящим документом';
}
setInterval(liveBar, 400);

function closeLive() { document.body.classList.remove('living'); live.page = -1; drawRulers(); }

async function liveRun(route, body, text) {
  if (live.busy) return;
  live.busy = true; $('#liveText').textContent = text; liveBar();
  try {
    const j = await api(route, body), n = body.page;
    live.page = n; live.rep = j.report; live.doubt = j.report.doubt; live.said = new Map();
    closeReview(); document.body.classList.add('living');
    await applyInfo(j.info, j.focus); paintLive(); drawRulers();
    toast(j.msg);
  } catch (e) { if (route === 'alive') live.off = liveKey(); toast(e.message, true); }
  live.busy = false; liveBar();
}

function paintLive() {
  const r = live.rep, box = $('#lvBody'), num = (v) => String(v).replace('.', ','); box.innerHTML = '';
  box.append(verdict(true, `Живых слов: ${r.alive} из ${r.words}`));
  box.append(h('p', 'phint', `Лист нарисован заново и сверен с фото по чернилам: совпало ${num(Math.round((100 - r.lost - r.extra) * 10) / 10)} %.` + (r.stamps ? ' Печати и подписи лежат отдельно, в своём цвете.' : '')));
  if (!live.doubt.length) { box.append(h('p', 'phint', 'Сомнительных слов нет. Щёлкните по любой строке и правьте.')); return; }
  const go = h('button', 'fix', '');
  const name = () => { const k = live.said.size; go.textContent = k ? `Оживить: ${many(k, 'слово', 'слова', 'слов')}` : 'Проверьте слова ниже'; go.disabled = !k; };
  box.append(h('h3', '', `Проверьте глазами: ${many(live.doubt.length, 'слово', 'слова', 'слов')}`));
  box.append(h('p', 'phint', 'Верно: Enter. Неверно: исправьте и Enter. Пропущенные останутся точками фото.'), go);
  go.onclick = () => liveRun('alive_say', { page: live.page, said: [...live.said.values()] }, 'Собираю лист с вашими ответами…');
  live.doubt.forEach((q) => {
    const d = h('div', 'lvw'), im = h('img'), inp = h('input'), row = h('div'), no = h('button', '', 'Не слово');
    im.src = q.img; im.alt = 'Кусочек фото'; inp.value = q.text; inp.spellcheck = false; inp.setAttribute('aria-label', 'Что здесь написано');
    const say = (text) => {
      live.said.set(q.id, { id: q.id, text, px: q.px }); d.classList.add('yes'); name();
      const next = [...box.querySelectorAll('.lvw:not(.yes) input')].find((x) => d.compareDocumentPosition(x) & 4) || box.querySelector('.lvw:not(.yes) input');
      if (next) next.focus(); else go.focus();
    };
    inp.onfocus = () => { inp.select(); flash(live.page, q.box, 'long'); };
    inp.onkeydown = (e) => { e.stopPropagation(); if (e.key === 'Enter' && inp.value.trim()) say(inp.value.trim()); };
    no.title = 'Это не текст: оставить картинкой'; no.onclick = () => say('');
    row.append(inp, no); d.append(im, h('small', '', q.why), row); box.append(d);
  });
  name();
}

$('#bLiveNo').onclick = () => { live.off = liveKey(); liveBar(); };
$('#bLive').onclick = () => liveRun('alive', { page: st.cur }, 'Собираю лист заново и сверяю с фото, около 20 секунд…');
$('#lvClose').onclick = closeLive;
