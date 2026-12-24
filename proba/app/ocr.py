# -*- coding: utf-8 -*-
"""Чтение текста на сканах без интернета (Tesseract внутри PyMuPDF, словари в app/tessdata).

Таблицы Tesseract читает плохо: путает сетку с буквами и пропускает ячейки. Поэтому строки и ячейки
находим сами, складываем их в один ровный столбик, читаем столбик и возвращаем каждое слово на его место.
"""
import os
import re

import cv2
import numpy as np
import pymupdf

HERE = os.path.dirname(os.path.abspath(__file__))
TESSDATA = os.path.join(HERE, "tessdata")
LANGS = "tgk+rus+eng"          # порядок важен: с русским впереди таджикские қ, ҳ, ӣ читались как к, х, й
DPI = 300
MM = DPI / 25.4


def available():
    return all(os.path.exists(os.path.join(TESSDATA, k + ".traineddata")) for k in LANGS.split("+"))


def bands(f, *a, dtype, edge=0, step=256):
    """f(*a) для картинок во весь лист, но полосами: промежуточные копии не занимают сотни мегабайт (важно на телефоне).
    edge: сколько соседних строк нужно f сверху и снизу (для расширения пятен)."""
    h, out = a[0].shape[0], np.empty(a[0].shape[:2], dtype)
    for y in range(0, h, step):
        s = max(0, y - edge)
        out[y:y + step] = f(*[q[s:y + step + edge] for q in a])[y - s:y - s + step]
    return out


def _binary(gray):
    """Чернила = 255. Порог местный: выдерживает тени и серую бумагу."""
    k = int(8 * MM) | 1
    bg = cv2.medianBlur(cv2.resize(gray, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA), min(k // 4 | 1, 255))
    bg = cv2.resize(bg, (gray.shape[1], gray.shape[0]), interpolation=cv2.INTER_LINEAR)
    bg = np.maximum(bg, np.uint8(.55 * np.percentile(gray[::8, ::8], 85)))      # темнее этого уже не тень, а краска
    flat = bands(lambda g, b: np.clip(g.astype(np.float32) / np.maximum(b, 1) * 255, 0, 255), gray, bg, dtype=np.uint8)
    t, _ = cv2.threshold(flat, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    t = min(max(t, 110), 205)
    return flat, (flat < t).astype(np.uint8) * 255


def _unfill(flat, ink):
    """Тёмные полосы с белыми буквами (шапки таблиц): переворачиваем, чтобы буквы стали тёмными."""
    solid = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((int(1.0 * MM), int(2.5 * MM)), np.uint8))
    solid = cv2.morphologyEx(solid, cv2.MORPH_CLOSE, np.ones((int(2 * MM), int(9 * MM)), np.uint8))
    n, _, stat, _ = cv2.connectedComponentsWithStats(solid)
    for x, y, w, h, a in stat[1:]:
        if w > 12 * MM and 3 * MM < h < 25 * MM and a > .8 * w * h and (ink[y:y + h, x:x + w] > 0).mean() > .55:
            p = flat[y:y + h, x:x + w]
            lo, hi = np.percentile(p, 30), max(int(p.max()), 1)
            q = 255 - np.clip((p.astype(np.float32) - lo) / max(hi - lo, 1) * 255, 0, 255)
            flat[y:y + h, x:x + w] = q.astype(np.uint8)
            ink[y:y + h, x:x + w] = (q < 128).astype(np.uint8) * 255
            for yy in (slice(y - 4, y + 5), slice(y + h - 5, y + h + 4)):       # кромка полосы не буквы
                flat[yy, x:x + w], ink[yy, x:x + w] = 255, 0


def _rules(ink):
    """Линии таблиц и подчёркивания: длинные тонкие полоски."""
    h = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, int(9 * MM)), np.uint8))
    v = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((int(6.5 * MM), 1), np.uint8))
    thick = cv2.morphologyEx(h | v, cv2.MORPH_OPEN, np.ones((int(1.2 * MM),) * 2, np.uint8))   # заливка, а не линия
    return cv2.dilate(h & ~thick, np.ones((5, 3), np.uint8)), cv2.dilate(v & ~thick, np.ones((3, 5), np.uint8))


