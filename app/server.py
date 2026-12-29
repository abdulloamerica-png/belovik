# -*- coding: utf-8 -*-
"""Беловик, редактор PDF: локальный сервер (мозг программы).

Работает только на этом компьютере (127.0.0.1), в интернет ничего не уходит.
Окно программы (папка web) общается с сервером через адреса /api/...
"""
import io
import json
import math
import os
import re
import subprocess
import sys
import itertools
import threading
import time
import uuid
from collections import Counter, defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import pymupdf as fitz

import surgeon
from PIL import Image, ImageOps

APP_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(APP_DIR, "web")
DATA_DIR = os.path.join(APP_DIR, "data")
SIG_DIR = os.path.join(DATA_DIR, "signatures")
if os.environ.get("PDFED_TEST") and os.environ.get("PDFED_SIGS"):
    SIG_DIR = os.environ["PDFED_SIGS"]
SIG_REMOVED_DIR = os.path.join(SIG_DIR, "_removed")
os.makedirs(SIG_DIR, exist_ok=True)

FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
TEXT_FLAGS = fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_MEDIABOX_CLIP
UNDO_LIMIT = 25

# ---------------------------------------------------------------- шрифты ----
# семейство: (название для меню, CSS-шрифт, файлы: обычный, жирный, курсив, жирный курсив)
FAMILIES = {
    "arial":   ("Arial", "Arial, sans-serif", ["arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"]),
    "arialn":  ("Arial Narrow", "'Arial Narrow', Arial, sans-serif", ["ARIALN.TTF", "ARIALNB.TTF", "ARIALNI.TTF", "ARIALNBI.TTF"]),
    "times":   ("Times New Roman", "'Times New Roman', serif", ["times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf"]),
    "calibri": ("Calibri", "Calibri, sans-serif", ["calibri.ttf", "calibrib.ttf", "calibrii.ttf", "calibriz.ttf"]),
    "courier": ("Courier New", "'Courier New', monospace", ["cour.ttf", "courbd.ttf", "couri.ttf", "courbi.ttf"]),
    "verdana": ("Verdana", "Verdana, sans-serif", ["verdana.ttf", "verdanab.ttf", "verdanai.ttf", "verdanaz.ttf"]),
    "tahoma":  ("Tahoma", "Tahoma, sans-serif", ["tahoma.ttf", "tahomabd.ttf", "tahoma.ttf", "tahomabd.ttf"]),
    "segoe":   ("Segoe UI", "'Segoe UI', sans-serif", ["segoeui.ttf", "segoeuib.ttf", "segoeuii.ttf", "segoeuiz.ttf"]),
    "impact":  ("Impact (плакатный)", "Impact, sans-serif", ["impact.ttf", "impact.ttf", "impact.ttf", "impact.ttf"]),
    "arialblack": ("Arial Black (жирный)", "'Arial Black', sans-serif", ["ariblk.ttf", "ariblk.ttf", "ariblk.ttf", "ariblk.ttf"]),
    "bahnschrift": ("Bahnschrift (узкий)", "Bahnschrift, sans-serif", ["bahnschrift.ttf", "bahnschrift.ttf", "bahnschrift.ttf", "bahnschrift.ttf"]),
}
FAMILY_RULES = [
    ("narrow", "arialn"), ("timesnewroman", "times"), ("times", "times"), ("roman", "times"),
    ("georgia", "times"), ("cambria", "times"), ("garamond", "times"), ("bookantiqua", "times"),
    ("calibri", "calibri"), ("courier", "courier"), ("consolas", "courier"), ("mono", "courier"),
    ("verdana", "verdana"), ("tahoma", "tahoma"), ("segoe", "segoe"), ("carlito", "calibri"),
    ("impact", "impact"), ("arialblack", "arialblack"), ("bahnschrift", "bahnschrift"),
]
_font_cache = {}


def clean_font_name(name):
    return re.sub(r"^[A-Z]{6}\+", "", name or "")


def guess_family(name):
    n = clean_font_name(name).lower().replace(" ", "").replace("-", "").replace("_", "")
    for key, fam in FAMILY_RULES:
        if key in n:
            return fam
    if "serif" in n and "sans" not in n:
        return "times"
    return "arial"


def span_style(s):
    """Семейство, жирность и наклон куска текста: по имени шрифта и по пометкам в файле."""
    name = clean_font_name(s["font"])
    low = name.lower()
    return (guess_family(name), bool(s["flags"] & 16) or any(k in low for k in ("bold", "black", "heavy", "semibold", "demi")),
            bool(s["flags"] & 2) or "italic" in low or "oblique" in low)


_spare = None


def spare_fonts():
    """Имена свободных шрифтов, которые в телефоне стоят вместо Arial, Times и Calibri. На Windows список пустой."""
    global _spare
    if _spare is None:
        _spare = set()
        for fam in ("arial", "times", "calibri", "courier"):
            for b, i in itertools.product((False, True), repeat=2):
                p = font_path(fam, b, i)
                name = get_font(p).name.replace(" ", "") if os.path.exists(p) else fam
                if fam[:5] not in name.lower():
                    _spare.add(name)
    return _spare


def join_spare(spans):
    """Буква из запасного шрифта называется иначе, чем шрифт файла, и строка распадается: «Сумма, 46» + «9». Собираем её обратно."""
    ours = spare_fonts()
    if not ours or len(spans) < 2:
        return spans
    names = {n.replace("-", "").removesuffix("Regular") for n in ours}
    mine = lambda s: clean_font_name(s["font"]).replace(" ", "").replace("-", "").removesuffix("Regular") in names
    out, last = [dict(spans[0])], mine(spans[0])            # last: последний присоединённый кусок наш
    for s in spans[1:]:
        q, own = out[-1], mine(s)
        if (q["chars"] and s["chars"] and last != own and span_style(q) == span_style(s) and s["color"] == q["color"]
                and abs(s["size"] - q["size"]) < .06):
            a, b = q["chars"][-1], s["chars"][0]
            turn = abs(a["bbox"][2] - a["bbox"][0]) < 1e-6
            room = lambda c, d: d["bbox"][0] - c["bbox"][2]
            word = [[c for c in k["chars"] if not c["c"].isspace()] for k in (q, s)]
            wide = _median([room(c, d) for k in word for c, d in zip(k, k[1:])] or [0])     # разрядка этой же строки
            if not turn and abs(a["origin"][1] - b["origin"][1]) < .1 and -.3 * s["size"] < room(a, b) < .12 * s["size"] + min(max(wide, 0), .5 * s["size"]):
                out[-1] = {**q, "font": s["font"] if mine(q) else q["font"], "chars": q["chars"] + s["chars"], "ascender": max(q.get("ascender", .9), s.get("ascender", .9))}
                last = own
                continue
        out.append(dict(s))
        last = own
    return out


def font_path(family, bold, italic):
    files = FAMILIES.get(family, FAMILIES["arial"])[2]
    idx = (1 if bold else 0) + (2 if italic else 0)
    p = os.path.join(FONT_DIR, files[idx])
    if not os.path.exists(p):
        p = os.path.join(FONT_DIR, files[0])
    return p


def get_font(path):
    f = _font_cache.get(path)
    if f is None:
        f = fitz.Font(fontfile=path)
        _font_cache[path] = f
    return f


def pick_font(family, bold, italic, text):
    """Шрифт, в котором есть все нужные буквы (в т.ч. таджикские ӣ ӯ ҳ қ ғ ҷ)."""
    for fam in [family, "arial", "segoe", "times"]:
        if fam not in FAMILIES:
            continue
        p = font_path(fam, bold, italic)
        if not os.path.exists(p):
            continue
        f = get_font(p)
        if all(ch.isspace() or f.has_glyph(ord(ch)) for ch in text):
            return fam, p, f
    p = font_path("arial", bold, italic)
    return "arial", p, get_font(p)


def font_alias(path):
    base = os.path.splitext(os.path.basename(path))[0].lower()
    return "pe" + re.sub(r"[^a-z0-9]", "", base)


def hex_to_rgb(h):
    h = (h or "#000000").lstrip("#")
    if len(h) != 6:
        return (0, 0, 0)
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


# ------------------------------------------------------------- документ ----
class State:
    def __init__(self):
        self.doc = None
        self.name = ""
        self.src_path = None
        self.save_path = None
        self.undo = []
        self.redo = []
        self.pv = []          # версия каждой страницы (для обновления картинок)
        self.doc_id = int(time.time() * 1000)   # не повторяется и после перезапуска: по нему окно отличает картинки разных файлов
        self.struct = 0       # растёт, когда меняется состав/порядок/поворот страниц
        self.dirty = False
        self.protected = False
        self.signed = False
        self.rec_id = None        # аварийная копия этого документа
        self.rec_ver = 0          # растёт с каждой правкой
        self.rec_done = 0         # какая правка уже в аварийной копии
        self.scans = {}           # фото, открытые в сканере
        self.suggest = None       # имя для первого сохранения (у сканов)
        self.pending = None       # файл, который не открылся сам (например, нужен пароль)
        self.last_ping = 0.0
        self.bye_at = 0.0
        self.alive = None                 # последний «живой» лист: папка работы и отпечаток вида
        self.lives = {}                   # собранные заново листы: номер объекта -> (номер прежнего листа, лист сразу после сборки)
        self.ocr = {}                     # прочитанные сканы: номер объекта страницы -> строки
        self.orig = None                  # файл как был при открытии (для «что изменено»)
        self.pages = {}                   # открытые окна: номер страницы и время последнего сигнала


S = State()
LOCK = threading.RLock()


class UserError(Exception):
    pass


IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp"}
WORD_EXT = {".doc", ".docx", ".rtf", ".odt", ".txt"}
EXCEL_EXT = {".xls", ".xlsx", ".csv", ".ods"}
TMP_DIR = os.path.join(DATA_DIR, "tmp")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def build_stamp():
    """Метка сборки: по ней ярлык узнаёт окно, оставшееся от прежней версии программы (так же считает start.pyw)."""
    t = 0
    for root, dirs, files in os.walk(APP_DIR):
        dirs[:] = [d for d in dirs if d not in ("data", "__pycache__")]
        t = max([t] + [int(os.path.getmtime(os.path.join(root, f))) for f in files])
    return t


BUILD = build_stamp()


def kill_automation_office():
    """Закрывает только служебные копии Word/Excel, запущенные программой (с ключом -Embedding).
    Документы, которые человек открыл сам, не трогаются."""
    ps = ("Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'WINWORD.EXE' -or $_.Name -eq 'EXCEL.EXE')"
          " -and $_.CommandLine -match 'Embedding' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=NO_WINDOW, capture_output=True)


def office_convert(kind, src, dst, timeout=180):
    app = "Excel" if kind.startswith("excel") else "Word"
    p = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                          os.path.join(APP_DIR, "office.ps1"), kind, src, dst],
                         creationflags=NO_WINDOW, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        _, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        kill_automation_office()
        raise UserError(f"{app} не ответил вовремя. Попробуйте ещё раз.")
    if p.returncode != 0 or not os.path.exists(dst):
        msg = err.decode("cp866", "replace").strip().splitlines()
        raise UserError(f"Не удалось перевести файл через {app}. " + (msg[0][:150] if msg else ""))


def tmp_path(name):
    os.makedirs(TMP_DIR, exist_ok=True)
    return os.path.join(TMP_DIR, uuid.uuid4().hex[:8] + "_" + name)


class NeedPassword(UserError):
    pass


def open_any(data, name, password=None):
    """Открывает PDF, картинку, XPS, EPUB и т.п. и возвращает как PDF."""
    ext = os.path.splitext(name)[1].lower()
    if ext in WORD_EXT | EXCEL_EXT:
        src, dst = tmp_path("in" + ext), tmp_path("out.pdf")
        with open(src, "wb") as f:
            f.write(data)
        try:
            office_convert("excel2pdf" if ext in EXCEL_EXT else "word2pdf", src, dst)
            with open(dst, "rb") as f:
                data, ext = f.read(), ".pdf"
        finally:
            for t in (src, dst):
                try:
                    os.remove(t)
                except OSError:
                    pass
    try:
        if ext in IMAGE_EXT:
            img = fitz.open(stream=data, filetype=ext.lstrip("."))
            d = fitz.open("pdf", img.convert_to_pdf())
        else:
            d = fitz.open(stream=data, filetype=ext.lstrip(".") or "pdf")
            if not d.is_pdf:
                d = fitz.open("pdf", d.convert_to_pdf())
    except Exception as e:  # noqa: BLE001
        raise UserError(f"Не удалось открыть файл: {e}")
    if d.needs_pass and not d.authenticate(""):
        if not password:
            raise NeedPassword("Файл защищён паролем. Введите пароль.")
        if not d.authenticate(password):
            raise NeedPassword("Пароль не подошёл. Попробуйте ещё раз.")
        # дальше работаем с расшифрованной копией: правка, отмена и сохранение без повторного пароля
        d = fitz.open("pdf", d.tobytes(encryption=fitz.PDF_ENCRYPT_NONE))
        try:
            d.was_protected = True
        except Exception:  # noqa: BLE001
            pass
    return d


def guard_dirty(force):
    """Правки не пропадают молча: без явного согласия другой файл поверх несохранённого не откроется."""
    if S.doc is not None and S.dirty and not force:
        raise UserError("В окне есть несохранённые правки. Сначала сохраните их (Ctrl+S).")


def load_bytes(data, name, path=None, password=None):
    d = open_any(data, name, password)
    flush_recovery()                      # от прежнего документа остаётся аварийная копия
    with LOCK:
        if S.rec_id and (not S.dirty or S.protected):
            drop_recovery(S.rec_id)
        S.rec_id, S.rec_ver, S.rec_done = None, 0, 0
        S.doc = d
        S.name = name
        S.src_path = path
        S.save_path = None
        S.undo, S.redo = [], []
        S.pv = [0] * d.page_count
        S.doc_id += 1
        S.dirty = False
        S.protected = bool(getattr(d, "was_protected", False))
        try:
            S.signed = d.get_sigflags() in (1, 3)
        except Exception:  # noqa: BLE001
            S.signed = False
        S.pending = S.suggest = None
        S.ocr, S.lives = {}, {}
        S.orig = d.tobytes()
    if path:
        remember_recent(path)
    return info()


def load_path(path, password=None):
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise UserError("Файл не найден: " + path)
    with open(path, "rb") as f:
        data = f.read()
    return load_bytes(data, os.path.basename(path), path, password)


# ---------- недавние файлы
RECENT_FILE = os.path.join(DATA_DIR, "recent.json")


def remember_recent(path):
    if os.environ.get("PDFED_TEST") or os.path.abspath(path).lower().startswith(
            os.path.abspath(os.path.join(APP_DIR, "..", "tests")).lower()):
        return
    try:
        items = json.load(open(RECENT_FILE, encoding="utf-8")) if os.path.exists(RECENT_FILE) else []
    except Exception:  # noqa: BLE001
        items = []
    items = [i for i in items if i.get("path", "").lower() != path.lower()]
    items.insert(0, {"path": path, "name": os.path.basename(path), "time": time.time()})
    with open(RECENT_FILE, "w", encoding="utf-8") as f:
        json.dump(items[:12], f, ensure_ascii=False)


RECENT_PNG = {}


def fast_png(samples, h, w, n):
    """PNG без потерь, но с лёгким сжатием: в 10 раз быстрее обычного."""
    import cv2
    import numpy as np
    a = np.frombuffer(samples, np.uint8).reshape(h, w, n)
    a = a[:, :, 0] if n == 1 else cv2.cvtColor(a[:, :, :3].copy() if n > 3 else a, cv2.COLOR_RGB2BGR)
    return cv2.imencode(".png", a, [cv2.IMWRITE_PNG_COMPRESSION, 1])[1].tobytes()


