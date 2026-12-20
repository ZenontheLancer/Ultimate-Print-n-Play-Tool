"""Lossless Saddle-Stitch Rulebook Booklet Imposition Engine (A5 / A6 / A7).

Converts any standard sequential PDF (1, 2, 3, ... N) into print-ready saddle-stitch
booklet sheets using lossless vector pypdf imposition (zero rasterization of vector text!):
- A5 Booklet (2-up): 1 spread per Landscape A4/Letter sheet (fold once & staple)
- A6 Pocket Booklet (4-up): 2 spreads per Portrait A4/Letter sheet (cut in half, stack & fold)
- A7 Mini/Mint-Tin Booklet (8-up): 4 spreads per Landscape A4/Letter sheet (quarter, stack & fold)
- Automatic 4-page padding with optional "keep back cover on last page" placement
- Inner-sheet creep compensation (mm) so outer trim edges align cleanly when folded
- Duplex flip orientation support (Short-Edge vs Long-Edge auto 180° back rotation)
- Optional vector dashed fold/cut guide overlay + Printer Profile X/Y duplex offset
"""

from __future__ import annotations

from dataclasses import dataclass
import io
import math
import os
from typing import Callable, Optional

from fpdf import FPDF
from pypdf import PdfReader, PdfWriter, Transformation

from core.pdf_utils import set_pdf_dashed, set_pdf_solid


MM_TO_PT = 72.0 / 25.4
PT_TO_MM = 25.4 / 72.0

# Base physical paper dimensions (portrait W x H in mm)
BOOKLET_PAPERS_MM: dict[str, tuple[float, float]] = {
    "A4":     (210.0, 297.0),
    "Letter": (215.9, 279.4),
    "A3":     (297.0, 420.0),
}

# Format presets: (label, spreads_per_side_cols, spreads_per_side_rows, sheet_is_landscape)
BOOKLET_FORMATS: dict[str, tuple[str, int, int, bool]] = {
    "A5": ("A5 Kitapçık (2-up • 1 katlama)",        1, 1, True),
    "A6": ("A6 Cep Kitapçığı (4-up • 1 kesim)",     1, 2, False),
    "A7": ("A7 Mini / Mint-Tin (8-up • 2 kesim)",   2, 2, True),
}


@dataclass
class BookletConfig:
    booklet_format: str = "A5"           # 'A5' | 'A6' | 'A7'
    paper_name: str = "A4"               # 'A4' | 'Letter' | 'A3'
    duplex_flip: str = "short_edge"      # 'short_edge' | 'long_edge'
    keep_back_cover_last: bool = True    # place blank padding pages BEFORE the back cover
    creep_mm: float = 0.0                # total inward shift on innermost sheet (mm)
    outer_margin_mm: float = 4.0         # safety margin around outer sheet edges (mm)
    inner_gutter_mm: float = 0.0         # extra spine gutter per half-page (mm)
    draw_guides: bool = True             # dashed fold spine + cut lines
    back_offset_x_mm: float = 0.0        # printer duplex calibration X offset (mm)
    back_offset_y_mm: float = 0.0        # printer duplex calibration Y offset (mm)
    duplicate_on_n_up: bool = False      # for A6/A7: repeat same spread on every strip (make 2 or 4 copies at once!)


@dataclass
class PlacedPageSlot:
    """One source PDF page placed inside a sheet side in top-down mm coordinates."""
    src_page_idx: Optional[int]   # 0-based original page index, or None for blank padding
    x_mm: float
    y_mm: float
    w_mm: float
    h_mm: float
    spread_num: int               # 1-based saddle-stitch spread sheet index
    side: str                     # 'L' | 'R'


@dataclass
class BookletSheetSide:
    """One output PDF page (Front or Back of a physical print sheet)."""
    sheet_index: int              # 1-based physical print sheet number
    is_back: bool
    sheet_w_mm: float
    sheet_h_mm: float
    rotate_180: bool              # True when duplex flip mode requires rotating the back 180°
    slots: list[PlacedPageSlot]
    fold_lines_mm: list[tuple[float, float, float, float]]
    cut_lines_mm: list[tuple[float, float, float, float]]


