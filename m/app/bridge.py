# -*- coding: utf-8 -*-
"""Беловик в телефоне: мост между экраном (app.js) и движком программы (server.py и остальные), который работает прямо в браузере.

Читать сканы эта сборка PyMuPDF не умеет, их читает tesseract.js снаружи. Порядок такой: Python просит прочитать картинку
(исключение Need), страница читает её и повторяет то же действие целиком, уже с ответом. Поэтому до чтения документ не меняем.
"""
import hashlib
import io
import json
import os
import re
import sys
import threading
import types

sys.path.insert(0, "/app")
os.makedirs("/tmp", exist_ok=True)
import pymupdf as fitz  # noqa: E402
import server as SV  # noqa: E402

GOT, ASK = {}, {}
S = SV.S


class Need(BaseException):
    pass


# ------------------------------------------------------------- чтение ----
def _tess(img):
    import cv2
    import ocr as OCR
    png = cv2.imencode(".png", img)[1].tobytes()
    key = hashlib.md5(png).hexdigest()
    if key not in GOT:
        ASK[key] = png
        raise Need(key)
    with fitz.open("pdf", GOT[key]) as d:
        raw = d[0].get_text("rawdict")
    k, words = OCR.DPI / 72, []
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


def _here():
    """Словари лежат у tesseract.js, а программа заходит в папку словарей: пусть папка будет."""
    import ocr as OCR
    os.makedirs("/app/tessdata", exist_ok=True)
    OCR._tess, OCR.available = _tess, lambda: True
    return OCR


def _run(args, input=None, **_):                                    # noqa: A002
    """На компьютере чтение скана идёт отдельной программой. Здесь то же самое прямо в этом потоке."""
    import cv2
    import numpy as np
    OCR = _here()
    g = cv2.imdecode(np.frombuffer(input, np.uint8), cv2.IMREAD_GRAYSCALE)
    res = [{"text": r["text"], "box": [int(v) for v in r["box"]], "stop": r["stop"], "start": r["start"],
            "words": [[w, round(float(a), 1), round(float(b), 1)] for w, a, b in r["words"]]} for r in OCR.read(g)]
    return types.SimpleNamespace(stdout=b"@@" + json.dumps(res, ensure_ascii=False).encode(), returncode=0, stderr=b"")


def _live_run(job):
    import alive
    _here()
    argv, sys.argv = sys.argv, ["alive.py", job]
    try:
        alive.main()
    finally:
        sys.argv = argv
    with open(os.path.join(job, "report.json"), encoding="utf-8") as f:
        return json.load(f)


SV.subprocess = types.SimpleNamespace(run=_run, CREATE_NO_WINDOW=0)
SV._alive_run = _live_run
SV.UNDO_BYTES = 60 * 1024 * 1024                                    # на телефоне память под «Отменить» скромнее
SV.flush_recovery = lambda: None                                    # аварийную копию держит страница: память движка после закрытия пропадает


# ------------------------------------------------------------ команды ----
def _bytes(b):
    return b if isinstance(b, bytes) else bytes(b.to_py()) if hasattr(b, "to_py") else bytes(b)


def open_doc(r):
    data = _bytes(r["data"])
    if not len(data):
        raise SV.UserError("Файл пустой. Попросите прислать его ещё раз.")
    try:
        return {"info": SV.load_bytes(data, r["name"], None, r.get("password"))}
    except SV.UserError as e:
        if re.search(r"[A-Za-z]{4,} [a-z]{3,}", str(e)):                # слова движка человеку не помогут
            raise SV.UserError("Файл повреждён или это не PDF. Попросите прислать его ещё раз.") from e
        raise


def restore(r):
    """Вернуть несохранённую работу: документ открыт, но считается неотправленным."""
    out = open_doc(r)
    S.dirty = True
    return {**out, "info": SV.info(), "msg": "Несохранённая работа возвращена."}


def page(r):
    """Страница точками экрана (красный, зелёный, синий, 255): так быстрее, чем упаковывать в картинку."""
    import numpy as np
    p = SV.need_doc()[int(r["n"])]
    s = min(max(float(r["s"]), .05), 6)
    px = p.get_pixmap(matrix=fitz.Matrix(s, s), alpha=False, colorspace=fitz.csRGB)
    a = np.full((px.height, px.width, 4), 255, np.uint8)
    a[:, :, :3] = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.width, 3)
    return {"raw": a.tobytes(), "w": px.width, "h": px.height, "key": f"{S.doc_id}-{S.struct}-{int(r['n'])}-{S.pv[int(r['n'])]}"}   # экран сверит, что это тот самый документ


def spans(r):
    p = SV.need_doc()[int(r["n"])]
    own, scan = SV.seen_spans(p)
    return {"spans": [SV.public_span(s) for s in own] + scan, "scan": p.xref not in S.ocr and SV.scan_page(p, own), "read": p.xref in S.ocr}


def read(r):
    _here()                                                         # программа сначала спросит, есть ли словари
    return SV.read_scan(int(r["n"]))


