import os

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

CANVAS = "#17181b"
PANEL = "#212327"
RAISED = "#2c2f35"
BORDER = "#363a41"
TEXT = "#e6e7ea"
MUTED = "#9a9fa9"
ACCENT = "#4f8cff"

_ICONS = {
    "select": '<path d="M5 3l14 8-6 1.8L10 19z"/>',
    "text": '<path d="M5 7V4h14v3M12 4v16M9 20h6"/>',
    "cover": '<path d="M4 4h16v16H4z"/><path d="M4 14L14 4M4 20L20 4M10 20L20 10"/>',
    "hand": '<path d="M12 3v18M3 12h18M12 3l-2.5 2.5M12 3l2.5 2.5M12 21l-2.5-2.5M12 21l2.5-2.5'
            'M3 12l2.5-2.5M3 12l2.5 2.5M21 12l-2.5-2.5M21 12l-2.5 2.5"/>',
    "open": '<path d="M3 19V5h6l2 3h10v11z"/>',
    "export": '<path d="M12 15V4M8 8l4-4 4 4M4 14v6h16v-6"/>',
    "undo": '<path d="M8 5L4 9l4 4M4 9h10a5 5 0 0 1 0 10h-4"/>',
    "redo": '<path d="M16 5l4 4-4 4M20 9H10a5 5 0 0 0 0 10h4"/>',
    "previous": '<path d="M15 5l-7 7 7 7"/>',
    "next": '<path d="M9 5l7 7-7 7"/>',
    "minus": '<path d="M5 12h14"/>',
    "plus": '<path d="M5 12h14M12 5v14"/>',
    "fit": '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>',
    "image": '<path d="M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4"/>',
    "trash": '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>',
    "note": '<path d="M4 4h16v12h-9l-4 4v-4H4zM8 8h8M8 12h5"/>',
    "signature": '<path d="M3 20h18M4 15c3-9 7-12 8-10s-5 10-3 10 3-5 5-5-1 5 1 5 2-2 4-2"/>',
    "rect": '<path d="M4 6h16v12H4z"/>',
    "ellipse": '<ellipse cx="12" cy="12" rx="8.5" ry="6.5"/>',
    "line": '<path d="M5 19L19 5"/>',
    "arrow": '<path d="M5 19L19 5M10 5h9v9"/>',
    "pen": '<path d="M3 17c3-8 6-10 7-7s-3 8 0 7 4-8 7-8 0 5 4 5"/>',
    "highlight": '<path d="M9 14L17 4l4 3-8 10zM9 14l4 3-2 2H6zM3 22h18"/>',
    "underline": '<path d="M7 4v7a5 5 0 0 0 10 0V4M5 20h14"/>',
    "strikeout": '<path d="M4 12h16M17 7c-1-4-10-4-10 0 0 2 2 3 5 5M7 17c1 4 10 4 10 0 0-1 0-2-1-3"/>',
    "link": '<path d="M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6'
            'l1-1"/>',
    "field": '<path d="M3 7h18v10H3zM7 10v4M10 14h7"/>',
    "redact": '<path d="M4 9h16v6H4z" fill="currentColor"/><path d="M4 5h10M4 19h12"/>',
    "rotate": '<path d="M19 12a7 7 0 1 1-2-5M19 3v5h-5"/>',
    "duplicate": '<path d="M8 8h12v12H8zM16 8V4H4v12h4"/>',
    "search": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L21 21"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "page": '<path d="M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6"/>',
    "drop": '<path d="M12 3v11M7.500 10l4.500 4.500 4.500-4.500M4 15v5h16v-5"/>',
    "edit": '<path d="M4 20l1-4L16 5l3 3L8 19z"/>',
}


def _pixmap(name, color, size=48):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
           f'stroke="{color}" color="{color}" stroke-width="1.7" stroke-linecap="round" '
           f'stroke-linejoin="round">{_ICONS[name]}</svg>')
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return pixmap


def icon(name, color=TEXT):
    result = QIcon(_pixmap(name, color))
    result.addPixmap(_pixmap(name, "#ffffff"), QIcon.Mode.Normal, QIcon.State.On)
    result.addPixmap(_pixmap(name, "#5b5f68"), QIcon.Mode.Disabled)
    return result


def palette():
    p = QPalette()
    role = QPalette.ColorRole
    for r, color in (
        (role.Window, PANEL), (role.WindowText, TEXT), (role.Base, "#1a1c1f"),
        (role.AlternateBase, RAISED), (role.Text, TEXT), (role.Button, RAISED),
        (role.ButtonText, TEXT), (role.ToolTipBase, RAISED), (role.ToolTipText, TEXT),
        (role.Highlight, ACCENT), (role.HighlightedText, "#ffffff"),
        (role.PlaceholderText, MUTED), (role.Link, ACCENT), (role.Accent, ACCENT),
    ):
        p.setColor(r, QColor(color))
    for r in (role.WindowText, role.Text, role.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, r, QColor("#666b75"))
    return p


