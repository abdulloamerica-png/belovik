# -*- coding: utf-8 -*-
"""Проверка перед отправкой: что изменено против исходного файла и сходятся ли суммы."""
import re

import cv2
import numpy as np
import pymupdf as fitz

import scantext as ST

DPI = 100


# ----------------------------------------------------------- изменения ----
def _shot(page):
    px = page.get_pixmap(dpi=DPI, alpha=False)
    return np.frombuffer(px.samples, np.uint8).reshape(px.height, px.width, 3)


def _inner(p):
    """Вложенные блоки страницы: текст бывает и в них (например, отметка об электронной подписи)."""
    d = p.parent
    return [(x[0], d.xref_stream_raw(x[0])) for x in p.get_xobjects()] + [(a.xref, tuple(a.rect)) for a in p.annots()]


def same_page(a, b):
    """Быстрая проверка, что страницу не трогали."""
    return (a.rotation == b.rotation and a.rect == b.rect and a.read_contents() == b.read_contents()
            and [i[:4] for i in a.get_images()] == [i[:4] for i in b.get_images()] and _inner(a) == _inner(b))


def regions(a, b):
    """Рамки мест, где картинка страницы отличается (точки экрана 72 на дюйм)."""
    d = (np.abs(a.astype(np.int16) - b).max(axis=2) > 48).astype(np.uint8)
    if not d.any():
        return []
    big = cv2.morphologyEx(d, cv2.MORPH_CLOSE, np.ones((5, 31), np.uint8))
    _, _, stat, _ = cv2.connectedComponentsWithStats(big)
    k = 72 / DPI
    return [[x * k, y * k, (x + w) * k, (y + h) * k] for x, y, w, h, s in stat[1:] if s >= 6]


def _texts(spans, box):
    r = fitz.Rect(box)
    got = []
    for s in spans:
        q = fitz.Rect(s["bbox"])
        q = fitz.Rect(q.x0, q.y0 + .18 * q.height, q.x1, q.y1 - .18 * q.height)
        if (q & r).get_area() > 0 and s["text"].strip():
            got.append(s)
    return got


def _still(old, new):
    """Те же строки, на том же месте, того же вида: их не трогали, это поверх легла подпись или картинка."""
    def key(s):
        return s["text"], round(s["bbox"][1]), round(s["bbox"][0])
    old, new = sorted(old, key=key), sorted(new, key=key)
    return len(old) == len(new) and all(
        a["text"] == b["text"] and max(abs(x - y) for x, y in zip(a["bbox"], b["bbox"])) < .3
        and all(a.get(k) == b.get(k) for k in ("size", "bold", "italic", "color")) for a, b in zip(old, new))


