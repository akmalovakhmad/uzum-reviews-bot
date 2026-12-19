"""Один PDF на A4 для FBS-поставки: этикетки товаров + этикетки заказов + акт.

Каждая этикетка Uzum отрисовывается так, как её показывает просмотрщик PDF (с поворотом и обрезкой по
странице), в высоком разрешении (600 dpi), и ставится на лист A4 в ячейку точного размера:
этикетка товара 48,5×25,4 мм (сетка 4×11), этикетка заказа 43×25 мм (как на листе из кабинета Uzum).
Если этикетка «стоит» поперёк ячейки, её разворачивают, чтобы текст читался ровно.
Акт добавляется в конце, вписанным в A4.
"""
import io
import os

import pypdfium2 as pdfium
from pypdf import PdfReader, PdfWriter, PageObject, Transformation
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

MM = 72 / 25.4
A4_W, A4_H = 210 * MM, 297 * MM
MARGIN = 5 * MM          # поле листа (принтеры не печатают у самого края)
DPI = 600
SKU_SIZE = (48.5, 25.4)  # этикетка товара Uzum, мм
ORDER_SIZE = tuple(float(x) for x in os.getenv("ORDER_LABEL_MM", "43x25").lower().split("x"))
# в какую сторону поворачивать этикетку, если она поперёк ячейки: -90 (по часовой) или 90
TURN = int(os.getenv("LABEL_TURN", "-90"))
ORDER_GAP = float(os.getenv("ORDER_LABEL_GAP_MM", "5"))   # расстояние между этикетками заказов, мм


def _images(pdf_bytes):
    """Каждая страница PDF → картинка (как в просмотрщике: поворот и обрезка уже учтены)."""
    doc = pdfium.PdfDocument(pdf_bytes)
    return [doc[i].render(scale=DPI / 72).to_pil().convert("L") for i in range(len(doc))]


def _trim(img):
    """Срезать пустые белые поля вокруг этикетки."""
    box = img.point(lambda v: 0 if v > 245 else 255).getbbox()
    if not box:
        return img
    pad = int(DPI / 25.4)   # 1 мм воздуха
    l, t, r, b = box
    return img.crop((max(0, l - pad), max(0, t - pad), min(img.width, r + pad), min(img.height, b + pad)))


def _is_sheet(img):
    return img.width > 150 / 25.4 * DPI and img.height > 200 / 25.4 * DPI   # уже лист A4


def _png(img):
    b = io.BytesIO()
    img.save(b, "PNG")
    return ImageReader(io.BytesIO(b.getvalue()))


def impose(images, c, cell_mm, trim=True, gap_mm=0):
    """Разложить картинки этикеток на листы A4 сеткой ячеек cell_mm по центру листа."""
    if not images:
        return
    cw, ch = cell_mm[0] * MM, cell_mm[1] * MM
    g = gap_mm * MM
    cols = max(1, int((A4_W - 2 * MARGIN + g + 0.1) // (cw + g)))
    rows = max(1, int((A4_H - 2 * MARGIN + g + 0.1) // (ch + g)))
    mx = (A4_W - cols * cw - (cols - 1) * g) / 2
    my = (A4_H - rows * ch - (rows - 1) * g) / 2
    for n, img in enumerate(images):
        k = n % (cols * rows)
        if k == 0 and n:
            c.showPage()
        col, row = k % cols, k // cols
        x, y = mx + col * (cw + g), A4_H - my - (row + 1) * ch - row * g
        if trim:
            img = _trim(img)
        if (img.width > img.height) != (cw > ch):      # поперёк ячейки — развернуть
            img = img.rotate(TURN, expand=True)
        s = min(cw / img.width, ch / img.height)
        w, h = img.width * s, img.height * s
        if not trim and abs((img.width / img.height) - (cw / ch)) < 0.08 * (cw / ch):
            w, h = cw, ch    # пропорции совпадают — ровно во всю ячейку
        c.drawImage(_png(img), x + (cw - w) / 2, y + (ch - h) / 2, w, h)
        if g:   # отдельные этикетки: пунктир реза посередине промежутка
            c.setStrokeGray(0.55)
            c.setLineWidth(0.4)
            c.setDash(3, 2)
            c.rect(x - g / 2, y - g / 2, cw + g, ch + g)
            c.setDash()
        else:   # лист наклеек: тонкая рамка
            c.setStrokeGray(0.82)
            c.setLineWidth(0.25)
            c.rect(x, y, cw, ch)
    c.showPage()


def _labels_pdf(sku_pdf, order_pdfs):
    sku_imgs = _images(sku_pdf) if sku_pdf else []
    order_imgs = [im for b in order_pdfs for im in _images(b)]
    sheets = [im for im in order_imgs if _is_sheet(im)]
    order_imgs = [im for im in order_imgs if not _is_sheet(im)]
    if not (sku_imgs or order_imgs or sheets):
        return None
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(A4_W, A4_H))
    impose(sku_imgs, c, SKU_SIZE, trim=False)   # страница Uzum = 48,5×25,4 целиком, без обрезки
    impose(order_imgs, c, ORDER_SIZE, gap_mm=ORDER_GAP)
    for im in sheets:   # Uzum сам прислал лист A4 — как есть
        c.drawImage(_png(im), 0, 0, A4_W, A4_H)
        c.showPage()
    c.save()
    return buf.getvalue()


def append_fit(pdf_bytes, writer):
    """Добавить страницы (акт) вписанными в A4."""
    for src in PdfReader(io.BytesIO(pdf_bytes)).pages:
        if int(src.get("/Rotate") or 0) % 360:
            src.transfer_rotation_to_content()
        box = src.cropbox or src.mediabox
        w, h = float(box.width), float(box.height)
        if abs(w - A4_W) < 3 and abs(h - A4_H) < 3:
            writer.add_page(src)
            continue
        scale = min(A4_W / w, A4_H / h)
        page = PageObject.create_blank_page(width=A4_W, height=A4_H)
        writer.add_page(page)
        page = writer.pages[-1]
        dx, dy = (A4_W - w * scale) / 2, (A4_H - h * scale) / 2
        page.merge_transformed_page(src, Transformation().translate(-float(box.left), -float(box.bottom))
                                    .scale(scale).translate(dx, dy))


def build(sku_pdf=None, order_pdfs=(), act_pdfs=(), title=""):
    """sku_pdf: bytes PDF этикеток товара; order_pdfs: [bytes]; act_pdfs: [bytes]. → bytes A4 PDF."""
    w = PdfWriter()
    labels = _labels_pdf(sku_pdf, list(order_pdfs))
    if labels:
        for p in PdfReader(io.BytesIO(labels)).pages:
            w.add_page(p)
    for a in act_pdfs:
        append_fit(a, w)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()
