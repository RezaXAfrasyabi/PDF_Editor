import functools
import gc
import html
import math
import os
import re
import sys
import tempfile
import unicodedata
import warnings
import zlib
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field

import pymupdf

MAX_UNDO = 100
MAX_UNDO_BYTES = 400 * 1024 * 1024
LINE_HEIGHT = 1.2
warnings.filterwarnings("ignore", message="Annot.rect: using annot bounds")
KEEP_PAGES, KEEP_TEXTS = 8, 40
KEEP_PICTURE_BYTES = 200 * 1024 * 1024

FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
_FONT_FILES = {
    "Arial": ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"),
    "Times New Roman": ("times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf"),
    "Courier New": ("cour.ttf", "courbd.ttf", "couri.ttf", "courbi.ttf"),
    "Calibri": ("calibri.ttf", "calibrib.ttf", "calibrii.ttf", "calibriz.ttf"),
    "Georgia": ("georgia.ttf", "georgiab.ttf", "georgiai.ttf", "georgiaz.ttf"),
    "Segoe UI": ("segoeui.ttf", "segoeuib.ttf", "segoeuii.ttf", "segoeuiz.ttf"),
    "Tahoma": ("tahoma.ttf", "tahomabd.ttf", "tahoma.ttf", "tahomabd.ttf"),
    "Verdana": ("verdana.ttf", "verdanab.ttf", "verdanai.ttf", "verdanaz.ttf"),
}
_BUILTIN = {
    "Arial": ("helv", "hebo", "heit", "hebi"),
    "Times New Roman": ("tiro", "tibo", "tiit", "tibi"),
    "Courier New": ("cour", "cobo", "coit", "cobi"),
}
FAMILIES = [
    name for name, files in _FONT_FILES.items()
    if name in _BUILTIN or all(os.path.exists(os.path.join(FONT_DIR, f)) for f in files)
]
ORIGINAL_FONT = "Original font"
INLINE_IMAGE = ("This picture is stored inside the page itself and can't be changed. "
                "You can hide it with “Cover area”.")

_COMPLEX = re.compile("[\u0590-\u08ff\u0900-\u109f\u1780-\u17ff\ufb1d-\ufdff\ufe70-\ufeff]")
_RTL = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff]")


class EditError(Exception):
    pass


class PasswordNeeded(Exception):
    pass


class _WrongImage(Exception):
    pass


@dataclass
class TextStyle:
    family: str = "Arial"
    size: float = 12.0
    color: tuple = (0.0, 0.0, 0.0)
    bold: bool = False
    italic: bool = False


@dataclass(eq=False)
class Element:
    kind: str
    rect: pymupdf.Rect
    text: str = ""
    style: TextStyle = None
    data: dict = field(default_factory=dict)


def _rgb(value):
    return tuple(((value >> s) & 255) / 255 for s in (16, 8, 0))


def _plain(text):
    return "".join(
        " " if c == "\u00a0" else unicodedata.normalize("NFKC", c)
        if "\ufb00" <= c <= "\ufdff" or "\ufe70" <= c <= "\ufefc" else c for c in text)


def guess_family(font_name, flags=0):
    name = re.sub(r"[^a-z]", "", font_name.lower())
    for key, family in (
        ("arial", "Arial"), ("helvet", "Arial"), ("times", "Times New Roman"),
        ("courier", "Courier New"), ("calibri", "Calibri"), ("georgia", "Georgia"),
        ("segoe", "Segoe UI"), ("tahoma", "Tahoma"), ("verdana", "Verdana"),
    ):
        if key in name and family in FAMILIES:
            return family
    if flags & 8:
        return "Courier New"
    if re.search("sans|gothic|grotesk|univers|frutiger|futura|myriad|roboto|inter|lato", name):
        return "Arial"
    return "Times New Roman" if flags & 4 else "Arial"


def _font_key(name):
    name = re.sub(r"\(.*?\)|regular|roman$|psmt|mt$|ps(?=-|$)", "", name.lower())
    name = name.replace("oblique", "italic")
    return "".join(sorted(re.findall("bold|italic", name))), re.sub(
        r"bold|italic|[^a-z0-9]", "", name)