def changes(orig, now, spans_old, spans_new, live=lambda page: None):
    """Список изменений по страницам. spans_old(page, n) и spans_new(page, n) отдают строки страницы.
    live(page): если лист собран «Живым сканом», (номер объекта прежнего листа, лист сразу после сборки). Это тот же лист, а не новый."""
    was = {p.xref: p.number for p in orig}
    out = []
    alive = set()
    for n in range(now.page_count):
        page = now[n]
        born = live(page)
        first = born[0] if born else page.xref
        if first not in was:
            out.append({"page": n, "kind": "page", "title": "Новая страница", "bbox": None})
            continue
        alive.add(first)
        if born:
            out.append({"page": n, "kind": "live", "title": "Лист собран заново «Живым сканом»", "bbox": None})
        old = born[1] if born else orig[was[first]]             # правки на ожившем листе ищем против него самого, а не против фото
        if same_page(old, page):
            continue
        if old.rotation != page.rotation:
            out.append({"page": n, "kind": "page", "title": "Страница повёрнута", "bbox": None})
            continue
        a, b = _shot(old), _shot(page)
        if a.shape != b.shape:
            out.append({"page": n, "kind": "page", "title": "Изменён размер страницы", "bbox": None})
            continue
        so, sn = spans_old(old, n), spans_new(page, n)
        seen = []
        for box in regions(a, b):
            told, tnew = _texts(so, box), _texts(sn, box)
            whole = fitz.Rect(box)
            for s in told + tnew:
                if (fitz.Rect(s["bbox"]) & fitz.Rect(box)).get_area() > .5 * abs(fitz.Rect(box).get_area()) or len(told + tnew) < 3:
                    whole |= fitz.Rect(s["bbox"])
            if bool(told) != bool(tnew):                          # изменился только край строки: берём её целиком с обеих сторон
                told, tnew = told or _texts(so, whole), tnew or _texts(sn, whole)
                for s in told + tnew:
                    whole |= fitz.Rect(s["bbox"])
            hit = next((q for q in seen if (q["r"] & whole).get_area() > .3 * min(q["r"].get_area(), whole.get_area())), None)
            if hit:
                hit["r"] |= whole
                hit["old"] += [s for s in told if s not in hit["old"]]
                hit["new"] += [s for s in tnew if s not in hit["new"]]
            else:
                seen.append({"r": whole, "old": told, "new": tnew})
        # строку сдвинули далеко: два места с одним и тем же текстом
        for q in seen:
            q["o"], q["n"] = (" ".join(s["text"] for s in sorted(q[k], key=lambda s: (round(s["bbox"][1] / 4), s["bbox"][0]))) for k in ("old", "new"))
        for q in seen:
            twin = next((t for t in seen if t is not q and q["o"] and q["o"] == t["n"] and not q["n"] and not t["o"]), None)
            if twin and not q.get("skip"):
                twin["moved"], q["skip"] = True, True
        for q in seen:
            if q.get("skip"):
                continue
            o, w = q["o"], q["n"]
            it = {"page": n, "bbox": [round(v, 1) for v in q["r"]]}
            over = o and o == w and not q.get("moved") and _still(q["old"], q["new"])
            if q.get("moved") or (o and o == w and not over):
                it.update(kind="move", title="Сдвинуто или другой вид", old="", new=w)
            elif o and w and not over:
                i, j, _ = ST.split_change(o, w)
                ow, ww = o.split(), w.split()
                it.update(kind="text", title="Заменён текст", old=" ".join(ow[i:len(ow) - j]), new=" ".join(ww[i:len(ww) - j]))
                if num(o) is not None and num(w) is not None:
                    it.update(old=o, new=w)
                if not it["old"]:
                    it["title"] = "Дописан текст"
                elif not it["new"]:
                    it["title"] = "Убран текст"
            elif w and not over:
                it.update(kind="add", title="Добавлен текст", old="", new=w)
            elif o and not over:
                it.update(kind="del", title="Удалён текст", old=o, new="")
            else:
                k = DPI / 72
                x0, y0, x1, y1 = (int(v * k) for v in q["r"])
                ink = b[y0:y1 + 1, x0:x1 + 1].std() if b[y0:y1 + 1, x0:x1 + 1].size else 0
                was_ink = a[y0:y1 + 1, x0:x1 + 1].std() if a[y0:y1 + 1, x0:x1 + 1].size else 0
                it.update(kind="img", title="Поставлена подпись, печать или картинка" if ink > was_ink else "Стёрто или удалена картинка", old="", new="")
            out.append(it)
    for x, n in was.items():
        if x not in alive:
            out.append({"page": None, "kind": "page", "title": f"Удалена страница {n + 1}", "bbox": None})
    return out


# ---------------------------------------------------------------- суммы ----
NUM = re.compile(r"^[−-]?\d{1,3}(?:[ \u00a0\u202f']\d{3})+(?:[.,]\d{1,3})?$|^[−-]?\d+(?:[.,]\d{1,4})?$|^\d{1,3}(?:,\d{3})+\.\d{2}$")
CUR = re.compile(r"\s*(?:сомон[иӣ]|смн|сом|c|с|tjs|руб(?:лей|\.)?|₽|\$|usd)\.?$", re.I)


