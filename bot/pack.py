"""Один PDF на A4 для FBS-поставки: этикетки товаров + этикетки заказов + акт.

Этикетки Uzum ставятся на листы A4 в своём настоящем размере (как их отдаёт Uzum), сеткой,
с тонкими линиями реза. Акт добавляется в конце, вписанным в A4.
"""
import io
import math

from pypdf import PdfReader, PdfWriter, PageObject, Transformation
from pypdf.generic import RectangleObject

MM = 72 / 25.4
A4_W, A4_H = 210 * MM, 297 * MM
MARGIN = 8 * MM
GAP = 3 * MM


def _pages(pdf_bytes):
    return list(PdfReader(io.BytesIO(pdf_bytes)).pages)


def _size(page):
    box = page.cropbox or page.mediabox
    w, h = float(box.width), float(box.height)
    rot = int(page.get("/Rotate") or 0) % 180
    return (h, w) if rot else (w, h)


def _cut_marks(page, x, y, w, h):
    """Тонкая серая рамка вокруг этикетки — по ней резать."""
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(A4_W, A4_H))
    c.setStrokeGray(0.7)
    c.setLineWidth(0.3)
    c.setDash(2, 2)
    c.rect(x, y, w, h)
    c.save()
    page.merge_page(PdfReader(io.BytesIO(buf.getvalue())).pages[0])


def _title(page, text):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(A4_W, A4_H))
    font = "Helvetica"
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/usr/share/fonts/dejavu/DejaVuSans.ttf"):
        try:
            pdfmetrics.registerFont(TTFont("DejaVu", path))
            font = "DejaVu"
            break
        except Exception:
            continue
    if font != "DejaVu":   # нет шрифта с кириллицей — без подписи
        return
    c.setFont(font, 8)
    c.setFillGray(0.45)
    c.drawString(MARGIN, A4_H - MARGIN + 2.5 * MM, text)
    c.save()
    page.merge_page(PdfReader(io.BytesIO(buf.getvalue())).pages[0])


def impose(label_pages, writer, title=""):
    """Разложить этикетки на листы A4 в натуральном размере."""
    if not label_pages:
        return
    usable_w, usable_h = A4_W - 2 * MARGIN, A4_H - 2 * MARGIN
    page, x, y, row_h = None, 0, 0, 0
    for src in label_pages:
        w, h = _size(src)
        scale = 1.0
        if w > usable_w or h > usable_h:          # больше листа — уменьшаем, иначе 1:1
            scale = min(usable_w / w, usable_h / h)
        w, h = w * scale, h * scale
        if page is not None and x + w > usable_w + 0.1:   # новая строка
            x, y, row_h = 0, y + row_h + GAP, 0
        if page is None or y + h > usable_h + 0.1:         # новый лист
            page = PageObject.create_blank_page(width=A4_W, height=A4_H)
            writer.add_page(page)
            page = writer.pages[-1]
            if title:
                _title(page, title)
            x, y, row_h = 0, 0, 0
        px, py = MARGIN + x, A4_H - MARGIN - y - h
        box = src.cropbox or src.mediabox
        t = Transformation().translate(-float(box.left), -float(box.bottom)).scale(scale).translate(px, py)
        page.merge_transformed_page(src, t)
        _cut_marks(page, px, py, w, h)
        x += w + GAP
        row_h = max(row_h, h)


def append_fit(pages, writer):
    """Добавить страницы (акт) вписанными в A4."""
    for src in pages:
        w, h = _size(src)
        if abs(w - A4_W) < 3 and abs(h - A4_H) < 3:
            writer.add_page(src)
            continue
        scale = min(A4_W / w, A4_H / h)
        page = PageObject.create_blank_page(width=A4_W, height=A4_H)
        writer.add_page(page)
        page = writer.pages[-1]
        box = src.cropbox or src.mediabox
        dx, dy = (A4_W - w * scale) / 2, (A4_H - h * scale) / 2
        page.merge_transformed_page(src, Transformation().translate(-float(box.left), -float(box.bottom))
                                    .scale(scale).translate(dx, dy))


def build(sku_pdf=None, order_pdfs=(), act_pdfs=(), title=""):
    """sku_pdf: bytes PDF этикеток товара; order_pdfs: [bytes]; act_pdfs: [bytes]. → bytes A4 PDF."""
    w = PdfWriter()
    if sku_pdf:
        impose(_pages(sku_pdf), w, (title + " · этикетки товаров").strip(" ·"))
    order_pages = [p for b in order_pdfs for p in _pages(b)]
    impose(order_pages, w, (title + " · этикетки заказов").strip(" ·"))
    for a in act_pdfs:
        append_fit(_pages(a), w)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()