def recent_thumb(path):
    """Первая страница недавнего файла маленькой картинкой. Только для файлов из списка недавних."""
    if path not in [i["path"] for i in recent_files()]:
        return None
    key = (path, os.path.getmtime(path))
    if key not in RECENT_PNG:
        png = b""
        ext = os.path.splitext(path)[1].lower()
        if ext in (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff") and os.path.getsize(path) < 80 * 1048576:
            try:
                with LOCK, fitz.open(path) as d:
                    if not d.needs_pass and d.page_count:
                        r = d[0].rect
                        k = 300 / max(r.width, r.height)
                        png = d[0].get_pixmap(matrix=fitz.Matrix(k, k), alpha=False).tobytes("png")
            except Exception:  # noqa: BLE001
                png = b""
        RECENT_PNG[key] = png
    return RECENT_PNG[key] or None


def recent_files():
    try:
        items = json.load(open(RECENT_FILE, encoding="utf-8")) if os.path.exists(RECENT_FILE) else []
    except Exception:  # noqa: BLE001
        return []
    out = []
    for i in items:
        if os.path.isfile(i.get("path", "")):
            i["folder"] = os.path.dirname(i["path"])
            out.append(i)
    return out[:8]


def need_doc():
    if S.doc is None:
        raise UserError("Сначала откройте файл.")
    return S.doc


def info():
    with LOCK:
        d = S.doc
        if d is None:
            return {"open": False, "doc_id": S.doc_id, "pending": S.pending}
        pages = []
        for p in d:
            r = p.rect
            pages.append([round(r.width, 2), round(r.height, 2)])
        return {
            "open": True, "name": S.name, "pages": pages, "pv": S.pv, "doc_id": S.doc_id,
            "dirty": S.dirty, "can_undo": bool(S.undo), "can_redo": bool(S.redo), "struct": S.struct,
            "save_path": S.save_path, "src_path": S.src_path, "protected": S.protected, "signed": S.signed,
        }


UNDO_BYTES = 350 * 1024 * 1024


_TEST_DIR = os.path.join(os.environ.get("TEMP", "."), "pdfed_test_recovery", str(os.getpid())) if os.environ.get("PDFED_TEST") else None
RECOVERY_DIR = os.environ.get("PDFED_RECOVERY") or _TEST_DIR or os.path.join(      # проверки не трогают настоящую папку
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "PDFEditor", "recovery")
RECOVERY_DAYS = 7


def _rec_files(rid):
    return os.path.join(RECOVERY_DIR, rid + ".pdf"), os.path.join(RECOVERY_DIR, rid + ".json")


REC_LOCK = threading.Lock()
_rec_num, _rec_last = itertools.count(1), {}        # сквозной номер снимка и номер последнего записанного для каждой копии


def _swap(tmp, path):
    """Ставит готовый файл на место. Антивирус или бэкап могут на миг занять его: тогда пробуем ещё."""
    for i in range(20):
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.1)


def flush_recovery():
    """Пишет несохранённую работу в аварийную копию (сразу целиком, без полузаписанных файлов).

    Снимок делается под LOCK, запись идёт под REC_LOCK, и LOCK внутри него не берётся: так зависнуть нельзя.
    Записи с двух сторон (таймер и открытие нового файла) идут по очереди, старый снимок новый не затирает.
    """
    try:
        with LOCK:
            if S.doc is None or not S.dirty or S.rec_ver == S.rec_done:
                return
            ver, data = S.rec_ver, S.doc.tobytes(garbage=1, deflate=True)
            meta = {"name": S.name, "src_path": S.src_path, "time": time.time(), "pid": os.getpid(), "pages": S.doc.page_count,
                    "protected": S.protected}
            if not S.rec_id:
                S.rec_id = uuid.uuid4().hex[:12]
            rid = S.rec_id
            seq = next(_rec_num)
        with REC_LOCK:
            if _rec_last.get(rid, 0) > seq:        # уже записан снимок новее или работу успели сохранить
                return
            os.makedirs(RECOVERY_DIR, exist_ok=True)
            pdf, js = _rec_files(rid)
            with open(pdf + ".tmp", "wb") as f:
                f.write(data)
            _swap(pdf + ".tmp", pdf)
            with open(js + ".tmp", "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False)
            _swap(js + ".tmp", js)
            _rec_last[rid] = seq
            if S.rec_id == rid:
                S.rec_done = ver
    except Exception:  # noqa: BLE001
        log_error("recovery")


def drop_recovery(rid):
    with REC_LOCK:
        _rec_last[rid] = next(_rec_num)            # снимок, сделанный до этой минуты, уже не запишется
        for p in _rec_files(rid):
            try:
                os.remove(p)
            except OSError:
                pass


def _pid_alive(pid):
    import ctypes
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1000, False, int(pid))
    if not h:
        return False
    code = ctypes.c_ulong()
    k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
    k.CloseHandle(ctypes.c_void_p(h))
    return code.value == 259


def list_recovery():
    """Работа, которую не успели сохранить (кроме той, что сейчас открыта в этом или другом окне)."""
    out = []
    if not os.path.isdir(RECOVERY_DIR):
        return out
    for fn in os.listdir(RECOVERY_DIR):
        if not fn.endswith(".json"):
            continue
        rid = fn[:-5]
        try:
            with open(os.path.join(RECOVERY_DIR, fn), encoding="utf-8") as f:
                m = json.load(f)
            if time.time() - m["time"] > RECOVERY_DAYS * 86400:
                drop_recovery(rid)
                continue
            if rid == S.rec_id or (m["pid"] != os.getpid() and _pid_alive(m["pid"])):
                continue
            if os.path.exists(_rec_files(rid)[0]):
                out.append({"id": rid, "name": m["name"], "time": m["time"], "pages": m.get("pages"),
                            "folder": os.path.dirname(m.get("src_path") or "")})
        except Exception:  # noqa: BLE001
            continue
    out.sort(key=lambda m: -m["time"])
    return out


def recover(rid):
    if not re.fullmatch(r"[0-9a-f]{12}", rid or ""):
        raise UserError("Неверная копия.")
    pdf, js = _rec_files(rid)
    if not os.path.exists(pdf):
        raise UserError("Аварийная копия не найдена.")
    with open(js, encoding="utf-8") as f:
        m = json.load(f)
    with open(pdf, "rb") as f:
        data = f.read()
    with LOCK:
        load_bytes(data, "копия.pdf")
        S.name, S.src_path = m["name"], m.get("src_path")
        S.dirty, S.protected = True, bool(m.get("protected"))
        S.rec_id, S.rec_ver, S.rec_done = rid, 1, 0
    flush_recovery()
    return {"info": info(), "msg": "Работа возвращена. Сохраните файл: Ctrl+S."}


def autosave_loop():
    while True:
        time.sleep(1)
        flush_recovery()


def push_undo(snapshot):
    S.rec_ver += 1
    S.undo.append(snapshot)
    S.redo.clear()
    while len(S.undo) > UNDO_LIMIT or (len(S.undo) > 2 and sum(len(x) for x in S.undo) > UNDO_BYTES):
        S.undo.pop(0)
    S.dirty = True


def reopen(data):
    S.doc = fitz.open("pdf", data)


def undo():
    with LOCK:
        need_doc()
        if not S.undo:
            raise UserError("Нечего отменять.")
        S.redo.append(S.doc.tobytes())
        reopen(S.undo.pop())
        S.pv = [0] * S.doc.page_count
        S.struct += 1
        S.dirty = True
        S.rec_ver += 1
        return info()


def redo():
    with LOCK:
        need_doc()
        if not S.redo:
            raise UserError("Нечего повторять.")
        S.undo.append(S.doc.tobytes())
        reopen(S.redo.pop())
        S.pv = [0] * S.doc.page_count
        S.struct += 1
        S.dirty = True
        S.rec_ver += 1
        return info()


# --------------------------------------------------------------- текст ----
# Координаты: PDF хранит текст «как до поворота страницы». Всё, что видит человек
# (рамки строк, места щелчков), считается в экранных координатах (с учётом поворота),
# а при записи в файл пересчитывается обратно через page.derotation_matrix.

def _vec(m, dx, dy):
    return (dx * m.a + dy * m.c, dx * m.b + dy * m.d)


def _median(v):
    v = sorted(v)
    n = len(v)
    if not n:
        return 0.0
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def page_chars(page):
    """Все буквы страницы (без пробелов) с их точкой привязки (координаты файла)."""
    out = []
    raw = page.get_text("rawdict", flags=TEXT_FLAGS)
    for b in raw["blocks"]:
        if b.get("type") != 0:
            continue
        for l in b["lines"]:
            for s in l["spans"]:
                for c in s["chars"]:
                    if not c["c"].isspace():
                        out.append((c["c"], c["origin"][0], c["origin"][1]))
    return out


def analyze_spacing(cs, size, sp_adv):
    """Разбирает расстановку букв строки.

    cs: [(буква, x, ширина)] слева направо на экране.
    Возвращает (текст без «лишних» пробелов, разрядка L, добавка к пробелу W, строка по ширине?).
    """
    ns, had = [], False
    for c, x, w in cs:
        if c.isspace():
            had = True
            continue
        ns.append((c, x, w, had))
        had = False
    if not ns:
        return "", 0.0, 0.0, False
    extras = [b[1] - (a[1] + a[2]) for a, b in zip(ns, ns[1:])]
    nosp = [e for e, b in zip(extras, ns[1:]) if not b[3]]
    L = _median(nosp) if nosp else (_median(extras) if extras else 0.0)
    thr = max(L, 0) + 0.5 * sp_adv
    text, gaps = ns[0][0], []
    for e, b in zip(extras, ns[1:]):
        if (b[3] and e >= thr) or (not b[3] and e >= max(L, 0) + 0.8 * sp_adv and e > 0.15 * size):
            text += " "
            gaps.append(e - sp_adv - L)
        text += b[0]
    W = _median(gaps) if gaps else 0.0
    just = bool(gaps) and W > 0.08 * size and (max(gaps) - min(gaps)) <= max(0.4 * W, 0.8)
    return text, L, W, just


def covered_text(page):
    """Рамки текста, который нарисован раньше большой картинки и целиком под ней спрятан (так делают некоторые сканеры)."""
    big = [fitz.Rect(i["bbox"]) for i in page.get_image_info() if not i.get("has-mask")]
    big = [r for r in big if r.get_area() > .35 * page.rect.get_area()]
    if not big:
        return []
    log, out, over = page.get_bboxlog(), [], []
    for kind, box in reversed(log):
        r = fitz.Rect(box)
        if kind == "fill-image" and any(abs((r & b).get_area() - b.get_area()) < .02 * b.get_area() for b in big):
            over.append(r)
        elif over and kind.endswith("text") and any(r in b + (-2, -2, 2, 2) for b in over):
            out.append(r)
    return out


def unseen(s, under):
    """Строки не видно на странице: невидимый распознанный слой (Tr 3), полная прозрачность или спрятана под картинкой."""
    if not s.get("char_flags", 16) & 48 or s.get("alpha", 255) == 0:
        return True
    b = fitz.Rect(s["bbox"])
    c = (b.tl + b.br) / 2
    return any(c in r for r in under)


def page_spans(page):
    """Видимые строки страницы. Невидимый слой под сканом не показываем: его правка ничего не меняет на экране."""
    out = []
    raw = page.get_text("rawdict", flags=TEXT_FLAGS)
    under = covered_text(page)
    R = page.rotation_matrix
    for b in raw["blocks"]:
        if b.get("type") != 0:
            continue
        for l in b["lines"]:
            ddx, ddy = _vec(R, *l["dir"])
            horiz = abs(ddx - 1) < 1e-3 and abs(ddy) < 1e-3
            for s in join_spare(l["spans"]):
                chars = s["chars"]
                i, j = 0, len(chars)
                while i < j and chars[i]["c"].isspace():
                    i += 1
                while j > i and chars[j - 1]["c"].isspace():
                    j -= 1
                if i >= j or unseen(s, under):
                    continue
                cs = chars[i:j]
                fname = clean_font_name(s["font"])
                size = s["size"]
                family, bold, italic = span_style(s)
                disp = []
                for c in cs:
                    o = fitz.Point(c["origin"]) * R
                    disp.append((c["c"], o.x, o.y, fitz.Rect(c["bbox"]) * R))
                if horiz:
                    sp_adv = get_font(font_path(family, bold, italic)).glyph_advance(32) * size
                    text, L, W, just = analyze_spacing([(c, x, r.width) for c, x, _, r in disp], size, sp_adv)
                else:
                    text, L, W, just = "".join(d[0] for d in disp).replace("\xa0", " "), 0.0, 0.0, False
                out.append({
                    "id": len(out),
                    "text": text,
                    "bbox": [round(min(d[3].x0 for d in disp), 3), round(min(d[3].y0 for d in disp), 3),
                             round(max(d[3].x1 for d in disp), 3), round(max(d[3].y1 for d in disp), 3)],
                    "origin": [round(disp[0][1], 3), round(disp[0][2], 3)],
                    "chars": [[c["c"], c["origin"][0], c["origin"][1]] for c in cs if not c["c"].isspace()],
                    "fw": [disp[0][3].width, disp[-1][3].width],
                    "L": round(L, 3), "W": round(W, 3), "just": just,
                    "size": round(size, 2),
                    "font": fname,
                    "family": family,
                    "bold": bold,
                    "italic": italic,
                    "color": "#%06x" % (s["color"] & 0xFFFFFF),
                    "asc": s.get("ascender", 0.9),
                    "editable": horiz,
                })
    return out


def public_span(sp):
    return {k: v for k, v in sp.items() if k not in ("chars", "fw")}


def vertical_lines(page, y):
    """Вертикальные линии таблицы (на экране), которые пересекают высоту y."""
    xs = []
    R = page.rotation_matrix
    if is_heavy(page):                    # ноты, чертежи: быстрый список рамок вместо полного разбора
        for kind, box in page.get_bboxlog():
            if "path" in kind:
                r = fitz.Rect(box) * R
                if r.y0 - 0.5 <= y <= r.y1 + 0.5 and r.width < 2:
                    xs.append((r.x0 + r.x1) / 2)
        return xs
    try:
        drawings = page.get_drawings()
    except Exception:  # noqa: BLE001
        return xs
    for p in drawings:
        for it in p["items"]:
            op = it[0]
            if op == "l":
                a, b = it[1] * R, it[2] * R
                if abs(a.x - b.x) < 1.0 and min(a.y, b.y) - 0.5 <= y <= max(a.y, b.y) + 0.5:
                    xs.append((a.x + b.x) / 2)
            elif op in ("re", "qu"):
                r = (it[1] if op == "re" else it[1].rect) * R
                if r.y0 - 0.5 <= y <= r.y1 + 0.5:
                    if r.width < 2:
                        xs.append((r.x0 + r.x1) / 2)
                    else:
                        xs += [r.x0, r.x1]
    return xs


def free_space(page, sp, spans):
    """Сколько места слева и справа от строки (до соседнего текста или линии таблицы)."""
    x0, _, x1, _ = sp["bbox"]
    oy, size = sp["origin"][1], sp["size"]
    band_top, band_bot = oy - 0.7 * size, oy + 0.05 * size
    left, right = page.rect.x0 + 4, page.rect.x1 - 4
    for o in spans:
        if o is sp:
            continue
        ox0, oy0, ox1, oy1 = o["bbox"]
        if oy1 < band_top or oy0 > band_bot:
            continue
        if ox0 >= x1 - 0.5:
            right = min(right, ox0 - 1.5)
        elif ox1 <= x0 + 0.5:
            left = max(left, ox1 + 1.5)
    R = page.rotation_matrix
    for im in page.get_image_info():
        r = fitz.Rect(im["bbox"]) * R
        if r.y1 < band_top or r.y0 > band_bot or r.width > page.rect.width * 0.8:
            continue
        if r.x0 >= x1 - 0.5:
            right = min(right, r.x0 - 1.5)
        elif r.x1 <= x0 + 0.5:
            left = max(left, r.x1 + 1.5)
    for x in vertical_lines(page, oy - 0.35 * size):
        if x >= x1 - 0.5:
            right = min(right, x - 1.5)
        elif x <= x0 + 0.5:
            left = max(left, x + 1.5)
    return left, right


