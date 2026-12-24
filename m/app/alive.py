# -*- coding: utf-8 -*-
"""Живой скан: лист рисуется заново и сверяется с фотографией по чернилам.

Правило одно: каждая капля чернил на фото должна быть объяснена буквой, линией таблицы или печатью.
Буквы берём у самого документа: все одинаковые «а» совмещаем и усредняем, из средних собираем настоящий шрифт.
Слово, которое после перерисовки не совпало с фото, остаётся кусочком фото. Поэтому скан не может молча
потерять запятую или выдумать цифру.
"""
import io
import re

import cv2
import numpy as np
import pymupdf as fitz

import ocr as OCR

DPI, UP, EM = 300, 6, 1000
K = DPI / 72
DOWN = set("уруфцщдҷқҳӯ,;()gjpqyQ«»№/|[]{}@$_„")          # хвостик ниже строки: по ним нижнюю линию не меряем
TWINS = str.maketrans("ABCEHKMOPTXaceopxyiIlӀ|jSsЅ", "АВСЕНКМОРТХасеорхуіІІІІјЅѕЅ")      # буквы-двойники латиницы и кириллицы: на вид одно и то же
ALIKE = ["0OОоo", "1IІlӀ|7!", "3Зз", "5Ss", "8Вв", "6бb", "кқ", "КҚ", "хҳx", "ХҲX", "ийӣнп", "ИЙӢНП", "уӯyч", "УӮY", "чҷ", "ЧҶ", "гғrт", "ГҒТ", ".,:;", "шщ", "ШЩ", "ЬЪБ", "ьъы", "сеcoо", "СGО", "9дg", "лдп", "ац", "цщ", "жк", "эз", "юо", "мт", "-_–—", "'\"`1°*"]


def coverage(gray):
    """Сколько чернил в каждой точке: 0 бумага, 1 сплошная чернота. Тени и серость бумаги убраны."""
    flat, ink = OCR._binary(gray)
    core = float(np.percentile(flat[ink > 0], 12)) if (ink > 0).any() else 0.0
    paper = float(np.median(flat[ink == 0]))

    def part(q):
        a = (paper - q.astype(np.float32)) / max(paper - core, 1)
        a[a < .08] = 0
        return np.clip(a, 0, 1)
    return OCR.bands(part, flat, dtype=np.float32), ink


def skew(ink):
    """Наклон листа в градусах по длинным строкам и линиям: точность около 0,02°."""
    s = cv2.resize(ink, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA).astype(np.float32)
    h, w = s.shape

    def sharp(deg):
        m = cv2.getRotationMatrix2D((w / 2, h / 2), deg, 1)
        p = cv2.warpAffine(s, m, (w, h)).sum(axis=1)
        return float(((p[1:] - p[:-1]) ** 2).sum())
    best, step = 0.0, .4
    while step > .015:
        best = max((best + i * step for i in range(-4, 5)), key=sharp)
        step /= 3
    return best


class Ruler:
    """Размеры букв прямо из файла шрифта (PyMuPDF отдаёт одну рамку на весь шрифт). Доли высоты кегля."""
    _all = {}

    def __new__(cls, path):
        if path not in cls._all:
            from fontTools.ttLib import TTFont
            r = super().__new__(cls)
            t = TTFont(path, fontNumber=0, lazy=True)
            r.set, r.map, r.em, r.got = t.getGlyphSet(), t.getBestCmap(), t["head"].unitsPerEm, {}
            cls._all[path] = r
        return cls._all[path]

    def __call__(self, ch):
        """(левый край чернил, правый край, ширина знака)"""
        if ch not in self.got:
            from fontTools.pens.boundsPen import BoundsPen
            g = self.map.get(ord(ch)) or self.map.get(ord("0"))
            b = BoundsPen(self.set)
            self.set[g].draw(b)
            a = self.set[g].width
            q = b.bounds or (0, 0, a, 0)
            self.got[ch] = (q[0] / self.em, q[2] / self.em, a / self.em)
        return self.got[ch]


class Letter:
    """Одна буква на листе: где она и как выглядит (вырезка чернил вокруг)."""
    __slots__ = ("c", "word", "x0", "x1", "cut", "cx", "cy", "ox", "oy", "clean", "key", "same", "vote")


def _expected(font, text, x0, x1):
    """Где должны стоять буквы слова, если набрать его похожим шрифтом и растянуть на измеренную ширину."""
    pos, x = [], 0.0
    for ch in text:
        a, b, w = font(ch)
        pos.append((x + a, x + b))
        x += w
    lo, hi = pos[0][0], max(p[1] for p in pos)
    k = (x1 - x0) / max(hi - lo, 1e-3)
    return [(x0 + (a - lo) * k, x0 + (b - lo) * k) for a, b in pos]


def letters_of(word, text, x0, x1, y0, y1, ink, font):
    """Делит слово на буквы: куски чернил раздаём буквам по ожидаемым местам. Слипшиеся помечаем, в среднюю букву они не идут."""
    want = _expected(font, text, x0, x1)
    X0, X1 = max(0, int(x0) - 3), int(x1) + 4
    n, lab, st, _ = cv2.connectedComponentsWithStats(ink[y0:y1, X0:X1], connectivity=8)
    own = [[] for _ in text]
    glued = set()
    for i in range(1, n):
        a, b = st[i, 0] + X0, st[i, 0] + X0 + st[i, 2]
        if st[i, 4] < 3:
            continue
        part = [max(0.0, min(b, q[1]) - max(a, q[0])) / max(1.0, min(b - a, q[1] - q[0])) for q in want]
        k = int(np.argmax([p - .001 * abs((a + b) / 2 - (q[0] + q[1]) / 2) for p, q in zip(part, want)]))
        more = [j for j, (p, q) in enumerate(zip(part, want)) if j != k and p > .6 and b - a > .8 * (want[k][1] - want[k][0]) + .5 * (q[1] - q[0])]
        if more:
            glued.update(more + [k])
        own[k].append((a, b, i))
    out = []
    for j, ch in enumerate(text):
        L = Letter()
        L.c, L.word, L.same, L.vote = ch, word, 1.0, 1.0
        L.clean = bool(own[j]) and j not in glued
        if L.clean:
            L.x0, L.x1 = min(q[0] for q in own[j]), max(q[1] for q in own[j])
            ids = [q[2] for q in own[j]]
            L.cut = np.isin(lab[:, max(0, L.x0 - X0 - 2):L.x1 - X0 + 2], [i for i in range(1, n) if i not in ids])
        else:
            L.x0, L.x1, L.cut = int(want[j][0]), int(np.ceil(want[j][1])), None
        out.append(L)
    return out


