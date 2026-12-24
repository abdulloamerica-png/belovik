/* Пока программа ещё едет по медленной связи: экран не молчит и не делает вид, что готов. */
(function () {
  function note(text, again) {
    var box = document.getElementById('load'); if (!box || window.belovikUp) return;
    box.innerHTML = ''; var s = document.createElement('span'); s.textContent = text; box.appendChild(s);
    if (again) { var b = document.createElement('button'); b.className = 'btn lite'; b.textContent = 'Обновить'; b.onclick = function () { location.reload(); }; box.appendChild(b); }
  }
  if (!('noModule' in document.createElement('script')) || !window.WebAssembly) document.addEventListener('DOMContentLoaded', function () { note('Браузер в этом телефоне слишком старый. Обновите Chrome и откройте страницу снова.'); });
  // ссылку открыли внутри Telegram или Instagram: там нет камеры и сохранения
  if (/Instagram|FBAN|FBAV|Telegram|; wv\)/.test(navigator.userAgent)) document.addEventListener('DOMContentLoaded', function () { var d = document.createElement('div'), s = document.createElement('span'), l = document.getElementById('load'); d.className = 'load'; d.id = 'inapp'; s.textContent = 'Страница открыта внутри другого приложения, камера и сохранение тут могут не работать. Нажмите три точки и выберите «Открыть в браузере».'; d.appendChild(s); l.parentNode.insertBefore(d, l); });
  setTimeout(function () { note('Связь медленная, программа ещё открывается…'); }, 9000);
  addEventListener('error', function (e) { if (e.target && e.target.tagName === 'SCRIPT') note('Программа не загрузилась. Проверьте связь.', true); }, true);
  addEventListener('click', function (e) { if (!window.belovikUp && e.target.closest && e.target.closest('#home button') && !e.target.closest('#load')) note('Секунду, программа ещё открывается…'); }, true);
})();
