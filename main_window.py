import math
import os

import pymupdf
from PySide6.QtCore import (QBuffer, QIODevice, QItemSelectionModel, QMimeData, QPointF, QRectF,
                            QSettings, QSize, QStandardPaths, Qt, QTimer, Signal)
from PySide6.QtGui import (QAction, QActionGroup, QColor, QIcon, QImage, QKeySequence, QPainter,
                           QPen, QPixmap)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QColorDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMenu, QMessageBox, QProgressBar, QPushButton, QSlider, QSplitter, QStackedWidget,
    QToolButton, QVBoxLayout, QWidget)

import theme
from canvas import InlineEditor, PageView
from dialogs import (PICTURES, AboutDialog, ExportDialog, FieldDialog, FindBar, HeaderFooterDialog,
                     ImagesDialog, LinkDialog, SignatureDialog, WatermarkDialog)
from inspector import Inspector
from jobs import PROCESSES, Jobs
from pdf_engine import EditError, PasswordNeeded, TextStyle, guess_family
from pdf_tools import OCR_LANGUAGES, PdfTools
from start_page import StartPage

MIN_ZOOM, MAX_ZOOM = 0.25, 5.0
PDF_FILES = "PDF files (*.pdf)"
COPYABLE = ("text", "image", "shape")
CLIP_MARK = "application/x-pdf-editor-items"
PICTURE_ENDINGS = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp")

TOOLS = {
    "select": ("select", "V", "Select", "Click to select, double-click to edit, drag to move."),
    "hand": ("hand", "H", "Hand", "Drag to move around the page."),
    "text": ("text", "T", "Text", "Click where you want to add text, or click text to edit it."),
    "note": ("note", "N", "Note", "Click where you want to put a note."),
    "rect": ("rect", "R", "Rectangle", "Drag to draw a rectangle."),
    "ellipse": ("ellipse", "O", "Ellipse", "Drag to draw an ellipse."),
    "line": ("line", "L", "Line", "Drag to draw a line."),
    "arrow": ("arrow", "A", "Arrow", "Drag from the start to the tip of the arrow."),
    "pen": ("pen", "P", "Pen", "Draw freehand."),
    "highlight": ("highlight", "M", "Highlight", "Drag over the text to highlight."),
    "underline": ("underline", "U", "Underline", "Drag over the text to underline."),
    "strikeout": ("strikeout", "K", "Strikeout", "Drag over the text to strike out."),
    "link": ("link", None, "Link", "Drag over the area that should open the link."),
    "field": ("field", None, "Form field", "Drag where the form field should be."),
    "cover": ("cover", "C", "Cover area",
              "Drag to hide an area. The content underneath stays in the file."),
    "redact": ("redact", "X", "Redact",
               "Drag to remove everything in an area for good and paint it black."),
}
SHAPE_TOOLS = ("rect", "ellipse", "line", "arrow")
MARK_TOOLS = ("highlight", "underline", "strikeout")


def to_qimage(pix):
    return QImage(pix.samples, pix.width, pix.height, pix.stride,
                  QImage.Format.Format_RGB888).copy()


def to_png(image):
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def clipboard_data():
    return QApplication.clipboard().mimeData() or QMimeData()


def is_own_copy(data):
    return bytes(data.data(CLIP_MARK)) == str(os.getpid()).encode()