def num(t):
    t = CUR.sub("", t.strip()).strip()
    if not NUM.match(t):
        return None
    u = re.sub(r"[ \u00a0\u202f']", "", t).replace("−", "-")
    u = u.replace(",", "") if re.search(r",\d{3}\.\d{2}$", u) else u.replace(",", ".")
    try:
        return round(float(u), 4)
    except ValueError:
        return None


def like(v, sample):
    """Число в том же виде, как написано рядом: те же пробелы, запятая и число знаков."""
    s = CUR.sub("", sample.strip())
    m = re.search(r"([.,])(\d{1,4})$", s)
    dec, sep = (len(m[2]), m[1]) if m and not re.fullmatch(r"\d{1,3}(?:,\d{3})+", s) else (0, ",")
    if not dec and abs(v - round(v)) > .004:
        dec = 2
    g = next((c for c in (" ", "\u00a0", "\u202f", "'") if c in s), None)
    if g is None:
        g = "" if re.search(r"\d{4}", s) else ("," if sep == "." and "," in s else " ")
    body, _, frac = f"{abs(v):,.{dec}f}".partition(".")
    return ("-" if v < 0 else "") + body.replace(",", g) + (sep + frac if dec else "") + sample.strip()[len(s):]


def rows_of(cells):
    rows = []
    for c in sorted(cells, key=lambda c: (c["bbox"][1] + c["bbox"][3]) / 2):
        y = (c["bbox"][1] + c["bbox"][3]) / 2
        h = c["bbox"][3] - c["bbox"][1]
        if rows and abs(rows[-1]["y"] - y) < .45 * min(h, rows[-1]["h"]):
            rows[-1]["c"].append(c)
        else:
            rows.append({"y": y, "h": h, "c": [c]})
    for r in rows:
        r["c"].sort(key=lambda c: c["bbox"][0])
        r["t"] = " ".join(c["text"] for c in r["c"])
    return rows


H_QTY = re.compile(r"^(?:кол|к-во|миқдор|микдор|шумора|qty)", re.I)
H_PRICE = re.compile(r"^(?:цена|нарх|price)", re.I)
H_SUM = re.compile(r"^(?:сумма|стоимость|маблағ|маблаг|ҳамагӣ|всего|total|amount)", re.I)
TOTAL = re.compile(r"итого|всего|ҷамъ|ҳамагӣ|к оплате|total", re.I)
VAT = re.compile(r"ндс|андоз|vat", re.I)

WORDS = {}
for _i, _w in enumerate("ноль|один|два|три|четыре|пять|шесть|семь|восемь|девять|десять|одиннадцать|двенадцать|тринадцать|четырнадцать|пятнадцать|шестнадцать|семнадцать|восемнадцать|девятнадцать".split("|")):
    WORDS[_w] = _i
for _i, _w in enumerate("сифр|як|ду|се|чор|панҷ|шаш|ҳафт|ҳашт|нӯҳ|даҳ|ёздаҳ|дувоздаҳ|сездаҳ|чордаҳ|понздаҳ|шонздаҳ|ҳабдаҳ|ҳаждаҳ|нуздаҳ".split("|")):
    WORDS[_w] = _i
