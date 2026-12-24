# -*- coding: utf-8 -*-
"""Точечная правка строки PDF.

Обычный путь библиотеки (redaction) переписывает всю страницу и теряет мелочи. Здесь иначе:
  1) читаем команды страницы и находим именно те, что рисуют нужную строку;
  2) меняем только их, остальные байты страницы не трогаем;
  3) новые буквы берём из РОДНОГО шрифта файла (того же, что у старой строки). Если какой-то
     буквы в нём нет, только она берётся из похожего шрифта Windows;
  4) неизменённые части строки остаются в своих исходных местах.
Если что-то не распознано, бросается Unsupported, и программа использует старый способ.
"""
import math
import re
from bisect import bisect_right

import pymupdf as fitz

MAX_CONTENT = 5_000_000


class Unsupported(Exception):
    """Этот случай точечно не правится: нужен запасной способ."""


class HiddenText(Exception):
    """Текст невидимый (распознанный слой поверх скана): правка ничего не изменит на экране."""


# ------------------------------------------------------- разбор команд ----
_TOKEN = re.compile(
    rb"[\x00\t\n\x0c\r ]+|%[^\r\n]*"
    rb"|(?P<num>[+-]?(?:\d+\.?\d*|\.\d+)(?=[\x00\t\n\x0c\r \[\]<>()/{}%]|$))"
    rb"|(?P<dopen><<)|(?P<dclose>>>)"
    rb"|(?P<hex><[0-9A-Fa-f\x00\t\n\x0c\r ]*>)"
    rb"|(?P<name>/[^\x00\t\n\x0c\r \[\]<>()/{}%]*)"
    rb"|(?P<punct>[\[\]{}])"
    rb"|(?P<lit>\()"
    rb"|(?P<op>[^\x00\t\n\x0c\r \[\]<>()/{}%]+)"
)
_ESC = {0x6E: 10, 0x72: 13, 0x74: 9, 0x62: 8, 0x66: 12}
_EI = re.compile(rb"[\x00\t\n\x0c\r ]EI(?=[\x00\t\n\x0c\r /]|$)")


def _literal(data, i):
    """Строка в скобках ( … ): возвращает (байты, позиция после)."""
    out, depth, n = bytearray(), 1, len(data)
    i += 1
    while i < n:
        c = data[i]
        if c == 0x5C:
            i += 1
            if i >= n:
                break
            c = data[i]
            if c in _ESC:
                out.append(_ESC[c])
            elif 0x30 <= c <= 0x37:
                j = i
                while j < n and j < i + 3 and 0x30 <= data[j] <= 0x37:
                    j += 1
                out.append(int(data[i:j], 8) & 255)
                i = j
                continue
            elif c == 13:
                if data[i + 1:i + 2] == b"\n":
                    i += 1
            elif c != 10:
                out.append(c)
        elif c == 0x28:
            depth += 1
            out.append(c)
        elif c == 0x29:
            depth -= 1
            if not depth:
                return bytes(out), i + 1
            out.append(c)
        else:
            out.append(c)
        i += 1
    raise Unsupported("незакрытая строка")


def tokenize(data):
    i, n, match = 0, len(data), _TOKEN.match
    while i < n:
        m = match(data, i)
        if not m:
            raise Unsupported("непонятный символ в командах страницы")
        kind, s, e = m.lastgroup, i, m.end()
        i = e
        if kind is None:
            continue
        if kind == "num":
            yield "num", float(m.group()), s, e
        elif kind == "hex":
            h = re.sub(rb"[^0-9A-Fa-f]", b"", m.group())
            yield "str", bytes.fromhex((h + b"0" * (len(h) % 2)).decode()), s, e
        elif kind == "lit":
            v, i = _literal(data, s)
            yield "str", v, s, i
        elif kind == "name":
            yield "name", re.sub(rb"#([0-9A-Fa-f]{2})", lambda x: bytes([int(x.group(1), 16)]), m.group()[1:]).decode("latin-1"), s, e
        elif kind in ("punct", "dopen", "dclose"):
            yield m.group().decode(), None, s, e
        else:
            op = m.group()
            if op == b"ID":                       # картинка прямо в командах: пропускаем её данные
                q = _EI.search(data, e)
                if not q:
                    raise Unsupported("незакрытая встроенная картинка")
                i = q.end()
                yield "op", b"EI", s, i
            else:
                yield "op", op, s, e