def chars_match(expected, after, removed, tol=0.3):
    """Проверка: все остальные буквы на месте (не пропали, не сдвинулись), старые убраны."""
    exp_by, aft_by = defaultdict(list), defaultdict(list)
    for c, x, y in expected:
        exp_by[c].append((x, y))
    for c, x, y in after:
        aft_by[c].append((x, y))
    missing = []
    for c in set(exp_by) | set(aft_by):
        pool = list(aft_by.get(c, []))
        for (x, y) in exp_by.get(c, []):
            hit = -1
            for k, (ax, ay) in enumerate(pool):
                if abs(ax - x) <= tol and abs(ay - y) <= tol:
                    hit = k
                    break
            if hit >= 0:
                pool.pop(hit)
            else:
                missing.append((c, x, y))
        if pool:          # остались лишние буквы: старый текст удалился не весь
            return False
    # пропавшие буквы допустимы, только если это «дубль» удалённой (жирный шрифт рисуют дважды)
    for c, x, y in missing:
        if not any(rc == c and abs(rx - x) <= 1.2 and abs(ry - y) <= 1.2 for rc, rx, ry in removed):
            return False
    return True


def apply_redactions(page):
    try:
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE,
                              graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                              text=fitz.PDF_REDACT_TEXT_REMOVE)
    except TypeError:
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)


# (верх полосы над базовой линией, низ полосы, отступ от краёв в долях ширины крайней буквы)
BANDS = [(0.55, 0.15, 0.30), (0.45, 0.25, 0.38), (0.38, 0.30, 0.45)]


def remove_span_text(n, sp):
    """Удаляет буквы строки по-настоящему. Возвращает (копия до правки, страница) или бросает ошибку."""
    backup = S.doc.tobytes()
    page = S.doc[n]
    before = page_chars(page)
    removed = [tuple(c) for c in sp["chars"]]
    exp, pool = [], list(removed)
    for ch in before:
        hit = next((k for k, r in enumerate(pool)
                    if r[0] == ch[0] and abs(r[1] - ch[1]) < 0.05 and abs(r[2] - ch[2]) < 0.05), -1)
        if hit >= 0:
            pool.pop(hit)
        else:
            exp.append(ch)
    x0, _, x1, _ = sp["bbox"]
    oy, size = sp["origin"][1], sp["size"]
    fw0, fw1 = sp["fw"]
    for top, bot, ins in BANDS:
        rx0, rx1 = x0 + ins * fw0, x1 - ins * fw1
        if rx1 <= rx0:
            rx0, rx1 = x0 + 0.2, x1 - 0.2
        rect = fitz.Rect(rx0, oy - top * size, rx1, oy - bot * size) * page.derotation_matrix
        page.add_redact_annot(rect, fill=False, cross_out=False)
        apply_redactions(page)
        if chars_match(exp, page_chars(page), removed):
            return backup, page
        reopen(backup)
        page = S.doc[n]
    raise UserError("Не получилось убрать старый текст, не задев соседние буквы. Правка отменена, файл не изменён.")


def find_span(page, origin, text):
    spans = page_spans(page)
    best, bd = None, 1e9
    for sp in spans:
        d = abs(sp["origin"][0] - origin[0]) + abs(sp["origin"][1] - origin[1])
        if sp["text"] == text and d < 1.2:
            return sp, spans
        if d < bd:
            best, bd = sp, d
    if best is not None and bd < 0.6:
        return best, spans
    raise UserError("Строка не найдена: страница изменилась. Нажмите на текст ещё раз.")


def fix_spaces(page):
    """Библиотека записывает пробел как «неразрывный» (U+00A0): тогда поиск и копирование
    в PDF работают плохо. Исправляем таблицу букв нашего шрифта: пробел = обычный пробел."""
    doc = page.parent
    for f in page.get_fonts():
        xref, refname = f[0], f[4]
        if not refname.startswith("pe"):
            continue
        kind, val = doc.xref_get_key(xref, "ToUnicode")
        if kind != "xref":
            continue
        tx = int(val.split()[0])
        data = doc.xref_stream(tx).decode("latin-1")
        fixed = re.sub(r"(<[0-9A-Fa-f]{4}>\s*)<00[Aa]0>", r"\1<0020>", data)
        if fixed != data:
            doc.update_stream(tx, fixed.encode("latin-1"))


def line_width(text, font, size, L=0.0, Wj=0.0):
    """Ширина строки с разрядкой L и добавкой к пробелам Wj."""
    if abs(L) < 0.12:
        L = 0.0
    w = font.text_length(text, fontsize=size)
    return w + L * max(len(text) - 1, 0) + Wj * text.count(" ")


def write_line(page, x, oy, text, family, bold, italic, size, color, L=0.0, Wj=0.0, hscale=1.0, unseen=False):
    """Пишет строку в файл ОДНОЙ командой (как профессиональные программы):
    точка начала x и базовая линия oy в экранных координатах, разрядка L (Tc),
    добавка к пробелам Wj (сдвиги в TJ), сжатие по ширине hscale (Tz). Учитывает поворот страницы."""
    fam, path, font = pick_font(family, bold, italic, text)
    alias = font_alias(path)
    page.insert_font(fontname=alias, fontfile=path)
    if abs(L) < 0.12:
        L = 0.0
    parts, cur = [], ""
    for ch in text:
        gid = font.has_glyph(32 if ch == " " else ord(ch))
        cur += "%04x" % gid
        if ch == " " and Wj > 0.01:
            parts.append("<%s>" % cur)
            parts.append("%.3f" % (-Wj / size * 1000))
            cur = ""
    if cur:
        parts.append("<%s>" % cur)
    pt = fitz.Point(x, oy) * page.derotation_matrix * ~page.transformation_matrix
    a = math.radians(page.rotation)
    ca, sa = round(math.cos(a), 6), round(math.sin(a), 6)
    r, g, b = hex_to_rgb(color)
    ops = ["q", "BT", "/%s %.3f Tf" % (alias, size), "%.4f %.4f %.4f rg" % (r, g, b)]
    if unseen:
        ops.append("3 Tr")                                     # невидимый слой для поиска
    if L:
        ops.append("%.4f Tc" % L)
    if abs(hscale - 1) > 0.001:
        ops.append("%.3f Tz" % (hscale * 100))
    ops.append("%g %g %g %g %.3f %.3f Tm" % (ca, sa, -sa, ca, pt.x, pt.y))
    ops.append("[%s] TJ" % " ".join(parts))
    ops += ["ET", "Q", ""]
    doc = page.parent
    if not page.is_wrapped:
        page.wrap_contents()
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, "\n".join(ops).encode("latin-1"))
    conts = page.get_contents() + [xref]
    doc.xref_set_key(page.xref, "Contents", "[%s]" % " ".join("%d 0 R" % c for c in conts))
    fix_spaces(page)
    return fam


def find_underline(page, sp):
    """Линия подчёркивания именно этой строки (отдельный тонкий штрих под текстом)."""
    x0, _, x1, _ = sp["bbox"]
    oy, size = sp["origin"][1], sp["size"]
    R = page.rotation_matrix
    # быстрый отсев: есть ли вообще под строкой тонкий штрих подходящей длины
    if not any("path" in kind and (lambda r: r.height <= max(0.12 * size, 2.0) + 1.5 and oy - 1.5 <= (r.y0 + r.y1) / 2 <= oy + 0.35 * size + 1
               and abs(r.x0 - x0) < 4 and abs(r.x1 - x1) < 5)(fitz.Rect(box) * R) for kind, box in page.get_bboxlog()):
        return None, None
    for d in page.get_drawings():
        if len(d["items"]) != 1:
            continue
        r = d["rect"] * R
        if r.height > max(0.12 * size, 2.0) or r.width < 3:
            continue
        if not (oy - 0.5 <= (r.y0 + r.y1) / 2 <= oy + 0.35 * size):
            continue
        if abs(r.x0 - x0) > 2.5 or abs(r.x1 - x1) > 3.5:
            continue
        return d, r
    return None, None


def fit_underline(n, page, sp, nx0, nx1, dy=0.0):
    """Подгоняет подчёркивание под новую длину текста. При любой неожиданности оставляет как было."""
    d, r = find_underline(page, sp)
    if d is None:
        return page
    doc = page.parent
    backup = doc.tobytes()
    count = len(page.get_drawings())
    try:
        page.add_redact_annot((r + (-0.5, -0.5, 0.5, 0.5)) * page.derotation_matrix, fill=False, cross_out=False)
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, text=fitz.PDF_REDACT_TEXT_NONE,
                              graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED)
        if len(page.get_drawings()) != count - 1:
            raise RuntimeError("задета другая графика")
        color = d.get("color") or d.get("fill") or (0, 0, 0)
        D = page.derotation_matrix
        if nx1 - nx0 < 0.5:
            pass                      # текст удалён: подчёркивание тоже убираем
        elif d["type"] == "s" or d["items"][0][0] == "l":
            y = (r.y0 + r.y1) / 2 + dy
            page.draw_line(fitz.Point(nx0, y) * D, fitz.Point(nx1, y) * D, color=color, width=d.get("width") or 0.5)
        else:
            page.draw_rect(fitz.Rect(nx0, r.y0 + dy, nx1, r.y1 + dy) * D, color=None, fill=color, width=0)
    except Exception:  # noqa: BLE001
        reopen(backup)
        page = S.doc[n]
    return page


HEAVY = 300_000          # байт команд на странице: дальше страница «тяжёлая» (ноты, чертежи)


def is_heavy(page):
    doc = page.parent
    return sum(len(doc.xref_stream(x) or b"") for x in page.get_contents()) > HEAVY


def page_gray(page, sp):
    """Снимок страницы для сравнения «до» и «после» (72 точки на дюйм, но не больше ~2 млн точек).
    На тяжёлой странице только полоса вокруг строки: остальное точечная правка не трогает."""
    import numpy as np
    clip = page.rect
    if is_heavy(page):
        clip = fitz.Rect(clip.x0, sp["bbox"][1] - 3 * sp["size"], clip.x1, sp["bbox"][3] + 3 * sp["size"]) & page.rect
    z = min(1.0, math.sqrt(2_000_000 / max(clip.width * clip.height, 1)))
    p = page.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False, clip=clip)
    return np.frombuffer(p.samples, np.uint8).reshape(p.height, p.width, p.n).astype(np.int16), z, p.x, p.y


def split_chars(before, removed):
    """Буквы страницы без букв правимой строки."""
    rest, pool = [], list(removed)
    for ch in before:
        hit = next((k for k, r in enumerate(pool)
                    if r[0] == ch[0] and abs(r[1] - ch[1]) < 0.05 and abs(r[2] - ch[2]) < 0.05), -1)
        if hit >= 0:
            pool.pop(hit)
        else:
            rest.append(ch)
    return rest


def surgical_ok(n, sp, new, before, shot, move=(0.0, 0.0)):
    """Двойная проверка точечной правки: все чужие буквы на месте, новая строка читается,
    и ни одна точка картинки вне строки не изменилась."""
    import numpy as np
    page = S.doc[n]
    after = page_chars(page)
    extra = list(after)
    for c, x, y in split_chars(before, [tuple(c) for c in sp["chars"]]):
        k = next((i for i, a in enumerate(extra) if a[0] == c and abs(a[1] - x) < 0.05 and abs(a[2] - y) < 0.05), -1)
        if k < 0:
            return False
        extra.pop(k)
    want = [c for c in new if not c.isspace()]
    if len(extra) != len(want):
        return False
    R = page.rotation_matrix
    pts = sorted(((fitz.Point(x, y) * R, c) for c, x, y in extra), key=lambda t: t[0].x)
    if [c for _, c in pts] != want:
        return False
    if any(abs(pt.y - sp["origin"][1] - move[1]) > 0.6 for pt, _ in pts):
        return False
    img0, z, px, py = shot
    img1 = page_gray(page, sp)[0]
    if img0.shape != img1.shape:
        return False
    x0, y0, x1, y1 = sp["bbox"]
    size = sp["size"]
    if pts:
        x0, x1 = min(x0, pts[0][0].x), max(x1, pts[-1][0].x + size)
    y0, y1 = min(y0, y0 + move[1]), max(y1, y1 + move[1])
    pad = 2 + 0.35 * size
    diff = np.abs(img0 - img1).max(axis=2) > 10
    diff[max(int((y0 - pad) * z) - py, 0):max(int((y1 + pad) * z) + 1 - py, 0),
         max(int((x0 - pad) * z) - px, 0):max(int((x1 + pad) * z) + 1 - px, 0)] = False
    return not diff.any()


def system_font_for(sp):
    def pick(text):
        fam, path, font = pick_font(sp["family"], sp["bold"], sp["italic"], text)
        return font_alias(path), path, font, FAMILIES[fam][0]
    return pick


HIDDEN = "Этого текста не видно на странице, поэтому править его нет смысла."


def surgical(n, sp, new, align="left", room=None):
    """Точечная правка. Возвращает (сжатие, чужие буквы, шрифт) или None, если нужен запасной способ."""
    backup, before = S.doc.tobytes(), page_chars(S.doc[n])
    shot = page_gray(S.doc[n], sp)
    try:
        if new:
            res = surgeon.replace(S.doc, n, sp, new, align, room, system_font_for(sp))
        else:
            surgeon.remove(S.doc, n, sp)
            res = (1.0, "", "")
        fix_spaces(S.doc[n])
        if surgical_ok(n, sp, new, before, shot):
            return res
    except surgeon.HiddenText:
        raise UserError(HIDDEN)
    except Exception:  # noqa: BLE001
        pass                      # необычный файл: ниже сработает запасной способ
    reopen(backup)
    return None


def take_out(n, sp):
    """Убирает строку: сначала точечно, если не вышло, то старым способом."""
    if surgical(n, sp, "") is None:
        remove_span_text(n, sp)
    return S.doc[n]


def edit_text(req):
    with LOCK:
        d = need_doc()
        n = int(req["page"])
        page = d[n]
        sp, spans = find_span(page, req["origin"], req["old"])
        if not sp["editable"]:
            raise UserError("Этот текст идёт под углом, его пока нельзя править.")
        new = req.get("text", "").replace("\n", " ").replace("\xa0", " ").strip()
        family = req.get("family") or sp["family"]
        if family not in FAMILIES:
            family = sp["family"]
        bold = bool(req.get("bold", sp["bold"]))
        italic = bool(req.get("italic", sp["italic"]))
        size = float(req.get("size") or sp["size"])
        color = req.get("color") or sp["color"]
        align = req.get("align", "left")
        fit = bool(req.get("fit", True))
        left, right = free_space(page, sp, spans)
        x0, _, x1, _ = sp["bbox"]
        ox, oy = sp["origin"]
        same_style = (family == sp["family"] and bold == sp["bold"] and italic == sp["italic"]
                      and abs(size - sp["size"]) < 0.011 and color.lower() == sp["color"].lower())
        backup = d.tobytes()
        msg = "Готово. Текст заменён." if new else "Готово. Текст удалён."
        try:
            res = surgical(n, sp, new, align, (x1 - left, right - ox) if fit else None) if (new and same_style) else None
            if res is not None:
                ratio, foreign, fname = res
                if ratio < 0.999:
                    msg = f"Готово. Текст не помещался, сжат до {round(ratio * 100)} %, чтобы не залезть на соседний."
                if foreign:
                    msg += f" В шрифте файла нет букв «{foreign}», они взяты из похожего: {fname}."
                now = next((q for q in page_spans(S.doc[n]) if abs(q["origin"][1] - oy) < 0.6 and q["text"] == new
                            and q["bbox"][0] < x1 + size and q["bbox"][2] > x0 - size), None)
                if now and abs((now["bbox"][2] - now["bbox"][0]) - (x1 - x0)) > 0.7:
                    fit_underline(n, S.doc[n], sp, now["bbox"][0], now["bbox"][2])
            else:
                page = take_out(n, sp)
                if new:
                    msg = rewrite_line(n, page, sp, new, family, bold, italic, size, color, align, fit, left, right, msg)
                else:
                    fit_underline(n, page, sp, 0, 0)
        except Exception:
            reopen(backup)
            raise
        push_undo(backup)
        S.pv[n] += 1
        return {"info": info(), "msg": msg}


