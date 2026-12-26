import bisect
import math

import pymupdf
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QColorDialog, QComboBox, QDoubleSpinBox, QFrame, QGraphicsItem,
                               QGraphicsPixmapItem, QGraphicsScene, QGraphicsView, QHBoxLayout,
                               QPlainTextEdit, QPushButton, QToolButton, QVBoxLayout)

import theme
from inspector import style_toggle
from pdf_engine import FAMILIES, ORIGINAL_FONT, TextStyle, shape_items

ACCENT = QColor("#2563eb")
GUIDE = QColor("#e11d74")
AREA_TOOLS = {"cover", "redact", "highlight", "underline", "strikeout", "rect", "ellipse",
              "line", "arrow", "link", "field"}
KIND_HINT = {
    "text": "Double-click to edit this text. Drag to move it, Delete to remove it.",
    "image": "Drag to move this picture, pull a corner to resize it, double-click to replace it.",
    "shape": "Drag to move this shape, pull a corner to resize it, double-click to recolour it.",
    "field": "Double-click to fill in this form field. Drag to move it.",
    "annot": "Double-click a note to read or change it. Delete removes the mark.",
}


def _distance_to_segment(p, a, b):
    dx, dy = b.x - a.x, b.y - a.y
    length = dx * dx + dy * dy
    t = max(0, min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / length)) if length else 0
    return math.hypot(p.x - a.x - t * dx, p.y - a.y - t * dy)


def _near_outline(items, p, tolerance):
    for item in items:
        if item[0] == "l":
            points = item[1:3]
        elif item[0] == "c":
            a, b, c, d = item[1:5]
            points = [a * (1 - t) ** 3 + b * (3 * t * (1 - t) ** 2)
                      + c * (3 * t * t * (1 - t)) + d * t ** 3
                      for t in (i / 12 for i in range(13))]
        else:
            q = item[1].quad if item[0] == "re" else item[1]
            points = [q.ul, q.ur, q.lr, q.ll, q.ul]
        if any(_distance_to_segment(p, a, b) <= tolerance for a, b in zip(points, points[1:])):
            return True
    return False


