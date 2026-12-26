import re

from PySide6.QtCore import QPointF, QRect, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
    QPushButton, QRadioButton, QSlider, QSpinBox, QToolButton, QVBoxLayout, QWidget)

import theme
from pdf_engine import FAMILIES, TextStyle

VERSION = "1.0.2"
DEVELOPER = "Reza Afrasyabi"
WEBSITE = "https://rezaafrasyabi.com"
PICTURES = "Pictures (*.png *.jpg *.jpeg *.bmp *.gif *.webp)"


def parse_pages(text, count):
    if not text.strip():
        return list(range(count))
    pages = []
    for part in re.split(r"[,;]", text):
        match = re.fullmatch(r"\s*(\d+)\s*(?:[-–]\s*(\d+)\s*)?", part)
        if not match:
            raise ValueError(f"“{part.strip()}” is not a page or a range such as 2-5.")
        first, last = int(match[1]), int(match[2] or match[1])
        if not 1 <= first <= last <= count:
            raise ValueError(f"“{part.strip()}” is outside pages 1 to {count}.")
        pages += [n for n in range(first - 1, last) if n not in pages]
    return pages


class Swatch(QToolButton):
    changed = Signal()

    def __init__(self, color=(0, 0, 0), tip="Colour"):
        super().__init__()
        self.setToolTip(tip)
        self.set_color(color)
        self.clicked.connect(self._pick)

    def set_color(self, color):
        self.color = tuple(color)
        self.setStyleSheet(theme.swatch_style(QColor.fromRgbF(*color).name()))

    def _pick(self):
        color = QColorDialog.getColor(QColor.fromRgbF(*self.color), self, "Choose a colour")
        if color.isValid():
            self.set_color(color.getRgbF()[:3])
            self.changed.emit()


