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
MARGIN = 5 * MM      # поле листа (принтеры не печатают у самого края)
GAP = 0              # этикетки вплотную, как в кабинете Uzum; режем по тонким линиям
SKU_SIZE = (48.5, 25.4)   # этикетка товара Uzum, мм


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
    c.setStrokeGray(0.8)
    c.setLineWidth(0.25)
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


def _is_sheet(page):
    w, h = _size(page)
    return w > 150 * MM and h > 200 * MM    # уже лист A4 (Uzum сам разложил) — не трогаем


def impose(label_pages, writer, title="", target_mm=None):
    """Разложить этикетки на листы A4. target_mm=(ш, в) — привести к точному размеру, иначе натуральный."""
    sheets = [p for p in label_pages if _is_sheet(p)]
    label_pages = [p for p in label_pages if not _is_sheet(p)]
    append_fit(sheets, writer)
    if not label_pages:
        return
    usable_w, usable_h = A4_W - 2 * MARGIN, A4_H - 2 * MARGIN
    mx, my = MARGIN, MARGIN
    if target_mm:   # стандартный лист наклеек A4 (48,5×25,4 → 4×11 = 44 шт.): сетка по центру листа
        cw, ch = target_mm[0] * MM, target_mm[1] * MM
        cols, rows = int((usable_w + 0.1) // cw), int((usable_h + 0.1) // ch)
        mx, my = (A4_W - cols * cw) / 2, (A4_H - rows * ch) / 2
        usable_w, usable_h = cols * cw, rows * ch
        title = ""   # лист наклеек без подписи
    page, x, y, row_h = None, 0, 0, 0
    for src in label_pages:
        sw, sh = _size(src)
        if target_mm:   # ячейка ровно 48,5×25,4 мм, содержимое вписано по центру
            w, h = target_mm[0] * MM, target_mm[1] * MM
            if (sw > sh) != (w > h):
                w, h = h, w
            scale = min(w / sw, h / sh)
        else:
            scale = 1.0
            if sw > usable_w or sh > usable_h:   # больше листа — уменьшаем
                scale = min(usable_w / sw, usable_h / sh)
            w, h = sw * scale, sh * scale
        if page is not None and x + w > usable_w + 0.1:   # новая строка
            x, y, row_h = 0, y + row_h + GAP, 0
        if page is None or y + h > usable_h + 0.1:         # новый лист
            page = PageObject.create_blank_page(width=A4_W, height=A4_H)
            writer.add_page(page)
            page = writer.pages[-1]
            if title:
                _title(page, title)
            x, y, row_h = 0, 0, 0
        px, py = mx + x, A4_H - my - y - h
        box = src.cropbox or src.mediabox
        ox, oy = (w - sw * scale) / 2, (h - sh * scale) / 2
        t = Transformation().translate(-float(box.left), -float(box.bottom)).scale(scale).translate(px + ox, py + oy)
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
        impose(_pages(sku_pdf), w, (title + " · этикетки товаров 48,5×25,4 мм").strip(" ·"), target_mm=SKU_SIZE)
    order_pages = [p for b in order_pdfs for p in _pages(b)]
    impose(order_pages, w, (title + " · этикетки заказов").strip(" ·"))
    for a in act_pdfs:
        append_fit(_pages(a), w)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()