def mul(m, n):
    return (m[0] * n[0] + m[1] * n[2], m[0] * n[1] + m[1] * n[3],
            m[2] * n[0] + m[3] * n[2], m[2] * n[1] + m[3] * n[3],
            m[4] * n[0] + m[5] * n[2] + n[4], m[4] * n[1] + m[5] * n[3] + n[5])


# -------------------------------------------------------------- шрифты ----
def _resolve(doc, xref, key):
    """(тип, значение) ключа; ссылка на объект раскрывается в (тип, текст, номер объекта)."""
    t, v = doc.xref_get_key(xref, key)
    if t == "xref":
        n = int(v.split()[0])
        return "obj", doc.xref_object(n, compressed=True), n
    return t, v, 0


def _numbers(text):
    """Массив PDF с числами и вложенными массивами -> список Python."""
    root, stack = [], []
    cur = root
    for k, v, _, _ in tokenize(text.encode("latin-1")):
        if k == "[":
            new = []
            cur.append(new)
            stack.append(cur)
            cur = new
        elif k == "]":
            cur = stack.pop()
        elif k == "num":
            cur.append(v)
        else:
            raise Unsupported("сложная таблица ширин")
    return root[0] if root else []


class FontInfo:
    def __init__(self, doc, xref):
        self.xref, self.ok = xref, False
        try:
            sub = doc.xref_get_key(xref, "Subtype")[1]
            if sub == "/Type0":
                if doc.xref_get_key(xref, "Encoding")[1] != "/Identity-H":
                    return
                self.simple = False
                t, v, _ = _resolve(doc, xref, "DescendantFonts")
                m = re.search(r"(\d+)\s+0\s+R", v)
                if not m:
                    return
                d = int(m.group(1))
                t, v = doc.xref_get_key(d, "DW")
                self.default = float(v) if t in ("int", "float", "real") else 1000.0
                self.w = {}
                t, v, _ = _resolve(doc, d, "W")
                if t in ("array", "obj"):
                    a, i = _numbers(v), 0
                    while i < len(a):
                        if isinstance(a[i + 1], list):
                            for k, w in enumerate(a[i + 1]):
                                self.w[int(a[i]) + k] = w
                            i += 2
                        else:
                            for c in range(int(a[i]), int(a[i + 1]) + 1):
                                self.w[c] = a[i + 2]
                            i += 3
            elif sub in ("/TrueType", "/Type1", "/MMType1"):
                self.simple, self.default = True, 0.0
                t, v, _ = _resolve(doc, xref, "Widths")
                if t not in ("array", "obj"):
                    return
                first = int(float(doc.xref_get_key(xref, "FirstChar")[1]))
                self.w = {first + k: w for k, w in enumerate(_numbers(v))}
            else:
                return
            self.ok = True
        except (Unsupported, ValueError, IndexError, RuntimeError, TypeError):
            self.ok = False

    def codes(self, raw):
        if self.simple:
            return list(raw)
        return [raw[i] << 8 | raw[i + 1] for i in range(0, len(raw) - 1, 2)]

    def width(self, code):
        return self.w.get(code, self.default)

    def pack(self, code):
        return "%02x" % code if self.simple else "%04x" % code


# --------------------------------------------------- чтение всей страницы ----
class Unit:
    """Кусок команд: сама страница или вложенный блок (Form XObject)."""

    def __init__(self, holder, xrefs, datas, is_form):
        self.holder, self.xrefs, self.is_form = holder, xrefs, is_form
        self.starts, self.data, pos = [], b"", 0
        parts = []
        for d in datas:
            self.starts.append(pos)
            parts.append(d + b"\n")
            pos += len(d) + 1
        self.data = b"".join(parts)


class Glyph:
    __slots__ = ("code", "t", "adv", "x", "y", "op", "elem", "k", "ch")

    def __init__(self, code, t, adv, x, y, op, elem, k):
        self.code, self.t, self.adv, self.x, self.y = code, t, adv, x, y
        self.op, self.elem, self.k, self.ch = op, elem, k, None


class Show:
    """Одна команда вывода текста со всем её состоянием."""
    __slots__ = ("unit", "start", "end", "kind", "elems", "font", "fname", "size", "tc", "tw", "tz", "tr", "ts", "m", "lead")