@dataclass
class BookletPlan:
    source_pages: int
    padded_pages: int
    blank_pages: int
    saddle_spreads: int           # P // 4 logical folded sheets
    physical_sheets: int          # actual paper sheets printed double-sided
    output_pdf_pages: int         # 2 * physical_sheets
    sheet_w_mm: float
    sheet_h_mm: float
    page_w_mm: float              # individual booklet page width (approx)
    page_h_mm: float              # individual booklet page height (approx)
    sides: list[BookletSheetSide]


def build_padded_page_sequence(source_pages: int, keep_back_cover_last: bool = True) -> list[Optional[int]]:
    """Pad 0-based page sequence [0..N-1] to a multiple of 4 with None (blank) entries.

    When keep_back_cover_last=True and N >= 2 and padding is needed, blanks are inserted right
    BEFORE the final page so the original back cover still lands on the outside back cover!
    """
    n = max(1, int(source_pages))
    padded_len = int(math.ceil(n / 4.0) * 4)
    blanks = padded_len - n
    seq: list[Optional[int]] = list(range(n))
    if blanks == 0:
        return seq
    if keep_back_cover_last and n >= 2:
        back_cover = seq.pop()
        seq.extend([None] * blanks)
        seq.append(back_cover)
    else:
        seq.extend([None] * blanks)
    return seq


def compute_saddle_spreads(
    source_pages: int, keep_back_cover_last: bool = True
) -> list[tuple[tuple[Optional[int], Optional[int]], tuple[Optional[int], Optional[int]]]]:
    """Return list of (front_pair, back_pair) for saddle-stitch sheets k = 0..S-1.

    Sheet 0 is outermost: Front = (P-1, 0), Back = (1, P-2).
    Sheet S-1 is centerfold.
    """
    seq = build_padded_page_sequence(source_pages, keep_back_cover_last=keep_back_cover_last)
    p = len(seq)
    s = p // 4
    spreads: list[tuple[tuple[Optional[int], Optional[int]], tuple[Optional[int], Optional[int]]]] = []
    for k in range(s):
        front_l = seq[p - 1 - 2 * k]
        front_r = seq[2 * k]
        back_l = seq[2 * k + 1]
        back_r = seq[p - 2 - 2 * k]
        spreads.append(((front_l, front_r), (back_l, back_r)))
    return spreads