@functools.lru_cache(maxsize=1)
def _installed_fonts():
    fonts = {}
    if sys.platform != "win32":
        return fonts
    import winreg
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(
                    root, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as key:
                for i in range(winreg.QueryInfoKey(key)[1]):
                    name, file, _ = winreg.EnumValue(key, i)
                    if str(file).lower().endswith((".ttf", ".otf", ".ttc")):
                        fonts.setdefault(_font_key(name.split(" & ")[0]),
                                         os.path.join(FONT_DIR, file))
        except OSError:
            pass
    return fonts


def _installed_font(name, style):
    wanted = "bold" * style.bold + "italic" * style.italic
    path = _installed_fonts().get((wanted, _font_key(name)[1]))
    return path if path and os.path.exists(path) else None


def _font_path(style):
    path = os.path.join(FONT_DIR, _FONT_FILES[style.family][style.bold + 2 * style.italic])
    return path if os.path.exists(path) else None


def _builtin_font(style):
    return pymupdf.Font(_BUILTIN[style.family][style.bold + 2 * style.italic])


def _missing_chars(font, text):
    missing = []
    for ch in dict.fromkeys(text):
        if ch.isspace():
            if ch not in "\n" and not font.has_glyph(ord(ch)):
                missing.append(ch)
        elif not font.has_glyph(ord(ch)) or pymupdf.Rect(font.glyph_bbox(ord(ch))).is_empty:
            missing.append(ch)
    return missing


_COMMON = [c for c in (*range(0x20, 0x7F), *range(0xA1, 0x100)) if c != 0xAD]


def _common_characters(cmap, font_file):
    head, start, rest = cmap.partition(b"endcodespacerange")
    body, end, tail = rest.partition(b"endcmap")
    if not font_file or not end or b"[" in body:
        return cmap
    font, codes = pymupdf.Font(fontbuffer=font_file), {}
    for kind, entries in re.findall(rb"beginbf(char|range)(.*?)endbf", body, re.S):
        values = re.findall(rb"<([0-9A-Fa-f]+)>", entries)
        if kind == b"char":
            codes.update((int(glyph, 16), text) for glyph, text in zip(values[::2], values[1::2]))
            continue
        for first, last, text in zip(values[::3], values[1::3], values[2::3]):
            for step in range(int(last, 16) - int(first, 16) + 1):
                codes[int(first, 16) + step] = b"%0*x" % (len(text), int(text, 16) + step)
    done, changed = set(), False
    for char in _COMMON:
        glyph = font.has_glyph(char)
        text = codes.get(glyph)
        if not glyph or glyph in done or text is None or len(text) != 4:
            continue
        done.add(glyph)
        if int(text, 16) != char and font.has_glyph(int(text, 16)) == glyph:
            codes[glyph], changed = b"%04x" % char, True
    if not changed:
        return cmap
    lines = [b"<%04x> <%s>" % item for item in sorted(codes.items())]
    blocks = [lines[i:i + 100] for i in range(0, len(lines), 100)]
    return head + start + b"\n" + b"".join(
        b"%d beginbfchar\n%s\nendbfchar\n" % (len(b), b"\n".join(b)) for b in blocks) + end + tail


class Snapshot:
    CUT = b"\nendobj\n"

    def __init__(self, data, earlier=()):
        known = {part: part for part in earlier}
        self.own_size, self.parts = 0, []
        for part in data.split(self.CUT):
            same = known.get(part)
            if same is None:
                self.own_size += len(part)
                same = part
            self.parts.append(same)

    def data(self):
        return self.CUT.join(self.parts)


class PdfEngine:
    def __init__(self, path, password=None):
        self.path = path
        with open(path, "rb") as f:
            data = f.read()
        try:
            doc = pymupdf.open(stream=data, filetype="pdf")
        except Exception as exc:
            raise EditError(f"This file could not be read as a PDF.\n\n{exc}") from exc
        self.was_encrypted = bool(doc.needs_pass or (doc.metadata or {}).get("encryption"))
        if doc.needs_pass and not (password and doc.authenticate(password)):
            raise PasswordNeeded()
        if self.was_encrypted and not doc.permissions & pymupdf.PDF_PERM_MODIFY:
            if not (password and doc.authenticate(password) & 4):
                raise EditError("The author of this PDF does not allow changes to it.")
        if doc.page_count == 0:
            raise EditError("This PDF has no pages.")
        self.doc = doc
        self._pages, self._page_texts, self._drawn = OrderedDict(), OrderedDict(), OrderedDict()
        if self.was_encrypted:
            self._load(doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_NONE))
        self._undo, self._redo = [], []
        self._changing = False
        self.revision = 0
        self._current = None
        self._parts = ()
        self.dirty = False

    def _load(self, data):
        self.doc = pymupdf.open(stream=data, filetype="pdf")
        self._forget()

    def snapshot(self):
        if self._current is None:
            self._current = Snapshot(self.doc.tobytes(), self._parts)
            self._parts = self._current.parts
        return self._current

    def _forget(self, pno=None):
        if pno is None:
            for store in (self._pages, self._page_texts, self._drawn):
                store.clear()
            return
        self._pages.pop(pno, None)
        self._page_texts.pop(pno, None)
        for key in [k for k in self._drawn if k[0] == pno]:
            del self._drawn[key]

    @staticmethod
    def _remember(store, key, read, limit):
        if key in store:
            store.move_to_end(key)
        else:
            store[key] = read()
            while len(store) > limit:
                store.popitem(last=False)
        return store[key]

    def knows(self, pno):
        return pno in self._pages

    def keep_page(self, pno, parts, scale, picture):
        self._remember(self._pages, pno, lambda: parts, KEEP_PAGES)
        self._remember(self._page_texts, pno, lambda: [e for e in parts if e.kind == "text"],
                       KEEP_TEXTS)
        self._drawn[pno, round(scale, 4)] = picture

    @contextmanager
    def change(self, pno):
        if self._changing:
            yield
            return
        before = self.snapshot()
        self._changing, self._edited = True, False
        try:
            yield
            if not self._edited:
                self._forget()
        except BaseException:
            self._load(before.data())
            raise
        finally:
            self._changing = False
        self._current = None
        self.revision += 1
        self._undo.append((pno, before))
        self._redo.clear()
        while len(self._undo) > MAX_UNDO or (
            len(self._undo) > 1 and sum(b.own_size for _, b in self._undo) > MAX_UNDO_BYTES
        ):
            self._undo.pop(0)
        self.dirty = True

    @contextmanager
    def _edit(self, pno):
        with self.change(pno):
            page = self.doc[pno]
            rotation = page.rotation
            page.set_rotation(0)
            self._edited = True
            self._forget(pno)
            first_new = self.doc.xref_length()
            yield page
            self._use_common_characters(first_new)
            self.doc[pno].set_rotation(rotation)
            self._forget(pno)

    def _use_common_characters(self, first_new):
        for xref in range(first_new, self.doc.xref_length()):
            kind, value = self.doc.xref_get_key(xref, "ToUnicode")
            if kind != "xref":
                continue
            target = int(value.split()[0])
            old = self.doc.xref_stream(target)
            new = _common_characters(old, self.doc.extract_font(xref)[3])
            if new != old:
                self.doc.update_stream(target, new)

    @property
    def can_undo(self):
        return bool(self._undo)

    @property
    def can_redo(self):
        return bool(self._redo)

    def _swap(self, source, target):
        pno, data = source.pop()
        target.append((pno, self.snapshot()))
        self._load(data.data())
        self._current, self._parts = data, data.parts
        self.revision += 1
        self.dirty = True
        return min(pno, self.doc.page_count - 1)

    def undo(self):
        return self._swap(self._undo, self._redo)

    def redo(self):
        return self._swap(self._redo, self._undo)

    @contextmanager
    def _unrotated(self, pno):
        page = self.doc[pno]
        rotation = page.rotation
        if rotation:
            page.set_rotation(0)
        try:
            yield page
        finally:
            if rotation:
                page.set_rotation(rotation)

    def to_display_matrix(self, pno):
        return pymupdf.Matrix(self.doc[pno].rotation_matrix)

    def render(self, pno, scale):
        key = pno, round(scale, 4)
        if key not in self._drawn:
            self._drawn[key] = self._draw(pno, scale)
            size = sum(p.stride * p.height for p in self._drawn.values())
            while size > KEEP_PICTURE_BYTES and len(self._drawn) > 1:
                old = self._drawn.popitem(last=False)[1]
                size -= old.stride * old.height
        self._drawn.move_to_end(key)
        return self._drawn[key]

    def _draw(self, pno, scale):
        return self.doc[pno].get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)

    def background_color(self, pno, rect):
        with self._unrotated(pno) as page:
            clip = (pymupdf.Rect(rect) + (-2, -2, 2, 2)) & page.rect
            if clip.is_empty:
                return (1, 1, 1)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=clip, alpha=False)
        return tuple(c / 255 for c in pix.color_topusage()[1])

    def elements(self, pno):
        return self._remember(self._pages, pno, lambda: self._read_page(pno), KEEP_PAGES)

    def texts(self, pno):
        def read():
            with self._contents_only(pno) as page:
                return self._texts(page)
        return self._remember(self._page_texts, pno, read, KEEP_TEXTS)

    def _read_page(self, pno):
        collecting = gc.isenabled()
        gc.disable()
        try:
            with self._unrotated(pno) as page:
                extras = self._fields(page) + self._annotations(page)
                images = self._images(page)
            with self._contents_only(pno) as page:
                texts = self._remember(self._page_texts, pno, lambda: self._texts(page),
                                       KEEP_TEXTS)
                return extras + texts + images + self._shapes(page)
        finally:
            if collecting:
                gc.enable()

    @contextmanager
    def _contents_only(self, pno):
        if self.doc.xref_get_key(self.doc.page_xref(pno), "Annots")[0] == "null":
            with self._unrotated(pno) as page:
                yield page
            return
        copy = pymupdf.open()
        copy.insert_pdf(self.doc, from_page=pno, to_page=pno, links=False, annots=False,
                        widgets=False)
        page = copy[0]
        page.set_rotation(0)
        yield page
        copy.close()

    def _annotations(self, page):
        return [
            Element("annot", pymupdf.Rect(a.rect), a.info.get("content", ""),
                    data={"xref": a.xref, "type": a.type[1]})
            for a in page.annots() or ()
            if a.type[0] not in (pymupdf.PDF_ANNOT_POPUP, pymupdf.PDF_ANNOT_LINK)
        ]

    def _fields(self, page):
        return [
            Element("field", pymupdf.Rect(w.rect), str(w.field_value or ""), data={
                "xref": w.xref, "type": w.field_type, "name": w.field_name or "",
                "choices": [c[1] if isinstance(c, (list, tuple)) else c
                            for c in (w.choice_values or [])],
            })
            for w in page.widgets()
        ]

    def _texts(self, page, near=None):
        clip = None if near is None else pymupdf.Rect(near) + (-3, -3, 3, 3)
        flags = pymupdf.TEXTFLAGS_RAWDICT & ~(
            pymupdf.TEXT_PRESERVE_LIGATURES | pymupdf.TEXT_PRESERVE_IMAGES)
        result = []
        for number, block in enumerate(page.get_text("rawdict", flags=flags, clip=clip)["blocks"]):
            runs = []
            for line in block.get("lines", ()):
                same_line = False
                for span in line["spans"]:
                    if not span["chars"]:
                        continue
                    key = (span["font"], round(span["size"], 1), span["color"], span["flags"])
                    if same_line and all(c["c"].isspace() for c in span["chars"]):
                        runs[-1][2].extend(span["chars"])
                        continue
                    if runs and runs[-1][0] == key and self._join(
                            runs[-1], span, line["dir"], same_line):
                        pass
                    else:
                        runs.append([key, span, list(span["chars"]), line["dir"]])
                    same_line = True
            for _, span, chars, direction in runs:
                element = self._text_element(span, chars, direction)
                if element:
                    element.data["block"] = number
                    result.append(element)
        return result

    @staticmethod
    def _join(run, span, direction, same_line):
        chars, new = run[2], span["chars"]
        a, b = chars[-1]["bbox"], new[0]["bbox"]
        if same_line:
            gap = max(b[0] - a[2], a[0] - b[2], b[1] - a[3], a[1] - b[3])
            if gap < span["size"]:
                chars.extend(new)
                return True
            return False
        if (direction != run[3] or abs(direction[1]) > 0.01
                or abs(new[0]["origin"][1] - chars[0]["origin"][1]) > 0.5
                or not all(_RTL.search("".join(c["c"] for c in part)) for part in (chars, new))):
            return False
        old_x = [x for c in chars for x in (c["bbox"][0], c["bbox"][2])]
        new_x = [x for c in new for x in (c["bbox"][0], c["bbox"][2])]
        before = min(new_x) >= max(old_x) - 1
        gap = min(new_x) - max(old_x) if before else min(old_x) - max(new_x)
        if not -1 <= gap < span["size"]:
            return False
        first, second = (list(new), chars) if before else (chars, list(new))
        space = dict(first[-1], c=" ")
        run[2] = first + [space] + second
        return True

    @staticmethod
    def _text_element(span, chars, direction):
        while chars and chars[0]["c"].isspace():
            chars.pop(0)
        while chars and chars[-1]["c"].isspace():
            chars.pop()
        if not chars:
            return None
        boxes = [c["bbox"] for c in chars]
        left, top, right, bottom = zip(*boxes)
        rect = pymupdf.Rect(min(left), min(top), max(right), max(bottom))
        name, bits = span["font"], span["flags"]
        lowered = name.lower()
        drawn = span.get("char_flags", 8) & (8 | 16)
        visible = bool(drawn) and span.get("alpha", 255) > 0
        style = TextStyle(
            ORIGINAL_FONT, round(span["size"], 2),
            _rgb(span["color"]) if visible else (0.0, 0.0, 0.0),
            bool(bits & 16) or "bold" in lowered,
            bool(bits & 2) or "italic" in lowered or "oblique" in lowered,
        )
        return Element("text", rect, _plain("".join(c["c"] for c in chars)), style, {
            "font": name, "flags": bits, "dir": direction, "visible": visible,
            "origin": pymupdf.Point(chars[0]["origin"]),
            "opacity": span.get("alpha", 255) / 255 if visible else 1,
            "chars": boxes,
        })

    def _images(self, page):
        return [
            Element("image", pymupdf.Rect(i["bbox"]),
                    data={"xref": i["xref"], "matrix": i["transform"],
                          "digest": i["digest"]})
            for i in page.get_image_info(xrefs=True)
            if not _covers(i["bbox"], page.rect) and (i["width"], i["height"]) != (1, 1)
        ]

    def _shapes(self, page):
        drawings, bounds = page.get_cdrawings(), tuple(page.rect)
        return [
            Element("shape", pymupdf.Rect(d["rect"]), data={
                "drawing": d, "drawings": drawings, "index": i,
                "filled": "f" in d["type"], "stroked": "s" in d["type"],
                "fill": d.get("fill"), "stroke": d.get("color")})
            for i, d in enumerate(drawings) if not _covers(d["rect"], bounds)
        ]

    @staticmethod
    def _shape_identity(element):
        data = element.data
        sig, x, y = _signature(data["drawing"]), element.rect.x0, element.rect.y0
        return sig, sum(
            abs(d["rect"][0] - x) < 0.02 and abs(d["rect"][1] - y) < 0.02 and _signature(d) == sig
            for d in data["drawings"][:data["index"]])

    def replace_text(self, pno, element, text, style, offset=(0, 0)):
        origin = element.data["origin"] + pymupdf.Point(offset)
        cover = None if element.data["visible"] else self.background_color(pno, element.rect)
        with self._edit(pno) as page:
            self._remove_text(page, element)
            if cover:
                page.draw_rect(element.rect, color=None, fill=cover)
            if text.strip():
                return self._write_text(page, origin, text, style, element.data["dir"], element)
        return None

    def add_text(self, pno, point, text, style, hidden=False):
        back = self.doc[pno].derotation_matrix
        direction = tuple(pymupdf.Point(1, 0) * back - pymupdf.Point(0, 0) * back)
        with self._edit(pno) as page:
            if not page.is_wrapped:
                page.wrap_contents()
            return self._write_text(page, pymupdf.Point(point), text, style, direction,
                                    hidden=hidden)

    def _remove_text(self, page, element):
        if any(a.type[0] == pymupdf.PDF_ANNOT_REDACT for a in page.annots() or ()):
            raise EditError("This page has redaction marks that were not applied yet. "
                            "Apply or remove them in the program that made them first.")
        links = page.get_links()
        if not page.is_wrapped:
            page.wrap_contents()
        rest = self._isolate(page, element) if self._is_overlapped(page, element) else None
        for mark in _removal_marks(element):
            page.add_redact_annot(mark, fill=False, cross_out=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        if rest:
            before, after, resources = rest
            changed = page.read_contents()
            self.doc.xref_set_key(page.xref, "Resources", resources)
            self._set_contents(page, before + b"\nq\n" + changed + b"\nQ\n" + after)
        kept = [(l["kind"], pymupdf.Rect(l["from"])) for l in page.get_links()]
        for link in links:
            rect = pymupdf.Rect(link["from"])
            if not any(k == link["kind"] and _same_place(r, rect) for k, r in kept):
                link.pop("xref", None)
                link.pop("id", None)
                page.insert_link(link)
        if any(abs(t.data["origin"] - element.data["origin"]) < 0.01 and t.text == element.text
               for t in self._texts(page, element.rect)):
            raise EditError("This text belongs to a comment or annotation, not to the page, "
                            "and can't be edited here.")
        if not page.is_wrapped:
            page.wrap_contents()

    def _is_overlapped(self, page, element):
        def same_spot(t):
            gap = t.data["origin"] - element.data["origin"]
            return t.text == element.text and abs(gap.x) < 1 and abs(gap.y) < 1
        chars = element.data["chars"]
        own = [((x0 + x1) / 2, (y0 + y1) / 2) for x0, y0, x1, y1 in chars]
        lines = set(chars) if "lines" in element.data else ()
        for t in self._texts(page, element.rect):
            if not t.rect.intersects(element.rect) or same_spot(t):
                continue
            if lines and lines.issuperset(t.data["chars"]):
                continue
            for x0, y0, x1, y1 in t.data["chars"]:
                if any(x0 - 1 <= x <= x1 + 1 and y0 - 1 <= y <= y1 + 1 for x, y in own):
                    return True
        return False

    def _isolate(self, page, element):
        data = page.read_contents()
        blocks = [b for b in _blocks(data) if b"BT" in data[b[0]:b[1]]]
        if len(blocks) < 2:
            return None
        resources = self.doc.xref_get_key(page.xref, "Resources")[1]
        original = page.get_contents()[0]
        for start, end in reversed(blocks[-80:] if len(blocks) > 80 else blocks):
            self._set_contents(page, data[start:end])
            if any(t.text == element.text and
                   _same_place(t.data["origin"], element.data["origin"], 0.05)
                   for t in self._texts(page, element.rect)):
                return data[:start], data[end:], resources
        page.set_contents(original)
        self._set_contents(page, data)
        return None

    def _embedded_font(self, page, name):
        for xref, *_, base, _res, _enc, _ref in page.get_fonts(full=True):
            if base.split("+", 1)[-1] == name:
                try:
                    buffer = self.doc.extract_font(xref)[3]
                    if buffer:
                        return pymupdf.Font(fontbuffer=buffer)
                except Exception:
                    pass
        return None

    def _write_text(self, page, origin, text, style, direction, element=None, hidden=False):
        text = text.replace("\t", "    ")
        note = font = path = None
        family = style.family
        if family == ORIGINAL_FONT:
            old = element.data
            family = guess_family(old["font"], old["flags"])
            same_look = (style.bold, style.italic) == (element.style.bold, element.style.italic)
            if same_look and not _COMPLEX.search(text):
                font = self._embedded_font(page, old["font"])
                if font and _missing_chars(font, text):
                    font = None
            if font is None:
                path = _installed_font(old["font"], style)
            if font is None and path is None:
                note = f"The PDF's own font ({old['font']}) can't be reused here; {family} was used."
        style = TextStyle(family, style.size, style.color, style.bold, style.italic)
        path = path or _font_path(style)
        font = font or (pymupdf.Font(fontfile=path) if path else _builtin_font(style))
        dx, dy = direction
        width, leading, align = (
            element.data.get(k) if element else None for k in ("width", "leading", "align"))
        leading = (leading or LINE_HEIGHT) * style.size
        opacity = 0 if hidden else element.data["opacity"] if element else 1

        if _COMPLEX.search(text) or _missing_chars(font, text):
            if min(abs(dx), abs(dy)) > 0.01:
                raise EditError("Slanted text in this script can't be edited.")
            direction = (round(dx), round(dy))
            right = _extent(element.rect, element.data["origin"], direction)[1] if element else 0
            self._write_html(page, origin, text, style, direction, right, opacity, path,
                             width, leading, align)
            return note

        writer = pymupdf.TextWriter(page.rect)
        end_of_page = page.rect.x1 - origin.x
        to_page, crop = page.transformation_matrix, page.cropbox_position
        origin = pymupdf.Point(
            origin.x - to_page.e - crop.x,
            origin.y - (to_page.f - page.rect.height - crop.y - page.mediabox.y0))
        lines = _wrap(text, font, style.size, width) if width else text.split("\n")
        longest = 0
        for i, line in enumerate(lines):
            if line:
                length = font.text_length(line, style.size)
                shift = {"center": (width - length) / 2, "right": width - length}.get(
                    align, 0) if width else 0
                writer.append(origin + (shift, i * leading), line, font=font, fontsize=style.size)
                longest = max(longest, length)
        morph = None
        if abs(dy) > 0.001 or dx < 0:
            morph = (origin, pymupdf.Matrix(math.degrees(math.atan2(-dy, dx))))
        writer.write_text(page, color=style.color, opacity=1 if hidden else opacity, morph=morph,
                          render_mode=3 if hidden else 0)
        if morph is None and longest > end_of_page:
            note = "The text runs past the edge of the page. Shorten it or use a smaller size."
        if width and len(lines) > element.data["lines"]:
            note = (f"The paragraph now takes {len(lines)} lines instead of "
                    f"{element.data['lines']}. Check that it does not cover what is below.")
        return note

    @staticmethod
    def _write_html(page, origin, text, style, direction, right, opacity, path,
                    width=None, leading=None, align=None):
        rtl = bool(_RTL.search(text))
        face, archive = "", None
        if path:
            archive = pymupdf.Archive(os.path.dirname(path))
            face = f"@font-face{{font-family:ed;src:url({os.path.basename(path)});}}"
        color = "#%02x%02x%02x" % tuple(round(c * 255) for c in style.color)
        css = (f"{face}*{{margin:0;padding:0;font-family:ed,sans-serif;"
               f"font-size:{style.size}px;line-height:{(leading or 0) / style.size or LINE_HEIGHT};"
               f"color:{color};}}" + (f"p{{text-align:{align};}}" if align else ""))
        attrs = ' dir="rtl"' if rtl else ""
        body = "".join(f"<p{attrs}>{html.escape(l) or '&#160;'}</p>" for l in text.split("\n"))
        page_start, page_end = _extent(page.rect, origin, direction)
        x0, x1 = (page_start, right) if rtl else (0, page_end)
        if width:
            x0, x1 = (right - width, right) if rtl else (0, width)
        elif x1 - x0 < style.size:
            x0, x1 = page_start, page_end
        count = text.count("\n") + 2 + (len(text) * style.size / width if width else 0)
        height = max((leading or style.size * LINE_HEIGHT) * count * 2, 40)

        scratch = pymupdf.open()
        trial = scratch.new_page(width=x1 - x0, height=height)
        spare, _ = trial.insert_htmlbox(trial.rect, body, css=css, archive=archive, scale_low=1)
        lines = [l for b in trial.get_text("dict")["blocks"] for l in b.get("lines", ())]
        if spare < 0 or not lines:
            raise EditError("The text does not fit on the page here.")
        top = -lines[0]["spans"][0]["origin"][1]
        dx, dy = direction
        corners = [origin + (x * dx - y * dy, x * dy + y * dx)
                   for x, y in ((x0, top), (x1, top + height))]
        page.insert_htmlbox(pymupdf.Rect(*corners).normalize(), body, css=css, archive=archive,
                            rotate={(1, 0): 0, (0, -1): 90, (-1, 0): 180, (0, 1): 270}[direction],
                            scale_low=1, opacity=opacity)

    def image_page_count(self, element):
        xref = element.data["xref"]
        if not xref:
            return 1
        return sum(any(i[0] == xref for i in self.doc.get_page_images(n, full=True))
                   for n in range(self.doc.page_count))

    def replace_image(self, pno, element, png):
        self._change_image(pno, element, {"stream": png})

    def delete_image(self, pno, element):
        with self._edit(pno) as page:
            data = page.read_contents()
            place = self._find_image(page, data, element)
            if place:
                start, end, _ = place
                self._set_contents(page, data[:start] + b" " + data[end:])
                return
        blank = pymupdf.Pixmap(pymupdf.csGRAY, (0, 0, 1, 1), 1)
        blank.clear_with()
        self._change_image(pno, element, {"pixmap": blank})

    @staticmethod
    def _find_image(page, data, element):
        names = {i[7].encode() for i in page.get_images(full=True)}
        found = None
        for name, start, end, ctm in _scan(data)[2]:
            if name in names:
                box = pymupdf.Rect(0, 0, 1, 1) * pymupdf.Matrix(*ctm) * page.transformation_matrix
                if _same_place(box, element.rect):
                    found = start, end, ctm
        return found

    def transform(self, pno, element, rect):
        old, new = element.rect, pymupdf.Rect(rect)
        sx = new.width / old.width if old.width > 0.01 else 1
        sy = new.height / old.height if old.height > 0.01 else 1
        change = pymupdf.Matrix(sx, 0, 0, sy, new.x0 - old.x0 * sx, new.y0 - old.y0 * sy)
        with self._edit(pno) as page:
            if element.kind == "field":
                widget = self._widget(page, element)
                widget.rect = new
                widget.update()
            elif element.kind == "annot":
                if element.data["type"] != "Text":
                    raise EditError("Only notes can be moved. Delete this mark and draw it again.")
                page.load_annot(element.data["xref"]).set_rect(new)
            elif element.kind == "image":
                data = page.read_contents()
                place = self._find_image(page, data, element)
                if not place:
                    raise EditError("This picture is part of a grouped graphic and can't be moved.")
                start, end, ctm = place
                self._set_contents(page, data[:start] + self._moved(page, ctm, change)
                                   + data[start:end] + b" Q " + data[end:])
            elif element.kind == "shape":
                data = page.read_contents()
                ops, matrices, _ = _scan(data)
                indexes = self._find_path(page, data, ops, matrices, element)
                if any(ops[i][3] for i in indexes):
                    raise EditError("This shape also crops other content, so it can't be moved.")
                for i in reversed(indexes):
                    start, op, end, _ = ops[i]
                    body = data[start:op]
                    later = b" ".join(_FILL_COLOR.findall(body) + _STROKE_COLOR.findall(body))
                    data = (data[:start] + self._moved(page, matrices[i], change)
                            + data[start:end] + b" Q " + later + b" " + data[end:])
                self._set_contents(page, data)

    @staticmethod
    def _moved(page, ctm, change):
        to_page, ctm = page.transformation_matrix, pymupdf.Matrix(*ctm)
        matrix = ctm * (to_page * change * ~to_page) * ~ctm
        return b" q %.6f %.6f %.6f %.6f %.6f %.6f cm " % tuple(matrix)

    @staticmethod
    def _widget(page, element):
        for widget in page.widgets():
            if widget.xref == element.data["xref"]:
                return widget
        raise EditError("The form field was not found.")

    def _change_image(self, pno, element, source):
        first = element.data["xref"]
        if not first:
            raise EditError(INLINE_IMAGE)
        images = self.doc.get_page_images(pno, full=True)
        size = next((i[2:4] for i in images if i[0] == first), None)
        for xref in dict.fromkeys([first] + [i[0] for i in images if i[2:4] == size]):
            try:
                with self._edit(pno):
                    self._forget()
                    page = self.doc.new_page()
                    new = page.insert_image(page.rect, **source)
                    self.doc.xref_copy(new, xref)
                    self.doc.delete_page(-1)
                    self._load(self.doc.tobytes())
                    if not self._image_changed(self.doc[pno], element):
                        raise _WrongImage()
                return
            except _WrongImage:
                continue
        raise EditError("This picture can't be changed.")

    @staticmethod
    def _image_changed(page, element):
        return not any(
            i["digest"] == element.data["digest"] and _same_place(i["bbox"], element.rect)
            for i in page.get_image_info(hashes=True))

    def delete_shape(self, pno, element):
        with self._edit(pno) as page:
            data = page.read_contents()
            ops, matrices, _ = _scan(data)
            indexes = self._find_path(page, data, ops, matrices, element)
            self._set_contents(page, _disable(data, [ops[i] for i in indexes]))

    def recolor_shape(self, pno, element, fill=None, stroke=None):
        with self._edit(pno) as page:
            data = page.read_contents()
            ops, matrices, _ = _scan(data)
            indexes = self._find_path(page, data, ops, matrices, element)
            if any(ops[i][3] for i in indexes):
                raise EditError("This shape also crops other content, so it can't be recoloured.")
            for i in reversed(indexes):
                start, op, end, _ = ops[i]
                body, colors, moved = data[start:op], b"", b""
                for color, operators, pattern in ((fill, b"rg", _FILL_COLOR),
                                                  (stroke, b"RG", _STROKE_COLOR)):
                    if color:
                        colors += b"%.4f %.4f %.4f " % tuple(color) + operators + b" "
                        moved += b" ".join(pattern.findall(body)) + b" "
                        body = pattern.sub(b" ", body)
                data = (data[:start] + b" q " + colors + body + b" " + data[op:end]
                        + b" Q " + moved + data[end:])
            self._set_contents(page, data)

    def _set_contents(self, page, data):
        xref = self.doc.get_new_xref()
        self.doc.update_object(xref, "<<>>")
        self.doc.update_stream(xref, zlib.compress(data, 1), new=True, compress=False)
        self.doc.xref_set_key(xref, "Filter", "/FlateDecode")
        page.set_contents(xref)

    def _find_path(self, page, data, ops, matrices, element):
        (sig, nth), pno = self._shape_identity(element), page.number
        original = page.get_contents()
        xref = self.doc.get_new_xref()
        self.doc.update_object(xref, "<<>>")
        self.doc.update_stream(xref, data, new=True, compress=False)
        page.set_contents(xref)

        def count(switched_off):
            self.doc.update_stream(xref, _disable(data, switched_off), compress=False)
            return sum(_signature(d) == sig for d in self.doc[pno].get_cdrawings())

        try:
            likely = _paths_at(data, ops, matrices, page.transformation_matrix, element.rect)
            units, skip = [], None
            for i in likely:
                if i == skip:
                    continue
                pair = (i + 1 in likely and data[ops[i][1]:ops[i][2]] in _FILL_ONLY
                        and data[ops[i + 1][1]:ops[i + 1][2]] in _STROKE_ONLY)
                units.append((i, i + 1) if pair and sig[0] == "fs" else (i,))
                skip = i + 1 if len(units[-1]) == 2 else None
            if len(units) <= 30 and count(ops) == 0:
                matching = [u for u in units
                            if count(ops[:u[0]] + ops[u[-1] + 1:]) == 1]
                if nth < len(matching):
                    return matching[nth]
            total = count([])

            def gone(k):
                return total - count(ops[:k]) > nth

            if not gone(len(ops)):
                raise EditError("This shape is part of a grouped graphic and can't be changed "
                                "on its own. You can hide it with “Cover area”.")
            low, high = 0, len(ops)
            while high - low > 1:
                mid = (low + high) // 2
                low, high = (low, mid) if gone(mid) else (mid, high)
            return (high - 1,)
        finally:
            page.set_contents(original[0])

    def set_field(self, pno, element, value):
        with self._edit(pno) as page:
            widget = self._widget(page, element)
            widget.field_value = value
            widget.update()
            self._forget()

    def cover(self, pno, rect):
        color = self.background_color(pno, rect)
        with self._edit(pno) as page:
            if not page.is_wrapped:
                page.wrap_contents()
            page.draw_rect(rect, color=None, fill=color)

    def export(self, path, password=None, compress=None, pages=None):
        out = pymupdf.open(stream=self.doc.tobytes(), filetype="pdf")
        if pages is not None:
            out.select(pages)
        options = {"garbage": 3, "deflate": True}
        if compress:
            _shrink_images(out, compress)
            try:
                out.subset_fonts()
            except Exception:
                pass
            options.update(garbage=4, deflate_images=True, deflate_fonts=True, use_objstms=1)
        if password:
            options.update(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=password,
                           owner_pw=password)
        save_safely(path, lambda temp: out.save(temp, **options))
        out.close()
        if pages is None:
            self.dirty = False


def _shrink_images(doc, dpi):
    shown = {}
    for page in doc:
        for info in page.get_image_info(xrefs=True):
            if info["xref"]:
                a, b, c, d = info["transform"][:4]
                size = max(math.hypot(a, b) / info["width"], math.hypot(c, d) / info["height"])
                shown[info["xref"]] = max(size, shown.get(info["xref"], 0))
    for xref, size in shown.items():
        def key(name):
            return doc.xref_get_key(xref, name)[0]
        if key("ImageMask") != "null" or key("Mask") != "null" or key("Decode") != "null":
            continue
        try:
            pix = pymupdf.Pixmap(doc, xref)
            if pix.colorspace is None or pix.colorspace.n not in (1, 3) or pix.alpha:
                continue
            factor = min(1, dpi * size / 72)
            if factor < 0.9:
                pix = pymupdf.Pixmap(pix, max(1, round(pix.width * factor)),
                                     max(1, round(pix.height * factor)))
            jpeg = pix.tobytes("jpeg", jpg_quality=75)
        except Exception:
            continue
        if len(jpeg) >= 0.9 * len(doc.xref_stream_raw(xref)):
            continue
        color = "/DeviceGray" if pix.colorspace.n == 1 else "/DeviceRGB"
        doc.update_stream(xref, jpeg, compress=False)
        for name, value in (("Filter", "/DCTDecode"), ("DecodeParms", "null"),
                            ("ColorSpace", color), ("BitsPerComponent", "8"),
                            ("Width", str(pix.width)), ("Height", str(pix.height))):
            doc.xref_set_key(xref, name, value)


def save_safely(path, write):
    handle, temp = tempfile.mkstemp(suffix=os.path.splitext(path)[1],
                                    dir=os.path.dirname(os.path.abspath(path)))
    os.close(handle)
    try:
        write(temp)
        os.replace(temp, path)
    except BaseException:
        if os.path.exists(temp):
            os.remove(temp)
        raise


def _wrap(text, font, size, width):
    lines = []
    for part in text.split("\n"):
        line = ""
        for word in part.split():
            longer = f"{line} {word}" if line else word
            if line and font.text_length(longer, size) > width + 0.5:
                lines.append(line)
                line = word
            else:
                line = longer
        lines.append(line)
    return lines


def _extent(rect, origin, direction):
    r = pymupdf.Rect(rect)
    along = [(p.x - origin.x) * direction[0] + (p.y - origin.y) * direction[1]
             for p in (r.tl, r.tr, r.bl, r.br)]
    return min(along), max(along)


def _same_place(a, b, tolerance=0.5):
    return all(abs(x - y) < tolerance for x, y in zip(a, b))


def shape_items(element):
    data = element.data
    if "items" not in data:
        data["items"] = [
            ("re", pymupdf.Rect(i[1]).normalize(), *i[2:]) if i[0] == "re"
            else ("qu", pymupdf.Quad(i[1])) if i[0] == "qu"
            else (i[0], *map(pymupdf.Point, i[1:])) for i in data["drawing"]["items"]]
    return data["items"]


def _removal_marks(element):
    level = abs(element.data["dir"][1]) < 0.001
    marks, last = [], None
    for x0, y0, x1, y1 in element.data["chars"]:
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        dx, dy = max((x1 - x0) * 0.1, 0.05), max((y1 - y0) * 0.05, 0.05)
        joined = (level and last and abs(y0 - last[1]) < 0.01 and abs(y1 - last[3]) < 0.01
                  and max(x0 - last[2], last[0] - x1) < 0.1 * (y1 - y0))
        if joined:
            marks[-1] |= pymupdf.Rect(cx - dx, cy - dy, cx + dx, cy + dy)
        else:
            marks.append(pymupdf.Rect(cx - dx, cy - dy, cx + dx, cy + dy))
        last = x0, y0, x1, y1
    return marks


def _covers(rect, bounds):
    x0, y0, x1, y1 = bounds
    width = min(rect[2], x1) - max(rect[0], x0)
    height = min(rect[3], y1) - max(rect[1], y0)
    return width > 0 and height > 0 and width * height > 0.9 * (x1 - x0) * (y1 - y0)


def _signature(d):
    def rounded(values):
        return tuple(round(v, 2) for v in values) if values else None
    return (d["type"], rounded(d["rect"]), rounded(d.get("fill")), rounded(d.get("color")),
            len(d["items"]))


_TOKEN = re.compile(
    rb"%[^\r\n]*|/[^\s()<>\[\]{}/%]*|<<|>>|<[0-9A-Fa-f\s]*>|[\[\]{}]|\(|[^\s()<>\[\]{}/%]+")
_FILL_ONLY, _STROKE_ONLY = {b"f", b"F", b"f*"}, {b"S", b"s"}
_PATH_REST = re.compile(rb"(?:[\s\d.+-]*(?:re|[lcvyhm])(?=[\s\d.+-]))*")
_PAINT = {b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"S", b"s"}
_OPERANDS = rb"(?:(?:/[^\s/]+|[+-]?[\d.]+)\s+)+"
_FILL_COLOR = re.compile(_OPERANDS + rb"(?:rg|g|k|scn|sc|cs)(?=\s|$)")
_STROKE_COLOR = re.compile(_OPERANDS + rb"(?:RG|G|K|SCN|SC|CS)(?=\s|$)")
_NUMBER = re.compile(rb"[+-]?[\d.]")


def _string_end(data, pos):
    depth = 0
    while pos < len(data):
        c = data[pos]
        if c == 0x5C:
            pos += 1
        elif c == 0x28:
            depth += 1
        elif c == 0x29:
            depth -= 1
            if not depth:
                return pos + 1
        pos += 1
    return pos


def _times(m, n):
    a, b, c, d, e, f = m
    p, q, r, s, t, u = n
    return (a * p + b * r, a * q + b * s, c * p + d * r, c * q + d * s,
            e * p + f * r + t, e * q + f * s + u)


def _scan(data):
    paths, matrices, objects = [], [], []
    pos, operand, path, clips = 0, None, None, False
    ctm, stack, numbers, name = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), [], [], b""
    while match := _TOKEN.search(data, pos):
        token, start, pos = match.group(), match.start(), match.end()
        if token[:1] == b"%":
            continue
        if token == b"(":
            pos = _string_end(data, start)
        if token[:1] in b"(/<>[]{}" or _NUMBER.match(token):
            operand = start if operand is None else operand
            if token[:1] == b"/":
                name = token[1:]
            elif _NUMBER.match(token):
                numbers.append(token)
            continue
        if token in (b"true", b"false", b"null"):
            continue
        if token in (b"m", b"re") and path is None:
            path = start if operand is None else operand
            pos = _PATH_REST.match(data, pos).end()
        elif token in (b"W", b"W*"):
            clips = True
        elif token in _PAINT or token == b"n":
            if token != b"n" and path is not None:
                paths.append((path, start, pos, clips))
                matrices.append(ctm)
            path, clips = None, False
        elif token == b"q":
            stack.append(ctm)
        elif token == b"Q":
            ctm = stack.pop() if stack else ctm
        elif token == b"cm" and len(numbers) >= 6:
            ctm = _times(tuple(map(float, numbers[-6:])), ctm)
        elif token == b"Do":
            objects.append((name, start if operand is None else operand, pos, ctm))
        elif token == b"ID":
            end = re.compile(rb"\sEI(?=\s|$)").search(data, pos)
            pos = end.end() if end else len(data)
        operand = None
        numbers.clear()
    return paths, matrices, objects