class PageReader:
    def __init__(self, doc, n):
        self.doc, self.n, self.page = doc, n, doc[n]
        self.fonts, self.glyphs, self.units, self.forms = {}, [], [], []
        xr = self.page.get_contents()
        datas = [doc.xref_stream(x) or b"" for x in xr]
        if sum(map(len, datas)) > MAX_CONTENT:
            raise Unsupported("слишком большая страница")
        self.res_page = self._page_resources()
        u = Unit(self.res_page, xr, datas, False)
        self.units.append(u)
        self._walk(u, (1, 0, 0, 1, 0, 0), 0)
        self._name_glyphs()

    def _page_resources(self):
        """Объект, у которого лежат Resources (у страницы или у её родителя)."""
        x = self.page.xref
        for _ in range(12):
            if self.doc.xref_get_key(x, "Resources")[0] != "null":
                return x
            t, v = self.doc.xref_get_key(x, "Parent")
            if t != "xref":
                break
            x = int(v.split()[0])
        raise Unsupported("нет ресурсов страницы")

    def res(self, holder, cat, name):
        """Номер объекта ресурса /cat/name."""
        x, path = holder, "Resources"
        for step in (cat, name):
            t, v = self.doc.xref_get_key(x, path)
            if t == "xref":
                x, path = int(v.split()[0]), step
            else:
                path = path + "/" + step
        t, v = self.doc.xref_get_key(x, path)
        return int(v.split()[0]) if t == "xref" else 0

    def font(self, holder, name):
        key = (holder, name)
        if key not in self.fonts:
            x = self.res(holder, "Font", name)
            self.fonts[key] = FontInfo(self.doc, x) if x else None
        return self.fonts[key]

    def _walk(self, unit, ctm, depth):
        st = dict(font=None, fname="", size=0.0, tc=0.0, tw=0.0, tz=1.0, tl=0.0, ts=0.0, tr=0)
        stack, args, tm, tlm = [], [], (1, 0, 0, 1, 0, 0), (1, 0, 0, 1, 0, 0)
        for tok in tokenize(unit.data):
            if tok[0] != "op":
                args.append(tok)
                continue
            op = tok[1]
            nums = [a[1] for a in args if a[0] == "num"]
            try:
                if op == b"q":
                    stack.append((ctm, dict(st)))
                elif op == b"Q":
                    if stack:
                        ctm, st = stack.pop()
                elif op == b"cm":
                    ctm = mul(tuple(nums[-6:]), ctm)
                elif op == b"BT":
                    tm = tlm = (1, 0, 0, 1, 0, 0)
                elif op == b"Tf":
                    st["fname"] = args[-2][1]
                    st["font"], st["size"] = self.font(unit.holder, args[-2][1]), nums[-1]
                elif op == b"Tc":
                    st["tc"] = nums[-1]
                elif op == b"Tw":
                    st["tw"] = nums[-1]
                elif op == b"Tz":
                    st["tz"] = nums[-1] / 100
                elif op == b"TL":
                    st["tl"] = nums[-1]
                elif op == b"Ts":
                    st["ts"] = nums[-1]
                elif op == b"Tr":
                    st["tr"] = int(nums[-1])
                elif op in (b"Td", b"TD"):
                    if op == b"TD":
                        st["tl"] = -nums[-1]
                    tm = tlm = mul((1, 0, 0, 1, nums[-2], nums[-1]), tlm)
                elif op == b"Tm":
                    tm = tlm = tuple(nums[-6:])
                elif op == b"T*":
                    tm = tlm = mul((1, 0, 0, 1, 0, -st["tl"]), tlm)
                elif op in (b"Tj", b"TJ", b"'", b'"'):
                    lead = b""
                    if op == b'"':
                        st["tw"], st["tc"] = nums[-2], nums[-1]
                        lead = b"%g Tw %g Tc T* " % (nums[-2], nums[-1])
                    elif op == b"'":
                        lead = b"T* "
                    if op in (b"'", b'"'):
                        tm = tlm = mul((1, 0, 0, 1, 0, -st["tl"]), tlm)
                    tm = self._show(unit, tok, op, args, st, tm, ctm, lead)
                elif op == b"Do" and depth < 4:
                    self._form(unit, args[-1][1], ctm, depth)
            except (IndexError, TypeError):
                raise Unsupported("необычная запись команд")
            args = []

    def _form(self, unit, name, ctm, depth):
        x = self.res(unit.holder, "XObject", name)
        if not x or self.doc.xref_get_key(x, "Subtype")[1] != "/Form":
            return
        self.forms.append(x)
        t, v, _ = _resolve(self.doc, x, "Matrix")
        m = tuple(_numbers(v)) if t in ("array", "obj") else (1, 0, 0, 1, 0, 0)
        holder = x if self.doc.xref_get_key(x, "Resources")[0] != "null" else unit.holder
        u = Unit(holder, [x], [self.doc.xref_stream(x) or b""], True)
        if len(u.data) > MAX_CONTENT:
            return
        self.units.append(u)
        self._walk(u, mul(m, ctm), depth + 1)

    def _show(self, unit, tok, op, args, st, tm, ctm, lead):
        f = st["font"]
        if f is None or not f.ok or not st["size"]:
            return tm                    # ширины неизвестны: буквы просто не попадут в список
        s = Show()
        if op == b"TJ":
            j = max(i for i, a in enumerate(args) if a[0] == "[")
            seq, start = [a for a in args[j + 1:] if a[0] in ("num", "str")], args[j][2]
        else:
            seq, start = [args[-1]], (args[-3][2] if op == b'"' else args[-1][2])
        s.unit, s.start, s.end, s.kind, s.lead = unit, start, tok[3], op, lead
        s.font, s.fname, s.size, s.tc, s.tw, s.tz, s.tr = f, st["fname"], st["size"], st["tc"], st["tw"], st["tz"], st["tr"]
        s.ts = st["ts"]
        s.m = mul(tm, ctm)
        s.elems, t = [], 0.0
        for e, a in enumerate(seq):
            if a[0] == "num":
                s.elems.append(a[1])
                t -= a[1] / 1000 * s.size * s.tz
                continue
            codes = f.codes(a[1])
            s.elems.append(codes)
            for k, c in enumerate(codes):
                adv = (f.width(c) / 1000 * s.size + s.tc + (s.tw if f.simple and c == 32 else 0)) * s.tz
                x = t * s.m[0] + st["ts"] * s.m[2] + s.m[4]
                y = t * s.m[1] + st["ts"] * s.m[3] + s.m[5]
                self.glyphs.append(Glyph(c, t, adv, x, y, s, e, k))
                t += adv
        return mul((1, 0, 0, 1, t, 0), tm)

    def _name_glyphs(self):
        """Какая буква у каждого рисунка: спрашиваем у библиотеки по месту на странице."""
        T = self.page.transformation_matrix
        flags = fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_MEDIABOX_CLIP
        grid = {}
        for b in self.page.get_text("rawdict", flags=flags)["blocks"]:
            for l in b.get("lines", ()):
                for sp in l["spans"]:
                    for c in sp["chars"]:
                        x, y = c["origin"]
                        grid.setdefault((round(x), round(y)), []).append((x, y, c["c"]))
        for g in self.glyphs:
            p = fitz.Point(g.x, g.y) * T
            g.x, g.y = p.x, p.y
            best, bd = None, 0.25
            for i in (-1, 0, 1):
                for j in (-1, 0, 1):
                    for x, y, c in grid.get((round(p.x) + i, round(p.y) + j), ()):
                        d = abs(x - p.x) + abs(y - p.y)
                        if d < bd:
                            best, bd = c, d
            g.ch = " " if best == "\xa0" else best

    def alphabet(self, font_xref):
        """Буквы, которые этим шрифтом уже нарисованы на странице: буква -> код."""
        out = {}
        for g in self.glyphs:
            if g.ch and g.op.font.xref == font_xref and g.op.tr != 3:
                out.setdefault(g.ch, g.code)
        return out