class InlineEditor(QFrame):
    finished = Signal(bool)

    def __init__(self, parent, text, style, preview_family, zoom, allow_original,
                 wrap_width=None):
        super().__init__(parent)
        self.zoom, self.color, self.preview_family = zoom, style.color, preview_family
        self.wrap_width = wrap_width
        self.setObjectName("editor")
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.family = QComboBox()
        self.family.addItems(([ORIGINAL_FONT] if allow_original else []) + FAMILIES)
        self.family.setCurrentText(style.family)
        self.size_box = QDoubleSpinBox()
        self.size_box.setRange(1, 500)
        self.size_box.setDecimals(1)
        self.size_box.setValue(style.size)
        self.bold, self.italic = style_toggle("B", "Bold"), style_toggle("I", "Italic")
        self.bold.setChecked(style.bold)
        self.italic.setChecked(style.italic)
        self.color_button = QToolButton()
        self.color_button.setToolTip("Text colour")
        ok, cancel = QPushButton("Apply"), QPushButton("Cancel")
        ok.setObjectName("primary")

        self.box = QPlainTextEdit(text)
        if not wrap_width:
            self.box.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
            self.box.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.box.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.box.setToolTip("Enter to apply, Shift+Enter for a new line, Esc to cancel")
        self.box.installEventFilter(self)

        bar = QHBoxLayout()
        bar.setSpacing(4)
        for widget in (self.family, self.size_box, self.bold, self.italic, self.color_button,
                       ok, cancel):
            bar.addWidget(widget)
        bar.addStretch()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addLayout(bar)
        layout.addWidget(self.box)

        ok.clicked.connect(lambda: self.finished.emit(True))
        cancel.clicked.connect(lambda: self.finished.emit(False))
        self.color_button.clicked.connect(self._pick_color)
        self.family.currentTextChanged.connect(self._refresh)
        self.size_box.valueChanged.connect(self._refresh)
        self.bold.toggled.connect(self._refresh)
        self.italic.toggled.connect(self._refresh)
        self.box.textChanged.connect(self._refresh)
        self._refresh()
        self.box.selectAll()

    def text(self):
        return self.box.toPlainText()

    def style_value(self):
        return TextStyle(self.family.currentText(), self.size_box.value(), self.color,
                         self.bold.isChecked(), self.italic.isChecked())

    def _pick_color(self):
        color = QColorDialog.getColor(QColor.fromRgbF(*self.color), self, "Text colour")
        if color.isValid():
            self.color = color.getRgbF()[:3]
            self._refresh()

    def _refresh(self, *_):
        family = self.family.currentText()
        font = QFont(self.preview_family if family == ORIGINAL_FONT else family)
        font.setPixelSize(max(11, min(120, round(self.size_box.value() * self.zoom))))
        font.setBold(self.bold.isChecked())
        font.setItalic(self.italic.isChecked())
        self.box.setFont(font)
        text_color = QColor.fromRgbF(*self.color)
        paper = "#374151" if text_color.lightnessF() > 0.75 else "#ffffff"
        self.box.setStyleSheet(
            f"QPlainTextEdit{{background:{paper};color:{text_color.name()};"
            "border:1px solid #2563eb;border-radius:3px;}")
        self.color_button.setStyleSheet(theme.swatch_style(text_color.name()))
        metrics = self.box.fontMetrics()
        lines = self.text().split("\n")
        width = max(metrics.horizontalAdvance(line) for line in lines) + metrics.height() + 24
        limit = max(self.parentWidget().width() - 40, 200)
        rows = len(lines)
        if self.wrap_width:
            width = self.wrap_width + 24
            rows = sum(metrics.horizontalAdvance(line) // max(self.wrap_width - 10, 50) + 1
                       for line in lines) + 1
        self.box.setFixedSize(round(min(max(width, 160), limit)),
                              min(metrics.lineSpacing() * rows + 14, 400))
        self.adjustSize()

    def eventFilter(self, watched, event):
        if event.type() == event.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.finished.emit(False)
                return True
            if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                    and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                self.finished.emit(True)
                return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):
        event.accept()


def _cursor(tool):
    return {"select": Qt.CursorShape.ArrowCursor, "text": Qt.CursorShape.IBeamCursor,
            "hand": Qt.CursorShape.OpenHandCursor}.get(tool, Qt.CursorShape.CrossCursor)


