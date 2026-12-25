# -*- coding: utf-8 -*-
"""Сканер: фото документа -> ровный чистый лист.

1) find_quad  находит на фото углы листа;
2) flatten    вырезает лист и выпрямляет (как будто снимали строго сверху);
   unbend     распрямляет волну и загнутые углы самой бумаги по строкам и линиям таблиц;
3) enhance    убирает тени и желтизну. Главное отличие от обычных сканеров: чёрный текст и ЦВЕТНЫЕ
              чернила обрабатываются отдельно, поэтому синяя мокрая печать остаётся синей, а не чернеет.
"""
import io

import cv2
import numpy as np
from PIL import Image, ImageOps

A4 = 297 / 210
CARD = 85.6 / 53.98                          # удостоверение, банковская карта
MODES = ("color", "gray", "photo")


def load(data):
    """Фото из байтов -> картинка BGR (с учётом поворота телефона)."""
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    if img.mode != "RGB":
        img = img.convert("RGB")
    if max(img.size) > 5000:
        img.thumbnail((5000, 5000), Image.LANCZOS)
    out = np.array(img)
    img = None
    for y in range(0, len(out), 256):                       # меняем местами красный и синий на месте, без ещё одной копии фото
        out[y:y + 256] = out[y:y + 256, :, ::-1].copy()
    return out


# ------------------------------------------------------------- углы листа ----
def _order(p):
    """Углы по порядку: левый верх, правый верх, правый низ, левый низ."""
    p = np.asarray(p, np.float32).reshape(4, 2)
    c = p.mean(axis=0)
    p = p[np.argsort(np.arctan2(p[:, 1] - c[1], p[:, 0] - c[0]))]
    return np.roll(p, -int(np.argmin(p.sum(axis=1))), axis=0)


def _quads(mask, area):
    """Четырёхугольники из маски."""
    found = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[-2]
    for c in sorted(found, key=cv2.contourArea, reverse=True)[:3]:
        hull = cv2.convexHull(c)
        ha = cv2.contourArea(hull)
        if ha < 0.10 * area:
            break
        per = cv2.arcLength(hull, True)
        for eps in (0.01, 0.015, 0.02, 0.03, 0.04, 0.06, 0.08):
            q = cv2.approxPolyDP(hull, eps * per, True)
            if len(q) == 4:
                yield _order(q), cv2.contourArea(c) / ha
                break
            if len(q) < 4:
                break
        box = cv2.boxPoints(cv2.minAreaRect(hull))
        if ha > 0.86 * cv2.contourArea(box):
            yield _order(box), cv2.contourArea(c) / ha