# ---------------------------------------------------------- сама правка ----
def _num(v):
    s = "%.3f" % v
    return s.rstrip("0").rstrip(".") if "." in s else s


class Line:
    """Строка (span программы), найденная среди команд страницы."""

    def __init__(self, reader, sp):
        self.r, self.sp = reader, sp
        by = {}
        for i, g in enumerate(reader.glyphs):
            by.setdefault((round(g.x), round(g.y)), []).append(i)
        idx = []
        for c, x, y in sp["chars"]:
            near = [k for i in (-1, 0, 1) for j in (-1, 0, 1) for k in by.get((round(x) + i, round(y) + j), ())
                    if abs(reader.glyphs[k].x - x) + abs(reader.glyphs[k].y - y) < 0.25 and reader.glyphs[k].ch == c]
            if len(near) != 1:
                raise Unsupported("буквы строки не найдены однозначно")
            idx.append(near[0])
        if len(set(idx)) != len(idx) or idx != sorted(idx):
            raise Unsupported("необычный порядок букв")
        a, b = reader.glyphs[idx[0]], reader.glyphs[idx[-1]]
        o = a.op
        self.op, inside = o, set(idx)
        for k in range(idx[0], idx[-1] + 1):
            g = reader.glyphs[k]
            if k in inside:
                continue
            if g.ch in (" ", None) and self._along(a, g) >= -0.1 and self._along(a, g) <= self._along(a, b) + 0.1 and self._across(a, g) < 0.5:
                inside.add(k)
        self.gl = [reader.glyphs[k] for k in sorted(inside)]
        # строка может состоять из частей с разным оформлением (например, прямая и наклонная)
        self.group, self.styles = [], []
        for g in self.gl:
            p, last = g.op, self.styles[-1] if self.styles else None
            if p.unit is not o.unit or p.tr != o.tr:
                raise Unsupported("строка собрана из разных блоков")
            if (last is None or p.font is not last.font or abs(p.size - last.size) > 1e-4 or abs(p.tz - last.tz) > 1e-4
                    or any(abs(p.m[i] - last.m[i]) > 1e-3 for i in range(4))):
                self.styles.append(p)
            self.group.append(len(self.styles) - 1)
        if o.tr == 3:
            raise HiddenText()
        if o.unit.is_form:
            self._check_form_single_use()
        self.scale = [math.hypot(p.m[0], p.m[1]) for p in self.styles]   # пунктов страницы в единице текста
        if min(self.scale) < 1e-6:
            raise Unsupported("нулевой масштаб")

    def _dir(self):
        T = self.r.page.transformation_matrix
        m = self.op.m
        dx, dy = m[0] * T.a + m[1] * T.c, m[0] * T.b + m[1] * T.d
        n = math.hypot(dx, dy) or 1
        return dx / n, dy / n

    def _along(self, a, g):
        dx, dy = self._dir()
        return (g.x - a.x) * dx + (g.y - a.y) * dy

    def _across(self, a, g):
        dx, dy = self._dir()
        return abs(-(g.x - a.x) * dy + (g.y - a.y) * dx)

    def _check_form_single_use(self):
        x = self.op.unit.xrefs[0]
        doc = self.r.doc
        if self.r.forms.count(x) > 1 or doc.page_count > 400:
            raise Unsupported("блок используется несколько раз")
        for i in range(doc.page_count):
            if i != self.r.n and any(o[0] == x for o in doc.get_page_xobjects(i)):
                raise Unsupported("блок используется на других страницах")

    # ---- старая строка: буквы и их точные места
    def old_items(self):
        """[[буква, место, ширина, код, номер части]]: места и ширины в пунктах страницы от начала строки."""
        a, items, gi = self.gl[0], [], 0
        pos = [self._along(a, g) for g in self.gl]
        text = self.sp["text"]
        for ch in text:
            while gi < len(self.gl) and self.gl[gi].ch != ch and self.gl[gi].ch in (" ", None) and ch != " ":
                gi += 1                                   # лишний пробел, которого на экране не видно
            if gi < len(self.gl) and self.gl[gi].ch == ch:
                items.append([ch, pos[gi], self.gl[gi].adv * self.scale[self.group[gi]], self.gl[gi].code, self.group[gi]])
                gi += 1
            elif ch == " " and items:
                s = items[-1][1] + items[-1][2]
                items.append([" ", s, (pos[gi] - s) if gi < len(self.gl) else 0.0, None, items[-1][4]])
            else:
                raise Unsupported("текст строки не совпал с командами")
        if gi < len(self.gl) and any(g.ch not in (" ", None) for g in self.gl[gi:]):
            raise Unsupported("остались лишние буквы")
        return items

    # ---- запись
    def apply(self, runs, rise=None):
        """runs: {номер части: [(вид шрифта, имя, размер, tz, [(позиция, hex-код, ширина)])]}, позиции в единицах
        текста от первой старой буквы этой части; пустой словарь = удалить строку."""
        doc, unit = self.r.doc, self.op.unit
        victims = {}
        for g in self.gl:
            victims.setdefault(id(g.op), (g.op, set()))[1].add((g.elem, g.k))
        anchor = {}
        for g, k in zip(self.gl, self.group):
            if k not in anchor.values():
                anchor[(id(g.op), g.elem, g.k)] = k
        edits = []
        for op, dead in victims.values():
            f, unit_n = op.font, 1000 / (op.size * op.tz)
            chunks, arr, buf = [op.lead.decode("latin-1")], [], ""

            def flush():
                nonlocal buf
                if buf:
                    arr.append("<%s>" % buf)
                    buf = ""

            def number(v):
                flush()
                if abs(v) < 0.0005:
                    return
                if arr and not arr[-1].startswith("<"):
                    v += float(arr.pop())
                arr.append(_num(v))

            for e, el in enumerate(op.elems):
                if not isinstance(el, list):
                    number(el)
                    continue
                for k, c in enumerate(el):
                    part = runs.get(anchor.get((id(op), e, k)))
                    up = (rise or {}).get(anchor.get((id(op), e, k)), 0.0)      # сдвиг вверх/вниз
                    if part:
                        cur = 0.0
                        for kind, name, size, tz, gl in part:
                            base = kind == "own" and abs(size - op.size) < 1e-6 and abs(tz - op.tz) < 1e-6 and not up
                            un = 1000 / (size * tz)
                            if not base:
                                flush()
                                if arr:
                                    chunks.append("[%s]TJ" % "".join(self._join(arr)))
                                    arr.clear()
                                chunks.append("/%s %s Tf %s Tz" % (name, _num5(size), _num5(tz * 100)) + (" %s Ts" % _num5(op.ts + up) if up else ""))
                            for x, hx, adv in gl:
                                number(-(x - cur) * un)
                                buf += hx
                                cur = x + adv
                            if not base:
                                flush()
                                chunks.append("[%s]TJ" % "".join(self._join(arr)))
                                arr.clear()
                                chunks.append("/%s %s Tf %s Tz" % (op.fname_pdf(), _num5(op.size), _num5(op.tz * 100)) + (" %s Ts" % _num5(op.ts) if up else ""))
                        number(cur * unit_n)              # вернуть «перо» туда, где начиналась строка
                    if (e, k) in dead:
                        adv = (f.width(c) / 1000 * op.size + op.tc + (op.tw if f.simple and c == 32 else 0)) * op.tz
                        number(-adv * unit_n)             # пустое место той же ширины: соседи не сдвинутся
                    else:
                        buf += f.pack(c)
            flush()
            if arr:
                chunks.append("[%s]TJ" % "".join(self._join(arr)))
            edits.append((op.start, op.end, " ".join(x for x in chunks if x).encode("latin-1")))
        # раскладываем правки по исходным потокам
        per = {}
        for s, e, new in edits:
            k = bisect_right(unit.starts, s) - 1
            lim = unit.starts[k + 1] if k + 1 < len(unit.starts) else len(unit.data)
            if e > lim:
                raise Unsupported("команда разорвана между частями страницы")
            per.setdefault(k, []).append((s - unit.starts[k], e - unit.starts[k], new))
        for k, lst in per.items():
            lim = (unit.starts[k + 1] if k + 1 < len(unit.starts) else len(unit.data)) - 1
            data = unit.data[unit.starts[k]:lim]
            for s, e, new in sorted(lst, reverse=True):
                data = data[:s] + new + data[e:]
            doc.update_stream(self._own_stream(k), data)

    @staticmethod
    def _join(arr):
        out = []
        for i, a in enumerate(arr):
            if i and not a.startswith("<") and not arr[i - 1].startswith("<"):
                out.append(" ")
            out.append(a)
        return out

    def _own_stream(self, k):
        """Если поток команд общий с другой страницей, делаем для этой страницы свою копию."""
        doc, unit = self.r.doc, self.op.unit
        x = unit.xrefs[k]
        if unit.is_form:
            return x
        pat = re.compile(r"(?<!\d)%d 0 R" % x)
        users = 0
        for i in range(doc.page_count):
            t, v = doc.xref_get_key(doc.page_xref(i), "Contents")
            if t == "xref" and not pat.search(v):
                y = int(v.split()[0])
                v = "" if doc.xref_is_stream(y) else doc.xref_object(y, compressed=True)
            users += bool(pat.search(v))
        if users <= 1:
            return x
        new = doc.get_new_xref()
        doc.update_object(new, "<<>>")
        xr = [new if i == k else y for i, y in enumerate(unit.xrefs)]
        doc.xref_set_key(self.r.page.xref, "Contents", "[%s]" % " ".join("%d 0 R" % y for y in xr))
        return new