def move_text(req):
    """Сдвигает одну или несколько строк. Буквы не перепечатываются: те же рисунки того же шрифта на новом месте."""
    with LOCK:
        d = need_doc()
        n = int(req["page"])
        dx, dy = float(req["dx"]), float(req["dy"])
        items = req["items"]
        if not items or abs(dx) + abs(dy) < 0.01:
            return {"info": info(), "msg": "Без изменений."}
        backup, foreign = d.tobytes(), 0
        scans = [scan_line(n, int(it["line"]))[1] for it in items if it.get("line") is not None]
        try:
            taken = lift_scan(n, scans, dx, dy)                 # сначала снять с листа все строки скана, потом класть: иначе соседняя сотрётся
            for it in items:
                if it.get("line") is not None:
                    continue
                page = S.doc[n]
                sp, _ = find_span(page, it["origin"], it["text"])
                if not sp["editable"]:
                    raise UserError("Этот текст идёт под углом, его пока нельзя сдвинуть.")
                r = fitz.Rect(sp["bbox"]) + (dx, dy, dx, dy)
                if (r & page.rect).get_area() < 0.3 * r.get_area():
                    raise UserError("Так строка уйдёт за край листа.")
                before, shot, one = page_chars(page), page_gray(page, sp), S.doc.tobytes()
                vx, vy = _vec(page.derotation_matrix, dx, dy)
                good = False
                try:
                    surgeon.move(S.doc, n, sp, vx, vy)
                    good = surgical_ok(n, sp, sp["text"], before, shot, (dx, dy))
                except surgeon.HiddenText:
                    raise UserError(HIDDEN)
                except Exception:  # noqa: BLE001
                    pass
                if not good:                 # необычный файл: переносим старым способом, похожим шрифтом
                    reopen(one)
                    page = take_out(n, sp)
                    write_line(page, sp["origin"][0] + dx, sp["origin"][1] + dy, sp["text"], sp["family"], sp["bold"],
                               sp["italic"], sp["size"], sp["color"], sp["L"], sp["W"] if sp["just"] else 0.0)
                    foreign += 1
                fit_underline(n, S.doc[n], sp, sp["bbox"][0] + dx, sp["bbox"][2] + dx, dy)
            put_scan(n, taken, dx, dy)
        except Exception:
            reopen(backup)
            raise
        push_undo(backup)
        S.pv[n] += 1
        mm = lambda v: ("%.1f" % abs(v / 72 * 25.4)).replace(".", ",")
        parts = ([mm(dy) + (" мм вниз" if dy > 0 else " мм вверх")] if abs(dy) >= 0.05 else []) + (
            [mm(dx) + (" мм вправо" if dx > 0 else " мм влево")] if abs(dx) >= 0.05 else [])
        msg = "Сдвинуто: " + ", ".join(parts) + "."
        if foreign:
            msg += " Родной шрифт взять не удалось, поставлен похожий."
        return {"info": info(), "msg": msg}


def rewrite_line(n, page, sp, new, family, bold, italic, size, color, align, fit, left, right, msg):
    """Запасной способ и смена оформления: строка пишется заново шрифтом Windows."""
    fam, _, font = pick_font(family, bold, italic, new)
    x0, _, x1, _ = sp["bbox"]
    ox, oy = sp["origin"]
    L = sp["L"] * size / sp["size"]
    if abs(L) < 0.12:
        L = 0.0
    Wj = 0.0
    if sp["just"] and align == "left" and " " in new:
        natural = line_width(new, font, size, L)
        target = x1 - ox
        if natural < target:
            Wj = min((target - natural) / new.count(" "), 3 * size)
    w = line_width(new, font, size, L, Wj)
    if align == "right":
        avail = x1 - left
    elif align == "center":
        c = (x0 + x1) / 2
        avail = 2 * min(c - left, right - c)
    else:
        avail = right - ox
    hscale, fs = 1.0, size
    if fit and avail > 0 and w > avail + 0.2:
        s = avail / w
        if s >= 0.8:
            hscale = s
        else:
            hscale = 0.8
            fs = size * max(s / 0.8, 0.5)
            L = L * fs / size
            Wj = 0.0
            w = line_width(new, font, fs, L)
        msg = f"Готово. Текст не помещался, сжат до {round(s * 100)} %, чтобы не залезть на соседний."
    eff = w * hscale
    if align == "right":
        x = x1 - eff
    elif align == "center":
        x = (x0 + x1) / 2 - eff / 2
    else:
        x = ox
    write_line(page, x, oy, new, fam, bold, italic, fs, color, L, Wj, hscale)
    fit_underline(n, page, sp, x, x + eff)
    if fam != family:
        msg += f" В шрифте {FAMILIES[family][0]} нет нужных букв, взят {FAMILIES[fam][0]}."
    return msg


def add_text(req):
    with LOCK:
        d = need_doc()
        n = int(req["page"])
        text = req.get("text", "").replace("\xa0", " ")
        if not text.strip():
            raise UserError("Пустой текст.")
        backup = d.tobytes()
        page = d[n]
        family = req.get("family", "arial")
        if family not in FAMILIES:
            family = "arial"
        bold, italic = bool(req.get("bold")), bool(req.get("italic"))
        size = float(req.get("size", 11))
        color = req.get("color", "#000000")
        fam, _, font = pick_font(family, bold, italic, text)
        asc = getattr(font, "ascender", 0.9) or 0.9
        x, y = float(req["x"]), float(req["y"])
        for i, line in enumerate(text.split("\n")):
            if line.strip():
                write_line(page, x, y + asc * size + i * size * 1.2, line.rstrip(), fam, bold, italic, size, color)
        push_undo(backup)
        S.pv[n] += 1
        return {"info": info(), "msg": "Текст добавлен."}