def edit(r):
    if r.get("scan"):
        st = SV.scan_style(int(r["page"]), int(r["line"]))
        return SV.edit_scan({**{k: st[k] for k in ("family", "size", "bold", "italic", "color", "align")}, **r})
    sp = next((q for q in SV.page_spans(SV.need_doc()[int(r["page"])]) if q["text"] == r["old"] and abs(q["origin"][0] - r["origin"][0]) < 1
               and abs(q["origin"][1] - r["origin"][1]) < 1), None)
    keep = {k: sp[k] for k in ("family", "size", "bold", "italic", "color")} if sp else {}
    return SV.edit_text({"align": "left", "fit": True, **keep, **r})


# ---------- съёмка
def _judge(sid):
    """Смаз, темнота, мелкий лист: говорим сразу, пока бумага под рукой. Пустая строка: снимок хороший."""
    import cv2
    import numpy as np
    import scanner as SC
    s = SV.scan_get(sid)
    if s["ready"]:
        return ""
    img = cv2.imdecode(np.frombuffer(s["data"], np.uint8), cv2.IMREAD_GRAYSCALE)
    H, W = img.shape
    q = np.asarray(s["quad"], np.float32) * [W, H]
    side = [float(np.linalg.norm(q[(i + 1) % 4] - q[i])) for i in range(4)]
    long = max(max(side[0], side[2]), max(side[1], side[3]))
    x0, y0 = np.maximum(q.min(axis=0), 0).astype(int)
    x1, y1 = q.max(axis=0).astype(int)
    g = img[y0:y1, x0:x1]
    light = float(np.percentile(g[::8, ::8], 75))
    # ширина перехода «буква, бумага»: у резкого снимка 2-4 точки, у смазанного больше
    k = 3508 / max(long, 1)
    wide = []
    for gy in range(6):
        for gx in range(4):
            c = g[gy * g.shape[0] // 6:(gy + 1) * g.shape[0] // 6, gx * g.shape[1] // 4:(gx + 1) * g.shape[1] // 4]
            if min(c.shape) < 40:
                continue
            f = c.astype(np.float32)
            gxx, gyy = cv2.Sobel(f, cv2.CV_32F, 1, 0, scale=.125), cv2.Sobel(f, cv2.CV_32F, 0, 1, scale=.125)
            box = np.ones((15, 15), np.uint8)
            span = cv2.dilate(c, box).astype(np.float32) - cv2.erode(c, box)
            top = np.hypot(gxx, gyy)
            if float(np.median(span[top >= np.percentile(top, 99.3)])) < .13 * light:
                continue                                            # чистая бумага, судить не по чему
            each = []                                               # дрогнула рука: вдоль движения края размыты, поперёк резкие, поэтому берём худшее направление
            for d in (np.abs(gxx), np.abs(gyy), np.abs(gxx + gyy) * .707, np.abs(gxx - gyy) * .707):
                on = d >= np.percentile(d, 99.3)
                each.append(float(np.median(span[on] / np.maximum(d[on], .5))) * k)
            wide.append(max(each))
    s["wide"], s["light"] = round(float(np.median(wide)), 2) if wide else None, round(light)
    if light < 62:
        return "Темно: текст может выйти неровным. Включите свет или подойдите к окну и снимите ещё раз."
    if long < 1700:
        return "Лист снят издалека, буквы мелкие. Поднесите телефон ближе, чтобы лист занял почти весь кадр."
    if len(wide) >= 3 and np.median(wide) > BLUR:
        return "Снимок смазан, мелкие буквы не прочитать. Коснитесь листа на экране камеры, подержите телефон ровно и снимите ещё раз."
    return ""


BLUR = 10.0                                                         # резкий снимок даёт 4-5, нечитаемый от 10 (замерено на придуманном листе)


def scan_add(r):
    import scanner as SC
    known = SC.ready_picture
    if r.get("camera"):                                             # снято сейчас камерой: это точно фото, даже если телефон сгладил всё зерно
        SC.ready_picture = lambda im: False
    try:
        s = SV.scan_add(_bytes(r["data"]), r["name"])
    finally:
        SC.ready_picture = known
    s["note"] = _judge(s["id"])
    return {"scan": s}


def scan_drop(r):
    S.scans.pop(r.get("id"), None)
    return {}


def scan_view(r):
    """Фото (для углов) или готовый лист (для показа)."""
    import scanner as SC
    s = SV.scan_get(r["id"])
    img = s["prev"] if r.get("photo") else SC.process(s["prev"], s["quad"], s["mode"], s["rot"], 1500)
    return {"jpg": SC.jpeg(img, 84), "w": img.shape[1], "h": img.shape[0]}


# ---------- подписи: библиотека хранится в телефоне, движок получает её при запуске
def sig_put(r):
    with open(os.path.join(SV.SIG_DIR, r["meta"]["id"] + ".png"), "wb") as f:
        f.write(_bytes(r["png"]))
    with open(os.path.join(SV.SIG_DIR, r["meta"]["id"] + ".json"), "w", encoding="utf-8") as f:
        json.dump(r["meta"], f, ensure_ascii=False)
    return {}


def sig_add(r):
    p = "/tmp/" + ("sig" + os.path.splitext(r["name"])[1].lower())
    with open(p, "wb") as f:
        f.write(_bytes(r["data"]))
    try:
        m = SV.process_signature(p, r["kind"])
    finally:
        os.remove(p)
    with open(os.path.join(SV.SIG_DIR, m["id"] + ".png"), "rb") as f:
        return {"meta": m, "png": f.read()}


def insert(r):
    """Добавить страницы из другого PDF после текущей."""
    d, n = SV.need_doc(), int(r["page"])
    with SV.open_any(_bytes(r["data"]), r["name"]) as other:
        count, backup = other.page_count, d.tobytes()
        d.insert_pdf(other, start_at=n + 1)
    return SV.structural(backup, f"Добавлено страниц: {count}.", n + 1)


# ---------- готовый файл
def out_name():
    base = S.suggest or S.name or "Документ.pdf"
    stem = os.path.splitext(base)[0]
    return stem + (".pdf" if S.suggest or not S.undo or stem.endswith("_изменён") else "_изменён.pdf")


def make_pdf(r):
    """Файл и его первая страница. Картинку рисуем из самого файла: человек видит ровно то, что отправит."""
    data = SV.need_doc().tobytes(garbage=4, deflate=True)
    with fitz.open("pdf", data) as d:
        n = min(max(int(r.get("n", 0)), 0), d.page_count - 1)
        k = 700 / d[n].rect.width
        jpg = d[n].get_pixmap(matrix=fitz.Matrix(k, k), alpha=False).tobytes("jpeg", jpg_quality=88)
        return {"pdf": data, "jpg": jpg, "name": out_name(), "pages": d.page_count, "shown": n, "ver": S.rec_ver, "doc_id": S.doc_id}


def saved(r):
    """Файл отправлен или сохранён. Если после этого успели поправить ещё, работа снова несохранённая."""
    if r.get("ver") == S.rec_ver and r.get("doc_id") == S.doc_id:
        S.dirty = False
    return {"info": SV.info()}


def backup(r):
    if S.doc is None or not S.dirty or S.protected:
        return {"pdf": None, "protected": S.protected}
    return {"pdf": S.doc.tobytes(garbage=1, deflate=True), "name": out_name(), "ver": S.rec_ver, "doc_id": S.doc_id, "pages": S.doc.page_count}


def close_doc(r):
    S.doc, S.dirty, S.undo, S.redo, S.ocr, S.orig, S.name = None, False, [], [], {}, None, ""
    S.scans.clear()
    SV.alive_clean()
    return {"info": SV.info()}


DO = {
    "open": open_doc, "restore": restore, "page": page, "spans": spans, "read": read, "edit": edit, "info": lambda r: {"info": SV.info()},
    "undo": lambda r: {"info": SV.undo(), "msg": "Отменено."}, "redo": lambda r: {"info": SV.redo(), "msg": "Возвращено."},
    "add_text": SV.add_text, "scan_add": scan_add, "scan_set": lambda r: {"scan": SV.scan_set(r)}, "scan_view": scan_view, "scan_drop": scan_drop, "scan_finish": SV.scan_finish,
    "alive": SV.alive_make, "alive_say": SV.alive_say, "review": lambda r: SV.review(), "page_op": SV.page_op, "insert": insert,
    "sig_put": sig_put, "sig_add": sig_add, "sig_drop": lambda r: SV.remove_signature(r["id"]) or {}, "sig_place": SV.add_image,
    "make_pdf": make_pdf, "saved": saved, "backup": backup, "close": close_doc,
}


def _plain(v):
    """Числа numpy и кортежи браузеру не понятны."""
    if isinstance(v, dict):
        return {str(k): _plain(q) for k, q in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_plain(q) for q in v]
    return v.item() if hasattr(v, "item") and not isinstance(v, (bytes, str)) else v


def _msg(t):
    """Подсказки про клавиши телефону не нужны."""
    t = re.sub(r"\s*(Вернуть|Сохраните его): Ctrl\+\w\.?", "", t)
    return re.sub(r"\s*\(Ctrl\+\w\)", "", t).replace("на верхней панели", "")


def call(name, req):
    """Ответ странице: {ok}, {ask: картинка для чтения}, {password} или {error}."""
    ASK.clear()
    if hasattr(req, "to_py"):
        req = req.to_py()
    try:
        res = _plain(DO[name](req or {}))
        if isinstance(res.get("msg"), str):
            res["msg"] = _msg(res["msg"])
        res = {"ok": res}
    except Need as e:
        return {"ask": ASK[str(e)], "key": str(e)}                  # прежние ответы не стираем: длинный лист читается в несколько приёмов
    except SV.NeedPassword as e:
        res = {"password": str(e)}
    except SV.UserError as e:
        res = {"error": _msg(str(e))}
    except Exception as e:  # noqa: BLE001
        import traceback
        res = {"error": "Не получилось: " + (str(e) or type(e).__name__)[:200], "trace": traceback.format_exc()[-1500:]}
    GOT.clear()                                                     # дело сделано: прочитанное с документа не храним
    return res


def answer(key, data):
    GOT[key] = _bytes(data)
