from collections import namedtuple

import pymupdf

from pdf_tools import PdfTools

Picture = namedtuple("Picture", "samples width height stride")

_open = (None, None)


def _document(path, name):
    global _open
    if _open[0] != path:
        _open = path, PdfTools(path)
    _open[1].path = name
    return _open[1]


def _picture(pix):
    return Picture(bytes(pix.samples), pix.width, pix.height, pix.stride)


def read_page(document, pno, scale):
    parts = document.elements(pno)
    picture = _picture(document.render(pno, scale))
    document._forget()
    return parts, picture


def thumbnail(document, pno, width, height):
    rect = document.doc[pno].rect
    picture = _picture(document.render(pno, min(width / rect.width, height / rect.height)))
    document._forget()
    return picture


def preview(document, path, width, height):
    with pymupdf.open(path, filetype="pdf") as file:
        if file.needs_pass:
            raise ValueError("password")
        rect = file[0].rect
        scale = min(width / rect.width, height / rect.height)
        return _picture(file[0].get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False))


def export_images(document, folder, pages, dpi, kind):
    return len(list(document.export_images(folder, pages, dpi, kind)))


def run(path, name, task, args, kwargs):
    try:
        document = _document(path, name) if path else None
        function = globals().get(task)
        if function:
            return True, function(document, *args, **kwargs)
        return True, getattr(document, task)(*args, **kwargs)
    except Exception as exc:
        return False, str(exc) or type(exc).__name__