# ---------------------------------------------------- подписи и печати ----
def remove_paper(img):
    """Убирает бумагу с фото подписи/печати, даже при тени и неровном свете.

    1) Находим, как освещён лист: уменьшаем фото и «стираем» тонкие линии чернил
       (морфологическое закрытие), получаем карту света бумаги.
    2) Делим фото на эту карту: бумага везде становится одинаково белой, тень исчезает.
    3) Всё, что заметно темнее бумаги, это чернила; остальное прозрачное.
    """
    import numpy as np
    from PIL import ImageFilter
    rgb = np.asarray(img.convert("RGB")).astype(np.float32)
    gray = rgb @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    h, w = gray.shape
    k = max(1, max(h, w) // 240)
    small = Image.fromarray(np.clip(gray, 0, 255).astype(np.uint8)).resize((max(1, w // k), max(1, h // k)), Image.BILINEAR)
    small = small.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.MinFilter(9)).filter(ImageFilter.GaussianBlur(1.5))
    bg = np.asarray(small.resize((w, h), Image.BILINEAR)).astype(np.float32)
    bg = np.maximum(bg, 25.0)
    norm = np.clip(gray / bg, 0.0, 1.0)                 # 1 = бумага, меньше = темнее бумаги
    alpha = np.clip((0.82 - norm) / (0.82 - 0.52), 0.0, 1.0)
    col = np.clip(rgb / bg[..., None] * 255.0, 0, 255)  # цвет чернил без тени
    strong = alpha > 0.95
    if strong.sum() > 30:
        # один цвет чернил на всю подпись, как от одной ручки (без пятен от тени)
        ink = np.median(col[strong], axis=0)
        col = np.broadcast_to(ink, col.shape)
    out = np.dstack([col, alpha * 255.0]).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


def process_signature(src_path, kind):
    """Убирает белый фон бумаги, обрезает края, сохраняет PNG в библиотеку."""
    img = Image.open(src_path)
    img = ImageOps.exif_transpose(img).convert("RGBA")
    if max(img.size) > 1600:
        img.thumbnail((1600, 1600), Image.LANCZOS)
    has_alpha = img.getextrema()[3][0] < 250
    if not has_alpha and kind != "photo":
        img = remove_paper(img)
    bbox = img.getchannel("A").point(lambda a: 255 if a > 25 else 0).getbbox()
    if bbox and kind != "photo":
        pad = 6
        bbox = (max(bbox[0] - pad, 0), max(bbox[1] - pad, 0),
                min(bbox[2] + pad, img.width), min(bbox[3] + pad, img.height))
        img = img.crop(bbox)
    sid = uuid.uuid4().hex[:12]
    img.save(os.path.join(SIG_DIR, sid + ".png"))
    meta = {"id": sid, "kind": kind, "name": os.path.splitext(os.path.basename(src_path))[0],
            "w": img.width, "h": img.height, "created": time.time()}
    with open(os.path.join(SIG_DIR, sid + ".json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    return meta


def list_signatures():
    out = []
    for fn in os.listdir(SIG_DIR):
        if fn.endswith(".json"):
            try:
                with open(os.path.join(SIG_DIR, fn), encoding="utf-8") as f:
                    m = json.load(f)
                if os.path.exists(os.path.join(SIG_DIR, m["id"] + ".png")):
                    out.append(m)
            except Exception:  # noqa: BLE001
                pass
    out.sort(key=lambda m: m.get("created", 0))
    return out


def remove_signature(sid):
    """Не удаляем, а убираем в папку _removed (на всякий случай)."""
    if not re.fullmatch(r"[0-9a-f]{12}", sid or ""):
        raise UserError("Неверная подпись.")
    os.makedirs(SIG_REMOVED_DIR, exist_ok=True)
    for ext in (".png", ".json"):
        p = os.path.join(SIG_DIR, sid + ext)
        if os.path.exists(p):
            os.replace(p, os.path.join(SIG_REMOVED_DIR, sid + ext))


def IMAGE_ROTATE(rot):  # noqa: N802
    return rot


def add_image(req):
    with LOCK:
        d = need_doc()
        n = int(req["page"])
        sid = req.get("sig")
        if not re.fullmatch(r"[0-9a-f]{12}", sid or ""):
            raise UserError("Не выбрана подпись или печать.")
        img = Image.open(os.path.join(SIG_DIR, sid + ".png")).convert("RGBA")
        opacity = float(req.get("opacity", 1.0))
        if opacity < 0.999:
            a = img.getchannel("A").point(lambda v: int(v * opacity))
            img.putalpha(a)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        backup = d.tobytes()
        page = d[n]
        r = fitz.Rect(*req["rect"]) * page.derotation_matrix
        page.insert_image(r, stream=buf.getvalue(), keep_proportion=False, overlay=True, rotate=IMAGE_ROTATE(page.rotation))
        push_undo(backup)
        S.pv[n] += 1
        return {"info": info(), "msg": "Подпись/печать поставлена."}


# --------------------------------------------------------- страницы ----
def parse_ranges(text, count):
    """«1-3, 5, 8-» в список номеров страниц (с нуля)."""
    out = []
    for part in re.split(r"[,;\s]+", (text or "").strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d*)\s*[-–]\s*(\d*)", part)
        if m:
            a = int(m.group(1) or 1)
            b = int(m.group(2) or count)
        elif part.isdigit():
            a = b = int(part)
        else:
            raise UserError(f"Не понял номера страниц: «{part}». Пример: 1-3, 5")
        if a > b:
            a, b = b, a
        if a < 1 or b > count:
            raise UserError(f"В документе {count} стр., а указано {part}.")
        out += list(range(a - 1, b))
    if not out:
        raise UserError("Не указаны страницы.")
    return out


def structural(backup, msg, focus):
    push_undo(backup)
    S.pv = [0] * S.doc.page_count
    S.struct += 1
    return {"info": info(), "msg": msg, "focus": focus}


def page_op(req):
    with LOCK:
        d = need_doc()
        op = req.get("op")
        n = int(req.get("page", 0))
        if not 0 <= n < d.page_count:
            raise UserError("Нет такой страницы.")
        if op == "rotate":
            backup = d.tobytes()
            p = d[n]
            S.ocr.pop(p.xref, None)                              # рамки прочитанного текста были для прежнего поворота
            p.set_rotation((p.rotation + int(req.get("angle", 90))) % 360)
            return structural(backup, f"Страница {n + 1} повёрнута.", n)
        if op == "delete":
            if d.page_count <= 1:
                raise UserError("Нельзя удалить единственную страницу.")
            backup = d.tobytes()
            d.delete_page(n)
            return structural(backup, f"Страница {n + 1} удалена. Вернуть: Ctrl+Z.", min(n, d.page_count - 1))
        if op in ("up", "down"):
            to = n - 1 if op == "up" else n + 1
            if not 0 <= to < d.page_count:
                return {"info": info(), "msg": "Дальше двигать некуда.", "focus": n}
            backup = d.tobytes()
            if op == "up":
                d.move_page(n, to)
            else:
                d.move_page(n, to + 1 if to + 1 < d.page_count else -1)
            return structural(backup, f"Страница перемещена на место {to + 1}.", to)
        if op == "move":                                         # перетащили миниатюру: to = новое место
            to = max(0, min(int(req.get("to", n)), d.page_count - 1))
            if to == n:
                return {"info": info(), "msg": "Страница на том же месте.", "focus": n}
            backup = d.tobytes()
            order = list(range(d.page_count))
            order.insert(to, order.pop(n))
            d.select(order)
            return structural(backup, f"Страница перенесена на место {to + 1}.", to)
        if op == "blank":
            backup = d.tobytes()
            r = d[n].rect
            d.new_page(n + 1, width=r.width, height=r.height)
            return structural(backup, f"Пустая страница вставлена после {n + 1}.", n + 1)
        if op == "insert":
            init = os.path.dirname(S.src_path) if S.src_path else os.path.expanduser("~\\Documents")
            path = file_dialog("open", init)
            if not path:
                return {"cancel": True}
            with open(path, "rb") as f:
                other = open_any(f.read(), os.path.basename(path))
            backup = d.tobytes()
            d.insert_pdf(other, start_at=n + 1)
            return structural(backup, f"Вставлено страниц: {other.page_count} (из «{os.path.basename(path)}»).", n + 1)
        raise UserError("Неизвестное действие со страницей.")


def extract_pages(req):
    with LOCK:
        d = need_doc()
        pages = parse_ranges(req.get("ranges", ""), d.page_count)
        stem = os.path.splitext(S.name)[0]
        label = (req.get("ranges") or "").replace(" ", "").replace(",", "_")
        init_dir = os.path.dirname(S.save_path or S.src_path or os.path.expanduser("~\\Documents"))
        path = file_dialog("save", init_dir, f"{stem}_стр_{label}.pdf")
        if not path:
            return {"cancel": True}
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        src = fitz.open("pdf", d.tobytes())
        src.select(pages)
        tmp = fitz.open("pdf", src.tobytes())
        try:
            tmp.subset_fonts()
        except Exception:  # noqa: BLE001
            pass
        tmp.save(path + ".tmp", garbage=3, deflate=True)
        tmp.close()
        os.replace(path + ".tmp", path)
        return {"msg": f"Сохранено страниц: {len(pages)} в {path}", "path": path}


# ----------------------------------------------------------------- поиск ----
def search_doc(q, limit=600):
    q = (q or "").strip()
    if len(q) < 1:
        return []
    hits = []
    with LOCK:
        d = need_doc()
        for n, page in enumerate(d):
            R = page.rotation_matrix
            # \u043f\u043e\u0438\u0441\u043a \u0431\u0435\u0437 \u0443\u0447\u0451\u0442\u0430 \u0431\u043e\u043b\u044c\u0448\u0438\u0445/\u043c\u0430\u043b\u0435\u043d\u044c\u043a\u0438\u0445 \u0431\u0443\u043a\u0432 (\u0434\u043b\u044f \u043a\u0438\u0440\u0438\u043b\u043b\u0438\u0446\u044b \u0431\u0438\u0431\u043b\u0438\u043e\u0442\u0435\u043a\u0430 \u0441\u0430\u043c\u0430 \u044d\u0442\u043e\u0433\u043e \u043d\u0435 \u0434\u0435\u043b\u0430\u0435\u0442)
            found = []
            for v in dict.fromkeys([q, q.lower(), q.upper(), q.capitalize(), q.title()]):
                for vv in ([v, v.replace(" ", "\u00a0")] if " " in v else [v]):
                    for r in page.search_for(vv):
                        if not any(abs(r.x0 - o.x0) < 0.5 and abs(r.y0 - o.y0) < 0.5 for o in found):
                            found.append(r)
            found.sort(key=lambda r: (round(r.y0), r.x0))
            low = q.lower()
            scan = [fitz.Rect(ln["bbox"]) for ln in scan_spans(page) if low in ln["text"].lower()]
            real = [r * R for r in found]                    # невидимый слой повторяет строки скана: одно место показываем один раз
            for rr in [r for r in real if not any((r.tl + r.br) / 2 in b + (-2, -2, 2, 2) for b in scan)] + scan:
                hits.append({"page": n, "bbox": [round(v, 2) for v in rr]})
                if len(hits) >= limit:
                    return hits
    return hits


# ----------------------------------------------------- текст на сканах ----
def scan_page(page, seen=None):
    """Страница-картинка: её можно прочитать. Немного настоящего текста не мешает: это прежние правки или номер страницы."""
    R = page.rotation_matrix
    areas = [abs((fitz.Rect(i["bbox"]) * R & page.rect).get_area()) / page.rect.get_area() for i in page.get_image_info()]
    if sum(areas) <= .35:
        return False
    n = sum(len(q["text"]) for q in (page_spans(page) if seen is None else seen))
    return n < 12 or (max(areas) > .75 and n < 600)


def _gray(page, k, clip=None):
    import numpy as np
    px = page.get_pixmap(matrix=fitz.Matrix(k, k), alpha=False, colorspace=fitz.csGRAY, clip=clip)
    return np.frombuffer(px.samples, np.uint8).reshape(px.height, px.width)


OCR_RUN = threading.Lock()


def read_scan(n):
    """Читает страницу-скан отдельным процессом. Окно в это время работает."""
    import ocr as OCR
    if not OCR.available():
        raise UserError("В этой сборке нет словарей для чтения сканов (папка tessdata).")
    with OCR_RUN:
        with LOCK:
            page = need_doc()[n]
            xref, doc_id = page.xref, S.doc_id
            if xref in S.ocr or not scan_page(page):
                return {"lines": len(scan_spans(page))}
            k = min(OCR.DPI / 72, 3508 / max(page.rect.width, page.rect.height))
            png = page.get_pixmap(matrix=fitz.Matrix(k, k), alpha=False, colorspace=fitz.csGRAY).tobytes("png")
            thumb = _gray(page, CUT)
        r = subprocess.run([sys.executable, os.path.join(APP_DIR, "ocr.py")], input=png, capture_output=True,
                           timeout=180, creationflags=NO_WINDOW, env={**os.environ, "OMP_THREAD_LIMIT": "4"})
        if b"@@" not in r.stdout:
            raise UserError("Не получилось прочитать текст на скане.")
        lines = json.loads(r.stdout.rsplit(b"@@", 1)[1].decode("utf-8"))
        for ln in lines:
            ln["box"] = [round(v / k, 2) for v in ln["box"]]
            for side in ("stop", "start"):
                ln[side] = round(ln[side] / k, 2) if ln.get(side) else None
            ln["words"] = [[w, round(a / k, 2), round(b / k, 2)] for w, a, b in ln["words"]]
            ln["cut"] = thumb[_cut(ln["box"])].copy()
        with LOCK:
            if S.doc_id != doc_id:
                return {"lines": 0}
            S.ocr[xref] = {"lines": lines}
            if lines:
                usual_fonts(S.doc[n])
            return {"lines": len(scan_spans(S.doc[n]))}


# ------------------------------------------------------- живой скан ----
def _stamp_of(page):
    """Отпечаток вида листа: по нему видно, правили ли лист с тех пор."""
    import zlib
    return zlib.crc32(page.get_pixmap(dpi=60, alpha=False).samples)


def _alive_run(job):
    r = subprocess.run([sys.executable, os.path.join(APP_DIR, "alive.py"), job], capture_output=True, timeout=240,
                       creationflags=NO_WINDOW, env={**os.environ, "OMP_THREAD_LIMIT": "4"})
    if r.returncode or not os.path.exists(os.path.join(job, "page.pdf")):
        log_error("alive: " + r.stderr.decode("utf-8", "replace")[-1500:])
        raise UserError("Не получилось оживить этот лист. Он остался как был, править его можно обычным способом.")
    with open(os.path.join(job, "report.json"), encoding="utf-8") as f:
        return json.load(f)


def live_of(page):
    """(номер прежнего листа, лист сразу после сборки), если лист собран «Живым сканом». После отмены тот же номер объекта
    может достаться другой странице, поэтому смотрим и на шрифт."""
    return S.lives.get(page.xref) if any("BelovikSkan" in f[3] for f in page.get_fonts()) else None


def _alive_put(n, job, doc_id, mark, msg):
    """Ставит собранный лист на место прежнего (отменяется одной кнопкой)."""
    with LOCK:
        doc = need_doc()
        if S.doc_id != doc_id or n >= doc.page_count or _stamp_of(doc[n]) != mark:
            raise UserError("Пока лист собирался, он изменился. Ваши правки на месте, оживление не применено.")
        backup, first = doc.tobytes(), (live_of(doc[n]) or (doc[n].xref,))[0]
        with fitz.open(os.path.join(job, "page.pdf")) as new:
            doc.insert_pdf(new, start_at=n)
            made = new.tobytes()
        doc.delete_page(n + 1)
        S.lives[doc[n].xref] = (first, made)
        S.alive = {"job": job, "doc": doc_id, "mark": _stamp_of(doc[n])}
        return structural(backup, msg, n)


ALIVE_DIR, ALIVE_JOBS = "belovik_live_", []


def alive_clean(old=False):
    """Рабочие папки «живого скана» лежат во временной папке Windows. В них картинка документа, поэтому не копим."""
    import glob
    import shutil
    import tempfile
    jobs = list(ALIVE_JOBS)
    if old:                                                     # остались после падения программы
        jobs += [p for p in glob.glob(os.path.join(tempfile.gettempdir(), ALIVE_DIR + "*")) if time.time() - os.path.getmtime(p) > 86400]
    for p in jobs:
        shutil.rmtree(p, ignore_errors=True)
    ALIVE_JOBS.clear()
    S.alive = None


def alive_make(req):
    """Фото листа собираем заново: живой текст буквами этого же листа, линии, печать отдельно. Каждое слово сверено с фото."""
    import tempfile
    n = int(req["page"])
    with OCR_RUN:
        with LOCK:
            page = need_doc()[n]
            if not scan_page(page):
                raise UserError("Этот лист не скан: его текст и так живой.")
            k, doc_id, mark = min(300 / 72, 3508 / max(page.rect.width, page.rect.height)), S.doc_id, _stamp_of(page)
            png = page.get_pixmap(matrix=fitz.Matrix(k, k), alpha=False).tobytes("png")
        alive_clean()
        job = tempfile.mkdtemp(prefix=ALIVE_DIR)
        ALIVE_JOBS.append(job)
        with open(os.path.join(job, "sheet.png"), "wb") as f:
            f.write(png)
        with open(os.path.join(job, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"k": k}, f)
        rep = _alive_run(job)
        if rep["words"] < 3:
            raise UserError("На этом листе почти нет печатного текста, оживлять нечего.")
        if rep["alive"] < .45 * rep["words"]:                   # макет, ноты, удостоверение: вышла бы каша из сомнений
            alive_clean()
            raise UserError("Этот лист не похож на обычный документ с текстом, поэтому я оставил его как был. Строки можно править по одной.")
        return {**_alive_put(n, job, doc_id, mark, "Лист собран заново."), "report": rep}


def alive_say(req):
    """Ответы человека по сомнительным словам: собираем лист ещё раз, теперь с ними."""
    n, a = int(req["page"]), S.alive
    if not a or a["doc"] != S.doc_id or not os.path.exists(os.path.join(a["job"], "study.pkl")):
        raise UserError("Этот лист уже нельзя дособрать. Слова можно вписать обычной правкой.")
    with LOCK:
        if _stamp_of(need_doc()[n]) != a["mark"]:
            raise UserError("Лист уже правили. Отмените правки (Ctrl+Z) и нажмите ещё раз или впишите слова обычной правкой.")
    with OCR_RUN:
        said = os.path.join(a["job"], "said.json")
        old = {}
        if os.path.exists(said):
            with open(said, encoding="utf-8") as f:
                old = json.load(f)
        for w in req.get("said", []):
            old[str(int(w["id"]))] = [" ".join(str(w["text"]).split())[:200], float(w["px"][0]), float(w["px"][1])]
        with open(said, "w", encoding="utf-8") as f:
            json.dump(old, f, ensure_ascii=False)
        rep = _alive_run(a["job"])
        return {**_alive_put(n, a["job"], a["doc"], a["mark"], "Слова ожили."), "report": rep}


CUT = 2                       # во сколько раз крупнее сравниваем строку «была и есть»: при 1 правка в шрифте 5,5 пт терялась


def _cut(b):
    x0, y0, x1, y1 = (int(v * CUT) for v in b)
    return slice(max(0, y0), y1 + 1), slice(max(0, x0), x1 + 1)


def on_sheet(page, moved):
    """Лежит ли сдвинутая строка на листе отдельным куском. После отмены номер куска мог достаться другому, поэтому сверяем и сам кусок."""
    now = set(page.get_contents())
    return all(x in now and page.parent.xref_stream(x) == v for x, v in moved["parts"].items())


def scan_spans(page, native=()):
    """Прочитанные строки, которые на странице до сих пор на месте (не стёрты и не закрыты правкой)."""
    import numpy as np
    o = S.ocr.get(page.xref)
    if not o:
        return []
    now = _gray(page, CUT)
    out, seen = [], {}
    for i, ln in enumerate(o["lines"]):
        x0, y0, x1, y1 = ln["box"]
        cut = now[_cut(ln["box"])]
        if cut.shape != ln["cut"].shape or np.abs(cut.astype(np.int16) - ln["cut"]).max(initial=0) > 60:
            continue
        r = fitz.Rect(ln["box"])
        if not ln.get("edited") and sum((r & fitz.Rect(q["bbox"])).get_area() for q in native if q["text"].strip()) > .8 * r.get_area():
            continue                                            # строка целиком настоящий текст: его правим родным шрифтом
        key = (ln["text"], *(round(v) for v in ln["box"]))      # отменили и сделали то же снова: записи две, строка на листе одна
        rank = 2 if ln.get("moved") and on_sheet(page, ln["moved"]) else 0 if ln.get("moved") else 1
        if key in seen:
            if rank < seen[key][0]:
                continue
            out.remove(seen[key][1])
        size = round(max(4, (y1 - y0) * 1.12), 1)
        out.append({"id": 100000 + i, "text": ln["text"], "bbox": ln["box"], "origin": [x0, round(y1 - .2 * (y1 - y0), 2)],
                    "L": 0, "W": 0, "just": False, "size": size, "font": "", "family": "times", "bold": False, "italic": False,
                    "color": "#000000", "asc": .9, "editable": True, "scan": True, "line": i, "edited": bool(ln.get("edited"))})
        seen[key] = rank, out[-1]
    return out


def seen_spans(page):
    """Всё, что можно править на странице: настоящий текст и строки скана, без повторов. (текст, строки скана)"""
    spans = page_spans(page)
    scan = scan_spans(page, spans)
    own = [fitz.Rect(q["bbox"]) + (-1, -1, 1, 1) for q in scan]   # слово, вписанное в строку скана, правится вместе со строкой
    return [q for q in spans if not any((r & fitz.Rect(q["bbox"])).get_area() > .5 * fitz.Rect(q["bbox"]).get_area() for r in own)], scan


def scan_line(n, i):
    page = need_doc()[n]
    o = S.ocr.get(page.xref)
    if not o or not 0 <= i < len(o["lines"]):
        raise UserError("Строка не найдена. Щёлкните по ней ещё раз.")
    return page, o["lines"][i]


def paper_and_ink(page, r):
    """Цвет бумаги и цвет букв строки скана. Меряем внутри самой строки: по кромке у мелкого шрифта идут линии таблицы и соседи."""
    import cv2
    import numpy as np
    px = page.get_pixmap(clip=fitz.Rect(r) & page.rect, dpi=300, alpha=False)
    a = np.frombuffer(px.samples, np.uint8).reshape(-1, px.n)[:, :3]
    g = a.astype(np.float32).mean(axis=1)
    if len(g) < 20 or g.max() - g.min() < 40:
        return (1, 1, 1), "#000000"
    t, _ = cv2.threshold(g.astype(np.uint8).reshape(-1, 1), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    light, dark = g > t, g <= t
    paper = light if light.sum() >= dark.sum() else dark          # букв всегда меньше, чем бумаги (в шапке бывает белым по тёмному)
    p = a[paper]
    d = np.abs(p.astype(np.float32) - np.median(p, axis=0)).sum(axis=1)
    bg = np.median(p[d <= np.percentile(d, 70)], axis=0)
    far = np.abs(a[~paper].astype(np.float32) - bg).sum(axis=1)   # самая середина букв: по краям скан размыт, и среднее бледное
    ink = np.median(a[~paper][far >= np.percentile(far, 60)], axis=0)
    return tuple(round(float(v) / 255, 4) for v in bg), "#%02x%02x%02x" % tuple(int(v) for v in ink)


def cell_align(ln):
    """К какому краю ячейки прижата строка: туда и держим новый текст. Без ячейки: числа вправо, остальное влево."""
    num = "right" if re.fullmatch(r"[\d\s.,%-]+", ln["text"]) else "left"
    if not ln.get("start") or not ln.get("stop"):
        return num
    a, b, h = ln["box"][0] - ln["start"], ln["stop"] - ln["box"][2], ln["box"][3] - ln["box"][1]
    if a > 1.5 * h and abs(a - b) < .15 * (a + b):
        return "center"
    return "left" if a < .7 * b else "right" if b < .7 * a else num


def usual_fonts(page):
    """Какими шрифтами набран лист: смотрим несколько длинных строк, один раз на страницу. {шрифт: доля}"""
    import scantext as ST
    o = S.ocr[page.xref]
    if "fonts" not in o:
        o["fonts"] = {}
        some = sorted((q for q in o["lines"] if not q.get("edited")), key=lambda q: -min(len(q["text"]), 40))[:32:4]
        for q in some:
            sc = ST.font_scores(_gray(page, 300 / 72, clip=fitz.Rect(q["box"]) + (-.5, -.5, .5, .5)), q["text"], font_path)
            k = max(sc, key=sc.get)
            o["fonts"][k] = o["fonts"].get(k, 0) + 1 / len(some)
    return o["fonts"]


def scan_style(n, i):
    """Гарнитура, размер и цвет строки на скане: чтобы новая надпись была похожа на соседние."""
    import scantext as ST
    with LOCK:
        page, ln = scan_line(n, i)
        r = fitz.Rect(ln["box"])
        if "style" not in ln:
            g = _gray(page, 300 / 72, clip=r + (-.5, -.5, .5, .5))
            fam, bold, ital = ST.match_font(g, ln["text"], font_path, usual_fonts(page))
            fam, path, _ = pick_font(fam, bold, ital, ln["text"])
            left, iw, up, down = measure_ink(path, ln["text"])
            k = r.height / max(up + down, 1e-3)
            bg, ink = paper_and_ink(page, r)
            c, grey = [int(ink[q:q + 2], 16) for q in (1, 3, 5)], 255 * sum(bg) / 3
            if sum(c) / 3 < grey - 40:                             # белые буквы на тёмном не трогаем
                q = ST.even_ink(g, path, ln["text"], grey, sum(c) / 3) / max(sum(c) / 3, 1)
                ink = "#%02x%02x%02x" % tuple(int(v * q) for v in c)
            ln["style"] = {"family": fam, "bold": bold, "italic": ital, "size": round(100 * k, 2), "base": round(r.y1 - down * k, 2),
                           "hscale": round(max(.7, min(1.35, r.width / max(iw * k, 1e-3))), 3), "color": ink, "bg": bg}
        return {**{x: v for x, v in ln["style"].items() if x != "bg"}, "align": cell_align(ln)}


def edit_scan(req):
    """Правит строку скана: неизменные слова остаются точками скана, меняется только то, что поменялось."""
    import scantext as ST
    with LOCK:
        n, i = int(req["page"]), int(req["line"])
        page, ln = scan_line(n, i)
        scan_style(n, i)
        stl = dict(ln["style"])
        base_size = stl["size"]
        for k in ("family", "bold", "italic", "color"):
            if req.get(k) is not None:
                stl[k] = req[k]
        if stl["family"] not in FAMILIES:
            stl["family"] = "times"
        stl["size"] = float(req.get("size") or stl["size"])
        new = " ".join((req.get("text") or "").replace("\xa0", " ").split())
        same_style = all(stl[k] == ln["style"][k] for k in ("family", "bold", "italic", "color")) and abs(stl["size"] - base_size) < .06
        words, x0, y0, x1, y1 = ln["words"], *ln["box"]
        a, b, mid = ST.split_change(ln["text"], new) if same_style and len(ln["text"].split()) == len(words) else (0, 0, new)
        alive = {q["line"] for q in scan_spans(page)} - {i}
        lines = [q["box"] for j, q in enumerate(S.ocr[page.xref]["lines"]) if j in alive]
        spans = [q for q in page_spans(page) if not (y0 - 1 < (q["bbox"][1] + q["bbox"][3]) / 2 < y1 + 1 and x0 - 1 < q["bbox"][0] < x1)]
        near = ([ln["stop"]] if ln.get("stop") else []) + [q[0] for q in lines + [q["bbox"] for q in spans] if q[0] > x1 - 1 and q[1] < y1 and q[3] > y0]
        stop = max(x1, min(near + [v for v in vertical_lines(page, (y0 + y1) / 2) if v > x1] + [page.rect.width - 14]) - 2.5)
        fam, path, font = pick_font(stl["family"], stl["bold"], stl["italic"], mid or "x")
        size, hs = stl["size"], stl["hscale"] if same_style else 1.0

        def ink(t):
            """Отступ слева и ширина самих чернил: по ним слово встаёт точно на место прежнего."""
            q = measure_ink(path, t)
            return q[0] * size / 100 * hs, q[1] * size / 100 * hs

        def width(t):
            return ink(t)[1]

        gaps = [q[1] - p[2] for p, q in zip(words, words[1:])]
        space = sorted(gaps)[len(gaps) // 2] if gaps else .25 * size
        space = min(max(space, .15 * size), .6 * size)
        nw, k0 = len(words), len(words) - b
        fx0 = x0 if not a else (words[a][1] if a < k0 else words[a - 1][2] + space)
        ex1 = x1 if not b else (words[k0 - 1][2] if a < k0 else words[k0][1])
        align = req.get("align") or cell_align(ln)
        w = width(mid) if mid else 0
        note = ""
        left_stop = max([14, (ln.get("start") or 0) - .5] + [q[2] for q in lines + [q["bbox"] for q in spans] if q[2] < x0 + 1 and q[1] < y1 and q[3] > y0]) + 2.5
        room = (stop - fx0) if not b else stop - fx0 - space - (x1 - words[k0][1])
        if not a and not b and align != "left":
            room = (x1 - left_stop) if align == "right" else 2 * min(stop - (x0 + x1) / 2, (x0 + x1) / 2 - left_stop)
        if mid and w > room and bool(req.get("fit", True)):
            hs *= max(.6, room / w)
            w, note = width(mid), " Места мало, буквы немного сжаты."
        x = fx0
        if not a and not b and align != "left":
            x = x1 - w if align == "right" else (x0 + x1 - w) / 2
        backup, tail, dx = S.doc.tobytes(), None, 0.0
        layer = len(page_chars(page)) > sum(len(q["chars"]) for q in page_spans(page))      # под сканом есть невидимый текст
        if b:                                                   # слова справа переезжают своими же точками
            tail = fitz.Rect(words[k0][1] - .25 * space, y0 - .5, x1 + .8, y1 + .5) & page.rect
            dx = (fx0 + (w + space if mid else 0)) - words[k0][1]
            if abs(dx) > .4:
                tail_png = page.get_pixmap(matrix=fitz.Matrix(400 / 72, 400 / 72), clip=tail, alpha=False).tobytes("png")
                ex1 = x1
            else:
                tail, dx = None, 0.0
        try:
            if a < k0 or tail:
                r = fitz.Rect(fx0 - .6, y0 - .5, ex1 + .8, y1 + .5) & page.rect
                page.add_redact_annot(r * page.derotation_matrix, fill=stl["bg"], cross_out=False)
                page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS, graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                                      text=fitz.PDF_REDACT_TEXT_NONE)
                # буквы (прежняя правка, невидимый слой) убираем узкой полосой по середине строки: у мелкого шрифта
                # рамки соседних строк заходят друг на друга, и широкая полоса стёрла бы соседей
                m, q = (y0 + y1) / 2, .12 * (y1 - y0)
                page = S.doc[n]
                page.add_redact_annot(fitz.Rect(r.x0 + .3, m - q, r.x1 - .3, m + q) * page.derotation_matrix, fill=False, cross_out=False)
                page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                                      text=fitz.PDF_REDACT_TEXT_REMOVE)
            if tail:
                page = S.doc[n]
                page.insert_image((tail + (dx, 0, dx, 0)) * page.derotation_matrix, stream=tail_png, rotate=IMAGE_ROTATE(page.rotation))
                if layer:                                       # переехавшие слова по-прежнему находятся поиском
                    write_line(S.doc[n], words[k0][1] + dx, stl["base"], " ".join(w[0] for w in words[k0:]), fam, stl["bold"], stl["italic"], size, "#000000", hscale=hs, unseen=True)
            if mid:
                write_line(S.doc[n], x - ink(mid)[0], stl["base"], mid, fam, stl["bold"], stl["italic"], size, stl["color"], hscale=hs)
        except Exception:
            reopen(backup)
            raise
        push_undo(backup)
        S.pv[n] += 1
        if new:                                                 # поправленную строку можно править снова
            put, cx = [], x - (ink(mid)[0] if mid else 0)
            for t in mid.split():
                p, w1 = ink(t)
                put.append([t, round(cx + p, 2), round(cx + p + w1, 2)])
                cx += font.text_length(t + " ", fontsize=size) * hs
            ws = words[:a] + put + [[t, round(p + dx, 2), round(q + dx, 2)] for t, p, q in (words[k0:] if b else [])]
            up = max(0, stl["base"] - y0)
            box = [min(q[1] for q in ws), min(y0, stl["base"] - max(up, .74 * size)), max(q[2] for q in ws), max(y1, stl["base"] + .22 * size)]
            box = [round(v, 2) for v in box]                    # сначала округлить: иначе вырезка и рамка расходились на точку и строка пропадала
            page = S.doc[n]
            S.ocr[page.xref]["lines"].append({"text": new, "words": ws, "box": box, "stop": ln.get("stop"), "start": ln.get("start"), "edited": True,
                                              "style": {**stl, "hscale": hs}, "cut": _gray(page, CUT)[_cut(box)].copy()})
        return {"info": info(), "msg": ("Готово. Строка на скане исправлена." if new else "Готово. Строка стёрта.") + note}


# ------------------------------------------------- сдвиг строк скана ----
def lift_scan(n, lines, dx, dy):
    """Снимает строки скана с листа: точки букв остаются как на фото, бумага между ними становится прозрачной.
    Место под ними закрашивается цветом бумаги. Возвращает [(строка, рамка, картинка)]."""
    import numpy as np
    import cv2
    out = []
    page = S.doc[n]
    for ln in lines:
        r = fitz.Rect(ln["box"]) + (dx, dy, dx, dy)
        if (r & page.rect).get_area() < 0.3 * r.get_area():
            raise UserError("Так строка уйдёт за край листа.")
    fresh = []
    for ln in lines:                                            # строку уже двигали: убираем её с листа целиком, под ней всё цело
        m = ln.get("moved")
        if m and on_sheet(page, m):
            for x in m["parts"]:
                S.doc.update_stream(x, b" ")
        else:
            fresh.append(ln)
    page = S.doc[n]
    marks = []
    for ln in lines:
        r = (fitz.Rect(ln["box"]) + (-.6, -.5, .8, .5)) & page.rect
        if ln.get("moved"):                                     # точки берём те же, что и в первый раз: от повторных сдвигов буквы не мылятся
            q = ln["moved"]
            out.append((ln, fitz.Rect(q["rect"]), q["png"]))
        else:
            bg, ink = paper_and_ink(page, fitz.Rect(ln["box"]))
            px = page.get_pixmap(matrix=fitz.Matrix(400 / 72, 400 / 72), clip=r, alpha=False)
            a = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.width, px.n)[:, :, :3].astype(np.float32) / 255
            b = np.array(bg, np.float32)
            dark = sum(hex_to_rgb(ink)) < sum(bg)
            k = ((b - a) / np.maximum(b, .05) if dark else (a - b) / np.maximum(1 - b, .05)).max(axis=2)
            k = np.clip((k - .1) / .9, 0, 1)[:, :, None]            # .1: зерно бумаги с собой не берём
            c = np.clip(np.where(k > 0, (a - (1 - k) * b) / np.maximum(k, .02), 0 if dark else 1), 0, 1)
            ok, png = cv2.imencode(".png", (np.dstack([c[:, :, ::-1], k]) * 255).round().astype(np.uint8))
            out.append((ln, fitz.Rect(px.irect) * (72 / 400), png.tobytes()))
        if ln in fresh:
            marks.append((r, ln["box"], paper_and_ink(page, fitz.Rect(ln["box"]))[0]))
    for r, (x0, y0, x1, y1), bg in marks:
        page = S.doc[n]
        page.add_redact_annot(r * page.derotation_matrix, fill=bg, cross_out=False)
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS, graphics=fitz.PDF_REDACT_LINE_ART_NONE, text=fitz.PDF_REDACT_TEXT_NONE)
        m, q = (y0 + y1) / 2, .12 * (y1 - y0)                   # невидимый слой и прежняя правка: узкой полосой, чтобы не задеть соседей
        page = S.doc[n]
        page.add_redact_annot(fitz.Rect(r.x0 + .3, m - q, r.x1 - .3, m + q) * page.derotation_matrix, fill=False, cross_out=False)
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE, text=fitz.PDF_REDACT_TEXT_REMOVE)
    return out


def put_scan(n, taken, dx, dy):
    """Кладёт снятые строки на новое место и запоминает их: дальше их можно править и двигать снова."""
    if not taken:
        return
    page = S.doc[n]
    lines, new = S.ocr[page.xref]["lines"], []
    layer = len(page_chars(page)) > sum(len(q["chars"]) for q in page_spans(page))          # под сканом есть невидимый текст
    if not page.is_wrapped:
        page.wrap_contents()
    for ln, r, png in taken:
        page = S.doc[n]
        box = [round(v + d, 2) for v, d in zip(ln["box"], (dx, dy, dx, dy))]
        r = r + (dx, dy, dx, dy)
        same = abs(dy) < box[3] - box[1]                        # осталась в своей ячейке: края ячейки те же
        q = {**{k: v for k, v in ln.items() if k not in ("cut", "moved", "style")}, "box": box, "edited": True,
             "words": [[w, round(a + dx, 2), round(b + dx, 2)] for w, a, b in ln["words"]],
             "start": ln.get("start") if same and (ln.get("start") or 1e9) < box[0] else None,
             "stop": ln.get("stop") if same and (ln.get("stop") or 0) > box[2] else None}
        if "style" in ln:
            q["style"] = {**ln["style"], "base": round(ln["style"]["base"] + dy, 2), "bg": paper_and_ink(page, fitz.Rect(box))[0]}
        old = set(page.get_contents())
        page.insert_image(r * page.derotation_matrix, stream=png, keep_proportion=False, overlay=True, rotate=IMAGE_ROTATE(page.rotation))
        if layer or ln.get("edited"):                           # строка по-прежнему находится поиском
            s = ln.get("style") or {"family": "times", "bold": False, "italic": False, "size": max(4, (box[3] - box[1]) * 1.1)}
            write_line(S.doc[n], box[0], box[3] - .2 * (box[3] - box[1]), ln["text"], s["family"], s["bold"], s["italic"], s["size"], "#000000", unseen=True)
        q["moved"] = {"rect": [round(v, 3) for v in r], "png": png, "parts": {x: S.doc.xref_stream(x) for x in S.doc[n].get_contents() if x not in old}}
        new.append(q)
    now = _gray(S.doc[n], CUT)
    for q in new:
        q["cut"] = now[_cut(q["box"])].copy()
    lines += new


# -------------------------------------------------- картинки и стирание ----
def page_images(page):
    """Картинки страницы в экранных координатах."""
    R = page.rotation_matrix
    out = []
    area = page.rect.width * page.rect.height
    for k, im in enumerate(page.get_image_info(xrefs=True)):
        r = (fitz.Rect(im["bbox"]) * R) & page.rect
        if r.is_empty or r.width < 2 or r.height < 2 or (im.get("width") == 1 and im.get("height") == 1):
            continue
        out.append({"id": k, "bbox": [round(v, 2) for v in r], "xref": im.get("xref", 0),
                    "w": im.get("width", 0), "h": im.get("height", 0),
                    "full": r.width * r.height > 0.8 * area})
    return out


def _img_boxes(n):
    """Рамки картинок страницы. Страницу берём заново: библиотека запоминает старый список картинок."""
    return sorted(tuple(round(v, 1) for v in im["bbox"]) for im in S.doc[n].get_image_info()
                  if im.get("width", 2) > 1 or im.get("height", 2) > 1)


def _same_box(a, b, tol=1.0):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def delete_image(req):
    with LOCK:
        d = need_doc()
        n = int(req["page"])
        page = d[n]
        want = fitz.Rect(req["bbox"])
        R = page.rotation_matrix
        infos = page.get_image_info(xrefs=True)
        tgt = next((im for im in infos if _same_box((fitz.Rect(im["bbox"]) * R) & page.rect, want)), None)
        if tgt is None:
            raise UserError("Картинка не найдена. Нажмите на неё ещё раз.")
        tb = fitz.Rect(tgt["bbox"])
        expected = _img_boxes(n)
        key = tuple(round(v, 1) for v in tb)
        for k, b in enumerate(expected):
            if _same_box(b, key, 0.15):
                expected.pop(k)
                break
        backup = d.tobytes()
        # способ 1: «вычеркнуть» только эту картинку (прямоугольник внутри неё)
        dx, dy = tb.width * 0.3, tb.height * 0.3
        inner = fitz.Rect(tb.x0 + dx, tb.y0 + dy, tb.x1 - dx, tb.y1 - dy)
        page.add_redact_annot(inner, fill=False, cross_out=False)
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_REMOVE, graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                              text=fitz.PDF_REDACT_TEXT_NONE)
        after = _img_boxes(n)
        if len(after) != len(expected) or not all(_same_box(a, b, 0.3) for a, b in zip(after, expected)):
            reopen(backup)
            page = S.doc[n]
            xref = tgt.get("xref", 0)
            uses = sum(1 for p in S.doc for im in p.get_image_info(xrefs=True) if im.get("xref") == xref) if xref else 0
            if uses != 1:
                raise UserError("Эта картинка лежит поверх другой (например, фона) или повторяется на других страницах. "
                                "Удалить её отдельно не получается, используйте «Стереть область».")
            page.delete_image(xref)        # способ 2: картинка встречается один раз: убираем её саму
        push_undo(backup)
        S.pv[n] += 1
        return {"info": info(), "msg": "Картинка удалена. Вернуть: Ctrl+Z."}


def background_color(page, r):
    """Цвет фона вокруг области: самый частый цвет в полоске по краю (линии таблицы и соседние буквы не мешают)."""
    try:
        import numpy as np
        k = 2
        outer = (fitz.Rect(r) + (-3, -3, 3, 3)) & page.rect
        pix = page.get_pixmap(clip=outer, matrix=fitz.Matrix(k, k), alpha=False)
        a = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].astype(np.int32)
        if min(a.shape[:2]) < 3:
            return (1, 1, 1)
        ring = np.ones(a.shape[:2], bool)
        w = 2 * k
        ring[w:-w or None, w:-w or None] = False
        p = a[ring]
        q = (p // 24) @ np.array([1, 16, 256])
        top = p[q == np.bincount(q).argmax()].mean(axis=0)
        med = np.median(p[np.abs(p - top).max(axis=1) <= 20], axis=0)
        return tuple(round(float(v) / 255, 4) for v in med)
    except Exception:  # noqa: BLE001
        return (1, 1, 1)


def ink_color(page, r, bg):
    """Цвет надписи в области: медиана пикселей, заметно отличающихся от фона."""
    try:
        import numpy as np
        pix = page.get_pixmap(clip=fitz.Rect(r) & page.rect, dpi=96, alpha=False)
        a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].astype(np.int32)
        b = np.array([int(v * 255) for v in bg])
        far = a[np.abs(a - b).sum(axis=2) > 150]
        if len(far) < 10:
            return "#000000"
        m = np.median(far, axis=0).astype(int)
        return "#%02x%02x%02x" % tuple(m)
    except Exception:  # noqa: BLE001
        return "#000000"