def _num5(v):
    s = "%.5f" % v
    return s.rstrip("0").rstrip(".")


def _fname_pdf(self):
    return "".join(c if 33 <= ord(c) <= 126 and c not in "#()<>[]{}/%" else "#%02X" % ord(c) for c in self.fname)


Show.fname_pdf = _fname_pdf


def _add_font(reader, unit, alias, xref):
    """Подключает шрифт Windows к ресурсам того блока, где лежит строка."""
    doc, x, path = reader.doc, unit.holder, "Resources"
    for step in ("Font", alias):
        t, v = doc.xref_get_key(x, path)
        if t == "xref":
            x, path = int(v.split()[0]), step
        else:
            path += "/" + step
    doc.xref_set_key(x, path, "%d 0 R" % xref)


def remove(doc, n, sp):
    Line(PageReader(doc, n), sp).apply({})


def move(doc, n, sp, dx, dy):
    """Сдвигает строку на (dx, dy) пунктов (координаты файла, y вниз). Буквы, шрифт и промежутки те же самые."""
    rd = PageReader(doc, n)
    ln = Line(rd, sp)
    ln.old_items()
    T = rd.page.transformation_matrix
    det = T.a * T.d - T.b * T.c
    ux, uy = (dx * T.d - dy * T.c) / det, (dy * T.a - dx * T.b) / det
    runs, rise, base = {}, {}, {}
    for g, k in zip(ln.gl, ln.group):
        o = ln.styles[k]
        if k not in base:
            base[k] = ln._along(ln.gl[0], g)
            d = o.m[0] * o.m[3] - o.m[1] * o.m[2]
            if abs(d) < 1e-9:
                raise Unsupported("вырожденная матрица")
            tx = (ux * o.m[3] - uy * o.m[2]) / d
            rise[k] = (uy * o.m[0] - ux * o.m[1]) / d
            runs[k] = [("own", o.fname_pdf(), o.size, o.tz, [])]
            base[k] = (base[k], tx)
        s0, tx = base[k]
        runs[k][0][4].append(((ln._along(ln.gl[0], g) - s0) / ln.scale[k] + tx, o.font.pack(g.code), g.adv))
    ln.apply(runs, rise)