class PageView(QGraphicsView):
    hint = Signal(str)
    edit_requested = Signal(object, object)
    move_requested = Signal(object, object)
    resize_requested = Signal(object, object)
    delete_requested = Signal(object)
    area_drawn = Signal(str, object, object)
    stroke_drawn = Signal(object)
    note_requested = Signal(object)
    menu_requested = Signal(object, object, object)
    zoom_requested = Signal(float)
    about_to_click = Signal()
    selection_changed = Signal()
    tool_left = Signal()

    def __init__(self):
        super().__init__()
        self._scene = QGraphicsScene()
        self.setScene(self._scene)
        self.setMouseTracking(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setBackgroundBrush(QColor(theme.CANVAS))
        self.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform
                            | QPainter.RenderHint.Antialiasing)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.pixmap_item = QGraphicsPixmapItem()
        self.pixmap_item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self._scene.addItem(self.pixmap_item)
        self.link_item = self._path_item(QColor("#3b82f6"), Qt.PenStyle.DotLine, 1)
        self.hover_item = self._path_item(ACCENT, Qt.PenStyle.DashLine)
        self.select_item = self._path_item(ACCENT, Qt.PenStyle.SolidLine)
        self.guide_item = self._path_item(GUIDE, Qt.PenStyle.SolidLine, 1)
        self.draft_item = self._path_item(ACCENT, Qt.PenStyle.SolidLine, 2)
        fill = QColor(ACCENT)
        fill.setAlpha(25)
        self.hover_item.setBrush(fill)
        self.handles = {}
        for x in (-1, 0, 1):
            for y in (-1, 0, 1):
                if x or y:
                    item = self._scene.addRect(QRectF(-4, -4, 8, 8), QPen(ACCENT, 1.5),
                                               QColor("white"))
                    item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
                    item.hide()
                    self.handles[x, y] = item
        self.elements, self.selection, self.overlay = [], [], None
        self.matrix = pymupdf.Matrix(1, 1)
        self.page_size = (0, 0)
        self.tool = "select"
        self._reset_drag()
        self._pan = None

    def _path_item(self, color, line, width=1.5):
        pen = QPen(color, width, line)
        pen.setCosmetic(True)
        return self._scene.addPath(QPainterPath(), pen)

    def _reset_drag(self):
        self._press = None
        self._mode = None
        self._offset = QPointF()
        self._handle = self._box = self._snap = None
        self._stroke = []
        self._keep = None

    @property
    def selected(self):
        return self.selection[0] if len(self.selection) == 1 else None

    def set_elements(self, elements, matrix, links=()):
        self.elements, self.matrix, self.selection = elements, matrix, []
        self._reset_drag()
        path = QPainterPath()
        for link in links:
            path.addRect(self.display_rect(link["rect"]))
        self.link_item.setPath(path)
        for item in (self.hover_item, self.guide_item, self.draft_item):
            item.setPath(QPainterPath())
        self._show_selection()

    def show_image(self, image, scale, zoom):
        self.pixmap_item.setPixmap(QPixmap.fromImage(image))
        self.pixmap_item.setScale(1 / scale)
        self.page_size = image.width() / scale, image.height() / scale
        self.setSceneRect(QRectF(0, 0, *self.page_size).adjusted(-20, -20, 20, 20))
        self.set_zoom(zoom)

    def set_zoom(self, zoom):
        if abs(self.transform().m11() - zoom) < 1e-9:
            return
        self.setTransformationAnchor(
            QGraphicsView.ViewportAnchor.AnchorUnderMouse if self.underMouse()
            else QGraphicsView.ViewportAnchor.AnchorViewCenter)
        factor = zoom / self.transform().m11()
        self.scale(factor, factor)

    def set_tool(self, tool, color=None, width=2):
        self.tool = tool
        self._reset_drag()
        self.select([])
        pen = QPen(QColor.fromRgbF(*color) if color else ACCENT, width)
        pen.setCosmetic(color is None)
        self.draft_item.setPen(pen)
        self.viewport().setCursor(_cursor(tool))

    def page_point(self, position):
        return self._to_page(self.mapToScene(position.toPoint()))

    def _to_page(self, p):
        return pymupdf.Point(p.x(), p.y()) * ~self.matrix

    def display_rect(self, rect):
        r = pymupdf.Rect(rect) * self.matrix
        return QRectF(r.x0, r.y0, r.width, r.height)

    def page_rect(self, r):
        return pymupdf.Rect(r.left(), r.top(), r.right(), r.bottom()) * ~self.matrix

    def to_page_offset(self, dx, dy):
        offset = self._to_page(QPointF(dx, dy)) - self._to_page(QPointF(0, 0))
        return offset.x, offset.y

    def visible_center(self):
        area = self.mapToScene(self.viewport().rect()).boundingRect()
        return area.intersected(QRectF(0, 0, *self.page_size)).center()

    def select(self, elements):
        self.selection = list(elements)
        self.hover_item.setPath(QPainterPath())
        self._show_selection()
        if self.selected:
            self.hint.emit(KIND_HINT[self.selected.kind])
        elif self.selection:
            self.hint.emit(f"{len(self.selection)} parts selected.")
        self.selection_changed.emit()

    def select_text_at(self, origin):
        def distance(e):
            start = e.data["origin"]
            return math.hypot(start.x - origin.x, start.y - origin.y)
        texts = [e for e in self.elements if e.kind == "text"]
        touching = [e for e in texts if origin in e.rect + (-1, -1, 1, 1)]
        best = min(touching or texts, key=distance, default=None)
        if best and (touching or distance(best) < 3):
            self.select([best])

    def select_places(self, places):
        found = []
        for kind, rect in places:
            for e in reversed(self.elements):
                if e.kind == kind and e not in found and all(
                        abs(a - b) < 1.5 for a, b in zip(e.rect, rect)):
                    found.append(e)
                    break
        self.select(found)

    def _union(self):
        box = QRectF()
        for i, e in enumerate(self.selection):
            r = self.display_rect(e.rect)
            box = r if not i else QRectF(
                QPointF(min(box.left(), r.left()), min(box.top(), r.top())),
                QPointF(max(box.right(), r.right()), max(box.bottom(), r.bottom())))
        return box

    def _show_selection(self, boxes=None):
        path = QPainterPath()
        boxes = boxes or [self.display_rect(e.rect) for e in self.selection]
        for box in boxes:
            path.addRect(box.adjusted(-1, -1, 1, 1))
        self.select_item.setPath(path)
        one = self.selected
        resizable = one is not None and one.kind in ("image", "shape", "field")
        for (x, y), item in self.handles.items():
            box = boxes[0] if boxes else QRectF()
            show = resizable and not (x and box.width() < 0.5) and not (y and box.height() < 0.5)
            item.setVisible(bool(show))
            if show:
                item.setPos(box.center().x() + x * box.width() / 2,
                            box.center().y() + y * box.height() / 2)

    def _handle_at(self, position):
        for key, item in self.handles.items():
            if item.isVisible():
                gap = self.mapFromScene(item.pos()) - position.toPoint()
                if abs(gap.x()) <= 7 and abs(gap.y()) <= 7:
                    return key
        return None

    def element_at(self, p):
        tolerance = 4 / max(self.transform().m11(), 0.1)
        best = {}
        for e in self.elements:
            r = e.rect
            pad = tolerance if e.kind == "shape" else 1
            if not (r.x0 - pad <= p.x <= r.x1 + pad and r.y0 - pad <= p.y <= r.y1 + pad):
                continue
            if e.kind == "shape" and not e.data["filled"] \
                    and not _near_outline(shape_items(e), p, tolerance):
                continue
            kind = "mark" if e.kind == "annot" and e.data["type"] not in (
                "Text", "FreeText", "Stamp") else e.kind
            size = r.width * r.height
            if kind not in best or size <= best[kind][0]:
                best[kind] = (size, e)
        for kind in ("annot", "field", "text", "mark", "image", "shape"):
            if kind in best:
                return best[kind][1]
        return None

    def mousePressEvent(self, event):
        self.about_to_click.emit()
        self.setFocus()
        left = event.button() == Qt.MouseButton.LeftButton
        if event.button() == Qt.MouseButton.MiddleButton or (left and self.tool == "hand"):
            self._pan = event.position()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if not left:
            return
        point = self.page_point(event.position())
        self._reset_drag()
        self._press = event.position()
        if self.tool == "text":
            self._press = None
            element = self.element_at(point)
            element = element if element and element.kind == "text" else None
            self.select([element] if element else [])
            self.edit_requested.emit(element, point)
        elif self.tool == "note":
            self._press = None
            self.note_requested.emit(point)
        elif self.tool == "pen":
            self._mode, self._stroke = "pen", [self.mapToScene(event.position().toPoint())]
        elif self.tool in AREA_TOOLS:
            self._mode = "area"
        else:
            self._press_select(event, point)

    def _press_select(self, event, point):
        self._handle = self._handle_at(event.position())
        if self._handle:
            self._mode, self._box = "resize", self._union()
            return
        element = self.element_at(point)
        adding = event.modifiers() & (Qt.KeyboardModifier.ShiftModifier
                                      | Qt.KeyboardModifier.ControlModifier)
        was_selected = element in self.selection
        self._mode = "band"
        if adding:
            if element:
                self.select([e for e in self.selection if e is not element] if was_selected
                            else self.selection + [element])
            return
        if was_selected:
            self._keep = element
        else:
            self.select([element] if element else [])
        if element and (was_selected or element.kind != "shape"):
            movable = all(e.kind != "annot" or e.data["type"] == "Text" for e in self.selection)
            self._mode = "move" if movable else None
            self._box = self._union()

    def mouseMoveEvent(self, event):
        if self._pan is not None:
            step = event.position() - self._pan
            self._pan = event.position()
            for bar, delta in ((self.horizontalScrollBar(), step.x()),
                               (self.verticalScrollBar(), step.y())):
                bar.setValue(bar.value() - round(delta))
            return
        if self._press is None:
            self._hover(event.position())
            return
        now = self.mapToScene(event.position().toPoint())
        start = self.mapToScene(self._press.toPoint())
        if self._mode == "pen":
            self._stroke.append(now)
            path = QPainterPath(self._stroke[0])
            for p in self._stroke[1:]:
                path.lineTo(p)
            self.draft_item.setPath(path)
            return
        if self._offset.isNull() and (event.position() - self._press).manhattanLength() < 6:
            return
        free = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        if self._mode == "move":
            self._offset = self._snapped(now - start, free)
            self._show_selection([self.display_rect(e.rect).translated(self._offset)
                                  for e in self.selection])
        elif self._mode == "resize":
            self._offset = now - start
            keep = self.selected.kind == "image" and not (
                event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self._show_selection([self._resized(self._offset, keep)])
        elif self._mode in ("band", "area"):
            self._offset = now - start
            self._draw_draft(start, now)

    def _hover(self, position):
        element = None
        if self.tool in ("select", "text"):
            handle = self._handle_at(position) if self.tool == "select" else None
            if self.tool == "select":
                shape = Qt.CursorShape.ArrowCursor
                if handle:
                    x, y = handle
                    shape = (Qt.CursorShape.SizeHorCursor if not y else
                             Qt.CursorShape.SizeVerCursor if not x else
                             Qt.CursorShape.SizeFDiagCursor if x == y else
                             Qt.CursorShape.SizeBDiagCursor)
                self.viewport().setCursor(shape)
            element = None if handle else self.element_at(self.page_point(position))
            if element and self.tool == "text" and element.kind != "text":
                element = None
        path = QPainterPath()
        if element is not None and element not in self.selection:
            path.addRect(self.display_rect(element.rect).adjusted(-1, -1, 1, 1))
        self.hover_item.setPath(path)

    def _draw_draft(self, start, now):
        path = QPainterPath()
        if self.tool in ("line", "arrow"):
            path.moveTo(start)
            path.lineTo(now)
            if self.tool == "arrow":
                angle = math.atan2(now.y() - start.y(), now.x() - start.x())
                size = max(8, self.draft_item.pen().widthF() * 4)
                for turn in (2.75, -2.75):
                    path.moveTo(now)
                    path.lineTo(now + QPointF(math.cos(angle + turn), math.sin(angle + turn)) * size)
        elif self.tool == "ellipse":
            path.addEllipse(QRectF(start, now).normalized())
        else:
            path.addRect(QRectF(start, now).normalized())
        self.draft_item.setPath(path)

    def _resized(self, offset, keep_ratio):
        box, (x, y) = QRectF(self._box), self._handle
        smallest = 4
        width = max(box.width() + x * offset.x(), smallest) if x else box.width()
        height = max(box.height() + y * offset.y(), smallest) if y else box.height()
        if keep_ratio and x and y and box.width() and box.height():
            factor = max(width / box.width(), height / box.height())
            width, height = box.width() * factor, box.height() * factor
        left = box.right() - width if x < 0 else box.left()
        top = box.bottom() - height if y < 0 else box.top()
        return QRectF(left, top, width, height)

    def _snapped(self, offset, free):
        self.guide_item.setPath(QPainterPath())
        if free:
            return offset
        if self._snap is None:
            others = [e for e in self.elements if e not in self.selection and (
                e.kind != "shape" or len(self.elements) < 3000)]
            w, h = self.page_size
            xs, ys = {0, w / 2, w}, {0, h / 2, h}
            for e in others:
                r = self.display_rect(e.rect)
                xs.update((r.left(), r.center().x(), r.right()))
                ys.update((r.top(), r.center().y(), r.bottom()))
            self._snap = sorted(xs), sorted(ys)
        moved = self._box.translated(offset)
        reach = 5 / self.transform().m11()
        path, shift = QPainterPath(), [0, 0]
        for axis, (marks, own) in enumerate(zip(self._snap, (
                (moved.left(), moved.center().x(), moved.right()),
                (moved.top(), moved.center().y(), moved.bottom())))):
            best = None
            for value in own:
                at = bisect.bisect(marks, value)
                for mark in marks[max(at - 1, 0):at + 1]:
                    if abs(mark - value) < reach and (best is None
                                                      or abs(mark - value) < abs(best[0])):
                        best = mark - value, mark
            if best:
                shift[axis], mark = best
                if axis == 0:
                    path.moveTo(mark, 0)
                    path.lineTo(mark, self.page_size[1])
                else:
                    path.moveTo(0, mark)
                    path.lineTo(self.page_size[0], mark)
        self.guide_item.setPath(path)
        return offset + QPointF(*shift)

    def mouseReleaseEvent(self, event):
        if self._pan is not None:
            self._pan = None
            self.viewport().setCursor(_cursor(self.tool))
            return
        if self._press is None or event.button() != Qt.MouseButton.LeftButton:
            return
        mode, offset, start = self._mode, self._offset, self.mapToScene(self._press.toPoint())
        handle, box, stroke, keep = self._handle, self._box, self._stroke, self._keep
        draft = self.draft_item.path().boundingRect()
        ratio = bool(self.selected and self.selected.kind == "image"
                     and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        final = self._resized(offset, ratio) if mode == "resize" else None
        self._reset_drag()
        self.guide_item.setPath(QPainterPath())
        self.draft_item.setPath(QPainterPath())
        if mode == "pen":
            if len(stroke) > 1:
                self.stroke_drawn.emit([self._to_page(p) for p in stroke])
        elif offset.isNull():
            if keep and len(self.selection) > 1:
                self.select([keep])
        elif mode == "move":
            self.move_requested.emit(list(self.selection),
                                     self.to_page_offset(offset.x(), offset.y()))
        elif mode == "resize" and handle and box != final:
            self.resize_requested.emit(self.selected, self.page_rect(final))
        elif mode == "band":
            area = self.page_rect(draft)
            self.select([e for e in self.elements
                         if area.x0 <= e.rect.x0 and area.y0 <= e.rect.y0
                         and e.rect.x1 <= area.x1 and e.rect.y1 <= area.y1])
        elif mode == "area":
            self.area_drawn.emit(self.tool, self._to_page(start), self._to_page(start + offset))

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.tool != "select":
            self.mousePressEvent(event)
            return
        self._reset_drag()
        point = self.page_point(event.position())
        element = self.element_at(point)
        self.select([element] if element else [])
        self.edit_requested.emit(element, point)

    def contextMenuEvent(self, event):
        point = self.page_point(QPointF(event.pos()))
        element = self.element_at(point)
        if self.tool != "select":
            self.tool_left.emit()
        if element not in self.selection:
            self.select([element] if element else [])
        self.menu_requested.emit(element, point, event.globalPos())

    def keyPressEvent(self, event):
        key = event.key()
        arrows = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                  Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.selection:
            self.delete_requested.emit(list(self.selection))
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_F2) and self.selected:
            self.edit_requested.emit(self.selected, self.selected.rect.tl)
        elif key == Qt.Key.Key_Escape:
            self.select([])
            self.tool_left.emit()
        elif key in arrows and self.selection:
            step = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            x, y = arrows[key]
            self.move_requested.emit(list(self.selection), self.to_page_offset(x * step, y * step))
        else:
            super().keyPressEvent(event)

    def leaveEvent(self, event):
        self.hover_item.setPath(QPainterPath())

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_requested.emit(1.15 if event.angleDelta().y() > 0 else 1 / 1.15)
        else:
            super().wheelEvent(event)

    def attach(self, widget, scene_rect):
        self.overlay = (widget, scene_rect)
        self._place_overlay()
        widget.show()

    def detach(self):
        self.overlay = None

    def _place_overlay(self):
        if not self.overlay:
            return
        widget, rect = self.overlay
        spot = self.mapFromScene(rect.topLeft())
        x = spot.x() - widget.box.x() - 4
        y = spot.y() - widget.box.y() - 4
        area = self.viewport().rect()
        widget.move(max(4, min(x, area.width() - widget.width() - 4)),
                    max(4, min(y, area.height() - widget.height() - 4)))

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        self._place_overlay()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_overlay()