class PageList(QListWidget):
    reordered = Signal(object, int)

    def __init__(self):
        super().__init__()
        self.setObjectName("thumbs")
        self.setIconSize(QSize(120, 156))
        self.setSpacing(3)
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setFlow(QListWidget.Flow.TopToBottom)
        self.setWrapping(False)
        self.setMovement(QListWidget.Movement.Static)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._target = None

    def rows(self):
        return sorted(self.row(i) for i in self.selectedItems())

    def show_only(self, row):
        self.setCurrentRow(row, QItemSelectionModel.SelectionFlag.ClearAndSelect)

    def target_row(self, y):
        for row in range(self.count()):
            if y < self.visualItemRect(self.item(row)).center().y():
                return row
        return self.count()

    def dragEnterEvent(self, event):
        event.accept() if event.source() is self else event.ignore()

    def dragMoveEvent(self, event):
        if event.source() is not self:
            event.ignore()
            return
        self._target = self.target_row(event.position().y())
        self.viewport().update()
        event.accept()

    def dragLeaveEvent(self, event):
        self._target = None
        self.viewport().update()

    def dropEvent(self, event):
        if event.source() is not self:
            event.ignore()
            return
        target, self._target = self.target_row(event.position().y()), None
        self.viewport().update()
        event.setDropAction(Qt.DropAction.IgnoreAction)
        event.accept()
        rows = self.rows()
        QTimer.singleShot(0, lambda: self.reordered.emit(rows, target))

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._target is not None and self.count():
            last = self._target == self.count()
            box = self.visualItemRect(self.item(self.count() - 1 if last else self._target))
            y = box.bottom() + 2 if last else box.top() - 2
            painter = QPainter(self.viewport())
            painter.setPen(QPen(QColor(theme.ACCENT), 3))
            painter.drawLine(box.left(), y, box.right(), y)
            painter.end()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.engine, self.page, self.zoom = None, 0, 1.25
        self.editor = self.edit_target = None
        self.last_style = TextStyle()
        self.clipboard_items, self.clipboard_page, self.paste_count = [], None, 0
        self.matches, self.match = [], -1
        self.tool_settings = {
            "shape": {"color": (0.86, 0.15, 0.15), "width": 2.0, "filled": False,
                      "fill_color": (1.0, 0.95, 0.6)},
            "pen": {"color": (0.1, 0.25, 0.8), "width": 2.0},
            "mark": {"color": (1.0, 0.86, 0.2)},
            "lines": {"color": (0.86, 0.15, 0.15)},
        }
        self.settings = QSettings("PDF Editor", "PDF Editor")
        self.setWindowTitle("PDF Editor")
        self.resize(1400, 900)
        self.setMinimumSize(980, 640)
        self.setAcceptDrops(True)

        self.jobs = Jobs(self)
        self.jobs.changed.connect(self._show_busy)
        self.document_actions = []
        self._make_actions()
        self._make_menus()
        self.view = PageView()
        self.inspector = Inspector()
        self.find_bar = FindBar()
        self.find_bar.hide()
        self.stack = QStackedWidget()
        self.stack.addWidget(self._start_page())
        self.stack.addWidget(self._workspace())
        middle = QWidget()
        column = QVBoxLayout(middle)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.top_bar = self._top_bar()
        self.top_bar.hide()
        self.statusBar().hide()
        for widget in (self.top_bar, self.find_bar, self.stack):
            column.addWidget(widget)
        self.setCentralWidget(middle)
        self._fill_status_bar()
        self._connect()

        self.thumb_queue, self.thumbs_running = [], 0
        self.ahead_running = set()
        self.ahead_timer = QTimer(self)
        self.ahead_timer.setSingleShot(True)
        self.ahead_timer.setInterval(250)
        self.ahead_timer.timeout.connect(self._read_ahead)
        self.render_timer = QTimer(self)
        self.render_timer.setSingleShot(True)
        self.render_timer.setInterval(120)
        self.render_timer.timeout.connect(self.render_page)
        self.update_actions()

    def _connect(self):
        view, panel, find = self.view, self.inspector, self.find_bar
        view.hint.connect(self.statusBar().showMessage)
        view.selection_changed.connect(self.show_properties)
        view.about_to_click.connect(self.commit_editor)
        view.edit_requested.connect(self.edit)
        view.move_requested.connect(self.move_items)
        view.resize_requested.connect(self.resize_item)
        view.delete_requested.connect(self.delete)
        view.area_drawn.connect(self.area_drawn)
        view.stroke_drawn.connect(self.pen_drawn)
        view.note_requested.connect(self.add_note)
        view.menu_requested.connect(self.page_menu)
        view.zoom_requested.connect(self.change_zoom)
        view.tool_left.connect(lambda: self.set_tool("select"))
        panel.style_changed.connect(self.restyle)
        panel.position_changed.connect(self.place_text)
        panel.color_requested.connect(lambda part: self.color_shape(view.selected, part))
        panel.edit_requested.connect(lambda: self.edit(view.selected, view.selected.rect.tl))
        panel.delete_requested.connect(lambda: self.delete(view.selection))
        panel.paragraph_requested.connect(self.edit_paragraph)
        panel.duplicate_requested.connect(self.duplicate_items)
        panel.tool_changed.connect(self.change_tool_settings)
        find.search.connect(self.search)
        find.step.connect(self.step_match)
        find.replace_one.connect(self.replace_match)
        find.replace_all.connect(self.replace_all)
        find.closed.connect(self.close_find)
        self.thumbs.currentRowChanged.connect(self.go_to)
        self.thumbs.reordered.connect(self.move_pages)
        self.thumbs.customContextMenuRequested.connect(
            lambda spot: self.pages_menu.exec(self.thumbs.viewport().mapToGlobal(spot)))

    def _action(self, label, icon, shortcut, slot, tip=None, document=True):
        action = QAction(theme.icon(icon) if icon else QIcon(), label, self)
        if shortcut:
            action.setShortcut(shortcut)
        keys = action.shortcut().toString()
        action.setToolTip((tip or label.rstrip("…")) + (f"  ({keys})" if keys else ""))
        action.triggered.connect(lambda *_: slot())
        self.addAction(action)
        if document:
            self.document_actions.append(action)
        return action

    def _make_actions(self):
        keys, add = QKeySequence.StandardKey, self._action
        self.open_action = add("Open…", "open", keys.Open, self.open_dialog, "Open a PDF", False)
        self.export_action = add("Export PDF…", "export", keys.Save, self.export)
        self.export_options_action = add("Export with options…", None, "Ctrl+Shift+S",
                                         self.export_with_options)
        self.images_action = add("Export pages as pictures…", None, None, self.export_images)
        self.text_action = add("Export text…", None, None, self.export_text)
        self.undo_action = add("Undo", "undo", keys.Undo, lambda: self.history("undo"))
        self.redo_action = add("Redo", "redo", keys.Redo, lambda: self.history("redo"))
        self.cut_action = add("Cut", None, keys.Cut, self.cut)
        self.copy_action = add("Copy", None, keys.Copy, self.copy)
        self.paste_action = add("Paste", None, keys.Paste, self.paste)
        self.duplicate_action = add("Duplicate", "duplicate", "Ctrl+D", self.duplicate_items)
        self.all_action = add("Select all", None, keys.SelectAll,
                              lambda: self.view.select(self.view.elements))
        self.find_action = add("Find and replace…", "search", keys.Find, self.open_find)
        self.picture_action = add("Picture…", "image", "Ctrl+Shift+P", self.insert_picture,
                                  "Insert a picture")
        self.signature_action = add("Signature", "signature", "Ctrl+Shift+G",
                                    self.insert_signature, "Insert your signature")
        self.new_signature_action = add("New signature…", None, None,
                                        lambda: self.insert_signature(True))
        self.watermark_action = add("Watermark…", None, None, self.add_watermark)
        self.header_action = add("Page numbers, header and footer…", None, None,
                                 self.add_header_footer)
        self.ocr_action = add("Recognise text in scanned pages…", None, None, self.recognise)
        self.merge_action = add("Insert pages from a PDF…", None, None, self.merge)
        self.blank_action = add("Insert blank page", None, None, self.insert_blank)
        self.copy_pages_action = add("Duplicate pages", "duplicate", None, self.duplicate_pages,
                                     "Duplicate the selected pages")
        self.left_action = add("Rotate left", None, None, lambda: self.rotate(-90))
        self.right_action = add("Rotate right", "rotate", None, lambda: self.rotate(90),
                                "Rotate the selected pages")
        self.delete_pages_action = add("Delete pages", "trash", None, self.delete_pages,
                                       "Delete the selected pages")
        self.extract_action = add("Save selected pages as PDF…", None, None, self.extract)
        self.split_action = add("Split into several files…", None, None, self.split)
        self.prev_action = add("Previous page", "previous", "PgUp", lambda: self.step(-1))
        self.next_action = add("Next page", "next", "PgDown", lambda: self.step(1))
        self.out_action = add("Zoom out", "minus", keys.ZoomOut,
                              lambda: self.change_zoom(1 / 1.2))
        self.in_action = add("Zoom in", "plus", "Ctrl+=", lambda: self.change_zoom(1.2))
        self.fit_action = add("Fit page", "fit", "Ctrl+0", self.fit_page)
        self.about_action = add("About", None, None, lambda: AboutDialog(self).exec(),
                                document=False)
        self.tool_actions = {}
        group = QActionGroup(self)
        for tool, (icon, key, title, hint) in TOOLS.items():
            action = add(title, icon, key, lambda t=tool: self.set_tool(t))
            keys_text = f"  ({key})" if key else ""
            action.setToolTip(f"{title}{keys_text}\n{hint}")
            action.setCheckable(True)
            group.addAction(action)
            self.tool_actions[tool] = action
        self.tool_actions["select"].setChecked(True)

    def _make_menus(self):
        def fill(menu, *actions):
            for action in actions:
                menu.addSeparator() if action is None else menu.addAction(action)
            return menu
        bar, tool = self.menuBar(), self.tool_actions
        fill(bar.addMenu("&File"), self.open_action, None, self.export_action,
             self.export_options_action, None, self.images_action, self.text_action,
             self.split_action)
        fill(bar.addMenu("&Edit"), self.undo_action, self.redo_action, None, self.cut_action,
             self.copy_action, self.paste_action, self.duplicate_action, self.all_action, None,
             self.find_action)
        fill(bar.addMenu("&Insert"), tool["text"], self.picture_action, self.signature_action,
             self.new_signature_action, None, *(tool[t] for t in SHAPE_TOOLS), None, tool["link"],
             tool["field"], None, self.watermark_action, self.header_action)
        fill(bar.addMenu("&Comment"), *(tool[t] for t in MARK_TOOLS), tool["pen"], tool["note"])
        self.pages_menu = fill(
            bar.addMenu("&Pages"), self.left_action, self.right_action, self.copy_pages_action,
            self.delete_pages_action, None, self.blank_action, self.merge_action, None,
            self.extract_action, self.split_action)
        fill(bar.addMenu("&Tools"), self.ocr_action, None, tool["cover"], tool["redact"])
        fill(bar.addMenu("&View"), self.in_action, self.out_action, self.fit_action, None,
             self.prev_action, self.next_action)
        bar.addAction(self.about_action)

    @staticmethod
    def _button(action, size=18):
        button = QToolButton()
        button.setDefaultAction(action)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        button.setIconSize(QSize(size, size))
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return button

    @staticmethod
    def _bar(name, layout_class):
        bar = QWidget()
        bar.setObjectName(name)
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        return bar, layout_class(bar)

    def _top_bar(self):
        bar, layout = self._bar("topbar", QHBoxLayout)
        layout.setContentsMargins(10, 7, 12, 7)
        layout.setSpacing(4)
        opener = self._button(self.open_action)
        opener.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.file_label = QLabel()
        self.file_label.setObjectName("filename")
        self.file_label.setTextFormat(Qt.TextFormat.PlainText)
        self.export_button = QPushButton(theme.icon("export", "#ffffff"), "Export PDF")
        self.export_button.setObjectName("primary")
        self.export_button.setToolTip(self.export_action.toolTip())
        self.export_button.clicked.connect(lambda: self.export())
        for widget in (opener, self._button(self.undo_action), self._button(self.redo_action),
                       self._button(self.find_action)):
            layout.addWidget(widget)
        layout.addStretch()
        layout.addWidget(self.file_label)
        layout.addStretch()
        layout.addWidget(self.export_button)
        return bar

    def _workspace(self):
        rail, outer = self._bar("rail", QVBoxLayout)
        outer.setContentsMargins(6, 8, 6, 8)
        grid = QGridLayout()
        grid.setSpacing(3)
        tool = self.tool_actions
        row = 0
        for section in (("select", "hand", "text", "note"),
                        (self.picture_action, self.signature_action, *SHAPE_TOOLS),
                        ("pen", *MARK_TOOLS), ("link", "field", "cover", "redact")):
            if row:
                line = QFrame()
                line.setObjectName("line")
                line.setFixedHeight(1)
                grid.addWidget(line, row, 0, 1, 2)
                row += 1
            for i, item in enumerate(section):
                action = tool[item] if isinstance(item, str) else item
                grid.addWidget(self._button(action, 19), row + i // 2, i % 2)
            row += (len(section) + 1) // 2
        outer.addLayout(grid)
        outer.addStretch()

        pages, column = self._bar("pages", QVBoxLayout)
        column.setContentsMargins(8, 9, 4, 0)
        heading = QLabel("Pages")
        heading.setObjectName("heading")
        top = QHBoxLayout()
        top.setSpacing(0)
        top.addWidget(heading)
        top.addStretch()
        for action in (self.right_action, self.copy_pages_action, self.delete_pages_action):
            top.addWidget(self._button(action, 15))
        self.thumbs = PageList()
        column.addLayout(top)
        column.addWidget(self.thumbs)
        pages.setMinimumWidth(176)

        splitter = QSplitter()
        splitter.setHandleWidth(1)
        splitter.setChildrenCollapsible(False)
        for widget in (pages, self.view, self.inspector):
            splitter.addWidget(widget)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([180, 900, 260])
        workspace = QWidget()
        layout = QHBoxLayout(workspace)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(rail)
        layout.addWidget(splitter)
        return workspace

    def _start_page(self):
        page = self.start_page = StartPage()
        page.open_requested.connect(self.open_dialog)
        page.file_chosen.connect(self.open_file)
        page.clear_requested.connect(self._clear_recent)
        files = [p for p in self._recent_files() if os.path.exists(p)]
        page.set_files(files)
        QTimer.singleShot(0, self._load_previews)
        return page

    def _load_previews(self):
        if self.engine:
            return
        for card in self.start_page.cards:
            def done(picture, error, path=card.path):
                if not error:
                    self.start_page.set_preview(path, to_qimage(picture))
            self.jobs.start(None, "preview", card.path, 248, 320, done=done)

    def _clear_recent(self):
        self.settings.remove("recent")
        self.start_page.set_files([])

    def _fill_status_bar(self):
        bar = self.statusBar()
        bar.setSizeGripEnabled(False)
        self.page_label, self.zoom_label = QLabel(), QLabel()
        self.zoom_label.setFixedWidth(44)
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(0, 100)
        self.zoom_slider.setFixedWidth(130)
        self.zoom_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.zoom_slider.setToolTip("Zoom")
        self.zoom_slider.valueChanged.connect(
            lambda v: self.set_zoom(MIN_ZOOM * (MAX_ZOOM / MIN_ZOOM) ** (v / 100)))
        self.status_controls = QWidget()
        row = QHBoxLayout(self.status_controls)
        row.setContentsMargins(0, 2, 8, 2)
        row.setSpacing(4)
        row.addStretch()
        for widget in (self._button(self.prev_action, 14), self.page_label,
                       self._button(self.next_action, 14), 16,
                       self._button(self.out_action, 14), self.zoom_slider,
                       self._button(self.in_action, 14), self.zoom_label,
                       self._button(self.fit_action, 14)):
            row.addSpacing(widget) if isinstance(widget, int) else row.addWidget(widget)
        self.busy_label = QLabel()
        self.busy_bar = QProgressBar()
        self.busy_bar.setRange(0, 0)
        self.busy_bar.setFixedSize(90, 8)
        self.busy_bar.setTextVisible(False)
        for widget in (self.busy_label, self.busy_bar):
            widget.hide()
            bar.addPermanentWidget(widget)
        bar.addPermanentWidget(self.status_controls)

    def _recent_files(self):
        value = self.settings.value("recent") or []
        return [value] if isinstance(value, str) else list(value)

    def open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open PDF", "", PDF_FILES)
        if path:
            self.open_file(path)

    def with_password(self, title, action):
        password = None
        while True:
            try:
                return action(password)
            except PasswordNeeded:
                message = "Wrong password. Try again:" if password else "This PDF needs a password:"
                password, ok = QInputDialog.getText(self, "Password", message,
                                                    QLineEdit.EchoMode.Password)
                if not ok:
                    return None
                password = password or " "
            except (EditError, OSError) as exc:
                QMessageBox.warning(self, title, str(exc))
                return None

    def open_file(self, path):
        path = os.path.abspath(path)
        self.commit_editor()
        if not self.may_discard():
            return
        engine = self.with_password("Can't open this file", lambda pw: PdfTools(path, pw))
        if engine is None:
            return
        self.engine, self.page = engine, 0
        self.close_find()
        recent = [path] + [p for p in self._recent_files() if p != path]
        self.settings.setValue("recent", recent[:5])
        self.stack.setCurrentIndex(1)
        self.top_bar.show()
        self.statusBar().show()
        self.rebuild_pages(0)
        self.set_tool("select")
        QTimer.singleShot(0, self.fit_page)
        self.statusBar().showMessage(
            "Double-click any part of the page to change it, or an empty place to add text.")

    def may_discard(self):
        if not self.engine or not self.engine.dirty:
            return True
        buttons = QMessageBox.StandardButton
        answer = QMessageBox.question(
            self, "Unsaved changes", "Export your changes first?",
            buttons.Save | buttons.Discard | buttons.Cancel, buttons.Save)
        return self.export(wait=True) if answer == buttons.Save else answer == buttons.Discard

    def closeEvent(self, event):
        self.commit_editor()
        if self.may_discard():
            if self.jobs.busy():
                self.jobs.wait(self.jobs.busy(), self, "Finishing the export…")
            self.thumb_queue = []
            self.ahead_timer.stop()
            self.render_timer.stop()
            self.jobs.close()
            self._release_clipboard()
            event.accept()
        else:
            event.ignore()

    @staticmethod
    def _release_clipboard():
        clipboard = QApplication.clipboard()
        data = clipboard_data()
        if not is_own_copy(data):
            return
        if data.hasText():
            clipboard.setText(data.text())
        elif data.hasImage():
            clipboard.setImage(QImage(data.imageData()))
        else:
            clipboard.clear()

    def _dropped(self, event):
        endings = (".pdf",) + (PICTURE_ENDINGS if self.engine else ())
        return next((u.toLocalFile() for u in event.mimeData().urls()
                     if u.toLocalFile().lower().endswith(endings)), None)

    def dragEnterEvent(self, event):
        if self._dropped(event):
            event.acceptProposedAction()
            self.start_page.drop_area.set_active(True)

    def dragLeaveEvent(self, event):
        self.start_page.drop_area.set_active(False)

    def dropEvent(self, event):
        self.start_page.drop_area.set_active(False)
        path = self._dropped(event)
        if path and path.lower().endswith(".pdf"):
            self.open_file(path)
        elif path:
            self.commit_editor()
            self.place_picture(QImage(path))

    def _save_name(self, title, ending, kinds):
        base = os.path.splitext(self.engine.path)[0]
        path, _ = QFileDialog.getSaveFileName(self, title, base + ending, kinds)
        extension = os.path.splitext(ending)[1]
        return path + extension if path and not path.lower().endswith(extension) else path

    def _background(self, label, task, *args, message="", clean=False, wait=False, **kwargs):
        engine, revision, worked = self.engine, self.engine.revision, []

        def done(_, error):
            worked.append(not error)
            if error:
                QMessageBox.warning(self, "Export failed", "The file could not be written. Is it "
                                    f"open in another program?\n\n{error}")
                return
            if clean and engine.revision == revision:
                engine.dirty = False
            self.update_actions()
            self.statusBar().showMessage(message() if callable(message) else message)
        job = self.jobs.start(engine, task, *args, done=done, visible=label, **kwargs)
        if not wait:
            return True
        self.jobs.wait([job], self, label)
        return worked == [True]

    def _show_busy(self):
        busy = self.jobs.busy()
        for widget in (self.busy_label, self.busy_bar):
            widget.setVisible(bool(busy))
        if busy:
            self.busy_label.setText(busy[0].visible)

    def export(self, wait=False):
        self.commit_editor()
        if not self.engine:
            return False
        path = self._save_name("Export PDF", "_edited.pdf", PDF_FILES)
        note = "  (the exported copy has no password)" if self.engine.was_encrypted else ""
        return bool(path) and self._background(
            "Exporting…", "export", path, message=f"Exported to {path}{note}", clean=True,
            wait=wait)

    def export_with_options(self):
        self.commit_editor()
        dialog = ExportDialog(self, self.engine.doc.page_count)
        if not dialog.exec():
            return
        path = self._save_name("Export PDF", "_edited.pdf", PDF_FILES)
        if path:
            options = dialog.options()
            self._background(
                "Exporting…", "export", path, clean=options["pages"] is None, **options,
                message=lambda: f"Exported to {path}  ({os.path.getsize(path) / 1e6:.2f} MB)")

    def export_images(self):
        self.commit_editor()
        dialog = ImagesDialog(self, self.engine.doc.page_count)
        if not dialog.exec():
            return
        folder = QFileDialog.getExistingDirectory(self, "Folder for the pictures")
        if folder:
            pages = dialog.pages
            self._background("Writing pictures…", "export_images", folder, pages,
                             dialog.dpi.value(), dialog.kind.currentText().lower(),
                             message=f"{len(pages)} pictures written to {folder}")

    def export_text(self):
        self.commit_editor()
        path = self._save_name("Export text", ".txt", "Text files (*.txt)")
        if path:
            self._background("Writing text…", "export_text", path,
                             message=f"Text written to {path}")

    def split(self):
        self.commit_editor()
        size, ok = QInputDialog.getInt(self, "Split into several files", "Pages in each file:",
                                       1, 1, self.engine.doc.page_count)
        folder = ok and QFileDialog.getExistingDirectory(self, "Folder for the files")
        if folder:
            count = -(-self.engine.doc.page_count // size)
            self._background("Splitting…", "split", folder, size,
                             message=f"{count} files written to {folder}")

    def extract(self):
        self.commit_editor()
        pages = self.thumbs.rows()
        path = self._save_name("Save selected pages", "_pages.pdf", PDF_FILES)
        if path:
            self._background("Saving pages…", "export", path, pages=pages,
                             message=f"{len(pages)} pages saved to {path}")

    def rebuild_pages(self, current, selected=()):
        count = self.engine.doc.page_count
        self.page = max(0, min(current, count - 1))
        self.thumbs.blockSignals(True)
        self.thumbs.clear()
        for n in range(count):
            item = QListWidgetItem(str(n + 1))
            item.setSizeHint(QSize(146, 190))
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            self.thumbs.addItem(item)
        self.thumbs.setCurrentRow(self.page)
        for n in selected:
            self.thumbs.item(n).setSelected(True)
        self.thumbs.blockSignals(False)
        self.refresh()
        self.thumb_queue = [self.page, *range(count)]
        QTimer.singleShot(0, self._next_thumbs)

    def refresh(self):
        self.view.set_elements(self.engine.elements(self.page),
                               self.engine.to_display_matrix(self.page),
                               self.engine.links(self.page))
        self.render_page()
        rect = self.engine.doc[self.page].rect
        self.inspector.set_document(self.engine.doc.page_count, rect.width, rect.height)
        self.show_properties()
        self.ahead_timer.start()

    def render_page(self):
        self.render_timer.stop()
        if not self.engine:
            return
        scale = self.zoom * self.devicePixelRatioF()
        self.view.show_image(to_qimage(self.engine.render(self.page, scale)), scale, self.zoom)
        self.update_actions()

    def _tool_group(self, tool):
        return ("shape" if tool in SHAPE_TOOLS else "pen" if tool == "pen" else
                "mark" if tool == "highlight" else "lines" if tool in MARK_TOOLS else None)

    def show_properties(self):
        selection, tool = self.view.selection, self.view.tool
        group = self._tool_group(tool)
        if group:
            settings = dict(self.tool_settings[group])
            if tool in ("line", "arrow"):
                settings.pop("filled")
            self.inspector.show_tool(TOOLS[tool][2], settings, TOOLS[tool][3])
        elif len(selection) > 1:
            self.inspector.show_several(selection)
        else:
            one = self.view.selected
            self.inspector.show_element(one, self.view.display_rect(one.rect) if one else None)
        self._enable_copying()

    def _enable_copying(self):
        possible = bool(self.engine) and any(e.kind in COPYABLE for e in self.view.selection)
        for action in (self.cut_action, self.copy_action, self.duplicate_action):
            action.setEnabled(possible)

    def change_tool_settings(self, settings):
        self.tool_settings[self._tool_group(self.view.tool)].update(settings)
        self.view.set_tool(self.view.tool, settings["color"], settings.get("width", 2))

    def update_actions(self):
        e = self.engine
        for action in self.document_actions:
            action.setEnabled(e is not None)
        self._enable_copying()
        self.export_button.setEnabled(e is not None)
        self.status_controls.setVisible(e is not None)
        self.undo_action.setEnabled(bool(e and e.can_undo))
        self.redo_action.setEnabled(bool(e and e.can_redo))
        count = e.doc.page_count if e else 0
        self.prev_action.setEnabled(self.page > 0)
        self.next_action.setEnabled(self.page < count - 1)
        self.page_label.setText(f"{self.page + 1} / {count}")
        self.zoom_label.setText(f"{round(self.zoom * 100)}%")
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(round(
            100 * math.log(self.zoom / MIN_ZOOM) / math.log(MAX_ZOOM / MIN_ZOOM)))
        self.zoom_slider.blockSignals(False)
        if e:
            name = os.path.basename(e.path)
            self.setWindowTitle(f"{'*' if e.dirty else ''}{name} – PDF Editor")
            self.file_label.setText(name + ("  •  not exported yet" if e.dirty else ""))

    def queue_thumbs(self, pages):
        self.thumb_queue = list(dict.fromkeys(list(pages) + self.thumb_queue))
        self._next_thumbs()

    def _next_thumbs(self):
        while self.thumb_queue and self.thumbs_running < PROCESSES:
            n = self.thumb_queue.pop(0)
            if n >= min(self.engine.doc.page_count, self.thumbs.count()):
                continue
            if n == self.page:
                self._set_thumb(n, self.view.pixmap_item.pixmap().toImage())
                continue
            engine, revision = self.engine, self.engine.revision

            def done(picture, error, n=n):
                self.thumbs_running -= 1
                if self.engine is engine and not error:
                    if engine.revision == revision:
                        self._set_thumb(n, to_qimage(picture))
                    elif n not in self.thumb_queue:
                        self.thumb_queue.append(n)
                self._next_thumbs()
            self.thumbs_running += 1
            self.jobs.start(engine, "thumbnail", n, 240, 312, done=done)

    def _set_thumb(self, n, image):
        if n < self.thumbs.count():
            pixmap = QPixmap.fromImage(image).scaled(
                240, 312, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation)
            icon = QIcon(pixmap)
            icon.addPixmap(pixmap, QIcon.Mode.Selected)
            self.thumbs.item(n).setIcon(icon)

    def _read_ahead(self):
        if not self.engine:
            return
        engine, revision = self.engine, self.engine.revision
        scale = self.zoom * self.devicePixelRatioF()
        for n in (self.page + 1, self.page - 1):
            key = engine, revision, n
            if (not 0 <= n < engine.doc.page_count or engine.knows(n)
                    or key in self.ahead_running):
                continue

            def done(result, error, n=n, key=key):
                self.ahead_running.discard(key)
                if not error and self.engine is engine and engine.revision == revision:
                    engine.keep_page(n, result[0], scale, result[1])
            self.ahead_running.add(key)
            self.jobs.start(engine, "read_page", n, scale, done=done)

    def go_to(self, row):
        if self.engine and 0 <= row < self.engine.doc.page_count and row != self.page:
            self.commit_editor()
            self.page = row
            self.refresh()
            self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().minimum())

    def step(self, delta):
        self.thumbs.show_only(
            max(0, min(self.page + delta, self.engine.doc.page_count - 1)))

    def change_zoom(self, factor):
        self.set_zoom(self.zoom * factor)

    def set_zoom(self, zoom):
        if not self.engine:
            return
        self.commit_editor()
        self.zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        self.view.set_zoom(self.zoom)
        self.update_actions()
        self.render_timer.start()

    def fit_page(self):
        if self.engine:
            rect = self.engine.doc[self.page].rect
            area = self.view.maximumViewportSize()
            self.set_zoom(min((area.width() - 50) / rect.width, (area.height() - 50) / rect.height))

    def set_tool(self, tool):
        self.commit_editor()
        self.tool_actions[tool].setChecked(True)
        settings = self.tool_settings.get(self._tool_group(tool))
        self.view.set_tool(tool, *((settings["color"], settings.get("width", 2))
                                   if settings else ()))
        self.statusBar().showMessage(TOOLS[tool][3])

    def apply(self, change, done=None, pages=None, text_at=None, places=None, show=None):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        note = error = None
        try:
            note = change()
        except EditError as exc:
            error = str(exc)
        except Exception as exc:
            error = f"This could not be done; the document was left as it was.\n\n{exc}"
        finally:
            QApplication.restoreOverrideCursor()
        if show is not None and not error:
            self.rebuild_pages(show() if callable(show) else show)
        else:
            self.refresh()
        if error:
            QMessageBox.warning(self, "Can't make this change", error)
            return False
        if text_at is not None:
            self.view.select_text_at(text_at)
        elif places:
            self.view.select_places(places)
        if show is None:
            self.queue_thumbs(pages or [self.page])
        self.statusBar().showMessage(note if isinstance(note, str) else done or "Changed.")
        if self.find_bar.isVisible():
            self.search(keep=True)
        return True

    def history(self, which):
        self.commit_editor()
        if not self.engine or not getattr(self.engine, f"can_{which}"):
            return
        page = getattr(self.engine, which)()
        self.rebuild_pages(page)
        if self.find_bar.isVisible():
            self.search(keep=True)
        self.statusBar().showMessage("Undone." if which == "undo" else "Redone.")

    def add_note(self, point):
        text, ok = QInputDialog.getMultiLineText(self, "Note", "Text of the note:")
        if ok and text.strip():
            self.apply(lambda: self.engine.add_note(self.page, point, text), "Note added.")

    def pen_drawn(self, points):
        s = self.tool_settings["pen"]
        self.apply(lambda: self.engine.add_ink(self.page, points, s["color"], s["width"]),
                   "Drawing added.")

    def area_drawn(self, tool, start, end):
        rect, engine, page = pymupdf.Rect(start, end).normalize(), self.engine, self.page
        settings = self.tool_settings.get(self._tool_group(tool))
        if tool in SHAPE_TOOLS:
            fill = settings["fill_color"] if settings["filled"] else None
            self.apply(lambda: engine.draw(page, tool, start, end, settings["color"],
                                           settings["width"], fill), "Shape added.")
            return
        if tool in MARK_TOOLS:
            self.apply(lambda: engine.mark_text(page, tool, rect, settings["color"]),
                       "Text marked.")
            return
        if rect.width < 2 or rect.height < 2:
            return
        if tool == "cover":
            self.apply(lambda: engine.cover(page, rect),
                       "Area covered. The content is hidden, not removed from the file.")
        elif tool == "redact":
            self.apply(lambda: engine.redact(page, rect),
                       "Removed for good once you export. Until then you can still undo it.")
        elif tool == "link":
            dialog = LinkDialog(self, engine.doc.page_count)
            if dialog.exec():
                self.apply(lambda: engine.add_link(page, rect, dialog.target()), "Link added.")
        elif tool == "field":
            dialog = FieldDialog(self)
            if dialog.exec():
                self.apply(lambda: engine.add_field(page, rect, *dialog.values()), "Field added.")

    def page_menu(self, element, point, where):
        self.build_menu(element, point).exec(where)

    def build_menu(self, element, point):
        selection, one = list(self.view.selection), self.view.selected
        kinds = {e.kind for e in selection}
        engine, page = self.engine, self.page
        menu = QMenu(self)

        def add(label, slot, icon=None, enabled=True):
            action = menu.addAction(theme.icon(icon) if icon else QIcon(), label)
            action.triggered.connect(lambda *_: slot())
            action.setEnabled(enabled)

        menu.addAction(self.cut_action)
        menu.addAction(self.copy_action)
        clip = clipboard_data()
        add("Paste here", lambda: self.paste(point),
            enabled=is_own_copy(clip) or clip.hasText() or clip.hasImage())
        menu.addAction(self.duplicate_action)
        add("Delete", lambda: self.delete(selection), "trash", bool(selection))
        menu.addSeparator()
        if one:
            kind, data = one.kind, one.data
            if kind == "text":
                add("Edit text", lambda: self.edit(one, point), "edit")
            elif kind == "image":
                add("Replace picture…", lambda: self.edit(one, point), "image")
                add("Save picture as…", lambda: self.save_picture(one), enabled=bool(data["xref"]))
            elif kind == "shape":
                if data["filled"]:
                    add("Change fill colour…", lambda: self.color_shape(one, "fill"), "edit")
                if data["stroked"]:
                    add("Change outline colour…", lambda: self.color_shape(one, "stroke"), "edit")
            elif kind == "field":
                add("Change value…", lambda: self.edit(one, point), "edit")
            elif data["type"] == "Text":
                add("Edit note…", lambda: self.edit(one, point), "edit")
        if kinds == {"text"}:
            add("Edit whole paragraph" if one else "Edit as one paragraph", self.edit_paragraph,
                "text")
            color = QMenu("Mark", menu)
            for tool in MARK_TOOLS:
                item = color.addAction(theme.icon(TOOLS[tool][0]), TOOLS[tool][2])
                item.triggered.connect(lambda *_, t=tool: self.mark_items(selection, t))
            menu.addMenu(color)
        if selection:
            menu.addSeparator()
            box = pymupdf.Rect(selection[0].rect)
            for e in selection[1:]:
                box |= e.rect
            thick = box + (-1, -1, 1, 1)
            add("Cover with background colour", lambda: self.apply(
                lambda: engine.cover(page, thick), "Covered. It is hidden, not removed."), "cover")
            add("Redact (remove for good)", lambda: self.apply(
                lambda: engine.redact(page, thick),
                "Removed for good once you export. Until then you can still undo it."), "redact")
        menu.addSeparator()
        add("Add text here", lambda: self.edit(None, point), "text")
        add("Add note here…", lambda: self.add_note(point), "note")
        add("Insert picture…", self.insert_picture, "image")
        add("Insert signature", self.insert_signature, "signature")
        menu.addSeparator()
        menu.addAction(self.all_action)
        for link in engine.links(page):
            if point in link["rect"]:
                target = link["target"].replace("&", "&&")
                add(f"Remove link to {target[:50]}", lambda x=link["xref"]: self.apply(
                    lambda: engine.delete_link(page, x), "Link removed."), "link")
        for mark in self.view.elements:
            if mark.kind == "annot" and mark not in selection and point in mark.rect:
                add(f"Remove {mark.data['type'].lower()}", lambda m=mark: self.delete([m]),
                    "trash")
        return menu

    def mark_items(self, elements, tool):
        color = self.tool_settings[self._tool_group(tool)]["color"]

        def work():
            with self.engine.change(self.page):
                for e in elements:
                    self.engine.mark_text(self.page, tool, e.rect, color)
        self.apply(work, "Text marked.")

    def save_picture(self, element):
        base = os.path.splitext(self.engine.path)[0]
        path, _ = QFileDialog.getSaveFileName(self, "Save picture", base + "_picture.png",
                                              "PNG picture (*.png)")
        if path:
            try:
                png = self.engine.image_png(element)
                with open(path, "wb") as f:
                    f.write(png)
            except (EditError, OSError) as exc:
                QMessageBox.warning(self, "Can't save this picture", str(exc))
            else:
                self.statusBar().showMessage(f"Picture saved to {path}")

    def edit(self, element, point):
        self.commit_editor()
        if element is None or element.kind == "text":
            self.open_editor(element, point)
        else:
            {"image": self.edit_image, "shape": self.edit_shape, "field": self.edit_field,
             "annot": self.edit_note}[element.kind](element)

    def edit_paragraph(self):
        self.commit_editor()
        selection = [e for e in self.view.selection if e.kind == "text"]
        if not selection:
            return
        paragraph = self.engine.paragraph(self.page, selection)
        self.open_editor(paragraph or selection[0], None)
        if paragraph is None:
            self.statusBar().showMessage("This text is a single line.")

    def open_editor(self, element, point):
        wrap = None
        if element:
            style, text = element.style, element.text
            place = self.view.display_rect(element.rect)
            family = guess_family(element.data["font"], element.data["flags"])
            wrap = element.data.get("width") and element.data["width"] * self.zoom
        else:
            style, text, family = self.last_style, "", self.last_style.family
            spot = point * self.view.matrix
            place = QRectF(spot.x, spot.y - style.size, 1, style.size)
        self.edit_target = (element, point)
        self.editor = InlineEditor(self.view.viewport(), text, style, family, self.zoom,
                                   element is not None, wrap)
        self.editor.finished.connect(self.close_editor)
        self.view.attach(self.editor, place)
        self.inspector.setEnabled(False)
        self.editor.box.setFocus()
        self.statusBar().showMessage(
            "Enter to apply, Shift+Enter for a new line, Esc to cancel.")

    def commit_editor(self):
        if self.editor:
            self.close_editor(True)

    def close_editor(self, accept):
        if not self.editor:
            return
        editor, (element, point) = self.editor, self.edit_target
        self.editor = self.edit_target = None
        self.view.detach()
        self.inspector.setEnabled(True)
        editor.hide()
        editor.deleteLater()
        self.view.setFocus()
        self.statusBar().clearMessage()
        if not accept:
            return
        text, style = editor.text(), editor.style_value()
        if element is None:
            if text.strip():
                self.last_style = style
                self.apply(lambda: self.engine.add_text(self.page, point, text, style),
                           "Text added.", text_at=point)
            return
        if abs(style.size - element.style.size) < 0.06:
            style.size = element.style.size
        if text != element.text or style != element.style:
            self.change_text(element, text, style)

    def change_text(self, element, text, style, offset=(0, 0), done="Text changed."):
        if not text.strip():
            done = "Text removed."
        spot = element.data["origin"] + pymupdf.Point(offset)
        self.apply(lambda: self.engine.replace_text(self.page, element, text, style, offset),
                   done, text_at=spot if text.strip() else None)

    def restyle(self, style):
        element = self.view.selected
        self.change_text(element, element.text, style)

    def place_text(self, x, y):
        element = self.view.selected
        now = self.view.display_rect(element.rect)
        dx, dy = (v if abs(v) > 0.06 else 0 for v in (x - now.x(), y - now.y()))
        if dx or dy:
            self.move_items([element], self.view.to_page_offset(dx, dy))

    def move_items(self, elements, offset):
        if any(e.kind == "annot" and e.data["type"] != "Text" for e in elements):
            self.statusBar().showMessage(
                "Marks and drawings can't be moved. Delete them and draw them again.")
            return
        if len(elements) == 1 and elements[0].kind == "text":
            self.change_text(elements[0], elements[0].text, elements[0].style, offset, "Moved.")
            return
        shift = (*offset, *offset)
        self.apply(lambda: self.engine.move_items(self.page, elements, offset), "Moved.",
                   places=[(e.kind, e.rect + shift) for e in elements])

    def resize_item(self, element, rect):
        self.apply(lambda: self.engine.transform(self.page, element, rect), "Size changed.",
                   places=[(element.kind, rect)])

    def delete(self, elements):
        elements = list(elements)
        if elements:
            self.apply(lambda: self.engine.delete_items(self.page, elements),
                       "Removed." if len(elements) == 1 else f"{len(elements)} parts removed.")

    def edit_note(self, element):
        if element.data["type"] != "Text":
            self.statusBar().showMessage("Press Delete to remove this mark.")
            return
        text, ok = QInputDialog.getMultiLineText(self, "Note", "Text of the note:", element.text)
        if ok and text != element.text:
            self.apply(lambda: self.engine.set_note(self.page, element, text), "Note changed.")

    def edit_image(self, element):
        count = self.engine.image_page_count(element)
        path, _ = QFileDialog.getOpenFileName(self, "Choose the new picture", "", PICTURES)
        if not path:
            return
        image = QImage(path)
        if image.isNull():
            QMessageBox.warning(self, "Can't use this picture", "The file could not be read.")
            return
        if count > 1 and QMessageBox.question(
                self, "Picture used on several pages",
                f"This picture appears on {count} pages and will change on all of them. Continue?"
        ) != QMessageBox.StandardButton.Yes:
            return
        png = self.fit_image(image, element.data["matrix"])
        self.apply(lambda: self.engine.replace_image(self.page, element, png),
                   "Picture replaced.", range(self.engine.doc.page_count),
                   places=[("image", element.rect)])

    @staticmethod
    def fit_image(image, matrix):
        a, b, c, d = matrix[:4]
        ratio = (math.hypot(a, b) or 1) / (math.hypot(c, d) or 1)
        w, h = image.width(), image.height()
        canvas = QImage(max(w, round(h * ratio)), max(h, round(w / ratio)),
                        QImage.Format.Format_ARGB32)
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        painter.drawImage(QRectF((canvas.width() - w) / 2, (canvas.height() - h) / 2, w, h), image)
        painter.end()
        return to_png(canvas)

    def edit_shape(self, element):
        d = element.data
        part = "fill" if d["filled"] else "stroke"
        if d["filled"] and d["stroked"]:
            choice, ok = QInputDialog.getItem(self, "Change shape", "Change the colour of:",
                                              ["Fill", "Outline"], 0, False)
            if not ok:
                return
            part = "fill" if choice == "Fill" else "stroke"
        self.color_shape(element, part)

    def color_shape(self, element, part):
        color = QColorDialog.getColor(QColor.fromRgbF(*(element.data[part] or (0, 0, 0))), self,
                                      "New colour for this shape")
        if color.isValid():
            self.apply(lambda: self.engine.recolor_shape(
                self.page, element, **{part: color.getRgbF()[:3]}), "Shape colour changed.",
                places=[("shape", element.rect)])

    def edit_field(self, element):
        kind, name = element.data["type"], element.data["name"] or "Form field"
        choices = element.data["choices"]
        if kind == pymupdf.PDF_WIDGET_TYPE_CHECKBOX:
            value = element.text in ("", "Off", "False")
        elif kind == pymupdf.PDF_WIDGET_TYPE_TEXT:
            value, ok = QInputDialog.getMultiLineText(self, "Form field", name, element.text)
            if not ok:
                return
        elif kind in (pymupdf.PDF_WIDGET_TYPE_COMBOBOX,
                      pymupdf.PDF_WIDGET_TYPE_LISTBOX) and choices:
            current = choices.index(element.text) if element.text in choices else 0
            value, ok = QInputDialog.getItem(self, "Form field", name, choices, current, False)
            if not ok:
                return
        else:
            QMessageBox.information(self, "Form field", "This kind of field can't be edited here.")
            return
        self.apply(lambda: self.engine.set_field(self.page, element, value), "Field changed.")

    def copy(self):
        elements = [e for e in self.view.selection if e.kind in COPYABLE]
        if not elements:
            self.statusBar().showMessage("Comments and form fields can't be copied.")
            return False
        try:
            self.clipboard_items = self.engine.copy_items(elements)
        except EditError as exc:
            QMessageBox.warning(self, "Can't copy this", str(exc))
            return False
        self.clipboard_page, self.paste_count = self.page, 0
        data = QMimeData()
        data.setData(CLIP_MARK, str(os.getpid()).encode())
        text = "\n".join(e.text for e in elements if e.kind == "text")
        if text:
            data.setText(text)
        elif len(elements) == 1 and elements[0].kind == "image":
            data.setImageData(QImage.fromData(self.clipboard_items[0][1]))
        QApplication.clipboard().setMimeData(data)
        self.statusBar().showMessage("Copied.")
        return True

    def cut(self):
        if self.copy():
            self.delete([e for e, _ in self.clipboard_items])

    def paste(self, at=None):
        self.commit_editor()
        data = clipboard_data()
        if is_own_copy(data) and self.clipboard_items:
            if at is not None:
                left = min(e.rect.x0 for e, _ in self.clipboard_items)
                top = min(e.rect.y0 for e, _ in self.clipboard_items)
                self._paste_items(self.clipboard_items, (at.x - left, at.y - top))
                return
            self.paste_count += 1
            shift = 12 * self.paste_count if self.clipboard_page == self.page else 0
            self._paste_items(self.clipboard_items, self.view.to_page_offset(shift, shift))
        elif data.hasImage():
            self.place_picture(QImage(data.imageData()), at=at)
        elif data.hasText() and data.text().strip():
            middle = self.view.visible_center()
            point = at or self.view.page_rect(QRectF(middle, middle)).tl
            self.apply(lambda: self.engine.add_text(self.page, point, data.text().strip(),
                                                    self.last_style), "Pasted.", text_at=point)

    def duplicate_items(self):
        elements = [e for e in self.view.selection if e.kind in COPYABLE]
        try:
            items = self.engine.copy_items(elements)
        except EditError as exc:
            QMessageBox.warning(self, "Can't copy this", str(exc))
            return
        if items:
            self._paste_items(items, self.view.to_page_offset(12, 12))

    def _paste_items(self, items, offset):
        self.set_tool("select")
        shift = (*offset, *offset)
        self.apply(lambda: self.engine.paste(self.page, items, offset), "Pasted.",
                   places=[(e.kind, e.rect + shift) for e, _ in items])

    def insert_picture(self):
        path, _ = QFileDialog.getOpenFileName(self, "Insert a picture", "", PICTURES)
        if path:
            self.place_picture(QImage(path))

    def place_picture(self, image, width=None, at=None):
        if image.isNull():
            QMessageBox.warning(self, "Can't use this picture", "The file could not be read.")
            return
        self.set_tool("select")
        page_w, page_h = self.view.page_size
        w = min(width or image.width() * 72 / 96, page_w * 0.6)
        h = w * image.height() / image.width()
        if h > page_h * 0.6:
            w, h = w * page_h * 0.6 / h, page_h * 0.6
        middle = self.view.visible_center()
        if at is not None:
            spot = at * self.view.matrix
            middle = QPointF(spot.x, spot.y)
        rect = self.view.page_rect(QRectF(middle.x() - w / 2, middle.y() - h / 2, w, h))
        self.apply(lambda: self.engine.insert_image(self.page, rect, to_png(image)),
                   "Drag it to its place, or pull a corner to resize it.",
                   places=[("image", rect)])

    @staticmethod
    def signature_path():
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
        return os.path.join(folder, "signature.png")

    def insert_signature(self, new=False):
        path = self.signature_path()
        image = QImage() if new else QImage(path)
        if image.isNull():
            dialog = SignatureDialog(self)
            if not dialog.exec():
                return
            image = dialog.pad.image()
            if dialog.remember.isChecked():
                os.makedirs(os.path.dirname(path), exist_ok=True)
                image.save(path, "PNG")
            elif new and os.path.exists(path):
                os.remove(path)
        self.place_picture(image, 150)

    def add_watermark(self):
        self.commit_editor()
        d = WatermarkDialog(self, self.engine.doc.page_count)
        if d.exec():
            angle = 45 if d.angle.currentText() == "Diagonal" else 0
            self.apply(lambda: self.engine.watermark(
                d.pages, d.text.text().strip(), d.style(), d.opacity.value() / 100, angle),
                "Watermark added.", d.pages)

    def add_header_footer(self):
        self.commit_editor()
        d = HeaderFooterDialog(self, self.engine.doc.page_count)
        if d.exec():
            self.apply(lambda: self.engine.header_footer(
                d.texts(), d.style(), d.first.value() - 1, d.start.value()),
                "Header and footer added.", range(self.engine.doc.page_count))

    def recognise(self):
        self.commit_editor()
        language, ok = QInputDialog.getItem(self, "Recognise text", "Language of the text:",
                                            list(OCR_LANGUAGES), 0, False)
        if not ok:
            return
        count = self.engine.doc.page_count
        choices = ["This page"] + (["All pages"] if count > 1 else [])
        choice, ok = QInputDialog.getItem(self, "Recognise text", "Pages:", choices, 0, False)
        if not ok:
            return
        pages = [self.page] if choice == "This page" else list(range(count))
        found, problems = {}, []

        def done_with(n):
            def done(lines, error):
                if error:
                    problems.append(error)
                elif lines:
                    found[n] = lines
            return done
        jobs = [self.jobs.start(self.engine, "read_scan", n, OCR_LANGUAGES[language],
                                done=done_with(n)) for n in pages]
        self.jobs.wait(jobs, self, "Reading the scanned text…", stoppable=True)
        if problems:
            QMessageBox.warning(self, "Recognise text",
                                f"{len(problems)} pages could not be read.\n\n{problems[0]}")
        if not found:
            self.statusBar().showMessage(
                "Nothing was recognised. Pages that contain text already are skipped.")
            return

        def work():
            with self.engine.change(min(found)):
                for n in sorted(found):
                    self.engine.write_scan(n, found[n])
        self.apply(work, f"Text recognised on {len(found)} of {len(pages)} pages. "
                   "It can now be edited.", sorted(found))

    def move_pages(self, rows, target):
        self.commit_editor()
        moved = []
        if self.apply(lambda: moved.append(self.engine.move_pages(rows, target)), "Pages moved.",
                      show=lambda: moved[0]):
            for n in range(moved[0], moved[0] + len(rows)):
                self.thumbs.item(n).setSelected(True)

    def rotate(self, degrees):
        self.commit_editor()
        rows, page = self.thumbs.rows() or [self.page], self.page
        if self.apply(lambda: self.engine.rotate_pages(rows, degrees), "Rotated.", show=page):
            self.thumbs.clearSelection()
            for n in rows:
                self.thumbs.item(n).setSelected(True)
            self.fit_page()

    def duplicate_pages(self):
        self.commit_editor()
        rows = self.thumbs.rows() or [self.page]
        self.apply(lambda: self.engine.duplicate_pages(rows), "Pages duplicated.",
                   show=rows[-1] + 1)

    def delete_pages(self):
        self.commit_editor()
        rows = self.thumbs.rows() or [self.page]
        self.apply(lambda: self.engine.delete_pages(rows),
                   f"{len(rows)} pages deleted." if len(rows) > 1 else "Page deleted.",
                   show=rows[0])

    def insert_blank(self):
        self.commit_editor()
        self.apply(lambda: self.engine.insert_blank(self.page + 1, self.page),
                   "Blank page inserted.", show=self.page + 1)

    def merge(self):
        self.commit_editor()
        path, _ = QFileDialog.getOpenFileName(self, "Insert pages from a PDF", "", PDF_FILES)
        if not path:
            return
        at = self.page + 1
        count = self.with_password("Can't insert this file",
                                   lambda pw: self.engine.merge(path, at, pw))
        if count:
            self.rebuild_pages(at)
            self.statusBar().showMessage(f"{count} pages inserted after page {at}.")

    def open_find(self):
        self.commit_editor()
        self.find_bar.show()
        self.find_bar.term.setFocus()
        self.find_bar.term.selectAll()
        self.search()

    def close_find(self):
        self.find_bar.hide()
        self.matches, self.match = [], -1
        self.view.setFocus()

    def search(self, keep=False):
        term = self.find_bar.term.text()
        self.matches = self.engine.find(term, self.find_bar.match_case.isChecked()) if term else []
        if keep:
            self.match = min(self.match, len(self.matches) - 1)
            self._show_match_count()
            return
        self.match = -1
        ahead = next((i for i, (n, _) in enumerate(self.matches) if n >= self.page), 0)
        if self.matches:
            self._show_match(ahead)
        self._show_match_count()

    def _show_match_count(self):
        count = len(self.matches)
        self.find_bar.status.setText(
            "" if not self.find_bar.term.text() else "Not found" if not count
            else f"{max(self.match, 0) + 1} of {count}")

    def _show_match(self, index):
        self.match = index
        page, element = self.matches[index]
        if page != self.page:
            self.thumbs.show_only(page)
        self.view.select_places([("text", element.rect)])
        self.view.ensureVisible(self.view.display_rect(element.rect), 80, 80)
        self._show_match_count()

    def step_match(self, delta):
        if self.matches:
            self._show_match((self.match + delta) % len(self.matches))

    def _replace(self, matches):
        bar, count = self.find_bar, []

        def work():
            number, note = self.engine.replace_found(
                matches, bar.term.text(), bar.new.text(), bar.match_case.isChecked())
            count.append(number)
            return note
        if self.apply(work, "Replaced.", pages=list(dict.fromkeys(n for n, _ in matches))):
            return count[0]
        return 0

    def replace_match(self):
        if self.matches and self.match >= 0:
            at = self.match
            if self._replace([self.matches[at]]) and self.matches:
                self._show_match(at % len(self.matches))

    def replace_all(self):
        if self.matches:
            number = self._replace(self.matches)
            if number:
                self.statusBar().showMessage(f"Replaced {number} times.")