def _lines(ink, v):
    """Прямоугольники строк. Каждая буква ищет соседей по своему росту, поэтому крупный заголовок и мелкая
    сноска собираются одинаково, а рамка или печать не проглатывает строки внутри себя."""
    _, _, stat, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    st = stat[1:][stat[1:, 4] >= 6].astype(np.int32)
    if not len(st):
        return []
    w, h = st[:, 2], st[:, 3]
    tall = (h > .95 * MM) & (h < 11 * MM) & (w < 16 * MM) & (w < 7 * h)
    big, small = st[tall], st[~tall & (h < 4 * MM) & (w < 30 * MM)]
    if len(big) < 2:
        return []
    big = big[np.argsort(big[:, 0])]
    x0, y0, x1, y1 = big[:, 0], big[:, 1], big[:, 0] + big[:, 2], big[:, 1] + big[:, 3]
    hh = big[:, 3].astype(np.float32)
    root = list(range(len(big)))

    def top(i):
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i

    def wall(ax1, bx0, ya, yb):
        return bx0 > ax1 and yb > ya and v[ya:yb, ax1:bx0].any()

    for i in range(len(big)):
        j1 = np.searchsorted(x0, x1[i] + 1.6 * 11 * MM)
        js = np.arange(i + 1, j1)
        if not len(js):
            continue
        ov = np.minimum(y1[i], y1[js]) - np.maximum(y0[i], y0[js])
        lo, hi = np.minimum(hh[i], hh[js]), np.maximum(hh[i], hh[js])
        ok = js[(ov > .5 * lo) & (hi < 2.7 * lo) & (x0[js] - x1[i] < 1.45 * hi)]
        for j in ok[:6]:
            if top(i) != top(j) and not wall(x1[i], x0[j], max(y0[i], y0[j]), min(y1[i], y1[j])):
                root[top(j)] = top(i)
    group = {}
    for i in range(len(big)):
        r = top(i)
        g = group.get(r)
        if g is None:
            group[r] = [int(x0[i]), int(y0[i]), int(x1[i]), int(y1[i]), [hh[i]]]
        else:
            g[0], g[1], g[2], g[3] = min(g[0], int(x0[i])), min(g[1], int(y0[i])), max(g[2], int(x1[i])), max(g[3], int(y1[i]))
            g[4].append(hh[i])
    rows = [g[:4] + [float(np.median(g[4])), len(g[4])] for g in group.values()]
    rows = [r for r in rows if r[3] - r[1] < 2.9 * r[4]]            # сцепившиеся узоры и печати не строки
    if not rows:
        return []
    R = np.array([r[:5] for r in rows], np.float32)
    for sx, sy, sw, sh, _ in small:                                 # точки, запятые, тире, чёрточки над буквами
        cx, cy = sx + sw / 2, sy + sh / 2
        H = R[:, 4]
        near = np.where((cy > R[:, 1] - .6 * H) & (cy < R[:, 3] + .5 * H) & (sx < R[:, 2] + 1.3 * H) & (sx + sw > R[:, 0] - 1.3 * H))[0]
        if len(near):
            k = near[np.argmin(np.abs((R[near, 1] + R[near, 3]) / 2 - cy))]
            if wall(int(R[k, 2]), sx, sy, sy + sh) or wall(sx + sw, int(R[k, 0]), sy, sy + sh) or sw > 12 * H[k]:
                continue
            R[k, 0], R[k, 1] = min(R[k, 0], sx), min(R[k, 1], sy)
            R[k, 2], R[k, 3] = max(R[k, 2], sx + sw), max(R[k, 3], sy + sh)
    rows = sorted([[int(a) for a in r[:4]] + [float(r[4])] for r in R], key=lambda r: r[0])
    out = []
    for r in rows:                                                  # куски одной строки, разделённые тире или широким пробелом
        for o in out:
            lo = min(r[3] - r[1], o[3] - o[1])
            if (min(r[3], o[3]) - max(r[1], o[1]) > .6 * lo and max(r[4], o[4]) < 1.5 * min(r[4], o[4])
                    and r[0] - o[2] < 1.7 * max(r[4], o[4]) and not wall(o[2], r[0], max(r[1], o[1]), min(r[3], o[3]))):
                o[1], o[2], o[3] = min(o[1], r[1]), max(o[2], r[2]), max(o[3], r[3])
                break
        else:
            out.append(r)
    return [o[:4] for o in out]