_INK_CACHE = {}


def measure_ink(path, text, size=100.0):
    """Точные границы нарисованных букв (не по таблице шрифта, а по картинке):
    (отступ слева, ширина, высота над базовой линией, глубина под ней) при размере size."""
    key = (path, text)
    if key in _INK_CACHE:
        return _INK_CACHE[key]
    import numpy as np
    font = get_font(path)
    w = font.text_length(text, fontsize=size) + size
    d = fitz.open()
    pg = d.new_page(width=w + 40, height=size * 2.2)
    base = size * 1.4
    pg.insert_text((20, base), text, fontsize=size, fontname="m", fontfile=path)
    zoom = 2
    pix = pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False, colorspace=fitz.csGRAY)
    a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    ys, xs = np.where(a < 128)
    if not len(xs):
        res = (0.0, font.text_length(text, fontsize=size), size * 0.72, 0.0)
    else:
        res = (xs.min() / zoom - 20, (xs.max() - xs.min() + 1) / zoom, base - ys.min() / zoom, (ys.max() + 1) / zoom - base)
    _INK_CACHE[key] = res
    return res


def fit_text(req):
    """Вписывает текст точно в прямоугольник (по высоте букв и по ширине), как надпись на табличке."""
    with LOCK:
        d = need_doc()
        n = int(req["page"])
        page = d[n]
        r = fitz.Rect(req["rect"])
        text = (req.get("text") or "").replace("\n", " ").strip()
        if not text:
            raise UserError("Пустой текст.")
        family = req.get("family", "arial")
        if family not in FAMILIES:
            family = "arial"
        bold, italic = bool(req.get("bold")), bool(req.get("italic"))
        fam, path, _ = pick_font(family, bold, italic, text)
        left, iw, up, down = measure_ink(path, text)
        k = r.height / max(up + down, 1e-3)          # во сколько раз увеличить размер 100
        size = 100.0 * k
        hscale = max(0.25, min(4.0, r.width / max(iw * k, 1e-3)))
        baseline = r.y1 - down * k
        x = r.x0 - left * k * hscale
        backup = d.tobytes()
        write_line(page, x, baseline, text, fam, bold, italic, size, req.get("color") or "#000000", hscale=hscale)
        push_undo(backup)
        S.pv[n] += 1
        msg = "Текст вписан в стёртое место."
        if fam != family:
            msg += f" В шрифте {FAMILIES[family][0]} нет нужных букв, взят {FAMILIES[fam][0]}."
        return {"info": info(), "msg": msg}


