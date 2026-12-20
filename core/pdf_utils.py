"""Shared PDF page definitions, resolution presets, and vector line helpers."""

from __future__ import annotations

import math
from typing import Optional
from fpdf import FPDF

from core.theme import hex_to_rgb

# Full page size catalog (used in Box Designer & shared tools)
SAYFA_BOYUTLARI: dict[str, tuple[Optional[float], Optional[float], Optional[str], Optional[str]]] = {
    "A4 Dikey":     (210.0, 297.0, "A4", "P"),
    "A4 Yatay":     (297.0, 210.0, "A4", "L"),
    "A3 Dikey":     (297.0, 420.0, "A3", "P"),
    "A3 Yatay":     (420.0, 297.0, "A3", "L"),
    "Letter Dikey": (215.9, 279.4, "Letter", "P"),
    "Letter Yatay": (279.4, 215.9, "Letter", "L"),
    "Özel":         (None,  None,  None, None),
}

# Compact set for segmented bar in Proxy Maker
PROXY_SAYFA_BOYUTLARI = {
    "A4 Dikey": (210.0, 297.0, "A4", "P"),
    "A4 Yatay": (297.0, 210.0, "A4", "L"),
    "A3 Dikey": (297.0, 420.0, "A3", "P"),
    "A3 Yatay": (420.0, 297.0, "A3", "L"),
    "Özel":     (None,  None,  None, None),
}

DPI_SECENEKLERI = [72, 150, 200, 300, 600]


def resolve_page_size(
    size_name: str, custom_w: float = 210.0, custom_h: float = 297.0
) -> tuple[float, float, Optional[str], str]:
    """Return (width_mm, height_mm, fpdf_format_name_or_None, orientation_char)."""
    if size_name == "Özel" or size_name not in SAYFA_BOYUTLARI:
        return max(30.0, float(custom_w)), max(30.0, float(custom_h)), None, "P"
    w, h, fmt, ori = SAYFA_BOYUTLARI[size_name]
    assert w is not None and h is not None and ori is not None
    return w, h, fmt, ori


def create_pdf(w_mm: float, h_mm: float, fmt: Optional[str] = None, ori: str = "P") -> FPDF:
    """Create a zero-margin FPDF document with auto page break disabled."""
    if fmt:
        pdf = FPDF(unit="mm", format=fmt, orientation=ori)
    else:
        pdf = FPDF(unit="mm", format=(w_mm, h_mm), orientation="P")
    pdf.set_auto_page_break(False)
    pdf.set_margins(0, 0, 0)
    return pdf


def set_pdf_dashed(pdf: FPDF, dash: float = 2.5, gap: float = 1.8) -> None:
    """Enable dashed strokes in fpdf2 (resets cleanly with set_pdf_solid)."""
    if hasattr(pdf, "set_dash_pattern"):
        pdf.set_dash_pattern(dash=dash, gap=gap)


def set_pdf_solid(pdf: FPDF) -> None:
    if hasattr(pdf, "set_dash_pattern"):
        pdf.set_dash_pattern(dash=0, gap=0)


def draw_polyline_pdf(
    pdf: FPDF,
    points: list[tuple[float, float]],
    offset_x: float = 0.0,
    offset_y: float = 0.0,
    color_hex: str = "#000000",
    line_width: float = 0.2,
    dashed: bool = False,
) -> None:
    """Draw a vector polyline (solid or dashed) in mm coordinates."""
    if len(points) < 2:
        return
    r, g, b = hex_to_rgb(color_hex)
    pdf.set_draw_color(r, g, b)
    pdf.set_line_width(line_width)
    if dashed:
        set_pdf_dashed(pdf, dash=2.4, gap=1.6)
    else:
        set_pdf_solid(pdf)

    for i in range(len(points) - 1):
        x1, y1 = points[i]
        x2, y2 = points[i + 1]
        pdf.line(x1 + offset_x, y1 + offset_y, x2 + offset_x, y2 + offset_y)

    if dashed:
        set_pdf_solid(pdf)


def draw_registration_crosshair(
    pdf: FPDF, cx: float, cy: float, radius: float = 3.5, color_hex: str = "#444444"
) -> None:
    """Draw a print-shop registration target crosshair for multi-page poster tiling."""
    r, g, b = hex_to_rgb(color_hex)
    pdf.set_draw_color(r, g, b)
    pdf.set_line_width(0.2)
    set_pdf_solid(pdf)
    pdf.line(cx - radius, cy, cx + radius, cy)
    pdf.line(cx, cy - radius, cx, cy + radius)
    # Small center circle approximated with 16-gon for universal fpdf compatibility
    cr = radius * 0.45
    pts = [
        (cx + cr * math.cos(2 * math.pi * k / 16), cy + cr * math.sin(2 * math.pi * k / 16))
        for k in range(17)
    ]
    for i in range(16):
        pdf.line(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
