import ctypes
import multiprocessing
import sys


def main():
    from PySide6.QtWidgets import QApplication

    import theme
    from main_window import MainWindow

    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PDFEditor.App")
    app = QApplication(sys.argv)
    app.setApplicationName("PDF Editor")
    theme.apply(app)
    window = MainWindow()
    window.show()
    if len(sys.argv) > 1:
        window.open_file(sys.argv[1])
    sys.exit(app.exec())


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