def erase_area(req):
    """Стирает всё в прямоугольнике: текст, части картинок (и сканов), линии. По желанию заливает белым."""
    with LOCK:
        d = need_doc()
        n = int(req["page"])
        page = d[n]
        r = fitz.Rect(req["rect"]).normalize() & page.rect
        if r.is_empty or r.width < 2 or r.height < 2:
            raise UserError("Слишком маленькая область. Выделите мышкой побольше.")
        backup = d.tobytes()
        bg = background_color(page, r)
        ink = ink_color(page, r, bg)
        fill = bg if req.get("fill", True) else False
        page.add_redact_annot(r * page.derotation_matrix, fill=fill, cross_out=False)
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS, graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                              text=fitz.PDF_REDACT_TEXT_REMOVE)
        push_undo(backup)
        S.pv[n] += 1
        return {"info": info(), "msg": "Область очищена. Вернуть: Ctrl+Z.", "ink": ink, "rect": [round(v, 2) for v in r]}


# --------------------------------------------------------------- экспорт ----
PUA = re.compile("[-]")


def fix_docx_symbols(path):
    """Значки списков из спецшрифтов (OpenSymbol, Wingdings) в Word выглядят квадратиками: меняем на «•»."""
    try:
        import docx
        from docx.oxml.ns import qn
    except Exception:  # noqa: BLE001
        return
    doc = docx.Document(path)
    changed = False
    parts = [doc.part] + [rel.target_part for rel in doc.part.rels.values()
                          if "header" in rel.reltype or "footer" in rel.reltype]
    for part in parts:
        for t in part.element.iter(qn("w:t")):
            if t.text and PUA.search(t.text):
                t.text = PUA.sub("•", t.text)
                changed = True
                rpr = t.getparent().find(qn("w:rPr"))
                fonts = rpr.find(qn("w:rFonts")) if rpr is not None else None
                if fonts is not None:
                    for a in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
                        fonts.set(qn(a), "Times New Roman")
    if changed:
        doc.save(path)


EXPORT_EXT = {"docx": ".docx", "jpg": ".jpg", "png": ".png", "txt": ".txt", "small": ".pdf"}


def export_doc(req):
    kind = req.get("kind")
    if kind not in EXPORT_EXT:
        raise UserError("Неизвестный формат.")
    ext = EXPORT_EXT[kind]
    with LOCK:
        d = need_doc()
        ranges = (req.get("ranges") or "").strip()
        pages = parse_ranges(ranges, d.page_count) if ranges else list(range(d.page_count))
        stem = os.path.splitext(S.name)[0]
        init_dir = os.path.dirname(S.save_path or S.src_path or os.path.expanduser("~\\Documents"))
        data = d.tobytes()
    path = (req.get("_path") if os.environ.get("PDFED_TEST") else None) or file_dialog("save", init_dir, stem + ("_сжатый" if kind == "small" else "") + ext, ext)
    if not path:
        return {"cancel": True}
    if not path.lower().endswith(ext):
        path += ext
    src = fitz.open("pdf", data)
    if kind in ("jpg", "png"):
        dpi = max(72, min(int(req.get("dpi", 200)), 600))
        base, e = os.path.splitext(path)
        outs = []
        for i in pages:
            pix = src[i].get_pixmap(dpi=dpi, alpha=False)
            out = path if len(pages) == 1 else f"{base}_{i + 1}{e}"
            if kind == "jpg":
                pix.save(out, jpg_quality=92)
            else:
                pix.save(out)
            outs.append(out)
        msg = f"Сохранено картинок: {len(outs)}. " + (f"Файл: {outs[0]}" if len(outs) == 1 else f"Первая: {outs[0]}")
    elif kind == "small":
        if len(pages) < src.page_count:
            src.select(pages)
        before = len(data)
        try:
            src.rewrite_images(dpi_threshold=170, dpi_target=150, quality=65)
        except Exception:  # noqa: BLE001
            pass
        try:
            src.subset_fonts()
        except Exception:  # noqa: BLE001
            pass
        src.save(path + ".tmp", garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, use_objstms=1)
        src.close()
        os.replace(path + ".tmp", path)
        after = os.path.getsize(path)
        msg = (f"Сжатый PDF сохранён: {path}. Было {before / 1048576:.1f} МБ, стало {after / 1048576:.1f} МБ"
               + (" (сильнее сжать нельзя без потери качества)" if after > before * 0.9 else "") + ".")
    elif kind == "txt":
        parts = [(f"--- Страница {i + 1} ---\n" if len(pages) > 1 else "") + (src[i].get_text() if not S.ocr.get(S.doc[i].xref)
                 else "\n".join(q["text"] for q in sorted(scan_spans(S.doc[i]), key=lambda q: (round(q["bbox"][3] / 6), q["bbox"][0])))) for i in pages]
        with open(path, "w", encoding="utf-8-sig") as f:
            f.write("\n".join(parts))
        msg = f"Текст сохранён: {path}"
        if not any(p.strip() for p in parts):
            msg += " (в документе нет текста, похоже, это скан)"
    else:
        if len(pages) < src.page_count:
            src.select(pages)
        tmp = tmp_path("export.pdf")
        src.save(tmp)
        try:
            import logging
            logging.disable(logging.INFO)
            from pdf2docx import Converter
            cv = Converter(tmp)
            cv.convert(path)
            cv.close()
            fix_docx_symbols(path)
        except Exception as e:  # noqa: BLE001
            raise UserError(f"Не получилось перевести в Word: {e}")
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        msg = f"Документ Word сохранён: {path}"
    return {"msg": msg, "path": path}


# --------------------------------------------------------------- сканер ----
def scan_add(data, name):
    import scanner as SC
    try:
        img = SC.load(data)
    except Exception:  # noqa: BLE001
        if name.lower().endswith((".heic", ".heif")):
            raise UserError("Это фото iPhone в формате HEIC, он пока не читается. На телефоне: Настройки, Камера, Форматы, "
                            "«Наиболее совместимые». Или отправьте фото себе через Telegram: оно станет JPG.")
        raise UserError(f"«{name}» не похоже на фото.")
    ready = SC.ready_picture(img)
    quad, conf = (SC.np.array([[0, 0], [1, 0], [1, 1], [0, 1]], SC.np.float32), 1.0) if ready else SC.find_quad(img)
    k = min(1.0, 1500 / max(img.shape[:2]))
    import cv2
    prev = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else img
    sid = uuid.uuid4().hex[:12]
    with LOCK:
        S.scans[sid] = {"id": sid, "name": name, "data": SC.jpeg(img, 95), "prev": prev, "quad": quad.tolist(), "auto": quad.tolist(),
                        "conf": conf, "ready": ready, "mode": "photo" if ready else "color", "rot": 0, "w": prev.shape[1], "h": prev.shape[0]}
    return scan_public(S.scans[sid])


def scan_public(s):
    return {k: s[k] for k in ("id", "name", "quad", "auto", "conf", "ready", "mode", "rot", "w", "h")}


def scan_get(sid):
    s = S.scans.get(sid or "")
    if not s:
        raise UserError("Фото не найдено. Добавьте его ещё раз.")
    return s


def scan_set(req):
    s = scan_get(req.get("id"))
    if req.get("quad"):
        q = [[min(1.0, max(0.0, float(v))) for v in p] for p in req["quad"]]
        if len(q) != 4:
            raise UserError("Нужно четыре угла.")
        s["quad"] = q
    if req.get("mode") in ("color", "gray", "photo"):
        s["mode"] = req["mode"]
    if "rot" in req:
        s["rot"] = int(req["rot"]) % 360
    return scan_public(s)


def scan_finish(req):
    """Готовые листы: новый документ или добавить в открытый после текущей страницы."""
    import cv2
    import numpy as np
    import scanner as SC
    ids = [i for i in req.get("ids", []) if i in S.scans]
    if not ids:
        raise UserError("Сначала добавьте фото.")
    made = []
    for i in ids:
        s = S.scans[i]
        out = SC.process(cv2.imdecode(np.frombuffer(s["data"], np.uint8), cv2.IMREAD_COLOR), s["quad"], s["mode"], s["rot"], straight=not s["ready"])
        made.append((SC.page_size(out), SC.jpeg(out)))
    with LOCK:
        if req.get("to") == "append" and S.doc is not None:
            backup, at = S.doc.tobytes(), int(req.get("page", S.doc.page_count - 1)) + 1
            for k, ((w, h), jpg) in enumerate(made):
                S.doc.new_page(at + k, width=w, height=h).insert_image(fitz.Rect(0, 0, w, h), stream=jpg)
            res = structural(backup, f"Добавлено листов: {len(made)}.", at)
        else:
            guard_dirty(req.get("force"))
            d = fitz.open()
            for (w, h), jpg in made:
                d.new_page(width=w, height=h).insert_image(fitz.Rect(0, 0, w, h), stream=jpg)
            name = "Скан " + time.strftime("%Y-%m-%d %H-%M") + ".pdf"
            load_bytes(d.tobytes(), name)
            S.dirty, S.suggest = True, name
            S.rec_ver += 1
            res = {"info": info(), "msg": f"Скан готов, листов: {len(made)}. Сохраните его: Ctrl+S.", "focus": 0}
        for i in ids:
            S.scans.pop(i, None)
    return res


# --------------------------------------------- проверка перед отправкой ----
def orig_doc():
    return fitz.open("pdf", S.orig)


def review():
    """Что изменено против исходного файла и сходятся ли суммы."""
    import check as CH
    with LOCK:
        d = need_doc()
        o = orig_doc()
        first = {x: [ln for ln in v["lines"] if not ln.get("edited")] for x, v in S.ocr.items()}
        made = {p.xref: fitz.open("pdf", live_of(p)[1]) for p in d if live_of(p)}

        def live(p):
            return (S.lives[p.xref][0], made[p.xref][0]) if p.xref in made else None

        def old(p, n):
            return page_spans(p) if d[n].xref in made else page_spans(p) + [{"text": ln["text"], "bbox": ln["box"]} for ln in first.get(p.xref, [])]

        def new(p, n):
            spans, scan = seen_spans(p)
            return spans + scan

        ch = CH.changes(o, d, old, new, live)
        ok, bad = [], []
        for n in range(min(d.page_count, 60)):
            r = CH.sums(new(d[n], n))
            ok += [{**x, "page": n} for x in r["ok"]]
            bad += [{**x, "page": n} for x in r["bad"]]
        return {"changes": ch, "ok": ok, "bad": bad, "scans": [n for n in range(d.page_count) if d[n].xref not in S.ocr and scan_page(d[n])][:60]}


# ----------------------------------------------------------- сохранение ----
def unique_path(path):
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    k = 2
    while os.path.exists(f"{stem}_{k}{ext}"):
        k += 1
    return f"{stem}_{k}{ext}"