WORDS.update({"одна": 1, "две": 2, "чаҳор": 4, "чаҳордаҳ": 14, "ҳафдаҳ": 17})
for _k, _t in ((10, "|".join(["", "двадцать|бист", "тридцать|си", "сорок|чил", "пятьдесят|панҷоҳ", "шестьдесят|шаст", "семьдесят|ҳафтод", "восемьдесят|ҳаштод", "девяносто|навад"])),):
    for _i, _w in enumerate([p for p in _t.split("|") if p]):
        WORDS[_w] = 20 + 10 * (_i // 2)
for _i, _w in enumerate("сто|двести|триста|четыреста|пятьсот|шестьсот|семьсот|восемьсот|девятьсот".split("|")):
    WORDS[_w] = 100 * (_i + 1)
for _i, _w in enumerate("сад|дусад|сесад|чорсад|панҷсад|шашсад|ҳафтсад|ҳаштсад|нӯҳсад".split("|")):
    WORDS[_w] = 100 * (_i + 1)
SCALE = [(re.compile(r"^(?:тысяч|ҳазор)"), 1000), (re.compile(r"^(?:миллион|млн)"), 10 ** 6), (re.compile(r"^(?:миллиард|млрд)"), 10 ** 9)]


def in_words(t):
    """Сумма прописью: число и дробная часть («Две тысячи сто … сомони 50 дирамов»)."""
    total = part = used = 0
    frac = None
    toks = re.findall(r"[а-яёғӣқӯҳҷ]+|\d+", t.lower())
    for i, w in enumerate(toks):
        if w.isdigit():
            if used and i + 1 < len(toks) and re.match(r"дирам|коп", toks[i + 1]) and len(w) <= 2:
                frac = int(w)
            elif used:
                break
            continue
        base = w if w in WORDS else next((w[:-n] for n in (1, 2) if w[:-n] in WORDS and w[-n:] in ("у", "ю", "ву", "ӯ", "ю")), None)
        sc = next((m for r, m in SCALE if r.match(w)), None)
        if sc:
            total += max(part, 1) * sc
            part, used = 0, used + 1
        elif base is not None:
            v = WORDS[base]
            if v == 100 and 0 < part < 10:       # таджикское «се сад»
                part *= 100
            else:
                part += v
            used += 1
        elif used and w not in ("и", "у", "ва"):
            if re.match(r"сомон|руб|дирам|коп", w):
                continue
            break
    return (total + part, frac) if used >= 2 or (used and re.search(r"сомон|руб", t.lower())) else None


def sums(cells):
    """Сверка таблиц одной страницы. cells: строки и ячейки {text, bbox, ...}."""
    ok, bad = [], []
    rows = rows_of([c for c in cells if c["text"].strip()])
    eq = lambda a, b, tol=.0101: abs(a - b) <= tol + 1e-9                       # noqa: E731

    def say(good, text, cell=None, want=None):
        it = {"text": text}
        if cell is not None:
            it.update(bbox=cell["bbox"], cell={k: cell.get(k) for k in ("text", "origin", "line", "scan")})
            if want is not None:
                it["want"] = like(want, cell["text"])
        (ok if good else bad).append(it)

    def under(cell, head):
        a, b = cell["bbox"], head["bbox"]
        w = max(b[2] - b[0], 24)
        return min(a[2], b[2] + .45 * w) - max(a[0], b[0] - .45 * w)

    final, i = None, 0
    while i < len(rows):
        head = {}
        for c in rows[i]["c"]:
            for k, rx in (("q", H_QTY), ("p", H_PRICE), ("s", H_SUM)):
                if rx.match(c["text"].strip()) and num(c["text"]) is None and len(c["text"]) < 32:
                    if k != "s" or "s" not in head:
                        head[k] = c
        if not {"p", "s"} <= set(head) and not {"q", "s"} <= set(head):
            i += 1
            continue
        got, j, miss = [], i + 1, 0
        while j < len(rows) and miss < 4:
            r = rows[j]
            if TOTAL.search(r["t"]) and got:
                break
            cell = {}
            for k, h in head.items():
                best = max((c for c in r["c"] if num(c["text"]) is not None), key=lambda c: under(c, h), default=None)
                if best is not None and under(best, h) > 0:
                    cell[k] = best
            if "s" in cell and len({id(c) for c in cell.values()}) == len(cell) and len(cell) >= 2:
                got.append(cell)
                miss = 0
            else:
                miss += 1
            j += 1
        fixed = {}
        for n, c in enumerate(got, 1):
            if len(c) == 3:
                q, p, s = (num(c[k]["text"]) for k in "qps")
                want = round(q * p + 1e-9, 2)
                # цена могла быть округлена до копейки: допускаем разницу на округление
                good = eq(want, s, max(.0101, min(q * .0051, .02 * abs(s))) if q > 2 and abs(want - s) < 1 else .0101)
                if not good:
                    fixed[n] = want
                say(good, f"Строка {n}: {c['q']['text']} × {c['p']['text']} = {like(want, c['s']['text'])}"
                    + ("" if good else f", а написано {c['s']['text']}"), c["s"], None if good else want)
        if not got:
            i = j
            continue
        base = round(sum(num(c["s"]["text"]) for c in got), 2)
        right = round(sum(fixed.get(n, num(c["s"]["text"])) for n, c in enumerate(got, 1)), 2)
        if right != base:                                       # ошибка в одной строке не должна тянуть за собой пять замечаний
            for r in rows[j:j + 6]:
                if any(num(c["text"]) is not None and eq(num(c["text"]), right) for c in r["c"]):
                    base = right
                    break
        vat, first, tail = None, True, 0
        while j < len(rows) and tail < 5:
            r = rows[j]
            nums = [c for c in r["c"] if num(c["text"]) is not None]
            v = nums[-1] if nums else None
            if v is None or not (TOTAL.search(r["t"]) or VAT.search(r["t"])):
                tail += 1
                j += 1
                if in_words(r["t"]) or re.search(r"на сумму", r["t"], re.I):
                    j -= 1
                    break
                continue
            x = num(v["text"])
            rate = re.search(r"(\d{1,2}(?:[.,]\d)?)\s*%", r["t"])
            is_vat = VAT.search(r["t"]) and not re.search(r"без ндс|с ндс|с уч[её]том|без андоз|бо андоз", r["t"], re.I)
            if is_vat:
                vat, vcell = x, v
                if rate:
                    pc = float(rate[1].replace(",", "."))
                    t = final if final is not None else base
                    inside, over = round(t * pc / (100 + pc), 2), round(t * pc / 100, 2)
                    inc = re.search(r"в т|в том числе|аз он|ҷумла", r["t"], re.I)
                    good = eq(x, inside) or eq(x, over)
                    want = inside if inc else over
                    say(good, f"НДС {rate[1]} % от {like(t, v['text'])}: {like(want if not good else x, v['text'])}"
                        + ("" if good else f", а написано {v['text']}"), v, None if good else want)
            else:
                want = base if first else (final if final is not None else base)
                opts = {base, final if final is not None else base}
                if vat is not None:
                    opts |= {round(base + vat, 2), round(base - vat, 2)}
                    want = round(base + vat, 2) if not eq(final or base, base) or not first else want
                good = any(eq(x, o) for o in opts)
                name = re.sub(r"[\s:.]+$", "", " ".join(c["text"] for c in r["c"] if num(c["text"]) is None))[:40] or "Итого"
                say(good, f"{name}: {like(x if good else want, v['text'])}" + ("" if good else f", а написано {v['text']}"), v, None if good else want)
                final, first = (x if good else want), False
            j += 1
        if final is None:
            final = base
        for r in rows[j:]:
            if any(H_SUM.match(c["text"].strip()) for c in r["c"]) and len(r["c"]) > 2:
                break
            m = re.search(r"наименовани\w*\s*:?\s*(\d+)", r["t"], re.I)
            if m:
                good = int(m[1]) == len(got)
                say(good, f"Наименований: {len(got)}" + ("" if good else f", а написано {m[1]}"), r["c"][0])
            m = re.search(r"на сумму\s*:?\s*([\d \u00a0]+(?:[.,]\d{1,2})?)", r["t"], re.I)
            if m and num(m[1]) is not None:
                good = eq(num(m[1]), final)
                say(good, f"«На сумму»: {like(final, m[1])}" + ("" if good else f", а написано {m[1].strip()}"), r["c"][0])
            w = in_words(r["t"]) if not m else None
            if w and w[0] > 0 and re.search(r"сомон|руб|дирам|коп", r["t"], re.I):
                cents = int(round((final - int(final)) * 100))
                good = w[0] == int(final) and (w[1] is None or w[1] == cents)
                shown = f"{w[0]}" + (f",{w[1]:02d}" if w[1] is not None else "")
                say(good, f"Прописью: {like(final, '0,00')}" + ("" if good else f", а словами написано {shown}"), r["c"][0])
        i = j
    return {"ok": ok, "bad": bad}