def measure(L, cov, y0, y1):
    """Вырезка чернил буквы без соседей и её центр тяжести (доли точки)."""
    a = max(0, L.x0 - 2)
    p = cov[y0:y1, a:L.x1 + 2].copy()
    if L.cut is not None and L.cut.shape == p.shape:
        p[cv2.dilate(L.cut.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0] = 0
    s = float(p.sum())
    if s < 1:
        return False
    L.cx = a + .5 + float((p.sum(axis=0) * np.arange(p.shape[1])).sum()) / s
    L.cy = y0 + .5 + float((p.sum(axis=1) * np.arange(p.shape[0])).sum()) / s
    L.cut, L.ox, L.oy = p, a, y0
    return True


def _centred(L, size):
    """Буква, увеличенная в UP раз и поставленная центром тяжести в центр квадрата."""
    c = size / 2
    m = np.float32([[UP, 0, c - UP * (L.cx - L.ox - .5) - .5], [0, UP, c - UP * (L.cy - L.oy - .5) - .5]])
    return cv2.warpAffine(L.cut, m, (size, size), flags=cv2.INTER_CUBIC)


def _flat(p):
    """Картинка в виде строки чисел, готовой к сравнению: похожесть двух таких это просто сумма произведений."""
    q = cv2.resize(p, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA).ravel()
    q = q - q.mean()
    return q / max(float(np.sqrt((q * q).sum())), 1e-6)


def _corr(a, b):
    return float(np.dot(_flat(a), _flat(b)))


def vote(group, size):
    """Буквы голосуют: среднее по группе, непохожие не участвуют."""
    pics = np.empty((min(len(group), 24), size, size), np.float32)
    for i, L in enumerate(group[:24]):
        pics[i] = _centred(L, size)

    def middle(good):
        out = np.zeros((size, size), np.float32)
        for i in np.where(good)[0]:
            out += pics[i]
        return out / np.float32(good.sum())
    mean = middle(np.ones(len(pics), bool))
    if len(pics) > 2:
        small = np.stack([_flat(p) for p in pics])
        for _ in range(2):
            like = small @ _flat(mean)
            good = like >= min(.97, float(np.median(like)) - .03)
            mean = middle(good) if good.any() else mean
    return mean


PRINTED = {}


def printed(path, ch, em, size):
    """Та же буква из похожего шрифта: второй свидетель, независимый от фото."""
    k = (path, ch, round(em), size)
    if k not in PRINTED:
        from PIL import Image, ImageDraw, ImageFont
        f = ImageFont.truetype(path, max(8, round(em * UP / 2)))
        im = Image.new("L", (size // 2, size // 2))
        ImageDraw.Draw(im).text((size // 4, size // 4), ch, font=f, fill=255, anchor="mm")
        q = np.asarray(im, np.float32) / 255
        t = float(q.sum())
        if t > 1:
            cx, cy = float((q.sum(0) * np.arange(q.shape[1])).sum()) / t, float((q.sum(1) * np.arange(q.shape[0])).sum()) / t
            q = cv2.warpAffine(q, np.float32([[1, 0, size / 4 - .5 - cx], [0, 1, size / 4 - .5 - cy]]), q.shape[::-1])
            q = cv2.GaussianBlur(q, (0, 0), UP * .35)
        q = q.ravel() - q.mean()
        PRINTED[k] = q / max(float(np.sqrt((q * q).sum())), 1e-6)
    return PRINTED[k]


def admit(ls, k, ch, size, look_of):
    """К голосованию допускаем только похожих на печатный образец: иначе обломки соседних букв портят среднюю."""
    path, em = look_of[k]
    own = printed(path, ch, em, size[k])
    like = np.array([float(_flat(_centred(L, size[k])) @ own) for L in ls])
    limit = max(.5, min(.72, float(np.median(like)) - .12))
    for L, a in zip(ls, like):
        if a < limit:
            L.clean, L.vote = False, (0.0, 0.0, 0.0, round(float(a), 3))
    return [L for L in ls if L.clean]


def witness(group, flat, size, look_of):
    """Каждой букве ставит оценку: похожа ли на свою группу и не похожа ли на соперницу больше, чем на себя.
    Буквы ничего не исправляют, а только поднимают руку: сомнительное слово останется кусочком фото."""
    for g, ls in group.items():
        k, ch = g
        rivals = sorted({o for a in ALIKE if ch in a for o in a if o != ch and o.translate(TWINS) != ch.translate(TWINS)})
        path, em = look_of[k]
        own = printed(path, ch, em, size[k])
        other_case = ch.translate(TWINS).swapcase()
        if other_case != ch and len(other_case) == 1 and other_case.lower() in "вгджзийклмнопстухцчшщъыьэюяқҳҷӣӯғcopsvwxzikmtu":
            rivals.append(other_case)                        # заглавная или строчная: форма одна, рост разный
        other = max((float(printed(path, o, em, size[k]) @ flat[g]) for o in rivals if ord(o) in Ruler(path).map), default=-1.0)
        self = float(own @ flat[g])
        mark = self - other                                     # больше нуля: печатный образец согласен с прочитанным
        foes = [o for o in rivals if len(group.get((k, o), ())) >= 3]
        near = [flat[k, o] for o in foes]
        small = np.stack([_flat(_centred(L, size[k])) for L in ls])
        like = small @ flat[g]
        foe = (small @ np.stack(near, 1)).max(axis=1) if near else np.full(len(ls), -1.0)
        for i, (L, a, b) in enumerate(zip(ls, like, foe)):
            gap = float(a - b)
            if -.05 < gap < -.005:                              # спор на волосок: решает печатный образец именно для этой буквы
                o = foes[int(np.argmax([small[i] @ q for q in near]))]
                gap = max(gap, 0.0) if float(small[i] @ own) > float(small[i] @ printed(path, o, em, size[k])) + .01 else gap
            if ch in "шШиИ" and tail(L) > .0006 * em * em:       # «щ» и «ц» отличаются одним хвостиком, на общем рисунке он почти не виден
                gap = -1.0
            L.vote = (round(float(a), 3), round(gap, 3), round(mark, 3), round(self, 3))


def tail(L):
    """Сколько чернил буквы лежит ниже строки."""
    return float(L.cut[max(0, int(round(L.word - L.oy + 3))):].sum())


def objection(L):
    """Почему букве нельзя верить (или пусто)."""
    if not isinstance(L.vote, tuple):
        return "слиплась"
    like, foe, mark, own = L.vote
    return ("не похожа на такие же" if like < .8 else "похожа на другую букву" if foe < -.005 else
            "образец спорит" if mark < -.03 else "не узнать" if own < .45 else "")


def outline(mean):
    """Контур буквы. Порог выбираем так, чтобы площадь контура равнялась сумме чернил: буква не толще и не тоньше, чем на фото."""
    mean = cv2.GaussianBlur(np.clip(mean, 0, 1), (0, 0), UP * .22)
    total, lo, hi = float(mean.sum()), .12, .8
    for _ in range(14):
        t = (lo + hi) / 2
        lo, hi = (t, hi) if (mean > t).sum() > total else (lo, t)
    big = cv2.resize(mean, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    cs, tree = cv2.findContours((big > (lo + hi) / 2).astype(np.uint8), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    out = []
    for i, c in enumerate(cs):
        if cv2.contourArea(c) < (UP * 2) ** 2 * .35:
            continue
        p = c[:, 0, :].astype(np.float32)
        r = 3
        q = sum(np.roll(p, d, axis=0) for d in range(-r, r + 1)) / (2 * r + 1)        # лесенка точек сглаживается
        q = cv2.approxPolyDP(q.reshape(-1, 1, 2), 1.1, True)[:, 0, :] / 2 + .25
        if len(q) > 2:
            out.append((q, tree[0][i][3] >= 0))
    return out


SPARE = "".join(map(chr, range(33, 127))) + "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯабвгдеёжзийклмнопрстуфхцчшщъыьэюяҒӢҚӮҲҶғӣқӯҳҷ№«»–—„“”…°§"


def make_font(glyphs, name, em_px, like):
    """Настоящий TrueType из средних букв. glyphs: {буква: (контуры, центр квадрата, высота центра над строкой, ширина)}, всё в точках листа."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    u = EM / em_px
    order, cmap, table, adv = [".notdef", "space"], {32: "space", 160: "space"}, {}, {".notdef": (500, 0), "space": (int(.25 * EM), 0)}
    table[".notdef"] = table["space"] = TTGlyphPen(None).glyph()
    for ch, (cont, mid, up, left, width) in sorted(glyphs.items()):
        g = "u%04X" % ord(ch)
        pen = TTGlyphPen(None)
        for pts, hole in cont:
            v = [(((x - mid) / UP + left) * u, (up - (y - mid) / UP) * u) for x, y in pts]
            area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(v, v[1:] + v[:1]))
            if (area > 0) != hole:                      # наружный контур по часовой, дырка против
                v.reverse()
            pen.moveTo((round(v[0][0]), round(v[0][1])))
            for q in v[1:]:
                pen.lineTo((round(q[0]), round(q[1])))
            pen.closePath()
        order.append(g)
        cmap[ord(ch)] = g
        table[g] = pen.glyph()
        adv[g] = (max(1, round(width * u)), 0)
    from fontTools.pens.filterPen import DecomposingFilterPen as DecomposingPen
    from fontTools.pens.transformPen import TransformPen
    ruler = Ruler(like)
    for ch in SPARE:                                            # букв, которых на листе не было, берём из похожего шрифта: вписать можно любое слово
        if ord(ch) in cmap or ord(ch) not in ruler.map:
            continue
        g, pen, k = "u%04X" % ord(ch), TTGlyphPen(None), EM / ruler.em
        ruler.set[ruler.map[ord(ch)]].draw(DecomposingPen(TransformPen(pen, (k, 0, 0, k, 0, 0)), ruler.set))
        order.append(g)
        cmap[ord(ch)], table[g], adv[g] = g, pen.glyph(), (max(1, round(ruler(ch)[2] * EM)), 0)
    f = FontBuilder(EM, isTTF=True)
    f.setupGlyphOrder(order)
    f.setupCharacterMap(cmap)
    f.setupGlyf(table)
    f.setupHorizontalMetrics({g: (adv[g][0], getattr(table[g], "xMin", 0) or 0) for g in order})
    f.setupHorizontalHeader(ascent=900, descent=-250)
    f.setupNameTable({"familyName": name, "styleName": "Regular", "psName": name, "fullName": name})
    f.setupOS2(sTypoAscender=900, sTypoDescender=-250, usWinAscent=900, usWinDescent=250)
    f.setupPost()
    b = io.BytesIO()
    f.save(b)
    return b.getvalue()


def rules(cov, h, v):
    """Линии таблиц: настоящие прямые. Толщина по сумме чернил."""
    out = []
    for mask, flat in ((h, True), (v, False)):
        n, _, st, _ = cv2.connectedComponentsWithStats(mask)
        for x, y, w, t, a in st[1:]:
            p = cov[y:y + t, x:x + w] if flat else cov[y:y + t, x:x + w].T
            m = np.minimum(p, 1)
            s = m.sum(axis=0)
            ok = s > .3
            if ok.sum() < 20 or p.shape[0] > 40:
                continue
            c = (m * np.arange(p.shape[0])[:, None]).sum(axis=0)[ok] / s[ok] + .5
            xs = np.where(ok)[0]
            k, b = np.polyfit(xs, c, 1) if len(xs) > 60 else (0.0, float(np.median(c)))
            wide = float(np.median(s[ok]))
            a0, a1 = float(xs[0]), float(xs[-1] + 1)
            if abs(k) * (a1 - a0) < 1.2:
                k, b = 0.0, float(np.median(c))
            q = (x + a0, y + b + k * a0, x + a1, y + b + k * a1) if flat else (x + b + k * a0, y + a0, x + b + k * a1, y + a1)
            out.append((*q, wide))
    flat = [q for q in out if abs(q[2] - q[0]) >= abs(q[3] - q[1])]
    tall = [q for q in out if abs(q[2] - q[0]) < abs(q[3] - q[1])]

    def meet(v, cross, near, wide):
        """Конец линии садится на край поперечной линии, если до неё пара точек: углы таблицы без хвостиков."""
        c = min((q for q in cross if q[0] - 8 < near < q[1] + 8), key=lambda q: abs(q[2] - v), default=None)
        return v if c is None or abs(c[2] - v) > 7 else c[2] + (c[3] / 2 if wide > 0 else -c[3] / 2)
    hs = [(q[0], q[2], (q[1] + q[3]) / 2, q[4]) for q in flat]
    vs = [(q[1], q[3], (q[0] + q[2]) / 2, q[4]) for q in tall]
    return ([(meet(a, vs, b, -1), b, meet(c, vs, e, 1), e, t) for a, b, c, e, t in flat]
            + [(a, meet(b, hs, a, -1), c, meet(e, hs, c, 1), t) for a, b, c, e, t in tall])


def fills(R, h, v):
    """Заливка ячеек: место, огороженное линиями, темнее соседних таких же мест. Тень от руки границ по линиям не имеет и сюда не попадает."""
    pic = R["color"] if R["color"] is not None else cv2.cvtColor(R["gray"], cv2.COLOR_GRAY2BGR)
    wall = cv2.dilate(((h | v) > 0).astype(np.uint8), np.ones((5, 5), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(1 - wall, connectivity=4)
    H, W = wall.shape
    cells = []
    for i in range(1, n):
        x, y, bw, bh, a = st[i]
        if a < 600 or min(bw, bh) < 14 or a < .85 * bw * bh or bw * bh > .5 * H * W:
            continue
        part = pic[y:y + bh, x:x + bw][lab[y:y + bh, x:x + bw] == i]
        cells.append((x, y, bw, bh, np.percentile(part[::max(1, len(part) // 4000)], 65, axis=0)))
    out = []
    for x, y, bw, bh, c in cells:
        near = [q[4] for q in cells if abs(q[1] + q[3] / 2 - y - bh / 2) < 500]
        ring = pic[max(0, y - 90):min(H, y + bh + 90):7, max(0, x - 30):x + bw + 30:7].reshape(-1, 3)
        best = np.maximum(max(near, key=lambda q: q.sum()), np.percentile(ring, 80, axis=0))
        k = np.clip(c / np.maximum(best, 1), 0, 1)
        if k.min() < .955:
            out.append((x - 3, y - 3, x + bw + 3, y + bh + 3, [round(float(t), 3) for t in k[::-1]]))
    return out


def _baseline(ls):
    """Нижняя линия слова по буквам без хвостиков (низ чернил до доли точки)."""
    ys = []
    for L in ls:
        if L.clean and L.c not in DOWN and L.c.isalnum():
            r = L.cut.max(axis=1)
            on = np.where(r > .5)[0]
            if len(on):
                j = int(on[-1])
                ys.append(L.oy + j + 1 + (float(r[j + 1]) if j + 1 < len(r) else 0))
    return float(np.median(ys)) if ys else None


def look(gray, color=None, style=None):
    """Разбирает лист на буквы, линии и печати. gray: серая картинка 300 dpi, color: она же в цвете (BGR).
    style(line): (файл похожего шрифта, размер в точках листа, жирный)."""
    ang = skew(coverage(gray)[1])
    if abs(ang) > .03:
        h, w = gray.shape
        m = cv2.getRotationMatrix2D((w / 2, h / 2), ang, 1)
        turn = lambda im: cv2.warpAffine(im, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        gray, color = turn(gray), None if color is None else turn(color)
    cov, ink = coverage(gray)
    tint = np.zeros(gray.shape, bool)
    if color is not None:                                       # печать и подпись: цветные чернила отдельно
        t = OCR.bands(lambda c: (c.max(axis=2).astype(np.int16) - c.min(axis=2)) > 38, color, dtype=np.uint8)
        t = cv2.morphologyEx(t, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        n, lab, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(t, np.ones((25, 25), np.uint8)))
        big = np.bincount(lab[t > 0], minlength=n) > 400
        big[0] = False
        tint = big[lab] & (cv2.dilate(t, np.ones((3, 3), np.uint8)) > 0)
        del lab
    lines = OCR.read(gray)
    if tint.any():
        n, lab, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(tint.astype(np.uint8), np.ones((25, 25), np.uint8)))
        for i in range(1, n):
            x, y, bw, bh, _ = st[i]
            own = [q for q in lines if y - 2 <= (q["box"][1] + q["box"][3]) / 2 <= y + bh + 2 and min(x + bw, q["box"][2]) - max(x, q["box"][0]) > 0]
            wide = sum(min(x + bw, q["box"][2]) - max(x, q["box"][0]) for q in own)
            tall = max((q["box"][3] - q["box"][1] for q in own), default=0)
            if own and wide > .8 * (bw - 24) and bh - 24 < 1.6 * tall:           # одна ровная строка: цветной текст, а не печать
                m = (lab == i) & tint
                dark = m & (cov > .7)
                for q in own:
                    q["rgb"] = [float(v) / 255 for v in np.median(color[dark if dark.sum() > 30 else m], axis=0)[::-1]]
                tint[m] = False
    return {"gray": gray, "color": color, "cov": cov, "ink": ink, "tint": tint, "angle": ang, "lines": lines}


def _pen(path, text, height):
    """Быстрый рисовальщик для подбора шрифта (Pillow вместо страницы PDF)."""
    import scantext as ST
    from PIL import Image, ImageDraw
    f = _pil(path, max(12, round(height * 1.4)))
    w = int(f.getlength(text)) + 40
    im = Image.new("L", (w, int(f.size * 2.2)), 255)
    ImageDraw.Draw(im).text((20, int(f.size * 1.5)), text, font=f, fill=0, anchor="ls")
    return ST._ink(np.asarray(im))


def _pil(path, size, _got={}):
    from PIL import ImageFont
    if (path, size) not in _got:
        _got[path, size] = ImageFont.truetype(path, size)
    return _got[path, size]


def _stroke(gray):
    """Средняя толщина штриха: площадь чернил к длине их края. От высоты букв и от ширины слова почти не зависит."""
    import scantext as ST
    ink = ST._ink(gray)
    if ink is None:
        return 0.0
    dy, dx = np.gradient(np.pad(ink.astype(np.float32), 1))
    return 2 * float(ink.sum()) / max(float(np.hypot(dx, dy).sum()), 1e-3)


def _styles(R):
    """Похожий шрифт и размер каждой строки: (файл, размер в точках листа, жирный). Соседи подсказывают (usual), но решает сама строка: на листе бывают две гарнитуры."""
    import scantext as ST
    import server as sv
    cut = lambda b: R["gray"][max(0, b[1] - 2):b[3] + 2, max(0, b[0] - 2):b[2] + 2]
    some = sorted(R["lines"], key=lambda q: -min(len(q["text"]), 40))[:32:4]
    usual = {}
    for q in some:
        sc = ST.font_scores(cut(q["box"]), q["text"], sv.font_path, None, _pen)
        k = max(sc, key=sc.get)
        usual[k] = usual.get(k, 0) + 1 / len(some)
    out = []
    for q in R["lines"]:
        fam, bold, ital = ST.match_font(cut(q["box"]), q["text"], sv.font_path, usual, None, _pen)
        def file(style):
            p = sv.font_path(*style)
            return p if p and all(ord(c) in Ruler(p).map for c in q["text"] if c != " ") else sv.pick_font(*style, q["text"])[1]
        path = file((fam, bold, ital))
        each = []
        pens = [_stroke(cut((int(x0), q["box"][1], int(x1), q["box"][3]))) for _, x0, x1 in q["words"]]
        fat = max((v for v, w in zip(pens, q["words"]) if len(w[0]) > 2), default=0)
        for i, (t, x0, x1) in enumerate(q["words"]):            # в одной строке бывают жирные и наклонные слова
            style = (fam, bold, ital)
            if len(t) > 1 and len(q["words"]) > 1:
                sc = ST.font_scores(cut((int(x0), q["box"][1], int(x1), q["box"][3])), t, sv.font_path, fam, _pen)
                best = max(sc, key=sc.get)
                rest = [v for j, v in enumerate(pens) if j != i and v and len(q["words"][j][0]) > 1]
                k = pens[i] / float(np.median(rest)) if rest else 0
                if k and best[1] and not bold and k < 1.15:
                    best = style                                # форма похожа на жирную, но штрих не толще, чем у соседей
                thin = (fam, False, ital)
                if bold and best == style and pens[i] < .85 * fat and sc.get(thin, -9) > sc[style] - .04:
                    each.append((file(thin), thin))             # строку сочли жирной из-за одного слова, а это слово заметно тоньше
                    continue
                if best != style and style in sc and sc[best] > sc[style] + .04:
                    style = best
            each.append((file(style), style))
        b = _pil(path, 200).getbbox(q["text"], anchor="ls")
        out.append((path, 200 * (q["box"][3] - q["box"][1]) / max(b[3] - b[1], 1), each))
    return out


def _runs(lines, dead, em_of, fonts, tone):
    """Команды текста. dead: слова, оставленные кусочком фото (пишутся невидимо, чтобы работал поиск)."""
    ops = []
    for ln in lines:
        part = []
        for w in ln["words"] + [None]:
            if w is not None and w["ls"] and (not part or ((part[0]["id"] in dead) == (w["id"] in dead) and part[0]["ls"][0].key[0] == w["ls"][0].key[0])):
                part.append(w)
                continue
            if part:
                k = part[0]["ls"][0].key[0]
                em, (_, gid, adv) = em_of[k], fonts[k]
                seq = []
                for w1 in part:
                    if seq:
                        seq.append((" ", seq[-1][1] + adv[seq[-1][0]]))
                    seq += [(L.c, L.cx - adv["<" + L.c]) for L in w1["ls"]]
                cur = "".join("<%04x>%.1f " % (gid[c], (adv[c] - (seq[i + 1][1] - x)) / em * 1000) if i + 1 < len(seq) else "<%04x>" % gid[c]
                              for i, (c, x) in enumerate(seq))
                if ln["rgb"]:
                    ops.append("%.3f %.3f %.3f rg" % tuple(ln["rgb"]))
                ops.append("BT /BS%d %.3f Tf %d Tr 1 0 0 1 %.3f %.3f Tm [%s] TJ ET" % (k, em / K, 3 if part[0]["id"] in dead else 0,
                                                                                     seq[0][1] / K, (ln["H"] - ln["base"]) / K, cur))
                if ln["rgb"]:
                    ops.append("%.3f g" % tone)
            part = [w] if w is not None and w["ls"] else []
    return ops


def _page(R, lines, dead, em_of, fonts, strokes, patches, ink, shade=()):
    """Новый лист PDF: линии, буквы, кусочки фото, печати."""
    h, w = R["gray"].shape
    d = fitz.open()
    pg = d.new_page(width=w / K, height=h / K)
    for k, (data, _, _) in fonts.items():
        pg.insert_font(fontname="BS%d" % k, fontbuffer=data)
    ops = ["q"] + ["%.3f %.3f %.3f rg %.3f %.3f %.3f %.3f re f" % (*c, x0 / K, (h - y1) / K, (x1 - x0) / K, (y1 - y0) / K) for x0, y0, x1, y1, c in shade]
    ops.append("%.3f g %.3f G" % (ink, ink))
    ops += ["%.3f w %.3f %.3f m %.3f %.3f l S" % (t / K, a / K, (h - b) / K, c / K, (h - e) / K) for a, b, c, e, t in strokes]
    ops += _runs(lines, dead, em_of, fonts, ink) + ["Q"]
    x = d.get_new_xref()
    d.update_object(x, "<<>>")
    d.xref_set_key(pg.xref, "Contents", "[%d 0 R]" % x)
    names = []
    for i, ((x0, y0, x1, y1), bgra) in enumerate(patches):       # кусочки фото: пишем сами, insert_image на сотне кусочков в разы медленнее
        size, a, c = "/Width %d/Height %d/BitsPerComponent 8" % (x1 - x0, y1 - y0), d.get_new_xref(), d.get_new_xref()
        d.update_object(a, "<</Type/XObject/Subtype/Image/ColorSpace/DeviceGray%s>>" % size)
        d.update_stream(a, bgra[:, :, 3].tobytes())
        d.update_object(c, "<</Type/XObject/Subtype/Image/ColorSpace/DeviceRGB%s/SMask %d 0 R>>" % (size, a))
        d.update_stream(c, bgra[:, :, 2::-1].tobytes())
        names.append("/FP%d %d 0 R" % (i, c))
        ops.append("q %.3f 0 0 %.3f %.3f %.3f cm /FP%d Do Q" % ((x1 - x0) / K, (y1 - y0) / K, x0 / K, (h - y1) / K, i))
    d.update_stream(x, "\n".join(ops).encode("latin-1"))
    if names:
        kind, val = d.xref_get_key(pg.xref, "Resources")
        where, key = (int(val.split()[0]), "XObject") if kind == "xref" else (pg.xref, "Resources/XObject")
        d.xref_set_key(where, key, "<<%s>>" % " ".join(names))
    return d


def _draw(d):
    px = d[0].get_pixmap(matrix=fitz.Matrix(K, K), alpha=False, colorspace=fitz.csGRAY)
    out = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.width)
    fitz.TOOLS.store_shrink(100)                                # раскрытые картинки листа больше не нужны
    return out


def _same(A, B):
    """Сверка двух кусочков: (потеряно, лишнее) долей чернил. Сдвиг в полточки не считается."""
    k = np.ones((3, 3), np.uint8)
    lost = np.clip(A - cv2.dilate(B, k) - .12, 0, None).sum() / max(A.sum(), 1)
    more = np.clip(B - cv2.dilate(A, k) - .12, 0, None).sum() / max(B.sum(), 1)
    return float(lost), float(more)


def _patch(a, ink, box):
    """Кусочек фото с прозрачной бумагой."""
    x0, y0, x1, y1 = box
    q = np.full((y1 - y0, x1 - x0, 4), int(ink * 255), np.uint8)
    q[:, :, 3] = (a[y0:y1, x0:x1] * 255).astype(np.uint8)
    return box, q


def _piece(R, box, mask):
    """Кусочек листа по маске (печать, подпись, остаток): цвет чернил настоящий, бумага прозрачная."""
    x0, y0, x1, y1 = box
    c = (R["color"] if R["color"] is not None else cv2.cvtColor(R["gray"], cv2.COLOR_GRAY2BGR))[y0:y1, x0:x1].astype(np.float32)
    c = np.clip(c / np.maximum(R["paper"], 1) * 255, 0, 255)
    a = (1 - c.min(axis=2) / 255) * mask
    rgb = np.clip((c - 255 * (1 - a[..., None])) / np.maximum(a[..., None], .02), 0, 255)
    return box, np.dstack([rgb, a * 255]).astype(np.uint8)


def _sane(R):
    """После выравнивания листа часть слов может оказаться за краем: их буквы взять неоткуда."""
    H, W = R["gray"].shape
    keep = []
    for q in R["lines"]:
        words = [w for w in q["words"] if w[0].strip() and min(w[2], W) - max(w[1], 0) >= 2]
        if words and min(q["box"][3], H) - max(q["box"][1], 0) >= 4:
            keep.append({**q, "words": words, "text": q["text"] if len(words) == len(q["words"]) else " ".join(w[0] for w in words)})
    R["lines"] = keep


def study(gray, color=None):
    """Медленная часть, один раз на лист: наклон, чтение, подбор шрифта."""
    R = look(gray, color)
    _sane(R)
    R["styles"] = _styles(R)
    return R


def build(gray, color=None):
    return compose(study(gray, color))


def compose(R, said=None):
    """Собирает лист заново. said: ответы человека {номер слова: (текст, левый край, правый край)}; пустой текст: это не слово, оставить картинкой.
    Возвращает (документ, отчёт)."""
    said = said or {}
    H, W = R["gray"].shape
    full = R.pop("cov")                                         # забираем насовсем: каждая копия листа это 35 МБ
    cov, ink = full.copy(), R["ink"].copy()
    pic = R["color"] if R["color"] is not None else cv2.cvtColor(R["gray"], cv2.COLOR_GRAY2BGR)
    R["paper"] = np.percentile(pic[::9, ::9].reshape(-1, 3), 70, axis=0)
    cov[R["tint"]], ink[R["tint"]] = 0, 0
    h, v = OCR._rules(ink)
    strokes, shade = rules(cov, h, v), fills(R, h, v)
    text = cov.copy()
    text[(h | v) > 0] = 0
    bits = ((text > .35) * 255).astype(np.uint8)
    styles, lines, wid, look_of = R["styles"], [], 0, {}
    em_of = {}
    for q, (_, em, each) in zip(R["lines"], styles):
        ln = {"H": H, "words": [], "base": None, "rgb": q.get("rgb")}
        y0, y1 = max(0, q["box"][1] - 2), min(H, q["box"][3] + 3)
        for (t, x0, x1), (path, style) in zip(q["words"], each):
            k = next((i for i, (e, b) in em_of.items() if b == style and abs(e - em) < .07 * e), None)
            if k is None:
                k = len(em_of)
                em_of[k] = (em, style)
                look_of[k] = (path, em)
            font = Ruler(path)
            if said.get(wid, ("",))[0]:
                t, x0, x1 = said[wid]
            w = {"id": wid, "text": t, "box": (int(x0) - 1, y0, int(x1) + 2, y1), "ls": []}
            wid += 1
            ls = letters_of(w, t, x0, x1, y0, y1, bits, font) if t and wid - 1 not in {k for k, v in said.items() if not v[0]} else []
            for L in ls:
                L.key = (k, L.c)
                L.clean = L.clean and L.c != " " and measure(L, text, y0, y1)
                b = font(L.c)
                L.same = (b[0] * em, b[2] * em)                    # отступ и ширина знака из похожего шрифта
                if not L.clean:
                    L.cx = (L.x0 + L.x1) / 2
            w["ls"], w["base"] = ls, _baseline(ls)
            ln["words"].append(w)
        bs = [w["base"] for w in ln["words"] if w["base"]]
        ln["base"] = float(np.median(bs)) if bs else q["box"][3] - .02 * em
        lines.append(ln)
    em_of = {k: e for k, (e, _) in em_of.items()}
    # буквы голосуют
    group = {}
    for ln in lines:
        for w in ln["words"]:
            for L in w["ls"]:
                L.word = ln["base"]
                if L.clean:
                    group.setdefault(L.key, []).append(L)
    size = {k: int(np.ceil(UP * e * 1.7 / 2) * 2) for k, e in em_of.items()}
    forms = {}                                                  # контуры средних букв
    for k in {g[0]: 1 for g in group}:                          # по одному шрифту: увеличенная буква весит больше мегабайта, все сразу не держим
        own = {g: ls for g, ls in ((g, admit(ls, *g, size, look_of)) for g, ls in group.items() if g[0] == k) if ls}
        flat = {}
        for g, ls in own.items():
            m = vote(ls, size[k])
            flat[g], forms[g] = _flat(m), outline(m)
        witness(own, flat, size, look_of)
        PRINTED.clear()
    group = {}
    for ln in lines:
        for w in ln["words"]:
            for L in w["ls"]:
                if L.c != " ":
                    group.setdefault(L.key, []).append(L)
    # из средних букв собираем шрифт
    fonts = {}
    for k, em in em_of.items():
        gl, adv = {}, {" ": .25 * em, "< ": 0.0}
        for (k1, ch), ls in group.items():
            if k1 != k:
                continue
            good = [L for L in ls if L.clean]
            left, wide = float(np.median([L.same[0] for L in ls])), float(np.median([L.same[1] for L in ls]))
            if not good:                                        # ни одного чистого образца: берём печатную букву, ставим по её месту в слове
                b = Ruler(look_of[k][0])(ch)
                adv[ch], adv["<" + ch] = max(1, round(b[2] * EM)) * em / EM, (b[0] + b[1]) / 2 * em
                continue
            cont = forms[k, ch]
            off = float(np.median([L.cx - L.x0 for L in good]))
            up = float(np.median([L.word - L.cy for L in good]))
            gl[ch] = (cont, size[k] / 2, up, left + off, wide)
            adv[ch], adv["<" + ch] = max(1, round(wide * EM / em)) * em / EM, left + off
        data = make_font(gl, "BelovikSkan%d" % (k + 1), em, look_of[k][0])
        f = fitz.Font(fontbuffer=data)
        fonts[k] = (data, {c: f.has_glyph(ord(c)) for c in adv if len(c) == 1}, adv)
    flat = OCR._binary(R["gray"])[0]
    tone = min(.35, float(np.percentile(flat[ink > 0], 12)) / 255) if (ink > 0).any() else 0.0
    # сверка: каждая буква и каждое слово против фото
    dark = lambda q: np.clip((255 - q.astype(np.float32)) / (255 * (1 - tone)), 0, 1)
    shot = lambda dead, patches: OCR.bands(dark, _draw(_page(R, lines, dead, em_of, fonts, strokes, patches, tone)), dtype=np.float32)
    B, dead, doubt, seal = shot(set(), []), set(), [], set()
    main = max(em_of, key=lambda k: sum(len(q) for g, q in group.items() if g[0] == k)) if group else 0
    for ln in lines:
        for w in ln["words"]:
            x0, y0, x1, y1 = w["box"]
            x0, x1 = max(0, x0), min(W, x1)
            lost, more = _same(cov[y0:y1, x0:x1], B[y0:y1, x0:x1])
            worst = 0.0
            for L in w["ls"]:
                a, b = max(0, int(L.x0) - 1), min(W, int(L.x1) + 1)
                if b - a > 1 and cov[y0:y1, a:b].sum() > 3:
                    worst = max(worst, *_same(cov[y0:y1, a:b], B[y0:y1, a:b]))
                else:
                    worst = 1.0
            if w["id"] in said:                                 # человек подтвердил: слово живое, что бы ни говорили свидетели
                if not w["ls"]:
                    dead.add(w["id"])
                continue
            ink_here = float(full[y0:y1, x0:x1].sum())
            if ink_here and float((full[y0:y1, x0:x1] * R["tint"][y0:y1, x0:x1]).sum()) > .4 * ink_here:
                seal.add(w["id"])                               # надпись самой печати: она целиком в слое печати, спрашивать не о чем
                dead.add(w["id"])
                continue
            if w["box"][2] - w["box"][0] < 3:
                dead.add(w["id"])
                continue
            why = "лишние или потерянные чернила" if not w["ls"] or lost > .15 or more > .15 or worst > .35 else ""
            heavy = float(B[y0:y1, x0:x1].sum()) / max(float(cov[y0:y1, x0:x1].sum()), 1)
            if not why and not .84 < heavy < 1.19:
                why = "другая толщина букв"
            if x1 - x0 > 2:                                     # рисунок слова целиком: совпадает ли с фото
                a0, b0 = cv2.GaussianBlur(cov[y0:y1, x0:x1], (0, 0), .7), cv2.GaussianBlur(B[y0:y1, x0:x1], (0, 0), 1.0)
                a0, b0 = a0 - a0.mean(), b0 - b0.mean()
                w["match"] = float((a0 * b0).sum() / max(np.sqrt((a0 * a0).sum() * (b0 * b0).sum()), 1e-6))
                if not why and w["match"] < .9:
                    why = "рисунок слова не совпал"
            why = why or next((f"«{L.c}» {o}" for L in w["ls"] for o in [objection(L)] if o and (L.clean or o != "слиплась" or isinstance(L.vote, tuple))), "")
            k = w["ls"][0].key[0] if w["ls"] else 0
            if not why and w["text"].isupper() and em_of[k] < .8 * em_of[main]:
                why = "маленькие заглавные"
            if not why and any(c in "'`‘’" for c in w["text"]):
                why = "кавычка или сноска"
            if not why and re.search("вьш|ьі|ьi|ьl|[®©™¢€]", w["text"].lower()):
                why = "похоже на ошибку чтения"
            if not why and re.fullmatch(r"[IІlӀ|][.)]?", w["text"]):
                why = "единица или буква?"
            if why:
                dead.add(w["id"])
                doubt.append({"id": w["id"], "px": [x0, x1], "why": why, "text": "".join(L.c for L in w["ls"]) or w["text"], "box": [v / K for v in (x0, y0, x1, y1)], "diff": round(max(lost, more, worst), 2)})
    k3, stamps = np.ones((3, 3), np.uint8), 0
    main_em = em_of[main] if em_of else 40
    for ln in lines:
        for w in ln["words"]:
            if w["id"] in said and w["id"] not in dead:         # человек подтвердил слово: остатки фото под ним больше не нужны
                b = w["box"]
                full[b[1]:b[3], max(0, b[0] - 2):b[2] + 2] = B[b[1]:b[3], max(0, b[0] - 2):b[2] + 2]
            elif w["id"] not in dead:                           # внутри живого слова осталось необъяснённое: оно не сошлось, возвращаем фото
                x0, y0, x1, y1 = max(0, w["box"][0]), w["box"][1], min(W, w["box"][2]), w["box"][3]
                left = ((cov[y0:y1, x0:x1] > .3) & (cv2.dilate(B[y0:y1, x0:x1], k3) < cov[y0:y1, x0:x1] - .2)).astype(np.uint8)
                n, _, st, _ = cv2.connectedComponentsWithStats(left)
                if n > 1 and st[1:, 4].max() > .0035 * main_em ** 2:
                    dead.add(w["id"])
                    doubt.append({"id": w["id"], "px": [x0, x1], "why": "рисунок слова не совпал", "text": "".join(L.c for L in w["ls"]), "box": [v / K for v in (x0, y0, x1, y1)], "diff": 0})
    patches = []
    for ln in lines:
        for w in ln["words"]:
            if w["id"] in dead:
                b = (max(0, w["box"][0]), w["box"][1], min(W, w["box"][2]), w["box"][3])
                patches.append(_piece(R, b, (text[b[1]:b[3], b[0]:b[2]] > 0).astype(np.float32)) if ln["rgb"] else _patch(text, tone, b))
    if R["tint"].any():
        n, _, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(R["tint"].astype(np.uint8), np.ones((25, 25), np.uint8)))
        for x, y, bw, bh, _ in st[1:]:
            patches.append(_piece(R, (x, y, x + bw, y + bh), R["tint"][y:y + bh, x:x + bw]))
            stamps += 1
    # закон сохранения чернил: всё, что осталось необъяснённым (и под печатью тоже), кладём кусочком фото
    B = None
    B = shot(dead, patches)
    rest = OCR.bands(lambda f, b: (f > .3) & (cv2.dilate(b, k3) < f - .2), full, B, dtype=np.uint8, edge=1)
    n, lab, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(rest, k3))
    dust = 0.0
    for i in range(1, n):
        x, y, bw, bh, _ = st[i]
        m = (lab[y:y + bh, x:x + bw] == i).astype(np.float32)
        body = float((full[y:y + bh, x:x + bw] * rest[y:y + bh, x:x + bw] * m).sum())
        if body < 6:
            dust += float((full[y:y + bh, x:x + bw] * m).sum())
        else:
            patches.append(_piece(R, (x, y, x + bw, y + bh), m))
            for ln in lines if body > .011 * main_em ** 2 else ():     # чернила есть, а буквы нет: рядом пропущен знак (запятая, точка, сноска)
                for w in ln["words"]:
                    a = w["box"]
                    if w["id"] not in dead and w["id"] not in said and a[0] - .35 * main_em < x + bw and x < a[2] + .35 * main_em and a[1] < y + bh / 2 < a[3] + .1 * main_em and bh < main_em:
                        doubt.append({"id": w["id"], "px": [min(a[0] + 1, x + 1), max(a[2] - 2, x + bw - 1)], "why": "рядом непрочитанный знак", "text": "".join(L.c for L in w["ls"]), "box": [v / K for v in (min(a[0], x), a[1], max(a[2], x + bw), a[3])], "diff": 0})
    doc = _page(R, lines, dead, em_of, fonts, strokes, patches, tone, shade)
    B = lab = None
    B = shot(dead, patches)
    over = lambda a, b: float(OCR.bands(lambda p, q: np.clip(p - cv2.dilate(q, k3) - .12, 0, None), a, b, dtype=np.float32, edge=1).sum() / max(a.sum(), 1))
    lost, more = over(full, B), over(B, full)
    words = sum(len(ln["words"]) for ln in lines) - len(seal)
    doubt.sort(key=lambda q: q["id"])
    return doc, {"words": words, "alive": words - len(dead - seal), "letters": sum(len(q) for q in group.values()), "shapes": len(group), "lines": len(strokes),
                 "stamps": stamps, "fills": len(shade), "lost": round(100 * lost, 2), "extra": round(100 * more, 2), "dust": round(100 * dust / max(float(full.sum()), 1), 2),
                 "angle": round(R["angle"], 2), "doubt": doubt, "match": [round(w["match"], 3) for ln in lines for w in ln["words"] if "match" in w], "votes": [([v / K for v in w["box"]], [(L.c, L.vote) for L in w["ls"]], w["id"] in dead) for ln in lines for w in ln["words"]]}


def main():
    """Отдельный процесс (PyMuPDF нельзя звать из двух потоков). Папка работы: sheet.png на входе, said.json с ответами; на выходе page.pdf и report.json."""
    import json
    import os
    import pickle
    import sys
    job = sys.argv[1]
    with open(os.path.join(job, "meta.json"), encoding="utf-8") as f:
        globals()["K"] = json.load(f)["k"]                      # точек листа на пункт (у листов больше А4 меньше обычного)
    data, words, said = os.path.join(job, "study.pkl"), os.path.join(job, "said.json"), {}
    here = OCR.TESSDATA
    if os.path.exists(data):
        with open(data, "rb") as f:                             # свой же временный файл, записан этим модулем
            R = pickle.load(f)
        R["cov"], R["ink"] = coverage(R["gray"])
        with open(words, encoding="utf-8") as f:
            said = {int(k): tuple(v) for k, v in json.load(f).items()}
    else:
        os.chdir(here)                                          # Tesseract не открывает словари, если в пути русские буквы
        OCR.TESSDATA = "."
        bgr = cv2.imdecode(np.fromfile(os.path.join(job, "sheet.png"), np.uint8), cv2.IMREAD_COLOR)
        R = study(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), bgr)
        with open(data, "wb") as f:
            pickle.dump({k: v for k, v in R.items() if k not in ("cov", "ink")}, f, protocol=5)      # их быстрее посчитать, чем хранить
    doc, rep = compose(R, said)
    rep.pop("votes")
    rep.pop("match")
    import base64
    pic = R["color"] if R["color"] is not None else R["gray"]
    seen = set()
    rep["doubt"] = [q for q in rep["doubt"] if not (q["id"] in seen or seen.add(q["id"]))]
    for q in rep["doubt"]:                                      # кусочек фото для вопроса человеку
        x0, y0, x1, y1 = (int(v * K) for v in q["box"])
        cut = pic[max(0, y0 - 6):y1 + 6, max(0, x0 - 16):x1 + 16]
        q["img"] = "data:image/jpeg;base64," + base64.b64encode(cv2.imencode(".jpg", cut, [1, 88])[1]).decode()
    with open(os.path.join(job, "page.pdf"), "wb") as f:
        f.write(doc.tobytes(garbage=4, deflate=True))
    with open(os.path.join(job, "report.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, default=float)


if __name__ == "__main__":
    main()