def build_booklet_plan(source_pages: int, cfg: BookletConfig) -> BookletPlan:
    """Compute complete geometric & page-order imposition plan for A5, A6, or A7 booklets."""
    fmt_key = cfg.booklet_format if cfg.booklet_format in BOOKLET_FORMATS else "A5"
    _lbl, g_cols, g_rows, is_land = BOOKLET_FORMATS[fmt_key]
    base_w, base_h = BOOKLET_PAPERS_MM.get(cfg.paper_name, (210.0, 297.0))
    sheet_w, sheet_h = (max(base_w, base_h), min(base_w, base_h)) if is_land else (min(base_w, base_h), max(base_w, base_h))

    spreads = compute_saddle_spreads(source_pages, keep_back_cover_last=cfg.keep_back_cover_last)
    total_spreads = len(spreads)
    padded = total_spreads * 4
    blanks = padded - max(1, int(source_pages))

    margin = max(0.0, float(cfg.outer_margin_mm))
    gutter = max(0.0, float(cfg.inner_gutter_mm))
    creep_max = max(0.0, float(cfg.creep_mm))

    strip_w = sheet_w / g_cols
    strip_h = sheet_h / g_rows
    cell_page_w = strip_w / 2.0
    cell_page_h = strip_h

    # Determine whether back side needs 180° rotation so printed text stays upright:
    # - Landscape sheets (A5, A7): natural book flip is SHORT_EDGE; LONG_EDGE needs 180° back flip.
    # - Portrait sheets (A6): natural book flip is LONG_EDGE; SHORT_EDGE needs 180° back flip.
    if is_land:
        rotate_back_180 = (cfg.duplex_flip == "long_edge")
    else:
        rotate_back_180 = (cfg.duplex_flip == "short_edge")

    # Group spreads onto physical print sheets
    strips_per_sheet = g_cols * g_rows
    if cfg.duplicate_on_n_up and strips_per_sheet > 1:
        # Each saddle-stitch spread is repeated across all strips of a physical sheet (produces N copies)
        sheet_groups: list[list[int]] = [[k] * strips_per_sheet for k in range(total_spreads)]
    else:
        sheet_groups = []
        for i in range(0, total_spreads, strips_per_sheet):
            sheet_groups.append(list(range(i, min(total_spreads, i + strips_per_sheet))))

    sides: list[BookletSheetSide] = []

    def _build_guides() -> tuple[list[tuple[float, float, float, float]], list[tuple[float, float, float, float]]]:
        folds: list[tuple[float, float, float, float]] = []
        cuts: list[tuple[float, float, float, float]] = []
        # Vertical fold line down the center of each strip column
        for c in range(g_cols):
            fx = c * strip_w + strip_w / 2.0
            folds.append((fx, 0.0, fx, sheet_h))
        # Cut lines separating strips on A6 (1 horizontal) and A7 (1 vertical + 1 horizontal)
        for c in range(1, g_cols):
            cx = c * strip_w
            cuts.append((cx, 0.0, cx, sheet_h))
        for r in range(1, g_rows):
            ry = r * strip_h
            cuts.append((0.0, ry, sheet_w, ry))
        return folds, cuts

    folds_mm, cuts_mm = _build_guides()

    for phys_idx, group in enumerate(sheet_groups, start=1):
        for is_back in (False, True):
            slots: list[PlacedPageSlot] = []
            for local_i, spread_k in enumerate(group):
                r, c = divmod(local_i, g_cols)
                # Mirror strip columns horizontally on the Back side so Front (col=0) backs Back (col=g_cols-1)!
                c_place = (g_cols - 1 - c) if is_back else c

                sx0 = c_place * strip_w
                sy0 = r * strip_h
                pair = spreads[spread_k][1] if is_back else spreads[spread_k][0]

                # Creep pushes inner sheets slightly inward toward the center spine
                creep_k = creep_max * (spread_k / max(1, total_spreads - 1)) if total_spreads > 1 else 0.0

                # Outer margin applies on outer edges of each strip
                m_top = margin if r == 0 else min(margin, 2.0)
                m_bot = margin if r == g_rows - 1 else min(margin, 2.0)
                m_left_outer = margin if c_place == 0 else min(margin, 2.0)
                m_right_outer = margin if c_place == g_cols - 1 else min(margin, 2.0)

                # Left half of strip
                lx = sx0 + m_left_outer + creep_k
                lw = max(8.0, (strip_w / 2.0) - m_left_outer - gutter - creep_k)
                ly = sy0 + m_top
                lh = max(8.0, strip_h - m_top - m_bot)
                slots.append(
                    PlacedPageSlot(
                        src_page_idx=pair[0],
                        x_mm=lx,
                        y_mm=ly,
                        w_mm=lw,
                        h_mm=lh,
                        spread_num=spread_k + 1,
                        side="L",
                    )
                )

                # Right half of strip
                rx = sx0 + (strip_w / 2.0) + gutter
                rw = max(8.0, (strip_w / 2.0) - m_right_outer - gutter - creep_k)
                slots.append(
                    PlacedPageSlot(
                        src_page_idx=pair[1],
                        x_mm=rx,
                        y_mm=ly,
                        w_mm=rw,
                        h_mm=lh,
                        spread_num=spread_k + 1,
                        side="R",
                    )
                )

            sides.append(
                BookletSheetSide(
                    sheet_index=phys_idx,
                    is_back=is_back,
                    sheet_w_mm=sheet_w,
                    sheet_h_mm=sheet_h,
                    rotate_180=(rotate_back_180 if is_back else False),
                    slots=slots,
                    fold_lines_mm=folds_mm,
                    cut_lines_mm=cuts_mm,
                )
            )

    return BookletPlan(
        source_pages=max(1, int(source_pages)),
        padded_pages=padded,
        blank_pages=blanks,
        saddle_spreads=total_spreads,
        physical_sheets=len(sheet_groups),
        output_pdf_pages=len(sides),
        sheet_w_mm=sheet_w,
        sheet_h_mm=sheet_h,
        page_w_mm=round(cell_page_w, 1),
        page_h_mm=round(cell_page_h, 1),
        sides=sides,
    )