STYLE = f"""
QToolTip {{ background: {RAISED}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px; }}
#topbar {{ background: {PANEL}; border-bottom: 1px solid {BORDER}; }}
#rail {{ background: {PANEL}; border-right: 1px solid {BORDER}; }}
#pages {{ background: {PANEL}; border-right: 1px solid {BORDER}; }}
#inspector {{ background: {PANEL}; border-left: 1px solid {BORDER}; }}
#findbar {{ background: {PANEL}; border-bottom: 1px solid {BORDER}; }}
#findbar QToolButton, #pages QToolButton {{ background: transparent; border: none; border-radius: 6px;
                                            padding: 5px; }}
#findbar QToolButton:hover, #pages QToolButton:hover {{ background: {RAISED}; }}
QMenuBar {{ background: {PANEL}; color: {TEXT}; padding: 3px 6px; }}
QMenuBar::item {{ background: transparent; padding: 5px 10px; border-radius: 5px; }}
QMenuBar::item:selected {{ background: {RAISED}; }}
QMenu {{ background: {PANEL}; border: 1px solid #4a4f58; padding: 5px; }}
QMenu::item {{ padding: 6px 26px 6px 26px; border-radius: 4px; }}
QMenu::item:selected {{ background: #2f6fe4; color: white; }}
QMenu::item:disabled {{ color: #666b75; background: transparent; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 5px 4px; }}
#welcome {{ background: {CANVAS}; }}
#droparea {{ background: {PANEL}; border: 2px dashed #454b55; border-radius: 14px; }}
#droparea:hover {{ border-color: #6b7482; }}
#droparea[active="true"] {{ background: #1e2a40; border-color: {ACCENT}; }}
QLabel#droptitle {{ font-size: 17px; font-weight: 600; }}
QToolButton#recentcard {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px;
                          padding: 10px 6px 8px 6px; color: {TEXT}; }}
QToolButton#recentcard:hover {{ background: {RAISED}; border-color: {ACCENT}; }}
QToolButton#recentcard:focus {{ border-color: {ACCENT}; }}
QPushButton#quiet {{ background: transparent; border: none; padding: 2px 4px; color: {MUTED}; }}
QPushButton#quiet:hover {{ color: {TEXT}; }}
QStatusBar {{ background: {PANEL}; border-top: 1px solid {BORDER}; color: {MUTED}; }}
QStatusBar::item {{ border: none; }}
QSplitter::handle {{ background: {BORDER}; }}

QLabel#heading {{ font-size: 13px; font-weight: 600; }}
QLabel#muted, QLabel#filename {{ color: {MUTED}; }}
QLabel#title {{ font-size: 26px; font-weight: 600; }}
QLabel#preview {{ background: #1a1c1f; border: 1px solid {BORDER}; border-radius: 6px;
                  padding: 8px; }}
QFrame#line {{ background: {BORDER}; max-height: 1px; border: none; }}

#topbar QToolButton, QStatusBar QToolButton, #rail QToolButton {{
    background: transparent; border: none; border-radius: 6px; padding: 6px; }}
#topbar QToolButton:hover, QStatusBar QToolButton:hover, #rail QToolButton:hover {{
    background: {RAISED}; }}
#rail QToolButton {{ padding: 7px; }}
#rail QToolButton:disabled {{ background: transparent; }}
#rail QToolButton:checked {{ background: {ACCENT}; }}

QPushButton {{ background: {RAISED}; border: 1px solid {BORDER}; border-radius: 6px;
               padding: 7px 14px; }}
QPushButton:hover {{ background: #373b42; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton#primary {{ background: #2f6fe4; color: white; border-color: #2f6fe4;
                       font-weight: 600; }}
QPushButton#primary:hover {{ background: #3f7df0; }}
QPushButton#primary:disabled {{ background: {RAISED}; border-color: {BORDER}; color: #666b75; }}
QPushButton#danger:hover {{ background: #5a2a2d; border-color: #8c3c41; }}
QPushButton#link {{ background: transparent; border: none; padding: 2px 6px; color: #7fb0ff;
                    text-decoration: underline; }}
QPushButton#link:hover {{ color: #b3d0ff; }}
QListWidget {{ background: {PANEL}; border: none; outline: none; color: {MUTED}; }}
QListWidget::item {{ border-radius: 6px; padding: 6px; }}
QListWidget::item:hover {{ background: {RAISED}; }}
QListWidget::item:selected {{ background: #2c4470; color: white; }}

#editor {{ background: {RAISED}; border: 1px solid #4a4f58; border-radius: 8px; }}
QToolButton#style {{ background: {RAISED}; border: 1px solid {BORDER}; border-radius: 5px;
                     min-width: 24px; min-height: 22px; }}
QToolButton#style:hover {{ background: #373b42; }}
QToolButton#style:checked {{ background: #2f6fe4; border-color: #2f6fe4; color: white; }}

QLineEdit {{ background: #1a1c1f; border: 1px solid #4a4f58; border-radius: 5px; padding: 5px 7px; }}
QLineEdit:focus {{ border-color: {ACCENT}; }}
QAbstractSpinBox QLineEdit, QComboBox QLineEdit {{ border: none; padding: 0; }}

QScrollBar {{ background: transparent; border: none; margin: 0; }}
QScrollBar:vertical {{ width: 12px; }}
QScrollBar:horizontal {{ height: 12px; }}
QScrollBar::handle {{ background: #4a4f58; border-radius: 4px; margin: 2px; }}
QScrollBar::handle:hover {{ background: #626873; }}
QScrollBar::handle:vertical {{ min-height: 30px; }}
QScrollBar::handle:horizontal {{ min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QAbstractScrollArea::corner {{ background: {CANVAS}; border: none; }}
"""


def swatch_style(color):
    return (f"QToolButton{{background:{color};border:1px solid #6b717c;border-radius:5px;"
            f"min-width:24px;min-height:22px;}}QToolButton:hover{{border-color:{ACCENT};}}")


def app_icon():
    folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
    return QIcon(os.path.join(folder, "icon.ico"))


def apply(app):
    app.setWindowIcon(app_icon())
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    app.setPalette(palette())
    app.setStyleSheet(STYLE)
