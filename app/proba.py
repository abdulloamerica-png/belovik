# -*- coding: utf-8 -*-
"""Пробная страница: настоящий код Беловика (server.py и остальные) внутри браузера телефона.

Чтение сканов в этой сборке PyMuPDF отсутствует, его делает tesseract.js. Он живёт снаружи, поэтому порядок такой:
Python просит прочитать картинку (исключение Need), страница читает её и запускает то же действие ещё раз, уже с ответом.
"""
import hashlib
import io
import json
import os
import sys
import time

sys.path.insert(0, "/app")
os.makedirs("/tmp", exist_ok=True)
import pymupdf as fitz  # noqa: E402
import server as SV  # noqa: E402

GOT, ASK = {}, {}
SCAN = {}                     # лист из задания 2: из него собираем «Живой скан»
NOW = {"name": ""}            # что сейчас открыто и уйдёт в PDF


class Need(BaseException):
    pass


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


def _live_run(job):
    """Вместо отдельного процесса: то же самое здесь же."""
    import alive
    argv, sys.argv = sys.argv, ["alive.py", job]
    try:
        alive.main()
    finally:
        sys.argv = argv
    with open(os.path.join(job, "report.json"), encoding="utf-8") as f:
        return json.load(f)


SV._alive_run = _live_run


def _png(top=1.0, width=1100):
    """Лист для показа. top: какую долю листа сверху взять (у счёта низ пустой, крупнее видно правку)."""
    p = SV.S.doc[0]
    r = p.rect
    k = width / r.width
    return p.get_pixmap(matrix=fitz.Matrix(k, k), clip=fitz.Rect(r.x0, r.y0, r.x1, r.y0 + r.height * top), alpha=False).tobytes("png")


def show_invoice():
    SV.load_bytes(open("/app/invoice.pdf", "rb").read(), "Счёт.pdf")
    NOW["name"] = "счёт без правки"
    return {"png": _png(.5)}


def edit(text):
    """Меняет сумму «960,00» и смотрит, сдвинулось ли что-нибудь ещё."""
    SV.load_bytes(open("/app/invoice.pdf", "rb").read(), "Счёт.pdf")
    spans = SV.page_spans(SV.S.doc[0])
    sp = next(s for s in spans if s["text"] == "960,00")
    before = sorted((s["text"], [round(v, 2) for v in s["origin"]]) for s in spans if s is not sp)
    t = time.time()
    r = SV.edit_text({"page": 0, "origin": sp["origin"], "old": sp["text"], "text": text, "align": "right", "fit": True})
    sec = time.time() - t
    now = [(s["text"], [round(v, 2) for v in s["origin"]]) for s in SV.page_spans(SV.S.doc[0])]
    moved = sum(1 for q in before if q not in now)
    NOW["name"] = "счёт с вашей суммой"
    return {"png": _png(.5), "sec": sec, "msg": r["msg"], "moved": moved}


def photo(data, name, example=False):
    from PIL import Image
    data = bytes(data.to_py()) if hasattr(data, "to_py") else bytes(data)
    t = time.time()
    s = SV.scan_add(data, name)
    a = time.time() - t
    t = time.time()
    SV.scan_finish({"ids": [s["id"]], "force": True})
    b = time.time() - t
    SCAN.update(pdf=SV.S.doc.tobytes(), example=bool(example))
    NOW["name"] = "чистый скан примера" if example else "чистый скан вашего фото"
    return {"png": _png(), "sec": a + b, "find": a, "clean": b, "conf": s["conf"], "size": "×".join(map(str, Image.open(io.BytesIO(data)).size))}


def live():
    import ocr as OCR
    OCR._tess = _tess
    os.makedirs("/app/tessdata", exist_ok=True)                     # словари живут у tesseract.js, а программа заходит в эту папку
    SV.load_bytes(SCAN.get("pdf") or open("/app/scan_invoice.pdf", "rb").read(), "Скан.pdf")
    t = time.time()
    r = SV.alive_make({"page": 0})["report"]
    sec = time.time() - t
    src = "готовый пример" if not SCAN else "пример фото" if SCAN["example"] else "ваше фото"
    NOW["name"] = f"«Живой скан» ({src})"
    return {"png": _png(), "sec": sec, "words": r["words"], "alive": r["alive"], "doubt": len(r["doubt"]), "src": src}


def pdf():
    """Файл и его картинка. Картинку рисуем из самого файла: человек видит ровно то, что отправит."""
    data = SV.S.doc.tobytes(garbage=4, deflate=True)
    with fitz.open("pdf", data) as d:
        k = 1100 / d[0].rect.width
        png = d[0].get_pixmap(matrix=fitz.Matrix(k, k), alpha=False).tobytes("png")
    return {"pdf": data, "png": png, "name": NOW["name"], "kb": round(len(data) / 1024)}


def call(name, *args):
    """Ответ для страницы: {ok}, {ask: картинка для чтения} или {error}."""
    ASK.clear()
    try:
        res = {"ok": globals()[name](*args)}
    except Need as e:
        return {"ask": ASK[str(e)], "key": str(e)}                  # прежние ответы не стираем: длинный лист читается в несколько приёмов
    except SV.UserError as e:
        res = {"error": str(e)}
    except Exception:
        GOT.clear()
        raise
    GOT.clear()                                                     # дело сделано: прочитанное с документа не храним
    return res


def answer(key, data):
    GOT[key] = bytes(data.to_py()) if hasattr(data, "to_py") else bytes(data)