def _make_guide_overlay_page(side: BookletSheetSide) -> object:
    """Create a tiny vector-only pypdf PageObject carrying fold (dashed cyan) & cut (solid gray) lines."""
    pdf = FPDF(unit="mm", format=(side.sheet_w_mm, side.sheet_h_mm), orientation="P")
    pdf.set_auto_page_break(False)
    pdf.set_margins(0, 0, 0)
    pdf.add_page()

    # Dashed cyan fold lines (subtle tick marks + light spine dash)
    pdf.set_draw_color(60, 170, 215)
    pdf.set_line_width(0.18)
    set_pdf_dashed(pdf, dash=2.4, gap=2.0)
    for x1, y1, x2, y2 in side.fold_lines_mm:
        pdf.line(x1, y1, x2, y2)

    # Solid dark-gray cut lines (only present on A6 4-up / A7 8-up)
    set_pdf_solid(pdf)
    pdf.set_draw_color(95, 95, 105)
    pdf.set_line_width(0.22)
    for x1, y1, x2, y2 in side.cut_lines_mm:
        pdf.line(x1, y1, x2, y2)

    raw = bytes(pdf.output())
    overlay_reader = PdfReader(io.BytesIO(raw))
    return overlay_reader.pages[0]


def export_booklet_pdf(
    input_pdf_path: str,
    output_pdf_path: str,
    cfg: Optional[BookletConfig] = None,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> BookletPlan:
    """Build a lossless vector saddle-stitch booklet PDF from input_pdf_path."""
    cfg = cfg or BookletConfig()
    reader = PdfReader(input_pdf_path)
    total_src = len(reader.pages)
    if total_src == 0:
        raise ValueError("Kaynak PDF dosyasında sayfa bulunamadı.")

    plan = build_booklet_plan(total_src, cfg)
    writer = PdfWriter()

    sheet_w_pt = plan.sheet_w_mm * MM_TO_PT
    sheet_h_pt = plan.sheet_h_mm * MM_TO_PT
    total_sides = len(plan.sides)

    for step, side in enumerate(plan.sides, start=1):
        out_page = writer.add_blank_page(width=sheet_w_pt, height=sheet_h_pt)

        # Apply printer duplex calibration offset on Back sides
        off_x_mm = cfg.back_offset_x_mm if side.is_back else 0.0
        off_y_mm = cfg.back_offset_y_mm if side.is_back else 0.0

        for slot in side.slots:
            if slot.src_page_idx is None or not (0 <= slot.src_page_idx < total_src):
                continue

            # Re-read clean source page via fresh reader reference when rotated, or direct page
            src_page = reader.pages[slot.src_page_idx]
            rot = int(getattr(src_page, "rotation", 0)) % 360

            mb = src_page.mediabox
            src_x0 = float(mb.left)
            src_y0 = float(mb.bottom)
            raw_w = max(1.0, float(mb.width))
            raw_h = max(1.0, float(mb.height))

            # Effective visual dimensions if page has /Rotate 90 or 270
            vis_w, vis_h = (raw_h, raw_w) if rot in (90, 270) else (raw_w, raw_h)

            slot_w_pt = slot.w_mm * MM_TO_PT
            slot_h_pt = slot.h_mm * MM_TO_PT
            scale = min(slot_w_pt / vis_w, slot_h_pt / vis_h)
            drawn_w = vis_w * scale
            drawn_h = vis_h * scale

            # Convert top-down mm slot origin into bottom-up PDF points
            dst_x_mm = slot.x_mm + off_x_mm
            dst_y_mm = slot.y_mm + off_y_mm
            dst_left_pt = dst_x_mm * MM_TO_PT + (slot_w_pt - drawn_w) / 2.0
            dst_bottom_pt = sheet_h_pt - (dst_y_mm * MM_TO_PT + slot_h_pt) + (slot_h_pt - drawn_h) / 2.0

            # Build exact transform mapping raw source coordinates -> visual upright -> target slot
            t = Transformation().translate(tx=-src_x0, ty=-src_y0)
            if rot == 90:
                t = t.rotate(-90).translate(tx=0.0, ty=raw_w)
            elif rot == 180:
                t = t.rotate(180).translate(tx=raw_w, ty=raw_h)
            elif rot == 270:
                t = t.rotate(90).translate(tx=raw_h, ty=0.0)
            t = t.scale(sx=scale, sy=scale).translate(tx=dst_left_pt, ty=dst_bottom_pt)

            out_page.merge_transformed_page(src_page, t, expand=False)

        if cfg.draw_guides:
            overlay = _make_guide_overlay_page(side)
            out_page.merge_page(overlay)

        if side.rotate_180:
            out_page.rotate(180)

        if on_progress:
            on_progress(step, total_sides)

    parent = os.path.dirname(os.path.abspath(output_pdf_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(output_pdf_path, "wb") as f:
        writer.write(f)
    return plan
