# -*- coding: utf-8 -*-
"""Правка строк на скане: какая это гарнитура, какие слова поменялись, что стереть и что вписать."""
import re

import cv2
import numpy as np
import pymupdf as fitz

CANDIDATES = [(f, b, i) for f in ("times", "arial", "calibri") for b, i in ((False, False), (True, False), (False, True))]


def _ink(gray):
    """Картинка букв, обрезанная по чернилам: 0..1."""
    if not gray.size:
        return None
    lo, hi = float(gray.min()), float(np.percentile(gray, 90))
    a = np.clip((hi - gray.astype(np.float32)) / max(hi - lo, 1), 0, 1)
    ys, xs = np.where(a > .45)
    if len(xs) < 8:
        return None
    return a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def draw(path, text, height):
    """Рисует текст шрифтом path и возвращает буквы, обрезанные по чернилам."""
    d = fitz.open()
    size = 60
    w = fitz.Font(fontfile=path).text_length(text, fontsize=size)
    pg = d.new_page(width=w + 60, height=size * 2.2)
    pg.insert_text((30, size * 1.4), text, fontsize=size, fontname="m", fontfile=path)
    k = max(.4, min(2.0, height / size * 1.3))
    px = pg.get_pixmap(matrix=fitz.Matrix(k, k), alpha=False, colorspace=fitz.csGRAY)
    return _ink(np.frombuffer(px.samples, np.uint8).reshape(px.height, px.width))


def match_font(gray, text, font_path, usual=None, only=None, pen=None):
    """Подбирает гарнитуру по картинке: рисует тот же текст каждым шрифтом и сравнивает точки и пропорции.
    usual: {(гарнитура, жирный, курсив): доля строк листа}. Мелкие буквы похожи во всех шрифтах, и тогда решают соседи."""
    u = (usual or {}).items()
    near = lambda k: .18 * sum(v for q, v in u if q[0] == k[0]) + .12 * sum(v for q, v in u if q[1:] == k[1:])
    return max(font_scores(gray, text, font_path, only, pen).items(), key=lambda q: q[1] + near(q[0]))[0]


def font_scores(gray, text, font_path, only=None, pen=None):
    src = _ink(gray)
    if src is None or not text.strip():
        return {("times", False, False): 0.0}
    H = 48
    W = max(8, int(src.shape[1] * H / src.shape[0]))
    a = cv2.GaussianBlur(cv2.resize(src, (W, H), interpolation=cv2.INTER_AREA), (0, 0), 1.2)
    out = {}
    for fam, b, i in CANDIDATES:
        if only and fam != only:
            continue
        path = font_path(fam, b, i)
        t = (pen or draw)(path, text, H) if path else None
        if t is None:
            continue
        ratio = (t.shape[1] / t.shape[0]) / (src.shape[1] / src.shape[0])
        c = cv2.GaussianBlur(cv2.resize(t, (W, H), interpolation=cv2.INTER_AREA), (0, 0), 1.2)
        same = float(np.corrcoef(a.ravel(), c.ravel())[0, 1])
        weight = abs(float(a.mean()) - float(c.mean())) / max(float(a.mean()), .02)
        out[fam, b, i] = float(same - .9 * abs(np.log(ratio)) - .35 * weight - (.03 if i else 0))
    return out or {("times", False, False): 0.0}


def even_ink(gray, path, text, paper, core):
    """Насколько тёмными рисовать буквы, чтобы слово было таким же чёрным, как на скане. У мелкого шрифта штрихи размыты,
    середина бледная, но сумма черноты при размытии не меняется: по ней и считаем. Серый уровень 0..255, не светлее core."""
    t = draw(path, text, 60)
    if t is None:
        return core
    dark = float(np.clip(paper - gray.astype(np.float32) - 6, 0, None).sum())
    ys, xs = np.where(gray < (paper + core) / 2)
    if len(xs) < 8:
        return core
    area = (ys.max() - ys.min() + 1) * (xs.max() - xs.min() + 1)
    return min(core, max(0.0, paper - dark / max(float(t.mean()) * area, 1.0)))


def split_change(old, new):
    """Одинаковые слова в начале и в конце остаются точками скана: (сколько слов слева, сколько справа, новая середина)."""
    a, b = old.split(), new.split()
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    j = 0
    while j < min(len(a), len(b)) - i and a[-1 - j] == b[-1 - j]:
        j += 1
    return i, j, " ".join(b[i:len(b) - j])


def baseline(gray, text):
    """Где стоит нижний край букв без хвостиков (доля высоты рамки сверху)."""
    if not re.search(r"[уруфцщдҷқҳўӯ,;()gjpqyQ«»]", text):
        return 1.0
    ink = _ink(gray)
    if ink is None:
        return .8
    rows = (ink > .45).sum(axis=1).astype(np.float32)
    n = len(rows)
    lo = int(n * .55)
    drop = rows[lo:-1] - rows[lo + 1:]
    return min(1.0, (lo + int(np.argmax(drop)) + 1) / n) if len(drop) else .8
