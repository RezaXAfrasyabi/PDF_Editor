<div align="center">

<img src="assets/icon.svg" width="96" alt="PDF Editor icon">

# PDF Editor

A desktop PDF editor for Windows. Double-click any part of a page to change it.

[**Download for Windows**](https://github.com/RezaXAfrasyabi/PDF_Editor/releases/latest)

<img src="https://github.com/user-attachments/assets/48f3daf0-afe7-4e17-854c-6cad79489093" width="800" alt="The PDF Editor start screen">

</div>

PDF Editor changes the text, pictures and shapes that are already in a PDF, not just what you put on top of them. It works on your own computer and does not upload your files. By default, your changes are exported to a new file, so the original stays as it was.

## Features

**Edit the page**
- Change existing text, one line or a whole paragraph at a time, and keep the PDF's own font when possible
- Move, recolour and delete text and shapes; move, resize, replace and delete pictures
- Add text, pictures, rectangles, ellipses, lines and arrows
- Find and replace across all pages
- Supports right-to-left text, such as Persian and Arabic

**Comment and sign**
- Highlight, underline, strike out, draw freehand and add notes
- Draw your signature or use a picture of it

**Organise pages**
- Drag to reorder; rotate, duplicate and delete pages
- Insert blank pages or pages from another PDF
- Save selected pages as a new PDF, or split a PDF into several files

**Forms, links and page extras**
- Fill in form fields, and add text boxes, checkboxes and dropdown lists
- Add links to websites, e-mail addresses or other pages
- Add watermarks, page numbers, headers and footers

**Scans and privacy**
- Recognise text in scanned pages (OCR) in English and Persian
- Redact an area to remove its content for good
- Protect the exported PDF with a password (AES-256)

**Export**
- PDF, with optional picture compression for a smaller file
- PNG or JPG pictures of the pages
- Plain text

## Install

1. Download the `.exe` file from the [latest release](https://github.com/RezaXAfrasyabi/PDF_Editor/releases/latest).
2. Run it. There is nothing to install, and you don't need Python.

It needs 64-bit Windows.

## How to use

1. Open a PDF, or drop one on the window.
2. Double-click something to edit it, or an empty place to add text. Drag to move things.
3. Press `Ctrl+S` to export the result.

Right-click the page for more options, and press `Ctrl+Z` to undo a change.

### Shortcuts

| Keys | Action | Keys | Action |
| --- | --- | --- | --- |
| `Ctrl+O` | Open | `V` | Select |
| `Ctrl+S` | Export PDF | `H` | Hand |
| `Ctrl+Shift+S` | Export with options | `T` | Text |
| `Ctrl+Z` / `Ctrl+Y` | Undo / redo | `N` | Note |
| `Ctrl+F` | Find and replace | `P` | Pen |
| `Ctrl+D` | Duplicate | `M` / `U` / `K` | Highlight / underline / strike out |
| `Ctrl+Shift+P` | Insert picture | `R` / `O` / `L` / `A` | Rectangle / ellipse / line / arrow |
| `Ctrl+Shift+G` | Insert signature | `C` | Cover area |
| `Ctrl+0` | Fit page | `X` | Redact |

## Good to know

- **Cover is not redact.** *Cover area* only hides content, which stays in the file. Use *Redact* for anything private, then export.
- **Signatures are pictures.** They are not certified digital signatures.
- **Passwords are not kept.** If you open a protected PDF, the exported copy has no password unless you set one in *Export with options*.

## Run from source

You need Windows and Python 3.11 or newer.

```powershell
git clone https://github.com/RezaXAfrasyabi/PDF_Editor.git
cd PDF_Editor
python -m venv .venv
.venv\Scripts\python -m pip install PyMuPDF PySide6-Essentials
.venv\Scripts\python pdf_editor.py
```

Text recognition also needs language files, which the download above already includes. To use it from source, create a folder named `tessdata` next to `pdf_editor.py` and put these two files in it:

- [`eng.traineddata`](https://github.com/tesseract-ocr/tessdata_fast/raw/main/eng.traineddata) (English)
- [`fas.traineddata`](https://github.com/tesseract-ocr/tessdata_fast/raw/main/fas.traineddata) (Persian)

## Built with

- [PyMuPDF](https://github.com/pymupdf/PyMuPDF) to read and change PDFs
- [PySide6](https://doc.qt.io/qtforpython-6/) (Qt) for the interface
- [Tesseract](https://github.com/tesseract-ocr/tesseract) language data for text recognition

## License

Copyright (c) 2026 Reza Afrasyabi [rezaafrasyabi.com](https://rezaafrasyabi.com)

The code in this repository is under the [MIT License](LICENSE.md).

The libraries it uses have their own licenses. PyMuPDF is under [AGPL-3.0](https://www.gnu.org/licenses/agpl-3.0.html) or a commercial license from Artifex, so the Windows download, which includes it, is also subject to those terms.

## Author

Made by **Reza Afrasyabi** · [rezaafrasyabi.com](https://rezaafrasyabi.com)