def write_pdf(path):
    data = S.doc.tobytes()
    tmp = fitz.open("pdf", data)
    try:
        tmp.subset_fonts()          # в файл попадают только нужные буквы шрифта, файл меньше
    except Exception:  # noqa: BLE001
        pass
    part = path + ".tmp"
    try:
        tmp.save(part, garbage=3, deflate=True)
        tmp.close()
        chk = fitz.open(part)             # не заменяем старый файл, пока новый не проверен
        good = chk.page_count == S.doc.page_count
        chk.close()
        if not good:
            raise UserError("Файл записался не полностью. Попробуйте «Сохранить как» в другую папку.")
        os.replace(part, path)
    except PermissionError:
        raise UserError(f"Файл «{os.path.basename(path)}» сейчас открыт в другой программе (или папка закрыта для записи). "
                        "Закройте его там и сохраните ещё раз. Или нажмите «Сохранить как». Правки не потеряны.")
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass


def save(save_as=False):
    with LOCK:
        need_doc()
        stem = os.path.splitext(S.name)[0]
        path = None
        if not save_as and S.save_path:
            path = S.save_path
        elif not save_as and S.src_path:
            path = unique_path(os.path.join(os.path.dirname(S.src_path), stem + "_изменён.pdf"))
        else:
            init_dir = os.path.dirname(S.save_path or S.src_path or os.path.expanduser("~\\Documents"))
            path = file_dialog("save", init_dir, S.suggest or stem + "_изменён.pdf")
            if not path:
                return {"cancel": True}
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
        write_pdf(path)
        S.save_path = path
        S.dirty = False
        if S.rec_id:
            drop_recovery(S.rec_id)
        S.rec_id, S.rec_done = None, S.rec_ver
        return {"info": info(), "msg": f"Сохранено: {path}", "path": path}


# -------------------------------------------------------- окна выбора ----
DIALOG_CODE = r"""
import sys, tkinter as tk
from tkinter import filedialog
kind, init_dir, init_name, ext = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
TYPES = {'.pdf': 'PDF', '.docx': 'Документ Word', '.jpg': 'Картинка JPG', '.png': 'Картинка PNG', '.txt': 'Текст'}
r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); r.update()
if kind == 'open':
    p = filedialog.askopenfilename(parent=r, title='Открыть файл', initialdir=init_dir or None,
        filetypes=[('PDF, Word, Excel, картинки', '*.pdf *.doc *.docx *.rtf *.odt *.xls *.xlsx *.csv *.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp *.xps *.epub'),
                   ('PDF', '*.pdf'), ('Word', '*.doc *.docx *.rtf *.odt'), ('Excel', '*.xls *.xlsx *.csv'), ('Картинки', '*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp'), ('Все файлы', '*.*')])
elif kind == 'save':
    p = filedialog.asksaveasfilename(parent=r, title='Сохранить как', initialdir=init_dir or None,
        initialfile=init_name, defaultextension=ext, filetypes=[(TYPES.get(ext, ext), '*' + ext)])
elif kind == 'scan':
    p = '\n'.join(filedialog.askopenfilenames(parent=r, title='Фото документа (можно сразу несколько)', initialdir=init_dir or None,
        filetypes=[('Фото', '*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff *.heic'), ('Все файлы', '*.*')]))
else:
    p = filedialog.askopenfilename(parent=r, title='Выберите фото подписи или печати', initialdir=init_dir or None,
        filetypes=[('Картинки', '*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff'), ('Все файлы', '*.*')])
sys.stdout.write(p or '')
"""


def file_dialog(kind, init_dir="", init_name="", ext=".pdf"):
    exe = sys.executable
    if exe.lower().endswith("pythonw.exe"):
        exe = exe[:-5] + ".exe"
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    r = subprocess.run([exe, "-c", DIALOG_CODE, kind, init_dir or "", init_name or "", ext],
                       capture_output=True, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.stdout.decode("utf-8", "replace").strip() or None


# --------------------------------------------------------------- HTTP ----
MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png"}


class Handler(BaseHTTPRequestHandler):
    server_version = "PDFEditor/1.0"

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json; charset=utf-8", fresh=False):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")                # документы не должны оседать в памяти браузера на диске
        if fresh:
            self.send_header("Clear-Site-Data", '"cache"')           # картинки, которые накопили прежние версии
        self.send_header("Content-Security-Policy", "frame-ancestors 'self'")
        self.end_headers()
        self.wfile.write(body)

    def trusted(self):
        """Команды принимаются только от окна самой программы, а не от сайтов, открытых в браузере."""
        port = self.server.server_address[1]
        good = (f"127.0.0.1:{port}", f"localhost:{port}")
        origin = (self.headers.get("Origin") or "").lower()
        if (self.headers.get("Host") or "").lower() in good and (not origin or origin in tuple("http://" + g for g in good)) \
                and self.headers.get("Sec-Fetch-Site") != "cross-site":
            return True
        self.close_connection = True
        self.send(403, {"error": "Доступ только из окна программы."})
        return False

    def body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def do_GET(self):
        if not self.trusted():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/" or not u.path.startswith("/api/"):
                return self.static(u.path)
            route = u.path[5:]
            if route == "state":
                return self.send(200, info())
            if route == "hello":
                return self.send(200, {"app": "pdf-editor", "v": 2, "build": BUILD, "since_ping": time.time() - S.last_ping, "open": S.doc is not None,
                                       "dirty": S.dirty, "name": S.name if S.doc is not None else "", "src": S.src_path})
            if route == "page":
                with LOCK:
                    page = need_doc()[int(q["n"])]
                    if q.get("was"):                                  # страница, какой она была при открытии
                        o, first = orig_doc(), (live_of(page) or (page.xref,))[0]
                        page = next((p for p in o if p.xref == first), None)
                        if page is None:
                            raise UserError("Этой страницы в исходном файле не было.")
                    s = min(max(float(q.get("s", 1.5)), 0.1), 6)
                    pix = page.get_pixmap(matrix=fitz.Matrix(s, s), alpha=False)
                    raw = pix.samples, pix.height, pix.width, pix.n
                return self.send(200, fast_png(*raw), "image/png")     # упаковка уже без замка: остальные не ждут
            if route == "spans":
                with LOCK:
                    page = need_doc()[int(q["n"])]
                    spans, scan = seen_spans(page)
                    return self.send(200, {"spans": [public_span(s) for s in spans] + scan,
                                           "scan": page.xref not in S.ocr and scan_page(page, spans)})
            if route == "ocr":
                return self.send(200, read_scan(int(q["n"])))
            if route == "review":
                return self.send(200, review())
            if route == "scan_style":
                return self.send(200, scan_style(int(q["n"]), int(q["line"])))
            if route == "images":
                with LOCK:
                    page = need_doc()[int(q["n"])]
                    return self.send(200, {"images": page_images(page)})
            if route == "scan_photo":
                import scanner as SC
                return self.send(200, SC.jpeg(scan_get(q.get("id"))["prev"], 82), "image/jpeg")
            if route == "scan_result":
                import scanner as SC
                s = scan_get(q.get("id"))
                return self.send(200, SC.jpeg(SC.process(s["prev"], s["quad"], s["mode"], s["rot"], 1500), 88), "image/jpeg")
            if route == "search":
                return self.send(200, {"hits": search_doc(q.get("q", ""))})
            if route == "recent_thumb":
                png = recent_thumb(q.get("path", ""))
                return self.send(200, png, "image/png") if png else self.send(404, {"error": "нет картинки"})
            if route == "recovery":
                return self.send(200, list_recovery())
            if route == "recent":
                return self.send(200, recent_files())
            if route == "fonts":
                return self.send(200, [{"id": k, "name": v[0], "css": v[1]} for k, v in FAMILIES.items()])
            if route == "sigs":
                return self.send(200, list_signatures())
            if route == "sig":
                sid = q.get("id", "")
                if not re.fullmatch(r"[0-9a-f]{12}", sid):
                    return self.send(404, {"error": "нет"})
                with open(os.path.join(SIG_DIR, sid + ".png"), "rb") as f:
                    return self.send(200, f.read(), "image/png")
            if route in ("download", "print.pdf"):
                # print.pdf: текущий документ со всеми правками (даже несохранёнными) для окна печати
                with LOCK:
                    data = need_doc().tobytes(garbage=3, deflate=True)
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Disposition", ("inline" if route == "print.pdf" else "attachment")
                                 + "; filename*=UTF-8''" + "document.pdf")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            return self.send(404, {"error": "Нет такого адреса"})
        except UserError as e:
            return self.send(400, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            log_error(self.path)
            return self.send(500, {"error": f"Ошибка: {e}. Подробности записаны в журнал ошибок."})

    def do_POST(self):
        if not self.trusted():
            return
        u = urlparse(self.path)
        route = u.path[5:] if u.path.startswith("/api/") else ""
        req = {}
        try:
            if route == "scan_upload":
                data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                return self.send(200, scan_add(data, unquote(self.headers.get("X-Filename") or "фото.jpg")))
            if route == "open_upload":
                n = int(self.headers.get("Content-Length") or 0)
                data = self.rfile.read(n)
                name = unquote(self.headers.get("X-Filename") or "document.pdf")
                pw = unquote(self.headers.get("X-Password") or "") or None
                guard_dirty(self.headers.get("X-Force"))
                return self.send(200, {"info": load_bytes(data, name, None, pw)})
            req = self.body_json()
            if route == "ping":
                S.last_ping = S.pages[req.get("page")] = time.time()
                S.bye_at = 0
                return self.send(200, {"doc_id": S.doc_id})
            if route == "bye":
                # «закрываюсь» от старой страницы (F5, второе окно) не должно выключать программу под живым окном
                S.pages.pop(req.get("page"), None)
                now = time.time()
                if not any(now - t < 150 for t in list(S.pages.values())):
                    S.bye_at = now
                return self.send(200, {})
            if route == "recover":
                guard_dirty(req.get("force"))
                return self.send(200, recover(req.get("id")))
            if route == "recovery_drop":
                if re.fullmatch(r"[0-9a-f]{12}", req.get("id") or ""):
                    drop_recovery(req["id"])
                return self.send(200, {"ok": True})
            if route == "open_dialog":
                guard_dirty(req.get("force"))
                init = os.path.dirname(S.src_path) if S.src_path else os.path.expanduser("~\\Documents")
                p = file_dialog("open", init)
                if not p:
                    return self.send(200, {"cancel": True})
                try:
                    return self.send(200, {"info": load_path(p)})
                except NeedPassword as e:
                    return self.send(200, {"need_password": True, "path": p, "msg": str(e)})
            if route == "open_path":
                guard_dirty(req.get("force"))
                return self.send(200, {"info": load_path(req["path"], req.get("password"))})
            if route == "scan_dialog":
                got, bad = [], []
                for p in (file_dialog("scan", os.path.expanduser("~\\Downloads")) or "").split("\n"):
                    if p.strip():
                        try:
                            with open(p.strip(), "rb") as f:
                                got.append(scan_add(f.read(), os.path.basename(p.strip())))
                        except UserError as e:
                            bad.append(str(e))
                return self.send(200, {"scans": got, "errors": bad})
            if route == "scan_set":
                return self.send(200, scan_set(req))
            if route == "scan_drop":
                S.scans.pop(req.get("id"), None)
                return self.send(200, {"ok": True})
            if route == "alive":
                return self.send(200, alive_make(req))
            if route == "alive_say":
                return self.send(200, alive_say(req))
            if route == "scan_finish":
                return self.send(200, scan_finish(req))
            if route == "move_text":
                return self.send(200, move_text(req))
            if route == "edit_scan":
                return self.send(200, edit_scan(req))
            if route == "edit_text":
                return self.send(200, edit_text(req))
            if route == "add_text":
                return self.send(200, add_text(req))
            if route == "add_image":
                return self.send(200, add_image(req))
            if route == "undo":
                return self.send(200, {"info": undo()})
            if route == "redo":
                return self.send(200, {"info": redo()})
            if route == "page_op":
                return self.send(200, page_op(req))
            if route == "delete_image":
                return self.send(200, delete_image(req))
            if route == "erase":
                return self.send(200, erase_area(req))
            if route == "fit_text":
                return self.send(200, fit_text(req))
            if route == "export":
                return self.send(200, export_doc(req))
            if route == "extract":
                return self.send(200, extract_pages(req))
            if route == "save":
                return self.send(200, save(bool(req.get("as"))))
            if route == "sig_add":
                p = file_dialog("image", os.path.expanduser("~\\Pictures"))
                if not p:
                    return self.send(200, {"cancel": True})
                return self.send(200, {"sig": process_signature(p, req.get("kind", "sign"))})
            if route == "sig_remove":
                remove_signature(req.get("id"))
                return self.send(200, {"ok": True})
            return self.send(404, {"error": "Нет такого адреса"})
        except NeedPassword as e:
            return self.send(200, {"need_password": True, "msg": str(e), "path": (req or {}).get("path") if isinstance(req, dict) else None})
        except UserError as e:
            return self.send(400, {"error": str(e)})
        except PermissionError:
            return self.send(400, {"error": "Файл занят другой программой или папка закрыта для записи. Закройте файл и повторите. Правки не потеряны."})
        except Exception as e:  # noqa: BLE001
            log_error(self.path)
            return self.send(500, {"error": f"Ошибка: {e}. Подробности записаны в журнал ошибок."})

    def static(self, path):
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        full = os.path.normpath(os.path.join(WEB_DIR, rel))
        if not full.startswith(WEB_DIR + os.sep) or not os.path.isfile(full):
            return self.send(404, {"error": "нет файла"})
        with open(full, "rb") as f:
            data = f.read()
        return self.send(200, data, MIME.get(os.path.splitext(full)[1], "application/octet-stream"), fresh=rel == "index.html")


LOG_FILE = os.path.join(DATA_DIR, "errors.log")


def log_error(where):
    """Записывает ошибку в app/data/errors.log (для разбора проблем). Файл не растёт больше ~300 КБ."""
    import traceback
    try:
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 300_000:
            with open(LOG_FILE, encoding="utf-8", errors="replace") as f:
                tail = f.read()[-150_000:]
            with open(LOG_FILE, "w", encoding="utf-8") as f:
                f.write(tail)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} {where} файл={S.name!r}\n{traceback.format_exc()}")
    except Exception:  # noqa: BLE001
        pass


class Server(ThreadingHTTPServer):
    allow_reuse_address = False           # иначе Windows пустит две программы на один адрес
    daemon_threads = True


def watchdog(started):
    """Закрывает программу, когда окно закрыто. Сон ноутбука закрытием не считается,
    а несохранённая работа перед выходом всегда уходит в аварийную копию."""
    while True:
        t = time.time()
        time.sleep(2)
        now = time.time()
        if now - t > 12:                  # компьютер спал: даём окну время проснуться
            S.bye_at, started = 0, now
            if S.last_ping:
                S.last_ping = now
            continue
        closed = S.bye_at and S.last_ping < S.bye_at and now - S.bye_at > 6
        if S.last_ping:
            silent = now - S.last_ping > (86400 if S.dirty else 7200)
        else:
            silent = now - started > 90   # окно так и не появилось
        if closed or silent:
            flush_recovery()
            alive_clean()
            os._exit(0)


def main():
    port = 17345
    alive_clean(old=True)
    args = sys.argv[1:]
    if "--port" in args:
        i = args.index("--port")
        port = int(args[i + 1])
        del args[i:i + 2]
    no_watchdog = "--no-watchdog" in args
    args = [a for a in args if a != "--no-watchdog"]
    if args and os.path.isfile(args[0]):
        try:
            load_path(args[0])
        except UserError:
            S.pending = os.path.abspath(args[0])      # окно откроет само: спросит пароль или покажет причину
    srv = Server(("127.0.0.1", port), Handler)
    threading.Thread(target=autosave_loop, daemon=True).start()
    if not no_watchdog:
        threading.Thread(target=watchdog, args=(time.time(),), daemon=True).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