def _tess(img):
    ok, png = cv2.imencode(".png", cv2.cvtColor(img, cv2.COLOR_GRAY2BGR))   # серую картинку движок читает пустой
    px = pymupdf.Pixmap(png.tobytes())
    px.set_dpi(DPI, DPI)
    with pymupdf.open("pdf", px.pdfocr_tobytes(compress=False, language=LANGS, tessdata=TESSDATA)) as d:
        raw = d[0].get_text("rawdict")
    k, words = DPI / 72, []
    for b in raw["blocks"]:
        for ln in b.get("lines", ()):
            w = []
            for c in (c for sp in ln["spans"] for c in sp["chars"]):
                x0, y0, x1, y1 = (v * k for v in c["bbox"])
                if c["c"].isspace() or (w and x0 - w[-1][3] > .28 * (y1 - y0)):
                    words.append(w)
                    w = []
                if not c["c"].isspace():
                    w.append((c["c"], x0, y0, x1, y1))
            words.append(w)
    return [w for w in words if w]


def _junk(t):
    """Узор рамки или герб, принятый за буквы."""
    a = [c for c in t.lower() if c.isalnum()]
    return not a or (len(a) > 6 and len(set(a)) < .3 * min(len(a), 24) and not any(c.isdigit() for c in a))


_CYR, _LAT = "АВЕКМНОРСТХаеорсухІіЅѕЈј", "ABEKMHOPCTXaeopcyxIiSsJj"
_TO_LAT, _TO_CYR = str.maketrans(_CYR, _LAT), str.maketrans(_LAT[:18], _CYR[:18])


def _own(w, same):
    """Чьи буквы в слове: «к» кириллица, «л» латиница, пусто, если все буквы похожи (А15, ТСО)."""
    a = [c for c in w if c.isalpha() and c not in same]
    cyr = sum("\u0400" <= c <= "\u04ff" for c in a)
    return "" if not a or 2 * cyr == len(a) else ("к" if 2 * cyr > len(a) else "л")


def _alphabet(t):
    """В одном слове не бывает русских и английских букв сразу: похожие (А и A, С и C) приводим к алфавиту слова или строки."""
    words = t.replace("‚", ",").replace("‘", "'").split(" ")     # движок иногда отдаёт запятую нижней кавычкой: на вид одно и то же
    own = [_own(w, _CYR + _LAT) for w in words]
    line = set(own) - {""}
    line = line.pop() if len(line) == 1 else ""
    out = []
    for w, o in zip(words, own):
        o = o or line
        if o == "л":
            w = w.translate(_TO_LAT)
        elif o == "к":
            w = w.translate(_TO_CYR)
            w = "аз" if w in ("а3", "aз") else re.sub(r"^r([.,]?)$", r"г\1", w)
        out.append(w)
    return re.sub(r"(?<!\w)[0OО]{3}[PР][1IІl|]0(?=\d{9,12}(?!\d))", "000PI0", " ".join(out))      # номер банковской проводки


def _tidy(t):
    t = re.sub(r"(?<!\w)(?:Мо|Ме|М°|Nо|No|Ne|№о)\s?(?=\d)", "№ ", t)
    t = re.sub(r"№(?=[\w])", "№ ", t)
    return _alphabet(" ".join(t.split()))


