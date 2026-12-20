"""Duplex Printer Calibration & Lossless PDF Toolkit Engine.

Provides:
- Print-shop grade 2-page Duplex Calibration Test PDF (mm rulers, corner skew reticles, 100mm scale check)
- Lossless external PDF X/Y page shifting (BackAlign / Duplex offset fix) via pypdf
- Lossless Front + Back PDF interleaving (with reverse-back & single-back repeat options)
- Lossless multi-PDF merging
- Page operations: rotate, reverse, delete, extract, and ink-saving grayscale playtest conversion
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import tempfile
from typing import Callable, Optional

from fpdf import FPDF
from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter, Transformation
import pypdfium2 as pdfium

from core.pdf_utils import create_pdf, resolve_page_size, set_pdf_dashed, set_pdf_solid
from engine.pdf_extractor import parse_page_selection


MM_TO_PT = 72.0 / 25.4
PT_TO_MM = 25.4 / 72.0


def _register_unicode_font(pdf: FPDF) -> tuple[str, bool]:
    """Register a system TrueType font with full Turkish Unicode support if available.

    Returns (font_family_name, has_unicode).
    """
    candidates = [
        (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"),
        (r"C:\Windows\Fonts\tahoma.ttf", r"C:\Windows\Fonts\tahomabd.ttf"),
        (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\segoeuib.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    for reg_path, bold_path in candidates:
        if os.path.isfile(reg_path):
            try:
                pdf.add_font("StudioUI", "", reg_path)
                if os.path.isfile(bold_path):
                    pdf.add_font("StudioUI", "B", bold_path)
                else:
                    pdf.add_font("StudioUI", "B", reg_path)
                return "StudioUI", True
            except Exception:
                continue
    return "Helvetica", False


def _safe_txt(text: str, has_unicode: bool) -> str:
    if has_unicode:
        return text
    tr_map = str.maketrans("çÇğĞıİöÖşŞüÜ—•→", "cCgGiIoOsSuU--*")
    return text.translate(tr_map)


# ══════════════════════════════════════════════════════════════════════════════
#  1. Duplex Calibration Test Sheet Generator
# ══════════════════════════════════════════════════════════════════════════════
def _draw_ruler_reticle(
    pdf: FPDF,
    cx: float,
    cy: float,
    span_mm: int,
    font_name: str,
    has_unicode: bool,
    show_labels: bool = True,
) -> None:
    """Draw a precision black crosshair with 1 mm ruler ticks on the FRONT sheet.

    Sign convention (hold FRONT facing you against a light source, long-edge duplex flip):
      - Horizontal X axis: -span (LEFT) ... 0 ... +span (RIGHT)
      - Vertical Y axis:   +span (UP)   ... 0 ... -span (DOWN)
    Reading the exact (X, Y) tick where the red BACK crosshair shines through gives the
    exact signed (offset_x_mm, offset_y_mm) correction to enter directly into Ultimate PnP Studio!
    """
    pdf.set_draw_color(20, 22, 28)
    pdf.set_text_color(20, 22, 28)
    set_pdf_solid(pdf)

    # Main crosshair axes
    pdf.set_line_width(0.22)
    pdf.line(cx - span_mm - 2.0, cy, cx + span_mm + 2.0, cy)
    pdf.line(cx, cy - span_mm - 2.0, cx, cy + span_mm + 2.0)

    # Outer concentric reference circle (r = 5 mm)
    if span_mm >= 6:
        pdf.set_draw_color(140, 145, 160)
        pdf.set_line_width(0.14)
        pdf.ellipse(cx - 5.0, cy - 5.0, 10.0, 10.0, style="D")
        if span_mm >= 10:
            pdf.ellipse(cx - 10.0, cy - 10.0, 20.0, 20.0, style="D")
        pdf.set_draw_color(20, 22, 28)

    # 1 mm tick marks along X and Y
    for mm in range(-span_mm, span_mm + 1):
        if mm == 0:
            continue
        is_major = (mm % 5 == 0)
        tick = 2.6 if is_major else 1.25
        pdf.set_line_width(0.22 if is_major else 0.13)

        # Horizontal X axis: +mm is RIGHT
        tx = cx + mm
        pdf.line(tx, cy - tick, tx, cy + tick)

        # Vertical Y axis: +mm is UP (so y_pdf = cy - mm)
        ty = cy - mm
        pdf.line(cx - tick, ty, cx + tick, ty)

        if show_labels and is_major:
            pdf.set_font(font_name, "B", 6.5)
            lbl_x = f"{mm:+d}"
            # Pinwheel quadrant layout prevents any overlap near (±5, ±5):
            # -X labels sit ABOVE the X-axis (Q2); +X labels sit BELOW the X-axis (Q4)
            y_lbl_x = (cy - 6.0) if mm < 0 else (cy + 3.2)
            pdf.set_xy(tx - 4.0, y_lbl_x)
            pdf.cell(8.0, 3.0, lbl_x, align="C")

            lbl_y = f"{mm:+d}"
            # +Y labels sit RIGHT of the Y-axis (Q1); -Y labels sit LEFT of the Y-axis (Q3)
            if mm > 0:
                pdf.set_xy(cx + 3.2, ty - 1.5)
                pdf.cell(8.0, 3.0, lbl_y, align="L")
            else:
                pdf.set_xy(cx - 11.2, ty - 1.5)
                pdf.cell(8.0, 3.0, lbl_y, align="R")

    if show_labels:
        pdf.set_font(font_name, "B", 7.5)
        pdf.set_text_color(20, 95, 145)
        pdf.set_xy(cx + span_mm + 3.0, cy - 2.0)
        pdf.cell(14.0, 4.0, "+X (mm)", align="L")
        pdf.set_xy(cx - span_mm - 17.0, cy - 2.0)
        pdf.cell(14.0, 4.0, "-X", align="R")
        pdf.set_xy(cx - 8.0, cy - span_mm - 6.5)
        pdf.cell(16.0, 4.0, "+Y (mm)", align="C")
        pdf.set_xy(cx - 8.0, cy + span_mm + 2.5)
        pdf.cell(16.0, 4.0, "-Y", align="C")
        pdf.set_text_color(20, 22, 28)


def _draw_back_target(pdf: FPDF, cx: float, cy: float, radius_mm: float = 10.0) -> None:
    """Draw a high-contrast crimson-red target on the BACK sheet to shine clearly through paper."""
    pdf.set_draw_color(215, 28, 52)
    set_pdf_solid(pdf)

    # Bold center cross
    pdf.set_line_width(0.35)
    pdf.line(cx - radius_mm, cy, cx + radius_mm, cy)
    pdf.line(cx, cy - radius_mm, cx, cy + radius_mm)

    # Crisp bullseye rings + center dot
    pdf.set_line_width(0.25)
    pdf.ellipse(cx - 2.0, cy - 2.0, 4.0, 4.0, style="D")
    if radius_mm >= 8.0:
        pdf.set_line_width(0.18)
        pdf.ellipse(cx - 5.0, cy - 5.0, 10.0, 10.0, style="D")

    pdf.set_fill_color(215, 28, 52)
    pdf.ellipse(cx - 0.55, cy - 0.55, 1.1, 1.1, style="F")


def generate_duplex_calibration_pdf(
    output_path: str,
    page_size_name: str = "A4 Dikey",
    custom_w_mm: float = 210.0,
    custom_h_mm: float = 297.0,
) -> str:
    """Generate a 2-page precision Duplex Calibration Test PDF (Front + Back).

    Print Page 1 & Page 2 double-sided (100% / Actual Size, flip on long edge), hold Page 1
    up to light, and read the exact (X, Y) mm coordinates where the red Back target sits.
    """
    w_mm, h_mm, fmt, ori = resolve_page_size(page_size_name, custom_w_mm, custom_h_mm)
    pdf = create_pdf(w_mm, h_mm, fmt, ori)
    font_name, has_unicode = _register_unicode_font(pdf)

    cx = w_mm / 2.0
    cy = h_mm / 2.0
    margin_corner = 26.0
    corners = [
        (margin_corner, margin_corner),
        (w_mm - margin_corner, margin_corner),
        (margin_corner, h_mm - margin_corner),
        (w_mm - margin_corner, h_mm - margin_corner),
    ]

    # ── PAGE 1: FRONT (ÖN YÜZ) ───────────────────────────────────────────────
    pdf.add_page()

    # Subtle page border guide at 10 mm inset
    pdf.set_draw_color(195, 200, 210)
    pdf.set_line_width(0.15)
    set_pdf_dashed(pdf, dash=2.0, gap=2.0)
    pdf.rect(10.0, 10.0, w_mm - 20.0, h_mm - 20.0, style="D")
    set_pdf_solid(pdf)

    # Header
    pdf.set_text_color(20, 22, 28)
    pdf.set_font(font_name, "B", 13)
    pdf.set_xy(42.0, 15.0)
    pdf.cell(w_mm - 84.0, 6.0, _safe_txt("ULTIMATE PNP STUDIO — DUPLEX KALİBRASYON", has_unicode), align="C")

    pdf.set_font(font_name, "", 8.5)
    pdf.set_text_color(70, 75, 88)
    pdf.set_xy(42.0, 22.0)
    pdf.cell(
        w_mm - 84.0,
        5.0,
        _safe_txt(f"SAYFA 1 / 2 • ÖN YÜZ (FRONT)  |  {page_size_name} ({w_mm:.1f} × {h_mm:.1f} mm)", has_unicode),
        align="C",
    )

    # 4 corner micro-reticles (±5 mm) to detect skew/rotation
    for kx, ky in corners:
        _draw_ruler_reticle(pdf, kx, ky, span_mm=5, font_name=font_name, has_unicode=has_unicode, show_labels=False)

    # 100 mm × 100 mm scale verification frame centered around (cx, cy)
    box_x = cx - 50.0
    box_y = cy - 50.0
    pdf.set_draw_color(115, 122, 138)
    pdf.set_line_width(0.22)
    pdf.rect(box_x, box_y, 100.0, 100.0, style="D")

    pdf.set_font(font_name, "", 7.5)
    pdf.set_text_color(80, 86, 100)
    pdf.set_xy(box_x, box_y - 4.5)
    pdf.cell(100.0, 4.0, _safe_txt("←  Ölçek Kontrol Çerçevesi: Tam 100.0 mm × 100.0 mm olmalıdır  →", has_unicode), align="C")

    # Main center precision millimeter reticle (±15 mm)
    _draw_ruler_reticle(pdf, cx, cy, span_mm=15, font_name=font_name, has_unicode=has_unicode, show_labels=True)

    # Bottom Turkish instructions card
    inst_w = min(w_mm - 76.0, 146.0)
    inst_x = (w_mm - inst_w) / 2.0
    inst_y = h_mm - 56.0
    pdf.set_draw_color(170, 175, 188)
    pdf.set_fill_color(246, 247, 250)
    pdf.set_line_width(0.2)
    pdf.rect(inst_x, inst_y, inst_w, 38.0, style="DF")

    pdf.set_text_color(20, 22, 28)
    pdf.set_font(font_name, "B", 8.5)
    pdf.set_xy(inst_x + 4.0, inst_y + 3.0)
    pdf.cell(inst_w - 8.0, 4.5, _safe_txt("NASIL ÖLÇÜLÜR? (4 ADIMDA SIFIR KAYMA)", has_unicode), align="L")

    steps_text = [
        "1. Bu 2 sayfayı yazıcınızdan 'Gerçek Boyut (%100 / Ölçekleme Yok)' ve 'Çift Yüzlü (Uzun Kenar)' ile basın.",
        "2. Önce ortadaki kareyi cetvelle ölçün: tam 100.0 mm değilse yazıcı sürücüsünde ölçeklemeyi kapatın.",
        "3. Kağıdı ÖN YÜZ size bakacak şekilde ışığa/pencereye tutun; arka yüzdeki KIRMIZI artı (+) görünecektir.",
        "4. Kırmızı artının siyah cetveldeki (X, Y) mm değerini okuyup Ultimate PnP Studio profilinize kaydedin.",
    ]
    pdf.set_font(font_name, "", 7.3)
    pdf.set_text_color(45, 50, 60)
    for i, line in enumerate(steps_text):
        pdf.set_xy(inst_x + 4.0, inst_y + 9.0 + i * 6.5)
        pdf.cell(inst_w - 8.0, 5.5, _safe_txt(line, has_unicode), align="L")

    # ── PAGE 2: BACK (ARKA YÜZ) ──────────────────────────────────────────────
    pdf.add_page()

    # Subtle red page border at 10 mm inset
    pdf.set_draw_color(235, 165, 175)
    pdf.set_line_width(0.15)
    set_pdf_dashed(pdf, dash=2.0, gap=2.0)
    pdf.rect(10.0, 10.0, w_mm - 20.0, h_mm - 20.0, style="D")
    set_pdf_solid(pdf)

    pdf.set_text_color(195, 32, 55)
    pdf.set_font(font_name, "B", 11)
    pdf.set_xy(42.0, 16.0)
    pdf.cell(w_mm - 84.0, 6.0, _safe_txt("SAYFA 2 / 2 • ARKA YÜZ (BACK TARGET)", has_unicode), align="C")

    # Corner red targets (mirror-symmetric to front corners!)
    for kx, ky in corners:
        _draw_back_target(pdf, kx, ky, radius_mm=5.5)

    # Center large crimson target
    _draw_back_target(pdf, cx, cy, radius_mm=12.0)

    # Matching 100 mm dashed red corner ticks
    pdf.set_draw_color(215, 28, 52)
    pdf.set_line_width(0.22)
    tk_len = 6.0
    for rx, ry, sx, sy in (
        (box_x, box_y, 1, 1),
        (box_x + 100.0, box_y, -1, 1),
        (box_x, box_y + 100.0, 1, -1),
        (box_x + 100.0, box_y + 100.0, -1, -1),
    ):
        pdf.line(rx, ry, rx + sx * tk_len, ry)
        pdf.line(rx, ry, rx, ry + sy * tk_len)

    parent = os.path.dirname(os.path.abspath(output_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    pdf.output(output_path)
    return output_path


# ══════════════════════════════════════════════════════════════════════════════
#  2. External PDF X/Y Alignment (Lossless Vector Shift / BackAlign)
# ══════════════════════════════════════════════════════════════════════════════
def shift_pdf_pages(
    input_path: str,
    output_path: str,
    offset_x_mm: float,
    offset_y_mm: float,
    page_mode: str = "even",
    custom_expr: str = "",
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> tuple[int, int]:
    """Losslessly shift selected pages of an existing PDF by (offset_x_mm, offset_y_mm).

    Coordinate convention matches Proxy Maker:
      +X moves content RIGHT
      +Y moves content DOWN (translated to -Y in native PDF coordinate space)

    Returns (shifted_page_count, total_page_count).
    """
    reader = PdfReader(input_path)
    total = len(reader.pages)
    if total == 0:
        raise ValueError("PDF dosyasında sayfa bulunamadı.")

    target_set = set(parse_page_selection(page_mode, custom_expr, total))
    tx = float(offset_x_mm) * MM_TO_PT
    ty = -float(offset_y_mm) * MM_TO_PT
    do_shift = (abs(tx) > 1e-4) or (abs(ty) > 1e-4)

    writer = PdfWriter()
    shifted_count = 0

    for idx, page in enumerate(reader.pages):
        w_page = writer.add_page(page)
        if idx in target_set and do_shift:
            # Normalize rotated pages so +X / +Y shift always matches visual screen/print axes
            try:
                if getattr(w_page, "rotation", 0):
                    w_page.transfer_rotation_to_content()
            except Exception:
                pass
            w_page.add_transformation(Transformation().translate(tx=tx, ty=ty))
            shifted_count += 1
        if on_progress:
            on_progress(idx + 1, total)

    parent = os.path.dirname(os.path.abspath(output_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(output_path, "wb") as f:
        writer.write(f)
    return shifted_count, total


# ══════════════════════════════════════════════════════════════════════════════
#  3. Front + Back PDF Interleaver
# ══════════════════════════════════════════════════════════════════════════════
def interleave_front_back_pdfs(
    front_pdf: str,
    back_pdf: str,
    output_path: str,
    reverse_backs: bool = False,
    repeat_single_back: bool = True,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> int:
    """Losslessly interleave Fronts and Backs into F1, B1, F2, B2, ...

    - If reverse_backs=True, back pages are taken in reverse order (Bn..B1).
    - If back_pdf has 1 page and repeat_single_back=True, that single back is paired
      after every front page.
    Returns total output page count.
    """
    f_reader = PdfReader(front_pdf)
    b_reader = PdfReader(back_pdf)

    n_front = len(f_reader.pages)
    n_back = len(b_reader.pages)
    if n_front == 0:
        raise ValueError("Ön yüz PDF dosyasında sayfa yok.")
    if n_back == 0:
        raise ValueError("Arka yüz PDF dosyasında sayfa yok.")

    back_indices = list(range(n_back))
    if reverse_backs:
        back_indices.reverse()

    writer = PdfWriter()
    out_pages = 0
    total_steps = max(n_front, n_back)

    for i in range(total_steps):
        if i < n_front:
            writer.add_page(f_reader.pages[i])
            out_pages += 1

        if n_back == 1 and repeat_single_back and i < n_front:
            writer.add_page(b_reader.pages[0])
            out_pages += 1
        elif i < n_back:
            writer.add_page(b_reader.pages[back_indices[i]])
            out_pages += 1

        if on_progress:
            on_progress(i + 1, total_steps)

    parent = os.path.dirname(os.path.abspath(output_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(output_path, "wb") as f:
        writer.write(f)
    return out_pages


# ══════════════════════════════════════════════════════════════════════════════
#  4. Multi-PDF Merger
# ══════════════════════════════════════════════════════════════════════════════
def merge_pdfs(
    input_paths: list[str],
    output_path: str,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> int:
    """Losslessly merge multiple PDFs in the given order. Returns total merged page count."""
    valid_paths = [p for p in input_paths if p and os.path.isfile(p)]
    if not valid_paths:
        raise ValueError("Birleştirilecek geçerli PDF bulunamadı.")

    writer = PdfWriter()
    total_pages = 0
    total_files = len(valid_paths)
    for idx, path in enumerate(valid_paths):
        reader = PdfReader(path)
        for page in reader.pages:
            writer.add_page(page)
            total_pages += 1
        if on_progress:
            on_progress(idx + 1, total_files)

    if total_pages == 0:
        raise ValueError("Seçilen PDF dosyalarında sayfa bulunamadı.")

    parent = os.path.dirname(os.path.abspath(output_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(output_path, "wb") as f:
        writer.write(f)
    return total_pages


# ══════════════════════════════════════════════════════════════════════════════
#  5. Page Operations & Grayscale Playtest Converter
# ══════════════════════════════════════════════════════════════════════════════
def transform_pdf_pages(
    input_path: str,
    output_path: str,
    action: str,
    page_mode: str = "all",
    custom_expr: str = "",
    rotation_deg: int = 90,
    grayscale_dpi: int = 200,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> int:
    """Apply a page-level transformation to a PDF and save to output_path.

    Supported actions:
      - 'rotate':    rotate selected pages clockwise by rotation_deg (90, 180, 270)
      - 'reverse':   reverse page order of entire document
      - 'delete':    delete selected pages, keep remaining
      - 'extract':   keep ONLY selected pages
      - 'grayscale': convert selected pages to ink-saving grayscale playtest PDF
    Returns output page count.
    """
    act = action.lower().strip()
    parent = os.path.dirname(os.path.abspath(output_path))
    if parent:
        os.makedirs(parent, exist_ok=True)

    if act == "grayscale":
        return _convert_pdf_grayscale(
            input_path=input_path,
            output_path=output_path,
            page_mode=page_mode,
            custom_expr=custom_expr,
            dpi=grayscale_dpi,
            on_progress=on_progress,
        )

    reader = PdfReader(input_path)
    total = len(reader.pages)
    if total == 0:
        raise ValueError("PDF dosyasında sayfa bulunamadı.")

    selected = parse_page_selection(page_mode, custom_expr, total)
    selected_set = set(selected)
    writer = PdfWriter()
    out_count = 0

    if act == "rotate":
        deg = int(rotation_deg) % 360
        for idx, page in enumerate(reader.pages):
            if idx in selected_set and deg:
                page.rotate(deg)
            writer.add_page(page)
            out_count += 1
            if on_progress:
                on_progress(idx + 1, total)

    elif act == "reverse":
        for step, idx in enumerate(range(total - 1, -1, -1)):
            writer.add_page(reader.pages[idx])
            out_count += 1
            if on_progress:
                on_progress(step + 1, total)

    elif act == "delete":
        kept = [i for i in range(total) if i not in selected_set]
        if not kept:
            raise ValueError("Tüm sayfalar silinemez; en az 1 sayfa kalmalıdır.")
        for step, idx in enumerate(kept):
            writer.add_page(reader.pages[idx])
            out_count += 1
            if on_progress:
                on_progress(step + 1, len(kept))

    elif act == "extract":
        if not selected:
            raise ValueError("Ayrılacak geçerli sayfa seçimi bulunamadı.")
        for step, idx in enumerate(selected):
            writer.add_page(reader.pages[idx])
            out_count += 1
            if on_progress:
                on_progress(step + 1, len(selected))
    else:
        raise ValueError(f"Desteklenmeyen işlem: {action}")

    with open(output_path, "wb") as f:
        writer.write(f)
    return out_count


def _convert_pdf_grayscale(
    input_path: str,
    output_path: str,
    page_mode: str = "all",
    custom_expr: str = "",
    dpi: int = 200,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> int:
    """Render selected PDF pages into crisp, ink-saving grayscale playtest pages."""
    doc = pdfium.PdfDocument(input_path)
    try:
        total = len(doc)
        if total == 0:
            raise ValueError("PDF dosyasında sayfa bulunamadı.")
        selected = parse_page_selection(page_mode, custom_expr, total)
        if not selected:
            raise ValueError("Gri tonlama için geçerli sayfa bulunamadı.")

        scale = max(72, min(400, int(dpi))) / 72.0
        pdf = FPDF(unit="mm")
        pdf.set_auto_page_break(False)
        pdf.set_margins(0, 0, 0)

        with tempfile.TemporaryDirectory() as tmpdir:
            for step, idx in enumerate(selected):
                w_pt, h_pt = doc.get_page_size(idx)
                w_mm = w_pt * PT_TO_MM
                h_mm = h_pt * PT_TO_MM

                page = doc[idx]
                try:
                    bmp = page.render(scale=scale)
                    pil_rgb = bmp.to_pil().convert("RGB")
                    bmp.close()
                finally:
                    page.close()

                # Convert to clean grayscale + gentle autocontrast for low-ink crispness
                gray = ImageOps.grayscale(pil_rgb)
                gray_rgb = gray.convert("RGB")

                tmp_jpg = os.path.join(tmpdir, f"g_{idx:04d}.jpg")
                gray_rgb.save(tmp_jpg, format="JPEG", quality=88, subsampling=0)

                pdf.add_page(format=(w_mm, h_mm))
                pdf.image(tmp_jpg, x=0, y=0, w=w_mm, h=h_mm)

                if on_progress:
                    on_progress(step + 1, len(selected))

        pdf.output(output_path)
        return len(selected)
    finally:
        doc.close()


# ══════════════════════════════════════════════════════════════════════════════
#  6. Images -> Multi-Page PDF Packager (A4/A5 & Native-Size Max-A4)
# ══════════════════════════════════════════════════════════════════════════════
IMAGE_PDF_PAGE_MODES: dict[str, tuple[Optional[float], Optional[float]]] = {
    "A4 Dikey":                       (210.0, 297.0),
    "A4 Yatay":                       (297.0, 210.0),
    "A5 Dikey":                       (148.0, 210.0),
    "A5 Yatay":                       (210.0, 148.0),
    "Kendi Boyutu (Maks. A4 Oto)":    (None, None),
    "Kendi Boyutu (Maks. A4 Dikey)":  (None, None),
    "Kendi Boyutu (Maks. A4 Yatay)":  (None, None),
}


@dataclass
class ImageToPdfConfig:
    page_mode: str = "A4 Dikey"
    fit_mode: str = "contain"          # 'contain' | 'cover' | 'actual'
    margin_mm: float = 0.0
    auto_orient: bool = False          # auto-flip A4/A5 orientation to match image aspect
    default_dpi: int = 300             # fallback DPI when metadata missing (or forced)
    use_image_dpi: bool = True         # read embedded DPI metadata when valid (50..2400)
    compression: str = "jpeg_high"     # 'lossless' | 'jpeg_high' | 'jpeg_compact'
    grayscale: bool = False


def read_image_dpi(im: Image.Image, default_dpi: int = 300, use_image_dpi: bool = True) -> tuple[float, float]:
    """Return effective (dpi_x, dpi_y) for an opened PIL Image."""
    fallback = float(max(36, min(2400, int(default_dpi))))
    if not use_image_dpi:
        return fallback, fallback
    raw_dpi = im.info.get("dpi")
    if isinstance(raw_dpi, (tuple, list)) and len(raw_dpi) >= 2:
        try:
            dx = float(raw_dpi[0])
            dy = float(raw_dpi[1])
            if 50.0 <= dx <= 2400.0 and 50.0 <= dy <= 2400.0:
                return dx, dy
        except Exception:
            pass
    return fallback, fallback


def compute_image_page_layout(
    img_w_px: int,
    img_h_px: int,
    dpi_xy: tuple[float, float],
    cfg: ImageToPdfConfig,
) -> tuple[float, float, float, float, float, float, bool]:
    """Compute (page_w_mm, page_h_mm, draw_x_mm, draw_y_mm, draw_w_mm, draw_h_mm, was_capped).

    Shared identically between live preview rendering and PDF generation.
    """
    w_px = max(1, int(img_w_px))
    h_px = max(1, int(img_h_px))
    dx = max(36.0, float(dpi_xy[0]))
    dy = max(36.0, float(dpi_xy[1]))
    nat_w = w_px * 25.4 / dx
    nat_h = h_px * 25.4 / dy
    margin = max(0.0, float(cfg.margin_mm))
    mode = cfg.page_mode

    # Native-size page capped to A4 upper bound (portrait, landscape, or auto per image)
    if mode.startswith("Kendi Boyutu"):
        if "Dikey" in mode:
            cap_w, cap_h = 210.0, 297.0
        elif "Yatay" in mode:
            cap_w, cap_h = 297.0, 210.0
        else:
            # Auto: landscape image gets A4 Yatay cap; portrait/square gets A4 Dikey cap
            cap_w, cap_h = (297.0, 210.0) if (nat_w > nat_h) else (210.0, 297.0)

        max_inner_w = max(10.0, cap_w - 2.0 * margin)
        max_inner_h = max(10.0, cap_h - 2.0 * margin)
        scale = min(1.0, max_inner_w / nat_w, max_inner_h / nat_h)
        was_capped = scale < 0.9999
        draw_w = max(5.0, nat_w * scale)
        draw_h = max(5.0, nat_h * scale)
        page_w = min(cap_w, draw_w + 2.0 * margin)
        page_h = min(cap_h, draw_h + 2.0 * margin)
        draw_x = (page_w - draw_w) / 2.0
        draw_y = (page_h - draw_h) / 2.0
        return page_w, page_h, draw_x, draw_y, draw_w, draw_h, was_capped

    # Fixed A4 / A5 page sizes
    pw, ph = IMAGE_PDF_PAGE_MODES.get(mode, (210.0, 297.0))
    assert pw is not None and ph is not None
    if cfg.auto_orient:
        img_is_land = nat_w > nat_h
        page_is_land = pw > ph
        if img_is_land != page_is_land:
            pw, ph = ph, pw

    inner_w = max(10.0, pw - 2.0 * margin)
    inner_h = max(10.0, ph - 2.0 * margin)
    fit = cfg.fit_mode.lower().strip()

    if fit == "actual":
        scale = min(1.0, inner_w / nat_w, inner_h / nat_h)
        was_capped = scale < 0.9999
        draw_w = nat_w * scale
        draw_h = nat_h * scale
    elif fit == "cover":
        was_capped = False
        draw_w = inner_w
        draw_h = inner_h
    else:
        # contain (default)
        scale = min(inner_w / nat_w, inner_h / nat_h)
        was_capped = False
        draw_w = nat_w * scale
        draw_h = nat_h * scale

    draw_x = (pw - draw_w) / 2.0
    draw_y = (ph - draw_h) / 2.0
    return pw, ph, draw_x, draw_y, draw_w, draw_h, was_capped


def _flatten_rgb(im: Image.Image) -> Image.Image:
    """Apply EXIF orientation and flatten RGBA/LA/P transparency neatly onto pure white."""
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        return bg
    if im.mode != "RGB":
        return im.convert("RGB")
    return im.copy()


def _crop_cover_aspect(im: Image.Image, target_w_mm: float, target_h_mm: float) -> Image.Image:
    """Center-crop image to match target aspect ratio for Cover mode."""
    iw, ih = im.size
    target_ar = target_w_mm / max(1e-6, target_h_mm)
    cur_ar = iw / max(1e-6, ih)
    if abs(cur_ar - target_ar) < 1e-3:
        return im
    if cur_ar > target_ar:
        new_w = max(1, int(round(ih * target_ar)))
        left = (iw - new_w) // 2
        return im.crop((left, 0, left + new_w, ih))
    new_h = max(1, int(round(iw / target_ar)))
    top = (ih - new_h) // 2
    return im.crop((0, top, iw, top + new_h))


def images_to_pdf(
    image_paths: list[str],
    output_path: str,
    cfg: Optional[ImageToPdfConfig] = None,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> tuple[int, list[tuple[float, float]]]:
    """Combine ordered images into a multi-page PDF with exact A4/A5 or native-size (max A4) pages.

    Returns (page_count, [(page_w_mm, page_h_mm), ...]).
    """
    valid = [p for p in image_paths if p and os.path.isfile(p)]
    if not valid:
        raise ValueError("PDF'e dönüştürülecek geçerli görsel bulunamadı.")
    cfg = cfg or ImageToPdfConfig()

    pdf = FPDF(unit="mm")
    pdf.set_auto_page_break(False)
    pdf.set_margins(0, 0, 0)

    page_dims: list[tuple[float, float]] = []
    total = len(valid)

    with tempfile.TemporaryDirectory() as tmpdir:
        for idx, path in enumerate(valid):
            with Image.open(path) as raw:
                dpi_xy = read_image_dpi(raw, cfg.default_dpi, cfg.use_image_dpi)
                im = _flatten_rgb(raw)

            pw, ph, dx, dy, dw, dh, _capped = compute_image_page_layout(im.size[0], im.size[1], dpi_xy, cfg)

            if not cfg.page_mode.startswith("Kendi Boyutu") and cfg.fit_mode == "cover":
                im = _crop_cover_aspect(im, dw, dh)

            if cfg.grayscale:
                im = ImageOps.grayscale(im).convert("RGB")

            if cfg.compression == "lossless":
                tmp_file = os.path.join(tmpdir, f"img_{idx:04d}.png")
                im.save(tmp_file, format="PNG", optimize=False)
            else:
                q = 82 if cfg.compression == "jpeg_compact" else 92
                tmp_file = os.path.join(tmpdir, f"img_{idx:04d}.jpg")
                im.save(tmp_file, format="JPEG", quality=q, subsampling=0)

            pdf.add_page(format=(pw, ph))
            pdf.image(tmp_file, x=dx, y=dy, w=dw, h=dh)
            page_dims.append((round(pw, 2), round(ph, 2)))

            if on_progress:
                on_progress(idx + 1, total)

    parent = os.path.dirname(os.path.abspath(output_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    pdf.output(output_path)
    return len(page_dims), page_dims