def replace(doc, n, sp, new, align, room, system_font):
    """Меняет текст строки. room: (сколько места влево от правого края, вправо от левого края) в пунктах или None.
    system_font(text) -> (alias, путь, fitz.Font, название). Возвращает (сжатие 0..1, буквы из чужого шрифта, его название)."""
    rd = PageReader(doc, n)
    ln = Line(rd, sp)
    old, text = ln.old_items(), sp["text"]
    p = 0
    while p < min(len(text), len(new)) and text[p] == new[p]:
        p += 1
    q = 0
    while q < min(len(text), len(new)) - p and text[-1 - q] == new[-1 - q]:
        q += 1
    middle = new[p:len(new) - q]
    part = old[p][4] if p < len(old) - q else old[max(p - 1, 0)][4]     # оформление новых букв: как у заменяемых
    op, scale = ln.styles[part], ln.scale[part]
    f = op.font

    # какие буквы есть в родном шрифте (сначала эта страница, потом соседние)
    abc = rd.alphabet(f.xref)
    need = {c for c in middle if c != " " and c not in abc}
    if need:
        order = sorted((i for i in range(doc.page_count) if i != n), key=lambda i: abs(i - n))[:12]
        for i in order:
            if not any(x[0] == f.xref for x in doc.get_page_fonts(i)):
                continue
            try:
                for c, code in PageReader(doc, i).alphabet(f.xref).items():
                    abc.setdefault(c, code)
            except Unsupported:
                continue
            need = {c for c in need if c not in abc}
            if not need:
                break
    sysf = system_font("".join(sorted(need))) if need else None

    # обычный промежуток между буквами и ширина пробела в этой строке (всё в пунктах страницы)
    em = op.size * op.tz * scale
    gaps = sorted(b[1] - (a[1] + a[2]) for a, b in zip(old, old[1:]) if a[0] != " " and b[0] != " ")
    extra = gaps[len(gaps) // 2] if gaps else 0.0
    if abs(extra) < 0.02 * em:
        extra = 0.0
    sp_steps = sorted(b[1] - a[1] for a, b in zip(old, old[1:]) if a[0] == " ")
    if sp_steps:
        space = sp_steps[len(sp_steps) // 2]
    elif " " in abc:
        space = (f.width(abc[" "]) / 1000 * op.size + op.tc + op.tw) * op.tz * scale
    else:
        space = 0.26 * em

    end_old = old[-1][1] + old[-1][2]
    items = [[c, s, adv, "own", code, g] for c, s, adv, code, g in old[:p]]
    cur = old[p][1] if p < len(old) else end_old + (extra if p else 0)
    for c in middle:
        if c == " ":
            items.append([" ", cur, space, "own", abc.get(" "), part])
            cur += space
            continue
        own = c in abc
        w = f.width(abc[c]) / 1000 if own else sysf[2].glyph_advance(ord(c))
        adv = (w * op.size + op.tc) * op.tz * scale
        items.append([c, cur, adv, "own" if own else "sys", abc[c] if own else sysf[2].has_glyph(ord(c)), part])
        cur += adv + extra
    if q:
        shift = cur - old[len(old) - q][1]
        items += [[c, s + shift, adv, "own", code, g] for c, s, adv, code, g in old[len(old) - q:]]
    end_new = items[-1][1] + items[-1][2]
    delta = end_new - end_old

    # строка «по ширине»: разницу раскладываем по пробелам, правый край остаётся на месте
    spaces = [i for i, it in enumerate(items) if it[0] == " "]
    if sp.get("just") and align == "left" and spaces and abs(delta) > 1e-6:
        add = max(-delta / len(spaces), 0.17 * em - space)
        k = 0
        for it in items:
            it[1] += add * k
            if it[0] == " ":
                k += 1
        end_new = items[-1][1] + items[-1][2]
        delta = end_new - end_old

    # не помещается: сжимаем
    fit, sx, ks, avail = 1.0, 1.0, 1.0, None
    if room:
        avail = {"right": room[0], "center": 2 * min(room[0], room[1]) - end_old}.get(align, room[1])
    if avail and avail > 0 and end_new > avail + 0.2 and delta > 0:
        fit = avail / end_new
        sx, ks = (fit, 1.0) if fit >= 0.8 else (0.8, max(fit / 0.8, 0.5))
        for it in items:
            it[1] *= sx * ks
        end_new *= sx * ks
    off = {"right": end_old - end_new, "center": (end_old - end_new) / 2}.get(align, 0.0)

    start = {}                             # где на странице начиналась каждая часть строки
    for g, k in zip(ln.gl, ln.group):
        start.setdefault(k, ln._along(ln.gl[0], g))
    runs = {}
    for c, s, _, kind, code, g in items:
        if code is None:
            continue                       # пробел без рисунка: просто промежуток
        o, sc = ln.styles[g], ln.scale[g]
        size, tz = o.size * ks, o.tz * sx
        if kind == "own":
            name, hx = o.fname_pdf(), o.font.pack(code)
            adv = (o.font.width(code) / 1000 * size + o.tc + (o.tw if o.font.simple and code == 32 else 0)) * tz
        else:
            name, hx = sysf[0], "%04x" % code
            adv = (sysf[2].glyph_advance(ord(c)) * size + o.tc) * tz
        lst = runs.setdefault(g, [])
        if not lst or lst[-1][0] != kind:
            lst.append((kind, name, size, tz, []))
        lst[-1][4].append(((s + off - start[g]) / sc, hx, adv))
    if sysf:
        x = rd.page.insert_font(fontname=sysf[0], fontfile=sysf[1])
        _add_font(rd, op.unit, sysf[0], x)
    ln.apply(runs)
    return fit, "".join(sorted(need)), (sysf[3] if sysf else "")
