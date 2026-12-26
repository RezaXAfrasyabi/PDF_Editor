import datetime
import math
import os
import re

import pymupdf

from pdf_engine import (_RTL, EditError, Element, PasswordNeeded, PdfEngine, TextStyle,
                        _builtin_font, _font_path, save_safely, shape_items)

TESSDATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tessdata")
OCR_LANGUAGES = {"English": "eng", "Persian": "fas", "Persian and English": "fas+eng"}
_LOOKALIKES = str.maketrans("يك", "یک")


def open_other(path, password=None):
    try:
        doc = pymupdf.open(path, filetype="pdf")
    except Exception as exc:
        raise EditError(f"This file could not be read as a PDF.\n\n{exc}") from exc
    if doc.needs_pass and not (password and doc.authenticate(password)):
        raise PasswordNeeded()
    return doc


def _font_for(style):
    path = _font_path(style)
    return pymupdf.Font(fontfile=path) if path else _builtin_font(style)


class PdfTools(PdfEngine):
    def move_pages(self, pages, target):
        count = self.doc.page_count
        pages = sorted(set(pages))
        rest = [n for n in range(count) if n not in pages]
        at = sum(n < target for n in rest)
        order = rest[:at] + pages + rest[at:]
        if order != list(range(count)):
            with self.change(pages[0]):
                self.doc.select(order)
        return at

    def delete_pages(self, pages):
        if len(set(pages)) >= self.doc.page_count:
            raise EditError("A PDF needs at least one page.")
        with self.change(min(pages)):
            self.doc.delete_pages(sorted(set(pages)))

    def rotate_pages(self, pages, degrees):
        with self.change(min(pages)):
            for n in pages:
                self.doc[n].set_rotation((self.doc[n].rotation + degrees) % 360)

    def duplicate_pages(self, pages):
        pages = sorted(set(pages))
        with self.change(pages[0]):
            source = pymupdf.open(stream=self.doc.tobytes(), filetype="pdf")
            for shift, n in enumerate(pages):
                self.doc.insert_pdf(source, from_page=n, to_page=n, start_at=pages[-1] + 1 + shift)

    def insert_blank(self, at, like):
        rect = self.doc[like].rect
        with self.change(like):
            self.doc.new_page(at, width=rect.width, height=rect.height)

    def merge(self, path, at, password=None):
        other = open_other(path, password)
        with self.change(min(at, self.doc.page_count - 1)):
            self.doc.insert_pdf(other, start_at=at)
        return other.page_count

    def split(self, folder, size):
        base = os.path.splitext(os.path.basename(self.path))[0]
        count = self.doc.page_count
        dirty, files = self.dirty, 0
        for first in range(0, count, size):
            last = min(first + size, count) - 1
            name = f"{base}_{first + 1}" + (f"-{last + 1}" if last > first else "") + ".pdf"
            self.export(os.path.join(folder, name), pages=list(range(first, last + 1)))
            files += 1
        self.dirty = dirty
        return files

    def insert_image(self, pno, rect, png):
        rotation = self.doc[pno].rotation
        with self._edit(pno) as page:
            if not page.is_wrapped:
                page.wrap_contents()
            page.insert_image(rect, stream=png, keep_proportion=False, rotate=rotation)

    def image_png(self, element):
        xref = element.data["xref"]
        if not xref:
            raise EditError("This picture is stored inside the page itself and can't be copied.")
        pix = pymupdf.Pixmap(self.doc, xref)
        if pix.colorspace is None or pix.colorspace.n != 3:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        mask = next((i[1] for n in range(self.doc.page_count)
                     for i in self.doc.get_page_images(n) if i[0] == xref), 0)
        if mask:
            alpha = pymupdf.Pixmap(self.doc, mask)
            if (alpha.width, alpha.height) == (pix.width, pix.height):
                pix = pymupdf.Pixmap(pymupdf.Pixmap(pix, 0) if pix.alpha else pix, alpha)
        return pix.tobytes("png")

    def paste(self, pno, items, offset):
        shift = pymupdf.Point(offset)
        note = None
        with self.change(pno):
            for element, png in items:
                with self._edit(pno) as page:
                    if not page.is_wrapped:
                        page.wrap_contents()
                    if element.kind == "text":
                        moved = Element("text", element.rect + (*shift, *shift), element.text,
                                        element.style,
                                        {**element.data, "origin": element.data["origin"] + shift})
                        note = self._write_text(page, moved.data["origin"], element.text,
                                                element.style, element.data["dir"], moved) or note
                    elif element.kind == "image":
                        a, b = element.data["matrix"][:2]
                        turn = round(-math.degrees(math.atan2(b, a)) / 90) * 90 % 360
                        page.insert_image(element.rect + (*shift, *shift), stream=png,
                                          keep_proportion=False, rotate=turn)
                    elif element.kind == "shape":
                        self._redraw(page, element, shift)
        return note

    def copy_items(self, elements):
        return [(e, self.image_png(e) if e.kind == "image" else None)
                for e in elements if e.kind in ("text", "image", "shape")]

    @staticmethod
    def _redraw(page, element, shift):
        shape, d = page.new_shape(), element.data["drawing"]
        for item in shape_items(element):
            if item[0] == "l":
                shape.draw_line(item[1] + shift, item[2] + shift)
            elif item[0] == "re":
                shape.draw_rect(item[1] + (*shift, *shift))
            elif item[0] == "qu":
                shape.draw_quad(pymupdf.Quad(*(p + shift for p in item[1])))
            elif item[0] == "c":
                shape.draw_bezier(*(p + shift for p in item[1:5]))
        caps = d.get("lineCap") or (0,)
        shape.finish(
            fill=d.get("fill"), color=d.get("color"), width=d.get("width") or 0,
            dashes=d.get("dashes"), even_odd=bool(d.get("even_odd")),
            closePath=bool(d.get("closePath")), lineCap=max(caps) if isinstance(caps, (tuple, list)) else caps,
            lineJoin=int(d.get("lineJoin") or 0),
            stroke_opacity=1 if d.get("stroke_opacity") is None else d["stroke_opacity"],
            fill_opacity=1 if d.get("fill_opacity") is None else d["fill_opacity"])
        shape.commit()

    @staticmethod
    def _safe_order(elements):
        return sorted(elements, key=lambda e: -e.data.get("index", 0))

    def move_items(self, pno, elements, offset):
        shift, note = (*offset, *offset), None
        with self.change(pno):
            for e in self._safe_order(elements):
                if e.kind == "text":
                    note = self.replace_text(pno, e, e.text, e.style, offset) or note
                else:
                    self.transform(pno, e, e.rect + shift)
        return note

    def delete_items(self, pno, elements):
        with self.change(pno):
            for e in self._safe_order(elements):
                if e.kind == "text":
                    self.replace_text(pno, e, "", e.style)
                else:
                    {"image": self.delete_image, "shape": self.delete_shape,
                     "field": self.delete_field, "annot": self.delete_annotation}[e.kind](pno, e)

    def draw(self, pno, kind, start, end, color, width, fill=None):
        a, b = pymupdf.Point(start), pymupdf.Point(end)
        with self._edit(pno) as page:
            if not page.is_wrapped:
                page.wrap_contents()
            box = pymupdf.Rect(a, b).normalize()
            if kind == "rect":
                page.draw_rect(box, color=color, fill=fill, width=width)
            elif kind == "ellipse":
                page.draw_oval(box, color=color, fill=fill, width=width)
            elif kind == "line":
                page.draw_line(a, b, color=color, width=width)
            else:
                length = abs(b - a) or 1
                along = (b - a) / length
                size = min(max(8, width * 4), length)
                base, side = b - along * size, pymupdf.Point(-along.y, along.x) * size * 0.4
                shape = page.new_shape()
                half = pymupdf.Point(-along.y, along.x) * width / 2
                shape.draw_polyline([a + half, base + half, base + side, b, base - side,
                                     base - half, a - half])
                shape.finish(color=None, fill=color, closePath=True)
                shape.commit()

    def mark_text(self, pno, kind, rect, color):
        rect = pymupdf.Rect(rect)
        quads = []
        for e in self.texts(pno):
            inside = [c for c in e.data["chars"]
                      if pymupdf.Point((c[0] + c[2]) / 2, (c[1] + c[3]) / 2) in rect]
            if not inside:
                continue
            box = pymupdf.Rect(inside[0])
            for c in inside[1:]:
                box |= c
            dx, dy = (round(v) for v in e.data["dir"])
            corners = [box.tl, box.tr, box.br, box.bl]
            turn = {(1, 0): 0, (0, 1): 1, (-1, 0): 2, (0, -1): 3}.get((dx, dy), 0)
            ul, ur, lr, ll = (corners[(k + turn) % 4] for k in range(4))
            quads.append(pymupdf.Quad(ul, ur, ll, lr))
        if not quads:
            raise EditError("There is no text in this area to mark.")
        with self._edit(pno) as page:
            annot = {"highlight": page.add_highlight_annot, "underline": page.add_underline_annot,
                     "strikeout": page.add_strikeout_annot}[kind](quads=quads)
            annot.set_colors(stroke=color)
            annot.update()

    def add_ink(self, pno, points, color, width):
        with self._edit(pno) as page:
            annot = page.add_ink_annot([[tuple(p) for p in points]])
            annot.set_colors(stroke=color)
            annot.set_border(width=width)
            annot.update()

    def add_note(self, pno, point, text):
        with self._edit(pno) as page:
            page.add_text_annot(point, text, icon="Note").update()

    def set_note(self, pno, element, text):
        with self._edit(pno) as page:
            annot = page.load_annot(element.data["xref"])
            annot.set_info(content=text)
            annot.update()

    def delete_annotation(self, pno, element):
        with self._edit(pno) as page:
            page.delete_annot(page.load_annot(element.data["xref"]))

    def links(self, pno):
        with self._unrotated(pno) as page:
            return [{"xref": l["xref"], "rect": pymupdf.Rect(l["from"]),
                     "target": l.get("uri") or (f"Page {l['page'] + 1}" if l.get("page", -1) >= 0
                                                else "Other target")}
                    for l in page.get_links()]

    def add_link(self, pno, rect, target):
        if isinstance(target, int):
            link = {"kind": pymupdf.LINK_GOTO, "page": target - 1, "to": pymupdf.Point(0, 0)}
        else:
            if not re.match(r"(https?://|mailto:)", target, re.I):
                target = ("mailto:" if re.fullmatch(r"[^@\s/]+@[^@\s/]+", target)
                          else "https://") + target
            link = {"kind": pymupdf.LINK_URI, "uri": target}
        with self._edit(pno) as page:
            page.insert_link({**link, "from": pymupdf.Rect(rect)})

    def delete_link(self, pno, xref):
        with self._edit(pno) as page:
            for link in page.get_links():
                if link["xref"] == xref:
                    page.delete_link(link)
                    return

    def add_field(self, pno, rect, kind, name, choices=()):
        used = {w.field_name for p in self.doc for w in p.widgets()}
        base, number = name or "Field", 2
        name = base
        while name in used:
            name, number = f"{base} {number}", number + 1
        widget = pymupdf.Widget()
        widget.rect = pymupdf.Rect(rect)
        widget.field_name = widget.field_label = name
        widget.border_color, widget.border_width = (0.45, 0.45, 0.45), 1
        widget.text_font = "Helv"
        widget.text_fontsize = 0
        if kind == "Checkbox":
            widget.field_type = pymupdf.PDF_WIDGET_TYPE_CHECKBOX
            widget.field_value = False
        elif kind == "Dropdown list":
            widget.field_type = pymupdf.PDF_WIDGET_TYPE_COMBOBOX
            widget.choice_values = list(choices)
            widget.field_value = choices[0]
        else:
            widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
            widget.field_value = ""
        with self._edit(pno) as page:
            page.add_widget(widget)

    def delete_field(self, pno, element):
        with self._edit(pno) as page:
            page.delete_widget(self._widget(page, element))

    def redact(self, pno, rect):
        rect = pymupdf.Rect(rect)
        with self._edit(pno) as page:
            if any(a.type[0] == pymupdf.PDF_ANNOT_REDACT for a in page.annots() or ()):
                raise EditError("This page has redaction marks from another program. "
                                "Apply or remove them there first.")
            for xref in [w.xref for w in page.widgets() if w.rect.intersects(rect)]:
                page.delete_widget(next(w for w in page.widgets() if w.xref == xref))
            for xref in [a.xref for a in page.annots() or () if a.rect.intersects(rect)]:
                page.delete_annot(page.load_annot(xref))
            page.add_redact_annot(rect, fill=(0, 0, 0), cross_out=False)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                                  graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                                  text=pymupdf.PDF_REDACT_TEXT_REMOVE)

    def paragraph(self, pno, elements):
        first = elements[0]
        if len(elements) == 1:
            texts = self.texts(pno)
            first = next((t for t in texts if t.text == first.text
                          and t.data["origin"] == first.data["origin"]), first)
            elements = [e for e in texts if e.data["block"] == first.data["block"]]
            elements += [e for e in self._neighbour_lines(first, texts) if e not in elements]
        parts = [e for e in elements if e.kind == "text"
                 and e.data["dir"][0] > 0.99 and e.data["visible"] == first.data["visible"]]
        lines = []
        for e in sorted(parts, key=lambda e: e.data["origin"].y):
            if lines and abs(e.data["origin"].y - lines[-1][0].data["origin"].y) < 2:
                lines[-1].append(e)
            else:
                lines.append([e])
        if len(lines) < 2:
            return None
        rtl = bool(_RTL.search("".join(e.text for e in parts)))
        rows = []
        for line in lines:
            line.sort(key=lambda e: -e.rect.x1 if rtl else e.rect.x0)
            row = pymupdf.Rect(line[0].rect)
            for e in line[1:]:
                row |= e.rect
            rows.append((row, " ".join(e.text for e in line)))
        boxes = [row for row, _ in rows]
        box = pymupdf.Rect(boxes[0])
        for row in boxes[1:]:
            box |= row
        text = rows[0][1]
        for (row, words), (_, following) in zip(rows, rows[1:]):
            letter = row.width / len(words)
            if re.search(r"\w-$", text) and following[:1].islower():
                text = text[:-1] + following
            elif row.width + (len(following.split()[0]) + 2) * letter < box.width:
                text += "\n" + following
            else:
                text += " " + following
        main = max(parts, key=lambda e: len(e.text))

        def even(values):
            return max(values) - min(values) < 2.5
        align = None
        if not even([b.x1 if rtl else b.x0 for b in boxes]):
            if even([b.x0 + b.x1 for b in boxes]):
                align = "center"
            elif even([b.x0 if rtl else b.x1 for b in boxes]):
                align = "left" if rtl else "right"
        tops = [line[0].data["origin"].y for line in lines]
        distance = (tops[-1] - tops[0]) / (len(tops) - 1)
        return Element("text", box, text, main.style, {
            **main.data, "origin": pymupdf.Point(box.x0, tops[0]), "dir": (1, 0),
            "chars": [c for e in parts for c in e.data["chars"]],
            "width": box.width, "lines": len(lines), "align": align,
            "leading": distance / main.style.size})

    @staticmethod
    def _neighbour_lines(first, texts):
        same = [e for e in texts if e.data["dir"] == first.data["dir"]
                and e.data["font"] == first.data["font"]
                and abs(e.style.size - first.style.size) < 0.3]
        lines, distance = [first], None
        for step in (1, -1):
            last = first
            while True:
                near = [e for e in same
                        if 0 < (e.data["origin"].y - last.data["origin"].y) * step
                        <= 1.7 * first.style.size
                        and min(e.rect.x1, last.rect.x1) - max(e.rect.x0, last.rect.x0)
                        > 0.5 * min(e.rect.width, last.rect.width)]
                if not near:
                    break
                line = min(near, key=lambda e: abs(e.data["origin"].y - last.data["origin"].y))
                gap = abs(line.data["origin"].y - last.data["origin"].y)
                if distance and abs(gap - distance) > 0.15 * distance:
                    break
                upper = last if step == 1 else line
                level = min(abs(line.rect.x0 - last.rect.x0), abs(line.rect.x1 - last.rect.x1))
                if level < 2.5 and upper.rect.width < 0.75 * max(e.rect.width for e in (*lines, line)):
                    break
                distance, last = gap, line
                lines.append(line)
        return lines

    def find(self, term, match_case=False):
        pattern = self._pattern(term, match_case)
        found = []
        for pno in range(self.doc.page_count):
            found += [(pno, e) for e in self.texts(pno)
                      if pattern.search(e.text.translate(_LOOKALIKES))]
        return found

    @staticmethod
    def _pattern(term, match_case):
        return re.compile(re.escape(term.translate(_LOOKALIKES)), 0 if match_case else re.I)

    def replace_found(self, matches, term, new, match_case=False):
        pattern, count, note = self._pattern(term, match_case), 0, None
        with self.change(matches[0][0]):
            for pno, e in matches:
                text, last = "", 0
                for m in pattern.finditer(e.text.translate(_LOOKALIKES)):
                    text += e.text[last:m.start()] + new
                    last = m.end()
                    count += 1
                note = self.replace_text(pno, e, text + e.text[last:], e.style) or note
        return count, note

    def watermark(self, pages, text, style, opacity, angle):
        font = _font_for(style)
        width = font.text_length(text, style.size) + style.size
        height = style.size * 1.6
        stamp = pymupdf.open()
        sheet = stamp.new_page(width=width, height=height)
        self._write_html(sheet, pymupdf.Point(0, style.size * 1.15), text, style, (1, 0),
                         width, opacity, _font_path(style), width, None, "center")
        turn = math.radians(angle)
        w = abs(width * math.cos(turn)) + abs(height * math.sin(turn))
        h = abs(width * math.sin(turn)) + abs(height * math.cos(turn))
        with self.change(pages[0]):
            for pno in pages:
                rotation = self.doc[pno].rotation
                with self._edit(pno) as page:
                    if not page.is_wrapped:
                        page.wrap_contents()
                    a, b = (h, w) if rotation in (90, 270) else (w, h)
                    middle = (page.rect.tl + page.rect.br) / 2
                    box = pymupdf.Rect(middle.x - a / 2, middle.y - b / 2,
                                       middle.x + a / 2, middle.y + b / 2)
                    page.show_pdf_page(box, stamp, 0, rotate=(angle + rotation) % 360)

    def header_footer(self, texts, style, first=0, start=1, margin=28):
        font = _font_for(style)
        total = self.doc.page_count
        with self.change(first):
            for pno in range(first, total):
                page = self.doc[pno]
                back, rect = page.derotation_matrix, page.rect
                for (edge, side), template in texts.items():
                    text = template
                    for key, value in (("{pages}", total - first + start - 1),
                                       ("{page}", pno - first + start),
                                       ("{date}", datetime.date.today().isoformat()),
                                       ("{file}", os.path.basename(self.path))):
                        text = text.replace(key, str(value))
                    if not text.strip():
                        continue
                    width = font.text_length(text, style.size)
                    x = {"left": margin, "center": (rect.width - width) / 2,
                         "right": rect.width - margin - width}[side]
                    if _RTL.search(text):
                        x += width
                    y = margin + style.size * 0.3 if edge == "top" else rect.height - margin
                    self.add_text(pno, pymupdf.Point(x, y) * back, text, style)

    def ocr(self, pno, language):
        lines = self.read_scan(pno, language)
        if lines:
            self.write_scan(pno, lines)
        return bool(lines)

    def read_scan(self, pno, language):
        if any(e.text.strip() for e in self.texts(pno)):
            return []
        page = self.doc[pno]
        lines = []
        for dpi in (300, 150, 100):
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            read = pymupdf.open(stream=pix.pdfocr_tobytes(language=language, tessdata=TESSDATA),
                                filetype="pdf")
            for box, text, baseline in self._read_lines(read[0]):
                if not any((box & other).get_area() > 0.2 * min(box.get_area(), other.get_area())
                           for other, _, _ in lines if box.intersects(other)):
                    lines.append((box, text, baseline))
        return [(tuple(box), text, baseline) for box, text, baseline in lines]

    def write_scan(self, pno, lines):
        back, font = self.doc[pno].derotation_matrix, _font_for(TextStyle())
        with self.change(pno):
            for box, text, baseline in lines:
                x0, y0, x1, y1 = box
                natural = font.text_length(text, 10) or 1
                size = min(max(10 * (x1 - x0) / natural, (y1 - y0) * 0.6), (y1 - y0) * 1.4)
                x = x1 if _RTL.search(text) else x0
                self.add_text(pno, pymupdf.Point(x, baseline) * back, text,
                              TextStyle(size=round(size, 1)), hidden=True)

    @staticmethod
    def _read_lines(page):
        words = []
        for block in page.get_text("rawdict", flags=0)["blocks"]:
            for line in block["lines"]:
                for span in line["spans"]:
                    text = "".join(c["c"] for c in span["chars"]).strip()
                    if text:
                        words.append((pymupdf.Rect(span["bbox"]), text, span["origin"][1]))
        rows = []
        for word in sorted(words, key=lambda w: w[0].x0):
            box = word[0]
            for row in rows:
                last = row[-1][0]
                overlap = min(box.y1, last.y1) - max(box.y0, last.y0)
                if (overlap > 0.5 * min(box.height, last.height)
                        and box.x0 - last.x1 < 1.2 * max(box.height, last.height)):
                    row.append(word)
                    break
            else:
                rows.append([word])
        result = []
        for row in rows:
            letters = "".join(w[1] for w in row)
            if len(_RTL.findall(letters)) > len(letters) / 2:
                row = row[::-1]
            box = pymupdf.Rect(row[0][0])
            for w in row[1:]:
                box |= w[0]
            result.append((box, " ".join(w[1] for w in row), max(w[2] for w in row)))
        return result

    def export_images(self, folder, pages, dpi, kind="png"):
        base = os.path.splitext(os.path.basename(self.path))[0]
        digits = len(str(self.doc.page_count))
        for n in pages:
            path = os.path.join(folder, f"{base}_{n + 1:0{digits}}.{kind}")
            pix = self.doc[n].get_pixmap(dpi=dpi, alpha=False)
            pix.save(path, output=kind, jpg_quality=90)
            yield path

    def export_text(self, path):
        text = "\n\n".join(self._page_text(n) for n in range(self.doc.page_count))

        def write(temp):
            with open(temp, "w", encoding="utf-8-sig") as f:
                f.write(text)
        save_safely(path, write)

    def _page_text(self, pno):
        texts = self.texts(pno)
        rows = []
        for e in sorted(texts, key=lambda e: e.data["origin"].y):
            if rows and abs(e.data["origin"].y - rows[-1][0].data["origin"].y) < 3:
                rows[-1].append(e)
            else:
                rows.append([e])
        lines = []
        for row in rows:
            letters = "".join(e.text for e in row)
            rtl = len(_RTL.findall(letters)) > len(letters) / 2
            row.sort(key=lambda e: -e.rect.x1 if rtl else e.rect.x0)
            lines.append("  ".join(e.text for e in row))
        return "\n".join(lines)