def _blocks(data):
    blocks, depth, pos, begin = [], 0, 0, 0
    while match := _TOKEN.search(data, pos):
        token, pos = match.group(), match.end()
        if token == b"(":
            pos = _string_end(data, match.start())
        elif token == b"q":
            if depth == 0:
                begin = match.start()
            depth += 1
        elif token == b"Q":
            depth -= 1
            if depth == 0:
                blocks.append((begin, pos))
            depth = max(depth, 0)
        elif token == b"ID":
            end = re.compile(rb"\sEI(?=\s|$)").search(data, pos)
            pos = end.end() if end else len(data)
        elif token in (b"m", b"re"):
            pos = _PATH_REST.match(data, pos).end()
    return blocks


def _paths_at(data, ops, matrices, to_page, rect):
    found, last, matrix, to_page = [], None, None, tuple(to_page)
    for i, (start, op, _, _) in enumerate(ops):
        if matrices[i] is not last:
            last = matrices[i]
            matrix = _times(last, to_page)
        a, b, c, d, e, f = matrix
        try:
            x, y = map(float, data[start:start + 60].split(None, 2)[:2])
        except ValueError:
            x = None
        if x is not None and not (
                rect[0] - 0.1 <= a * x + c * y + e <= rect[2] + 0.1
                and rect[1] - 0.1 <= b * x + d * y + f <= rect[3] + 0.1):
            continue
        points, numbers = [], []
        for token in _TOKEN.findall(data[start:op]):
            if _NUMBER.match(token):
                numbers.append(float(token))
                continue
            if token == b"re" and len(numbers) >= 4:
                x, y, w, h = numbers[-4:]
                points += [(x, y), (x + w, y), (x, y + h), (x + w, y + h)]
            elif token in (b"m", b"l", b"c", b"v", b"y"):
                points += zip(numbers[::2], numbers[1::2])
            numbers = []
        xs = [a * x + c * y + e for x, y in points]
        ys = [b * x + d * y + f for x, y in points]
        if points and _same_place((min(xs), min(ys), max(xs), max(ys)), rect, 0.05):
            found.append(i)
    return found


def _disable(data, ops):
    parts, last = [], 0
    for _, start, end, _ in ops:
        parts += [data[last:start], b"n"]
        last = end
    return b"".join(parts) + data[last:]