class FormDialog(QDialog):
    def __init__(self, parent, title, ok="OK"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(430)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(16)
        self.form = QFormLayout()
        self.form.setHorizontalSpacing(16)
        self.form.setVerticalSpacing(11)
        layout.addLayout(self.form)
        buttons = QDialogButtonBox()
        accept = buttons.addButton(ok, QDialogButtonBox.ButtonRole.AcceptRole)
        accept.setObjectName("primary")
        buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def check(self):
        return None

    def _accept(self):
        problem = self.check()
        if problem:
            QMessageBox.warning(self, self.windowTitle(), problem)
        else:
            self.accept()

    def hint(self, text):
        label = QLabel(text)
        label.setObjectName("muted")
        label.setWordWrap(True)
        self.form.addRow(label)


class PagesDialog(FormDialog):
    def __init__(self, parent, title, count, ok="OK"):
        super().__init__(parent, title, ok)
        self.count, self.pages = count, []
        self.range_box = QLineEdit()
        self.range_box.setPlaceholderText(f"All {count} pages, or for example 1-3, 5")

    def check(self):
        try:
            self.pages = parse_pages(self.range_box.text(), self.count)
        except ValueError as exc:
            return str(exc)
        return None


class ExportDialog(PagesDialog):
    QUALITY = {"Keep original quality": None, "Good quality (200 dpi)": 200,
               "Smaller file (150 dpi)": 150, "Smallest file (96 dpi)": 96}

    def __init__(self, parent, count):
        super().__init__(parent, "Export with options", count, "Export…")
        self.quality = QComboBox()
        self.quality.addItems(list(self.QUALITY))
        self.password, self.repeat = QLineEdit(), QLineEdit()
        for box in (self.password, self.repeat):
            box.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("No password")
        self.form.addRow("Pages", self.range_box)
        self.form.addRow("Pictures", self.quality)
        self.form.addRow("Password", self.password)
        self.form.addRow("Repeat password", self.repeat)
        self.hint("With a password, the file is encrypted (AES-256) and can't be opened "
                  "without it. A forgotten password can't be recovered.")

    def check(self):
        if self.password.text() != self.repeat.text():
            return "The two passwords are not the same."
        return super().check()

    def options(self):
        everything = self.pages == list(range(self.count))
        return {"password": self.password.text() or None,
                "compress": self.QUALITY[self.quality.currentText()],
                "pages": None if everything else self.pages}


class ImagesDialog(PagesDialog):
    def __init__(self, parent, count):
        super().__init__(parent, "Export pages as pictures", count, "Choose folder…")
        self.kind = QComboBox()
        self.kind.addItems(["PNG", "JPG"])
        self.dpi = QSpinBox()
        self.dpi.setRange(36, 600)
        self.dpi.setValue(150)
        self.dpi.setSuffix(" dpi")
        self.form.addRow("Pages", self.range_box)
        self.form.addRow("Format", self.kind)
        self.form.addRow("Resolution", self.dpi)


class WatermarkDialog(PagesDialog):
    def __init__(self, parent, count):
        super().__init__(parent, "Add watermark", count, "Add")
        self.text = QLineEdit("CONFIDENTIAL")
        self.text.selectAll()
        self.size = QSpinBox()
        self.size.setRange(6, 300)
        self.size.setValue(64)
        self.color = Swatch((0.5, 0.5, 0.5))
        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(5, 100)
        self.opacity.setValue(25)
        self.angle = QComboBox()
        self.angle.addItems(["Diagonal", "Horizontal"])
        for name, widget in (("Text", self.text), ("Size", self.size), ("Colour", self.color),
                             ("Strength", self.opacity), ("Direction", self.angle),
                             ("Pages", self.range_box)):
            self.form.addRow(name, widget)

    def check(self):
        return super().check() if self.text.text().strip() else "Type the text of the watermark."

    def style(self):
        return TextStyle(FAMILIES[0], self.size.value(), self.color.color, bold=True)


class HeaderFooterDialog(FormDialog):
    def __init__(self, parent, count):
        super().__init__(parent, "Page numbers, header and footer", "Add")
        grid = QGridLayout()
        grid.setSpacing(8)
        self.boxes = {}
        for column, side in enumerate(("left", "center", "right"), 1):
            caption = QLabel({"left": "Left", "center": "Middle", "right": "Right"}[side])
            caption.setObjectName("muted")
            grid.addWidget(caption, 0, column)
            for row, edge in enumerate(("top", "bottom"), 1):
                self.boxes[edge, side] = box = QLineEdit()
                grid.addWidget(box, row, column)
        grid.addWidget(QLabel("Header"), 1, 0)
        grid.addWidget(QLabel("Footer"), 2, 0)
        self.boxes["bottom", "center"].setText("{page} / {pages}")
        self.form.addRow(grid)
        self.hint("{page} becomes the page number, {pages} the number of pages, {date} today's "
                  "date and {file} the file name.")
        self.size = QSpinBox()
        self.size.setRange(5, 40)
        self.size.setValue(10)
        self.color = Swatch((0.25, 0.25, 0.25))
        self.first = QSpinBox()
        self.first.setRange(1, count)
        self.start = QSpinBox()
        self.start.setRange(0, 99999)
        self.start.setValue(1)
        for name, widget in (("Size", self.size), ("Colour", self.color),
                             ("Begin on page", self.first), ("First number", self.start)):
            self.form.addRow(name, widget)

    def texts(self):
        return {place: box.text() for place, box in self.boxes.items() if box.text().strip()}

    def check(self):
        return None if self.texts() else "Fill in at least one of the six places."

    def style(self):
        return TextStyle(FAMILIES[0], self.size.value(), self.color.color)


class LinkDialog(FormDialog):
    def __init__(self, parent, count):
        super().__init__(parent, "Add link", "Add")
        self.web, self.inside = QRadioButton("Web or e-mail address"), QRadioButton("Page")
        self.web.setChecked(True)
        self.address = QLineEdit()
        self.address.setPlaceholderText("example.com")
        self.page = QSpinBox()
        self.page.setRange(1, count)
        self.page.valueChanged.connect(lambda: self.inside.setChecked(True))
        self.form.addRow(self.web, self.address)
        self.form.addRow(self.inside, self.page)

    def target(self):
        return self.address.text().strip() if self.web.isChecked() else self.page.value()

    def check(self):
        return None if self.target() else "Type the address to open."


class FieldDialog(FormDialog):
    def __init__(self, parent):
        super().__init__(parent, "Add form field", "Add")
        self.kind = QComboBox()
        self.kind.addItems(["Text", "Checkbox", "Dropdown list"])
        self.name = QLineEdit()
        self.name.setPlaceholderText("For example: First name")
        self.choices = QPlainTextEdit()
        self.choices.setPlaceholderText("One choice per line")
        self.choices.setFixedHeight(90)
        self.form.addRow("Kind", self.kind)
        self.form.addRow("Name", self.name)
        self.form.addRow("Choices", self.choices)
        self.kind.currentTextChanged.connect(self._show)
        self._show(self.kind.currentText())

    def _show(self, kind):
        self.form.setRowVisible(self.choices, kind == "Dropdown list")
        self.adjustSize()

    def values(self):
        lines = [l.strip() for l in self.choices.toPlainText().split("\n") if l.strip()]
        return self.kind.currentText(), self.name.text().strip(), lines

    def check(self):
        kind, _, choices = self.values()
        return "Type at least one choice." if kind == "Dropdown list" and not choices else None


class SignaturePad(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(520, 200)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.strokes, self.picture = [], None

    def clear(self):
        self.strokes, self.picture = [], None
        self.update()

    def mousePressEvent(self, event):
        self.picture = None
        self.strokes.append([event.position()])
        self.update()

    def mouseMoveEvent(self, event):
        if self.strokes and event.buttons() & Qt.MouseButton.LeftButton:
            self.strokes[-1].append(event.position())
            self.update()

    def _draw(self, painter):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#14213d"), 2.6, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        for points in self.strokes:
            if len(points) == 1:
                painter.drawPoint(points[0])
                continue
            path = QPainterPath(points[0])
            for a, b in zip(points[1:], points[2:]):
                path.quadTo(a, QPointF((a.x() + b.x()) / 2, (a.y() + b.y()) / 2))
            path.lineTo(points[-1])
            painter.drawPath(path)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("white"))
        if self.picture:
            size = self.picture.size().scaled(self.size() - QSize(20, 20),
                                              Qt.AspectRatioMode.KeepAspectRatio)
            painter.drawImage(QRect((self.width() - size.width()) // 2,
                                    (self.height() - size.height()) // 2,
                                    size.width(), size.height()), self.picture)
        else:
            painter.setPen(QColor("#c5cad3"))
            painter.drawLine(30, 150, self.width() - 30, 150)
            self._draw(painter)
        painter.end()

    def image(self):
        if self.picture:
            return self.picture
        if not self.strokes:
            return None
        image = QImage(self.size() * 4, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.scale(4, 4)
        self._draw(painter)
        painter.end()
        points = [p for s in self.strokes for p in s]
        left, right = min(p.x() for p in points) - 4, max(p.x() for p in points) + 4
        top, bottom = min(p.y() for p in points) - 4, max(p.y() for p in points) + 4
        area = QRect(round(left * 4), round(top * 4), round((right - left) * 4),
                     round((bottom - top) * 4))
        return image.copy(area.intersected(image.rect()))


class SignatureDialog(FormDialog):
    def __init__(self, parent):
        super().__init__(parent, "Signature", "Use signature")
        self.pad = SignaturePad()
        self.form.addRow(self.pad)
        clear, load = QPushButton("Clear"), QPushButton("Use a picture…")
        clear.clicked.connect(self.pad.clear)
        load.clicked.connect(self._load)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(clear)
        row.addWidget(load)
        row.addStretch()
        self.form.addRow(row)
        self.remember = QCheckBox("Remember it on this computer")
        self.form.addRow(self.remember)
        self.hint("Draw with the mouse, a pen or your finger. This places a picture of your "
                  "signature; it is not a certified digital signature.")

    def _load(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a picture", "", PICTURES)
        if path:
            image = QImage(path)
            if image.isNull():
                QMessageBox.warning(self, "Signature", "The picture could not be read.")
            else:
                self.pad.clear()
                self.pad.picture = image

    def check(self):
        return None if self.pad.image() else "Draw your signature first."


class AboutDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("About PDF Editor")
        self.setFixedWidth(360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 28, 28, 22)
        layout.setSpacing(8)
        picture = QLabel()
        picture.setPixmap(theme.app_icon().pixmap(QSize(88, 88)))
        name, version = QLabel("PDF Editor"), QLabel(f"Version v{VERSION}")
        name.setObjectName("title")
        version.setObjectName("muted")
        developer = QLabel(f"Developed by {DEVELOPER}")
        self.website = QPushButton(WEBSITE.removeprefix("https://"))
        self.website.setObjectName("link")
        self.website.setToolTip(WEBSITE)
        self.website.setCursor(Qt.CursorShape.PointingHandCursor)
        self.website.setAutoDefault(False)
        self.website.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(WEBSITE)))
        close = QPushButton("Close")
        close.setDefault(True)
        close.clicked.connect(self.accept)
        for widget, space in ((picture, 6), (name, 0), (version, 12), (developer, 0),
                              (self.website, 14), (close, 0)):
            layout.addWidget(widget, alignment=Qt.AlignmentFlag.AlignCenter)
            layout.addSpacing(space)


class FindBar(QWidget):
    search = Signal()
    step = Signal(int)
    replace_one = Signal()
    replace_all = Signal()
    closed = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("findbar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.term, self.new = QLineEdit(), QLineEdit()
        self.term.setPlaceholderText("Find in all pages")
        self.new.setPlaceholderText("Replace with")
        self.match_case = QCheckBox("Match case")
        self.status = QLabel("")
        self.status.setObjectName("muted")
        self.status.setMinimumWidth(80)
        back, forward = self._tool("previous", "Previous"), self._tool("next", "Next  (Enter)")
        one, every = QPushButton("Replace"), QPushButton("Replace all")
        close = self._tool("close", "Close  (Esc)")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 7, 8, 7)
        row.setSpacing(8)
        for widget in (self.term, back, forward, self.status, self.match_case, self.new, one, every):
            row.addWidget(widget)
        row.addStretch()
        row.addWidget(close)
        self.term.textChanged.connect(self.search)
        self.match_case.toggled.connect(self.search)
        self.term.returnPressed.connect(lambda: self.step.emit(1))
        back.clicked.connect(lambda: self.step.emit(-1))
        forward.clicked.connect(lambda: self.step.emit(1))
        one.clicked.connect(self.replace_one)
        every.clicked.connect(self.replace_all)
        close.clicked.connect(self.closed)

    @staticmethod
    def _tool(icon, tip):
        button = QToolButton()
        button.setIcon(theme.icon(icon))
        button.setToolTip(tip)
        return button

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.closed.emit()
        else:
            super().keyPressEvent(event)
