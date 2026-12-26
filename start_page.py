import os

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout,
                               QWidget)

import theme

PREVIEW = QSize(124, 160)


def _named(text, name):
    label = QLabel(text)
    label.setObjectName(name)
    return label


def _preview_icon(image=None):
    scale = 2
    canvas = QPixmap(PREVIEW * scale)
    canvas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(canvas)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing
                           | QPainter.RenderHint.SmoothPixmapTransform)
    if image is None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.RAISED))
        painter.drawRoundedRect(QRectF(canvas.rect()), 8, 8)
        side = 88
        theme.icon("page", theme.MUTED).paint(
            painter, (canvas.width() - side) // 2, (canvas.height() - side) // 2, side, side)
    else:
        size = image.size().scaled(canvas.size(), Qt.AspectRatioMode.KeepAspectRatio)
        painter.drawImage(QRectF((canvas.width() - size.width()) / 2,
                                 canvas.height() - size.height(),
                                 size.width(), size.height()), image)
    painter.end()
    return QIcon(canvas)


class RecentCard(QToolButton):
    def __init__(self, path):
        super().__init__()
        self.path = path
        self.setObjectName("recentcard")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.setIconSize(PREVIEW)
        self.setIcon(_preview_icon())
        self.setFixedSize(156, 224)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(path)
        folder = os.path.basename(os.path.dirname(path)) or os.path.dirname(path)
        self.setText("\n".join(
            self.fontMetrics().elidedText(line, Qt.TextElideMode.ElideMiddle, 132)
            .replace("&", "&&") for line in (os.path.basename(path), folder)))

    def set_preview(self, image):
        self.setIcon(_preview_icon(image))


class DropArea(QFrame):
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("droparea")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        layout = QVBoxLayout(self)
        layout.setSpacing(6)
        picture = QLabel()
        picture.setPixmap(theme.icon("drop", theme.ACCENT).pixmap(QSize(46, 46)))
        self.text = _named("Drop a PDF here", "droptitle")
        self.text.setMinimumWidth(260)
        self.text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        opener = QPushButton(theme.icon("open", "#ffffff"), "Open PDF…")
        opener.setObjectName("primary")
        opener.setMinimumSize(170, 40)
        opener.clicked.connect(self.clicked)
        layout.addStretch()
        for widget, space in ((picture, 2), (self.text, 0),
                              (_named("or choose one from your computer", "muted"), 10),
                              (opener, 0)):
            layout.addWidget(widget, alignment=Qt.AlignmentFlag.AlignCenter)
            layout.addSpacing(space)
        layout.addStretch()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
                event.position().toPoint()):
            self.clicked.emit()

    def set_active(self, active):
        self.text.setText("Let go to open it" if active else "Drop a PDF here")
        self.setProperty("active", active)
        self.style().unpolish(self)
        self.style().polish(self)


class StartPage(QWidget):
    open_requested = Signal()
    file_chosen = Signal(str)
    clear_requested = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("welcome")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        content = QWidget()
        content.setFixedWidth(836)
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)

        logo = QLabel()
        logo.setPixmap(theme.app_icon().pixmap(QSize(60, 60)))
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(_named("PDF Editor", "title"))
        names.addWidget(_named("Double-click any part of a page to change it.", "muted"))
        header = QHBoxLayout()
        header.setSpacing(16)
        header.addWidget(logo)
        header.addLayout(names)
        header.addStretch()
        column.addLayout(header)
        column.addSpacing(22)

        self.drop_area = DropArea()
        self.drop_area.clicked.connect(self.open_requested)
        column.addWidget(self.drop_area)

        self.recent = QWidget()
        recent = QVBoxLayout(self.recent)
        recent.setContentsMargins(0, 22, 0, 0)
        recent.setSpacing(8)
        clear = QPushButton("Clear list")
        clear.setObjectName("quiet")
        clear.setCursor(Qt.CursorShape.PointingHandCursor)
        clear.clicked.connect(self.clear_requested)
        top = QHBoxLayout()
        top.addWidget(_named("Recent files", "heading"))
        top.addStretch()
        top.addWidget(clear)
        recent.addLayout(top)
        self.row = QHBoxLayout()
        self.row.setSpacing(14)
        recent.addLayout(self.row)
        column.addWidget(self.recent)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.addStretch(1)
        outer.addWidget(content, 0, Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(1)
        self.cards = []

    def set_files(self, paths):
        while self.row.count():
            item = self.row.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.cards = [RecentCard(path) for path in paths]
        for card in self.cards:
            card.clicked.connect(lambda _=False, p=card.path: self.file_chosen.emit(p))
            self.row.addWidget(card)
        self.row.addStretch()
        self.recent.setVisible(bool(self.cards))
        self.drop_area.setFixedHeight(200 if self.cards else 300)

    def set_preview(self, path, image):
        for card in self.cards:
            if card.path == path:
                card.set_preview(image)