def _snap(words, b, text):
    """Границы слов по самим чернилам: движок отдаёт их с ошибкой в несколько точек, и промежутки после правки плыли."""
    cols = np.where(text[b[1]:b[3], b[0]:b[2]].any(axis=0))[0]
    if not len(cols) or not words:
        return words
    cols = cols + b[0]
    holes = [(int(p) + 1, int(q)) for p, q in zip(cols, cols[1:]) if q - p > 1]
    words[0][1], words[-1][2] = float(cols[0]), float(cols[-1] + 1)
    for w, u in zip(words, words[1:]):
        lo, hi = (w[1] + w[2]) / 2, (u[1] + u[2]) / 2
        near = [h for h in holes if h[1] > lo and h[0] < hi]
        if near:
            w[2], u[1] = map(float, max(near, key=lambda h: h[1] - h[0] - .2 * abs((h[0] + h[1]) / 2 - (w[2] + u[1]) / 2)))
    return words


def read(gray):
    """Строки скана: [{text, box (точки картинки), words}] сверху вниз. gray: серая картинка 300 dpi."""
    flat, ink = _binary(gray)
    _unfill(flat, ink)
    h, v = _rules(ink)
    clean = flat.copy()
    rule = (h | v) > 0
    clean[rule] = 255
    text = ink.copy()
    text[rule] = 0
    lines = _lines(text, v)
    if not lines:
        return []
    pad, gap = int(1.0 * MM), int(2.6 * MM)
    W = max(b[2] - b[0] for b in lines) + 2 * pad + 40
    out = []
    parts, H = [[]], 0
    for b in lines:                                       # столбик не выше 6000 точек: так Tesseract быстрее и точнее
        bh = b[3] - b[1] + gap
        if H + bh > 6000:
            parts.append([])
            H = 0
        parts[-1].append(b)
        H += bh
    for part in parts:
        H = sum(b[3] - b[1] + gap for b in part) + gap
        col = np.full((H, W), 255, np.uint8)
        y, place = gap, []
        for b in part:
            x0, y0, x1, y1 = b
            col[y:y + y1 - y0, pad:pad + x1 - x0] = clean[y0:y1, x0:x1]
            place.append((y, y + y1 - y0, b))
            y += y1 - y0 + gap
        rows = [[] for _ in place]
        mids = np.array([(a + c) / 2 for a, c, _ in place])
        for w in _tess(col):
            rows[int(np.argmin(np.abs(mids - (w[0][2] + w[0][4]) / 2)))].append(w)
        for (_, _, b), ws in zip(place, rows):
            ws.sort(key=lambda w: w[0][1])
            t = _tidy(" ".join("".join(c[0] for c in w) for w in ws))
            if not _junk(t):
                wall = v[(b[1] + b[3]) // 2]                      # линии таблицы слева и справа от строки
                right, left = np.where(wall[b[2] + 2:])[0], np.where(wall[:max(0, b[0] - 1)])[0]
                put = _snap([["".join(c[0] for c in w), w[0][1] - pad + b[0], w[-1][3] - pad + b[0]] for w in ws], b, text)
                if len(put) == len(t.split()):
                    put = [[q, x0, x1] for q, (_, x0, x1) in zip(t.split(), put)]
                out.append({"text": t, "box": b, "stop": int(b[2] + 2 + right[0]) if len(right) else None,
                            "start": int(left[-1]) + 1 if len(left) else None, "words": put})
    out.sort(key=lambda r: (round((r["box"][1] + r["box"][3]) / 2 / (3 * MM)), r["box"][0]))
    return out


def main():
    """Отдельный процесс: картинка на входе, строки в JSON на выходе. Окно программы при этом не ждёт."""
    import json
    import sys
    global TESSDATA
    os.chdir(TESSDATA)          # Tesseract не открывает словари, если в пути русские буквы (C:\\Users\\Умед): даём ему короткий путь «здесь»
    TESSDATA = "."
    g = cv2.imdecode(np.frombuffer(sys.stdin.buffer.read(), np.uint8), cv2.IMREAD_GRAYSCALE)
    res = [{"text": r["text"], "box": [int(v) for v in r["box"]], "stop": r["stop"], "start": r["start"],
            "words": [[w, round(float(a), 1), round(float(b), 1)] for w, a, b in r["words"]]} for r in read(g)]
    sys.stdout.buffer.write(b"\n@@" + json.dumps(res, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