def _refine(quad, gray):
    """Уточняет каждую сторону: ищет самый резкий перепад рядом с ней и проводит прямую по точкам."""
    h, w = gray.shape
    g = cv2.GaussianBlur(gray, (5, 5), 0).astype(np.float32)
    lines = []
    for i in range(4):
        a, b = quad[i], quad[(i + 1) % 4]
        d = b - a
        ln = np.hypot(*d)
        if ln < 20:
            return quad
        nrm = np.array([-d[1], d[0]]) / ln
        t = np.linspace(0.08, 0.92, 60)[:, None]
        off = np.arange(-9, 10)
        base = a + t * d
        px = base[:, None, :] + off[None, :, None] * nrm
        xs, ys = np.clip(px[..., 0], 0, w - 1).astype(np.float32), np.clip(px[..., 1], 0, h - 1).astype(np.float32)
        v = cv2.remap(g, xs, ys, cv2.INTER_LINEAR)
        gr = np.abs(v[:, 2:] - v[:, :-2])
        k = gr.argmax(axis=1)
        good = gr.max(axis=1) > 12
        if good.sum() < 20:
            lines.append((a, d / ln))
            continue
        pts = (base + (off[1:-1][k])[:, None] * nrm)[good].astype(np.float32)
        vx, vy, x0, y0 = cv2.fitLine(pts, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        lines.append((np.array([x0, y0]), np.array([vx, vy])))
    out = []
    for i in range(4):
        (p, u), (q, v) = lines[i - 1], lines[i]
        m = np.array([[u[0], -v[0]], [u[1], -v[1]]])
        if abs(np.linalg.det(m)) < 1e-3:
            return quad
        s = np.linalg.solve(m, q - p)
        out.append(p + s[0] * u)
    out = np.array(out, np.float32)
    return out if np.abs(out - quad).max() < 0.05 * max(h, w) else quad


def ready_picture(bgr):
    """Готовая картинка (снимок экрана, макет, чистый скан), а не фото: кромка со всех сторон идеально ровная, у камеры там всегда зерно.
    Такую берём целиком и ничего в ней не меняем."""
    g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    k = np.ones((3, 3), np.uint8)
    even = (cv2.dilate(g, k) - cv2.erode(g, k)) <= 1
    m = max(4, min(g.shape) // 50)
    return min(float(x.mean()) for x in (even[:m], even[-m:], even[:, :m], even[:, -m:])) > .9


def find_quad(bgr):
    """(углы в долях 0..1, уверенность 0..1). Не нашёл лист: весь кадр, уверенность 0."""
    full = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], np.float32)
    H, W = bgr.shape[:2]
    s = 720 / max(H, W)
    im = cv2.resize(bgr, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    h, w = im.shape[:2]
    area = h * w
    gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    lab = cv2.GaussianBlur(cv2.cvtColor(im, cv2.COLOR_BGR2LAB), (7, 7), 0).astype(np.float32)
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))
    big = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25))
    masks = []
    # 1) бумага светлая и бесцветная
    chroma = np.hypot(lab[..., 1] - 128, lab[..., 2] - 128)
    paper = np.clip(lab[..., 0] - 1.6 * chroma, 0, 255).astype(np.uint8)
    masks.append(cv2.threshold(paper, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1])
    # 2) отличается от стола (цвет стола берём с краёв кадра)
    m = max(6, min(h, w) // 40)
    ring = np.concatenate([lab[:m].reshape(-1, 3), lab[-m:].reshape(-1, 3), lab[:, :m].reshape(-1, 3), lab[:, -m:].reshape(-1, 3)])
    dist = np.linalg.norm(lab - np.median(ring, axis=0), axis=2)
    masks.append(cv2.threshold(np.clip(dist * 2, 0, 255).astype(np.uint8), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1])
    masks = [cv2.morphologyEx(cv2.morphologyEx(x, cv2.MORPH_CLOSE, big), cv2.MORPH_OPEN, kern) for x in masks]
    # 3) контур по резким границам (белый лист на светлом столе)
    smooth = cv2.bilateralFilter(gray, 9, 40, 9)
    for lo, hi in ((20, 60), (50, 150)):
        e = cv2.dilate(cv2.Canny(smooth, lo, hi), np.ones((5, 5), np.uint8))
        ff = cv2.copyMakeBorder(e, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
        cv2.floodFill(ff, None, (0, 0), 128)
        masks.append(cv2.erode(np.where(ff[1:-1, 1:-1] == 128, 0, 255).astype(np.uint8), np.ones((5, 5), np.uint8)))
    grad = cv2.GaussianBlur(cv2.magnitude(cv2.Sobel(smooth, cv2.CV_32F, 1, 0), cv2.Sobel(smooth, cv2.CV_32F, 0, 1)), (7, 7), 0)
    norm = np.percentile(grad, 97) + 1e-3
    best, score = None, 0.0
    for mask in masks:
        for q, solid in _quads(mask, area):
            a = cv2.contourArea(q) / area
            v = np.roll(q, -1, axis=0) - q
            ln = np.linalg.norm(v, axis=1)
            if ln.min() < 40:
                continue
            cos = [abs(float(v[i] @ v[i - 1]) / (ln[i] * ln[i - 1])) for i in range(4)]
            if max(cos) > 0.55:
                continue
            sup = []
            for i in range(4):
                p = q[i] + np.linspace(0.06, 0.94, 50)[:, None] * v[i]
                x, y = np.clip(p[:, 0], 0, w - 1).astype(int), np.clip(p[:, 1], 0, h - 1).astype(int)
                border = (p[:, 0] < 4) | (p[:, 1] < 4) | (p[:, 0] > w - 5) | (p[:, 1] > h - 5)
                sup.append(np.where(border, 0.35, np.clip(grad[y, x] / norm, 0, 1)).mean())
            sc = (0.35 + 0.65 * min(a / 0.5, 1)) * (0.25 + 0.75 * np.mean(sup)) * (1 - 0.6 * max(cos)) * solid
            if sc > score:
                best, score = q, sc
    if best is None or score < 0.18:
        return full, 0.0
    best = _refine(best, gray)
    return np.clip(best / np.array([w, h], np.float32), 0, 1), float(min(1, score))


# ---------------------------------------------------------- выпрямление ----
def true_ratio(q, W, H):
    """Настоящее отношение высоты листа к ширине. На фото дальний край короче, поэтому просто измерить стороны
    нельзя: восстанавливаем лист в пространстве (камера телефона: фокусное около 0,78 длинной стороны кадра)."""
    f, c = 0.78 * max(W, H), np.array([W / 2, H / 2])
    a, b, d, e = (np.append((np.asarray(p, float) - c) / f, 1.0) for p in q)      # ЛВ, ПВ, ПН, ЛН: лучи из камеры
    # d = параллелограмм: a + d = b + e, ищем расстояния по лучам
    m = np.column_stack([b, e, -d])
    if abs(np.linalg.det(m)) < 1e-9:
        return None
    kb, ke, kd = np.linalg.solve(m, a)
    if min(kb, ke, kd) <= 0:
        return None
    return float(np.linalg.norm(ke * e - a) / np.linalg.norm(kb * b - a))


def flatten(bgr, quad, rot=0, limit=3508):
    """Вырезает лист по углам и выпрямляет. Почти A4 становится ровно A4."""
    H, W = bgr.shape[:2]
    q = np.asarray(quad, np.float32)
    if np.abs(q - np.array([[0, 0], [1, 0], [1, 1], [0, 1]], np.float32)).max() < .004:      # весь кадр: пропорции не трогаем
        k = min(limit / max(W, H), 1)
        out = cv2.resize(bgr, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else bgr.copy()
        return np.ascontiguousarray(np.rot90(out, -(int(rot) // 90 % 4)))
    q = q * np.array([W, H], np.float32)
    c = q.mean(axis=0)
    q = c + (q - c) * 0.996                    # чуть внутрь, чтобы не захватить кромку стола
    top, right, bot, left = (np.linalg.norm(q[(i + 1) % 4] - q[i]) for i in range(4))
    w, h = max(top, bot), max(left, right)
    if w < 8 or h < 8:
        raise ValueError("слишком маленькая область")
    r = true_ratio(q, W, H) or h / w
    side = max(r, 1 / r)
    known = A4 if 1.24 < side < 1.52 else CARD if abs(side - CARD) < .06 else side       # допуск на неточность углов
    r = known if r > 1 else 1 / known
    if r > h / w:                              # растягиваем укороченную сторону, ничего не теряя
        h = w * r
    else:
        w = h / r
    k = min(limit / max(w, h), 1.15)
    w, h = max(8, int(round(w * k))), max(8, int(round(h * k)))
    m = cv2.getPerspectiveTransform(q.astype(np.float32), np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], np.float32))
    out = cv2.warpPerspective(bgr, m, (w, h), flags=cv2.INTER_CUBIC if k > 0.7 else cv2.INTER_AREA, borderMode=cv2.BORDER_REPLICATE)
    for _ in range(int(rot) // 90 % 4):
        out = cv2.rotate(out, cv2.ROTATE_90_CLOCKWISE)
    return out


# ----------------------------------------------------------- мятый лист ----
ROWS, COLS, SMOOTH, LIMITS = (12, 9, 0), (6, 9, 1), .0004, (24, 8, 3.5, 2)       # сколько волн, насколько плавных, и какие промахи терпим


def _waves(x, y, w, h, n, m, first):
    """Плавные волны по листу: cos(i·πx/w)·cos(j·πy/h). first=0: волна обязательно меняется вдоль x, first=1: вдоль y."""
    cx, cy = np.cos(np.pi * np.outer(x, np.arange(n)) / w), np.cos(np.pi * np.outer(y, np.arange(m)) / h)
    i, j = np.array([(i, j) for i in range(n) for j in range(m) if (i, j)[first] > 0]).T
    return cx[:, i] * cy[:, j], (i * i + j * j).astype(float) ** 2


def _fit(runs, w, h, n, m, first):
    """Изгиб листа по строкам. runs: [(x, y, что должно быть одинаковым, линия ли это)] по одной строке или линии.
    Возвращает (веса волн, наибольший сдвиг) или None. Строка, которая не ложится на общий изгиб (подпись, печать), не участвует."""
    runs = [r for r in runs if len(r[0]) > 3]
    if len(runs) < 4:
        return None
    x, y, v = (np.concatenate([r[i] for r in runs]).astype(float) for i in range(3))
    N, who = len(runs), np.repeat(np.arange(len(runs)), [len(r[0]) for r in runs])
    rule = np.array([r[3] for r in runs])[who]
    A, hard = _waves(x, y, w, h, n, m, first)
    good, stiff = np.ones(len(v), bool), np.diag(.02 + SMOOTH * hard) / 400
    for limit in LIMITS:
        num = np.maximum(np.bincount(who[good], minlength=N), 1)
        mean = lambda q: np.bincount(who[good], q[good], minlength=N) / num
        A0, v0 = A - np.stack([mean(A[:, k]) for k in range(A.shape[1])], 1)[who], v - mean(v)[who]
        G = A0[good]
        c = np.linalg.solve(G.T @ G + stiff * len(G), G.T @ v0[good])
        off = np.abs(v0 - A0 @ c)
        bad = np.array([np.median(off[who == k]) for k in range(N)]) > limit / 2
        good = (off < np.where(rule, 2 * limit, limit)) & ~bad[who]
        if good.sum() < 40:
            return None
    was, now = np.abs(v0[good]).mean(), off[good].mean()
    if good.mean() < .5 or now > .85 * was:                     # строки ровнее не стали: это не волна
        return None
    return c, float(np.percentile(np.abs((A0 @ c)[good]), 99))


def unbend(gray, color=None):
    """Бумага лежала волной: строки и линии таблицы на снимке чуть изогнуты, и лист не собрать.
    Изгиб находим по самим строкам и распрямляем. Ровный лист не трогаем. Возвращает (серый, цветной, наибольший сдвиг в точках)."""
    import ocr as OCR
    zoom = 3508 / max(gray.shape)                               # всё ниже считается на листе 300 точек на дюйм
    work = gray if .97 < zoom < 1.03 else cv2.resize(gray, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_AREA if zoom < 1 else cv2.INTER_CUBIC)
    zoom = work.shape[0] / gray.shape[0]
    H, W = work.shape
    ink = OCR._binary(work)[1]
    n, _, st, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    st = st[1:]
    ok = (st[:, 3] > 11) & (st[:, 3] < 80) & (st[:, 2] > 5) & (st[:, 2] < 2.2 * st[:, 3]) & (st[:, 4] > 30)
    st = st[ok][np.argsort(st[ok][:, 0] + st[ok][:, 2] / 2)]
    rows, cols = [], []
    if len(st) > 40:
        x, y, tall = st[:, 0] + st[:, 2] / 2, (st[:, 1] + st[:, 3]).astype(float), st[:, 3]
        size, chain, k, ends = float(np.median(tall)), np.zeros(len(x), int), 0, np.zeros((2, len(x)))
        for i in range(len(x)):                                 # буквы цепляются одна за другую вдоль строки, хвостики вниз пропускаем
            near = np.where((ends[0, :k] > x[i] - 5 * size) & (np.abs(ends[1, :k] - y[i]) < max(3.0, .16 * size)))[0]
            j = near[np.argmax(ends[0, near])] if len(near) else k
            k += j == k
            ends[:, j], chain[i] = (x[i], y[i]), j
        for k in range(k):
            m = chain == k
            if m.sum() > 7 and np.ptp(x[m]) > 7 * size:
                rows.append((x[m], y[m], y[m], False))
    for axis, out in ((0, rows), (1, cols)):                    # линии таблицы: и лежачие, и стоячие. Загнутая линия идёт наискосок, поэтому ищем её чуть толще
        turn = (lambda q: q) if axis == 0 else (lambda q: q.T)
        thick = cv2.dilate(turn(ink), np.ones((3, 1), np.uint8))
        q = cv2.morphologyEx(thick, cv2.MORPH_OPEN, np.ones((1, 41), np.uint8)) & turn(ink)
        q = cv2.morphologyEx(q, cv2.MORPH_CLOSE, np.ones((1, 9), np.uint8))
        n, lab, st, _ = cv2.connectedComponentsWithStats(q, connectivity=8)
        for i in range(1, n):
            a, b, long, thin, area = st[i]
            if long < 220 or area / long > 9 or thin > 90:
                continue
            m = lab[b:b + thin, a:a + long] == i
            s, pos = m.sum(axis=0), (m * np.arange(thin)[:, None]).sum(axis=0)
            t = np.where((s > 0) & (s < 14))[0][8:-8:16]
            u, v = t + a, pos[t] / s[t] + b
            out.append((u, v, v, True) if axis == 0 else (v, u, v, True))
    up, side = _fit(rows, W, H, *ROWS), _fit(cols, W, H, *COLS)
    move = max(up[1] if up else 0, side[1] if side else 0)
    if move < .9:
        return gray, color, 0.0
    gx, gy = (q.ravel() for q in np.meshgrid(np.arange(0, W + 32, 32, dtype=float), np.arange(0, H + 32, 32, dtype=float)))
    dx, dy = np.zeros(len(gx)), np.zeros(len(gx))
    for _ in range(4):                                          # сдвиг берём там, где точка лежит на снимке, а не там, куда она придёт
        px, py = np.clip(gx + dx, 0, W), np.clip(gy + dy, 0, H)
        dx = _waves(px, py, W, H, *COLS)[0] @ side[0] if side and side[1] > .5 else dx
        dy = _waves(px, py, W, H, *ROWS)[0] @ up[0] if up and up[1] > .5 else dy
    shape = (len(range(0, H + 32, 32)), len(range(0, W + 32, 32)))
    grid = [(q.reshape(shape) / zoom).astype(np.float32) for q in (dx, dy)]
    step, far = 32 / zoom, int(np.abs(dy).max() / zoom) + 4
    H, W = gray.shape
    out = [np.empty_like(gray), None if color is None else np.empty_like(color)]
    for y0 in range(0, H, 256):                                 # полосами: карта сдвигов на весь лист весит 70 МБ
        y1 = min(H, y0 + 256)
        u, v = np.meshgrid(np.arange(W, dtype=np.float32), np.arange(y0, y1, dtype=np.float32))
        du, dv = (cv2.remap(g, u / step, v / step, cv2.INTER_LINEAR) for g in grid)
        a, b = max(0, y0 - far), min(H, y1 + far)
        for k, im in enumerate((gray, color)):
            if im is not None:
                out[k][y0:y1] = cv2.remap(im[a:b], u + du, v + dv - a, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return out[0], out[1], round(move, 1)


# -------------------------------------------------------------- очистка ----
def _step(x, a, b):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def enhance(bgr, mode="color"):
    """Чистый лист. color: текст чёрный, цветные чернила живые; gray: оттенки серого; photo: без обработки.

    Лист идёт полосами: целиком промежуточные картинки занимали гигабайт, и телефон закрывал страницу. Полоса берётся
    с запасом сверху и снизу больше всех размытий вместе, поэтому швов нет и результат тот же, что у целого листа."""
    if mode == "photo":
        return bgr
    h, w = bgr.shape[:2]
    # свет на бумаге: уменьшаем, «закрашиваем» буквы бумагой, сглаживаем
    s = 420 / max(h, w)
    small = cv2.resize(bgr, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (19, 19))
    light = cv2.morphologyEx(small, cv2.MORPH_CLOSE, k)
    light = cv2.GaussianBlur(cv2.medianBlur(light, 21), (0, 0), 5)
    light = np.maximum(cv2.resize(light, (w, h), interpolation=cv2.INTER_LINEAR), 24)
    unit = max(h, w) / 3508                                 # толщины считаем от листа 300 точек/дюйм
    bright = np.percentile(light[::16, ::16].astype(np.float32).mean(axis=2), 90)
    lowest = min(float(light[y:y + BAND].astype(np.float32).mean(axis=2).min()) for y in range(0, h, BAND))
    shade = 1 - _step(lowest / bright, 0.30, 0.72) > 0.02   # есть ли на листе глубокая тень
    pad, out = int(56 * unit) + 16, np.empty_like(bgr)
    for y in range(0, h, BAND):
        a, b = max(0, y - pad), min(h, y + BAND + pad)
        out[y:y + BAND] = _clean(bgr[a:b], light[a:b].astype(np.float32), bright, shade, unit, mode)[y - a:y - a + BAND]
    return out


BAND = 384                                                  # высота полосы


def _clean(bgr, light, bright, shade, unit, mode):
    """Очистка одной полосы листа."""
    n = np.clip(bgr.astype(np.float32) / light, 0, 1.15)    # тень и желтизна ушли, бумага около 1
    # в глубокой тени камера шумит, и после выравнивания шум усиливается: там сглаживаем сильнее
    dark = 1 - _step(light.mean(axis=2) / bright, 0.30, 0.72)
    if shade:
        n += (cv2.GaussianBlur(n, (0, 0), max(1.0, 2.2 * unit)) - n) * (0.85 * dark)[..., None]
    gray = n @ np.array([0.114, 0.587, 0.299], np.float32)
    if mode == "gray":
        g = np.clip((gray - 0.18) / 0.70, 0, 1)
        return cv2.cvtColor((g * 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
    # цветные чернила отделяем по цветности, сглаженной, чтобы кайма вокруг чёрных букв не считалась цветом
    soft = cv2.GaussianBlur(n, (0, 0), max(1.2, 2.6 * unit))
    chroma = soft.max(axis=2) - soft.min(axis=2)
    lift = 0.075 * dark                                     # в тени цветной шум не принимаем за чернила
    is_ink = _step(chroma - lift, 0.055, 0.13)
    is_ink = np.minimum(is_ink, _step(cv2.GaussianBlur(is_ink, (0, 0), max(2.0, 5 * unit)), 0.02, 0.16))   # одиночные точки: не чернила
    is_ink = np.maximum(is_ink, cv2.GaussianBlur(cv2.dilate(is_ink, np.ones((3, 3), np.uint8)), (0, 0), max(0.8, 1.5 * unit)) * 0.9)
    text = np.clip((gray - 0.27) / 0.57, 0, 1) ** 1.3     # чёрный текст: глубже, бумага чисто белая
    ink = np.clip((n - 0.04) / 0.90, 0, 1)
    lum = ink @ np.array([0.114, 0.587, 0.299], np.float32)
    ink = np.clip(lum[..., None] + (ink - lum[..., None]) * 1.35, 0, 1)       # сочнее цвет
    ink = np.clip(1 - (1 - ink) * 1.28, 0, 1)
    paper = _step(gray, 0.86, 0.95)[..., None]                                 # сама бумага между штрихами белая
    ink = ink + (1 - ink) * paper
    a = is_ink[..., None]
    out = ink * a + text[..., None] * (1 - a)
    out = (out * 255).astype(np.uint8)
    blur = cv2.GaussianBlur(out, (0, 0), max(0.8, 1.4 * unit))
    return cv2.addWeighted(out, 1.35, blur, -0.35, 0)


def process(bgr, quad, mode="color", rot=0, limit=3508, straight=False):
    """straight: распрямить и волну бумаги. Это лишняя секунда, поэтому только для готового листа, а не при каждом сдвиге угла."""
    out = flatten(bgr, quad, rot, limit)
    if straight:
        out = unbend(cv2.cvtColor(out, cv2.COLOR_BGR2GRAY), out)[1]
    out = enhance(out, mode)
    if mode != "photo":                        # тонкая кромка стола по краю листа
        e = max(2, int(max(out.shape[:2]) * 0.004))
        out[:e] = out[-e:] = 255
        out[:, :e] = out[:, -e:] = 255
    return out


def jpeg(bgr, quality=86):
    return cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()


def page_size(bgr):
    """Размер страницы в пунктах: A4, если лист похож на A4, иначе ширина 210 мм."""
    h, w = bgr.shape[:2]
    r = h / w
    if abs(r - A4) < 0.02:
        return 595.28, 841.89
    if abs(1 / r - A4) < 0.02:
        return 841.89, 595.28
    k = 595.28 / min(w, h) if max(w, h) / min(w, h) < 2.2 else 841.89 / max(w, h)
    return w * k, h * k
