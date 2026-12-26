from dataclasses import replace

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QPushButton, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

import theme
from pdf_engine import FAMILIES, ORIGINAL_FONT


def label(text="", name=None, wrap=False):
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)
    if name:
        result.setObjectName(name)
    result.setWordWrap(wrap)
    return result


def button(text, icon, slot, name=None):
    result = QPushButton(theme.icon(icon), text)
    result.setIconSize(QSize(16, 16))
    if name:
        result.setObjectName(name)
    result.clicked.connect(lambda: slot())
    return result


def style_toggle(text, tip):
    result = QToolButton()
    result.setObjectName("style")
    result.setText(text)
    result.setToolTip(tip)
    result.setCheckable(True)
    font = result.font()
    font.setBold(text == "B")
    font.setItalic(text == "I")
    result.setFont(font)
    return result


def _hex(color):
    return QColor.fromRgbF(*color).name()


class Inspector(QWidget):
    style_changed = Signal(object)
    position_changed = Signal(float, float)
    color_requested = Signal(str)
    edit_requested = Signal()
    delete_requested = Signal()
    paragraph_requested = Signal()
    duplicate_requested = Signal()
    tool_changed = Signal(object)

    def __init__(self):
        super().__init__()
        self.setObjectName("inspector")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setMinimumWidth(230)
        self.element, self._loading = None, False
        self.title = label("Document", "heading")
        self.stack = QStackedWidget()
        self.pages = {}
        for name in ("document", "text", "image", "shape", "field", "annot", "several",
                     "tool"):
            page = QWidget()
            layout = QVBoxLayout(page)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(12)
            getattr(self, f"_build_{name}")(layout)
            layout.addStretch()
            self.pages[name] = page
            self.stack.addWidget(page)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(12)
        outer.addWidget(self.title)
        line = QFrame()
        line.setObjectName("line")
        line.setFixedHeight(1)
        outer.addWidget(line)
        outer.addWidget(self.stack)

    @staticmethod
    def _form(layout):
        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(9)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(form)
        return form

    @staticmethod
    def _row(form, name, *widgets):
        row = QHBoxLayout()
        row.setSpacing(6)
        for w in widgets:
            row.addWidget(w)
        row.addStretch()
        caption = label(name, "muted")
        form.addRow(caption, row)
        return caption

    def _spin(self, low, high, slot):
        spin = QDoubleSpinBox()
        spin.setRange(low, high)
        spin.setDecimals(1)
        spin.setKeyboardTracking(False)
        spin.valueChanged.connect(slot)
        spin.installEventFilter(self)
        return spin

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.ShortcutOverride and (
                event.matches(QKeySequence.StandardKey.Undo)
                or event.matches(QKeySequence.StandardKey.Redo)):
            event.ignore()
            return True
        return super().eventFilter(watched, event)

    def _build_document(self, layout):
        form = self._form(layout)
        self.doc_pages, self.doc_size = label(), label()
        self._row(form, "Pages", self.doc_pages)
        self._row(form, "Page size", self.doc_size)
        layout.addSpacing(6)
        layout.addWidget(label(
            "Select something on the page to see its properties. "
            "Double-click it to edit it directly. "
            "Hold Shift, or drag over an area, to select several parts.", "muted", True))

    def _build_text(self, layout):
        self.text_preview = label("", "preview", True)
        self.text_preview.setMaximumHeight(110)
        layout.addWidget(self.text_preview)
        layout.addWidget(button("Edit text", "edit", self.edit_requested.emit, "primary"))
        layout.addWidget(button("Edit whole paragraph", "text", self.paragraph_requested.emit))
        form = self._form(layout)
        self.family = QComboBox()
        self.family.addItems([ORIGINAL_FONT] + FAMILIES)
        self.family.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.family.setMinimumContentsLength(14)
        self.size_box = self._spin(1, 500, self._emit_style)
        self.bold, self.italic = style_toggle("B", "Bold"), style_toggle("I", "Italic")
        self.text_color = QToolButton()
        self.text_color.setToolTip("Text colour")
        self.x_box = self._spin(-9999, 9999, self._emit_position)
        self.y_box = self._spin(-9999, 9999, self._emit_position)
        self._row(form, "Font", self.family)
        self._row(form, "Size", self.size_box)
        self._row(form, "Style", self.bold, self.italic, self.text_color)
        self._row(form, "Left", self.x_box)
        self._row(form, "Top", self.y_box)
        self.font_name = label("", "muted", True)
        layout.addWidget(self.font_name)
        layout.addWidget(button("Delete", "trash", self.delete_requested.emit, "danger"))
        self.family.currentTextChanged.connect(self._emit_style)
        self.bold.toggled.connect(self._emit_style)
        self.italic.toggled.connect(self._emit_style)
        self.text_color.clicked.connect(self._pick_text_color)

    def _build_image(self, layout):
        form = self._form(layout)
        self.image_size = label()
        self._row(form, "Size", self.image_size)
        layout.addWidget(button("Replace picture…", "image", self.edit_requested.emit, "primary"))
        layout.addWidget(button("Delete", "trash", self.delete_requested.emit, "danger"))

    def _build_shape(self, layout):
        form = self._form(layout)
        self.shape_size = label()
        self._row(form, "Size", self.shape_size)
        self.swatches = {}
        for part, name in (("fill", "Fill"), ("stroke", "Outline")):
            swatch = QToolButton()
            swatch.setToolTip("Change colour")
            swatch.clicked.connect(lambda _=False, p=part: self.color_requested.emit(p))
            self.swatches[part] = (self._row(form, name, swatch), swatch)
        layout.addWidget(button("Delete", "trash", self.delete_requested.emit, "danger"))

    def _build_field(self, layout):
        form = self._form(layout)
        self.field_value = label("", wrap=True)
        self._row(form, "Value", self.field_value)
        self.field_name = label("", "muted", True)
        layout.addWidget(self.field_name)
        layout.addWidget(button("Change value…", "edit", self.edit_requested.emit, "primary"))
        layout.addWidget(button("Delete field", "trash", self.delete_requested.emit, "danger"))

    def _build_annot(self, layout):
        self.annot_text = label("", "preview", True)
        layout.addWidget(self.annot_text)
        self.annot_edit = button("Edit note…", "edit", self.edit_requested.emit, "primary")
        layout.addWidget(self.annot_edit)
        layout.addWidget(button("Delete", "trash", self.delete_requested.emit, "danger"))

    def _build_several(self, layout):
        self.several_text = label("", "muted", True)
        layout.addWidget(self.several_text)
        self.several_join = button("Edit as one paragraph", "text",
                                   self.paragraph_requested.emit, "primary")
        layout.addWidget(self.several_join)
        layout.addWidget(button("Duplicate", "duplicate", self.duplicate_requested.emit))
        layout.addWidget(button("Delete all", "trash", self.delete_requested.emit, "danger"))

    def _build_tool(self, layout):
        self.tool_hint = label("", "muted", True)
        form = self._form(layout)
        self.tool_color = QToolButton()
        self.tool_color.setToolTip("Colour")
        self.tool_color.clicked.connect(lambda: self._pick_tool_color("color"))
        self.tool_width = self._spin(0.2, 60, self._emit_tool)
        self.tool_fill = QCheckBox("Fill")
        self.tool_fill.toggled.connect(self._emit_tool)
        self.tool_fill_color = QToolButton()
        self.tool_fill_color.setToolTip("Fill colour")
        self.tool_fill_color.clicked.connect(lambda: self._pick_tool_color("fill_color"))
        self._row(form, "Colour", self.tool_color)
        self.tool_rows = {
            "width": (self._row(form, "Width", self.tool_width), self.tool_width),
            "filled": (self._row(form, "Inside", self.tool_fill, self.tool_fill_color),
                       self.tool_fill, self.tool_fill_color)}
        layout.addWidget(self.tool_hint)

    def set_document(self, pages, width, height):
        self.doc_pages.setText(str(pages))
        self.doc_size.setText(self._mm(width, height))

    @staticmethod
    def _mm(width, height):
        return f"{width * 25.4 / 72:.0f} × {height * 25.4 / 72:.0f} mm"

    def show_tool(self, title, settings, hint):
        self.element, self._loading, self.settings = None, True, dict(settings)
        self.title.setText(title)
        self.tool_hint.setText(hint)
        for name, widgets in self.tool_rows.items():
            for widget in widgets:
                widget.setVisible(name in settings)
        self.tool_width.setValue(settings.get("width", 1))
        self.tool_fill.setChecked(settings.get("filled", False))
        self._show_tool_colors()
        self.stack.setCurrentWidget(self.pages["tool"])
        self._loading = False

    def _show_tool_colors(self):
        self.tool_color.setStyleSheet(theme.swatch_style(_hex(self.settings["color"])))
        self.tool_fill_color.setStyleSheet(
            theme.swatch_style(_hex(self.settings.get("fill_color", (1, 1, 1)))))

    def _pick_tool_color(self, name):
        color = QColorDialog.getColor(QColor.fromRgbF(*self.settings[name]), self, "Colour")
        if color.isValid():
            self.settings[name] = color.getRgbF()[:3]
            self._show_tool_colors()
            self._emit_tool()

    def _emit_tool(self, *_):
        if self._loading:
            return
        if "width" in self.settings:
            self.settings["width"] = self.tool_width.value()
        if "filled" in self.settings:
            self.settings["filled"] = self.tool_fill.isChecked()
        self.tool_changed.emit(dict(self.settings))

    def show_several(self, elements):
        self.element = None
        self.title.setText(f"{len(elements)} parts")
        names = {"text": "text", "image": "picture", "shape": "shape", "field": "form field",
                 "annot": "comment"}
        counts = {}
        for e in elements:
            counts[names[e.kind]] = counts.get(names[e.kind], 0) + 1
        self.several_text.setText(
            "Selected: " + ", ".join(f"{n} × {name}" for name, n in counts.items())
            + ". Drag any of them to move them together.")
        self.several_join.setVisible(set(counts) == {"text"})
        self.stack.setCurrentWidget(self.pages["several"])

    def show_element(self, element, place=None):
        self.element, self._loading = element, True
        kind = element.kind if element else "document"
        self.title.setText({"document": "Document", "text": "Text", "image": "Picture",
                            "shape": "Shape", "field": "Form field",
                            "annot": "Comment"}[kind])
        if kind == "text":
            s = element.style
            self.text_preview.setText(element.text)
            self.family.setCurrentText(s.family)
            self.size_box.setValue(s.size)
            self.bold.setChecked(s.bold)
            self.italic.setChecked(s.italic)
            self.text_color.setStyleSheet(theme.swatch_style(_hex(s.color)))
            self.x_box.setValue(place.x())
            self.y_box.setValue(place.y())
            self.font_name.setText(f"Font in the PDF: {element.data['font']}")
        elif kind == "image":
            self.image_size.setText(self._mm(place.width(), place.height()))
        elif kind == "shape":
            self.shape_size.setText(self._mm(place.width(), place.height()))
            for part, used in (("fill", "filled"), ("stroke", "stroked")):
                for widget in self.swatches[part]:
                    widget.setVisible(element.data[used])
                self.swatches[part][1].setStyleSheet(
                    theme.swatch_style(_hex(element.data[part] or (0, 0, 0))))
        elif kind == "field":
            self.field_value.setText(element.text or "(empty)")
            self.field_name.setText(element.data["name"])
        elif kind == "annot":
            is_note = element.data["type"] == "Text"
            names = {"Text": "Note", "Ink": "Pen drawing", "StrikeOut": "Strikeout",
                     "FreeText": "Text comment"}
            self.title.setText(names.get(element.data["type"], element.data["type"]))
            self.annot_text.setText(element.text)
            self.annot_text.setVisible(bool(element.text))
            self.annot_edit.setVisible(is_note)
        self.stack.setCurrentWidget(self.pages[kind])
        self._loading = False

    def _emit_style(self, *_, **changes):
        if self._loading or not self.element or self.element.kind != "text":
            return
        old = self.element.style
        size = self.size_box.value()
        style = replace(
            old, family=self.family.currentText(),
            size=old.size if abs(size - old.size) < 0.06 else size,
            bold=self.bold.isChecked(), italic=self.italic.isChecked(), **changes)
        if style != old:
            self.style_changed.emit(style)

    def _pick_text_color(self):
        color = QColorDialog.getColor(QColor.fromRgbF(*self.element.style.color), self,
                                      "Text colour")
        if color.isValid():
            self._emit_style(color=color.getRgbF()[:3])

    def _emit_position(self, *_):
        if not self._loading and self.element and self.element.kind == "text":
            self.position_changed.emit(self.x_box.value(), self.y_box.value())
