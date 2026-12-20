"""Board & Poster Physical Tiling Engine (Modül 7).

Splits large game boards, battle maps, or posters (from high-res image or PDF page)
into exact physical cm/mm multi-page printable PDF tiles across A4 / A3 / Letter sheets:
- Exact physical target size (mm/cm) with aspect-ratio preservation
- Wrap Bleed (mirrored or cloned outer rim for wrapping printed sheets around chipboard/greyboard)
- Configurable inter-tile overlap (mm) with precision print-shop registration crosshairs
- Per-tile crop marks, playable-board fold/trim boundary line, and margin coordinate labels (R1-C1...)
- Memory-efficient per-tile cropping so large boards export quickly with low RAM
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import os
import tempfile
from typing import Callable, Optional

from PIL import Image, ImageOps

from core.image_utils import add_bleed
from core.pdf_utils import (
    create_pdf,
    draw_registration_crosshair,
    resolve_page_size,
    set_pdf_dashed,
    set_pdf_solid,
)
from engine.pdf_extractor import render_pdf_page


BOARD_PRESETS_MM: dict[str, tuple[float, float]] = {
    "A3 Poster (297 × 420 mm)":       (297.0, 420.0),
    "A2 Tahta (420 × 594 mm)":        (420.0, 594.0),
    "Kare Tahta (400 × 400 mm)":      (400.0, 400.0),
    "Standart Kutu Tahtası (500 × 500 mm)": (500.0, 500.0),
    "Geniş Harita (600 × 400 mm)":    (600.0, 400.0),
}


@dataclass
class BoardSplitConfig:
    board_w_mm: float = 420.0
    board_h_mm: float = 297.0
    wrap_bleed_mm: float = 0.0         # outer mirrored wrap-around bleed for chipboard mounting
    wrap_bleed_mode: str = "mirror"    # 'mirror' | 'clone'
    page_size_name: str = "A4 Dikey"
    custom_page_w_mm: float = 210.0
    custom_page_h_mm: float = 297.0
    margin_mm: float = 8.0             # unprintable paper margin on all 4 sides
    overlap_mm: float = 12.0           # overlap glue band between adjacent tiles
    dpi: int = 300
    draw_crosshairs: bool = True
    draw_trim_guides: bool = True      # marks playable board edge inside wrap bleed + cut corners
    draw_labels: bool = True           # R1-C1 assembly label in outer margin
    pdf_page_index: int = 0            # 0-based page index when source is a PDF


@dataclass
class BoardTile:
    index: int            # 0-based tile index
    row: int              # 0-based row
    col: int              # 0-based col
    label: str            # e.g. 'R1-C1'
    x0_mm: float          # start X inside total (board + 2*wrap_bleed) canvas
    y0_mm: float          # start Y inside total canvas
    w_mm: float           # tile printed image width on paper
    h_mm: float           # tile printed image height on paper
    has_left_join: bool
    has_right_join: bool
    has_top_join: bool
    has_bottom_join: bool
    ov_left_mm: float = 0.0
    ov_right_mm: float = 0.0
    ov_top_mm: float = 0.0
    ov_bottom_mm: float = 0.0


@dataclass
class BoardTilePlan:
    board_w_mm: float
    board_h_mm: float
    wrap_bleed_mm: float
    total_w_mm: float
    total_h_mm: float
    page_w_mm: float
    page_h_mm: float
    printable_w_mm: float
    printable_h_mm: float
    overlap_mm: float
    cols: int
    rows: int
    tiles: list[BoardTile] = field(default_factory=list)


def _axis_tile_starts(total_mm: float, printable_mm: float, overlap_mm: float) -> list[tuple[float, float]]:
    """Compute equal-sized (start_mm, span_mm) intervals covering [0, total_mm] with EXACT overlap_mm.

    Shrinks each tile evenly to (total_mm + (n - 1) * overlap_mm) / n <= printable_mm so there are
    no awkward sliver tiles AND no wasted giant overlap bands (ink-efficient + exact crosshairs!).
    """
    if total_mm <= printable_mm + 1e-4:
        return [(0.0, total_mm)]
    eff_ov = min(max(0.0, overlap_mm), printable_mm * 0.4)
    step_max = max(10.0, printable_mm - eff_ov)
    n = max(2, int(math.ceil((total_mm - eff_ov) / step_max)))
    tile_span = (total_mm + (n - 1) * eff_ov) / n
    stride = tile_span - eff_ov
    return [(i * stride, tile_span) for i in range(n)]


def compute_board_tile_plan(cfg: BoardSplitConfig) -> BoardTilePlan:
    """Calculate exact multi-page tile grid for a physical board + wrap bleed."""
    pw, ph, _fmt, _ori = resolve_page_size(cfg.page_size_name, cfg.custom_page_w_mm, cfg.custom_page_h_mm)
    margin = max(0.0, min(min(pw, ph) * 0.25, float(cfg.margin_mm)))
    printable_w = max(20.0, pw - 2.0 * margin)
    printable_h = max(20.0, ph - 2.0 * margin)

    bw = max(20.0, float(cfg.board_w_mm))
    bh = max(20.0, float(cfg.board_h_mm))
    wb = max(0.0, float(cfg.wrap_bleed_mm))
    total_w = bw + 2.0 * wb
    total_h = bh + 2.0 * wb

    x_spans = _axis_tile_starts(total_w, printable_w, cfg.overlap_mm)
    y_spans = _axis_tile_starts(total_h, printable_h, cfg.overlap_mm)
    cols = len(x_spans)
    rows = len(y_spans)

    tiles: list[BoardTile] = []
    idx = 0
    for r, (y0, th) in enumerate(y_spans):
        ov_top = (y_spans[r - 1][0] + y_spans[r - 1][1] - y0) if r > 0 else 0.0
        ov_bot = (y0 + th - y_spans[r + 1][0]) if r < rows - 1 else 0.0
        for c, (x0, tw) in enumerate(x_spans):
            ov_left = (x_spans[c - 1][0] + x_spans[c - 1][1] - x0) if c > 0 else 0.0
            ov_right = (x0 + tw - x_spans[c + 1][0]) if c < cols - 1 else 0.0
            tiles.append(
                BoardTile(
                    index=idx,
                    row=r,
                    col=c,
                    label=f"R{r + 1}-C{c + 1}",
                    x0_mm=x0,
                    y0_mm=y0,
                    w_mm=tw,
                    h_mm=th,
                    has_left_join=(c > 0),
                    has_right_join=(c < cols - 1),
                    has_top_join=(r > 0),
                    has_bottom_join=(r < rows - 1),
                    ov_left_mm=max(0.0, ov_left),
                    ov_right_mm=max(0.0, ov_right),
                    ov_top_mm=max(0.0, ov_top),
                    ov_bottom_mm=max(0.0, ov_bot),
                )
            )
            idx += 1

    return BoardTilePlan(
        board_w_mm=bw,
        board_h_mm=bh,
        wrap_bleed_mm=wb,
        total_w_mm=total_w,
        total_h_mm=total_h,
        page_w_mm=pw,
        page_h_mm=ph,
        printable_w_mm=printable_w,
        printable_h_mm=printable_h,
        overlap_mm=max(0.0, float(cfg.overlap_mm)),
        cols=cols,
        rows=rows,
        tiles=tiles,
    )


def choose_optimal_paper_orientation(cfg: BoardSplitConfig) -> str:
    """Compare Portrait vs Landscape for the selected base paper (A4/A3/Letter) and return fewer-sheet option."""
    base = cfg.page_size_name.split()[0] if cfg.page_size_name else "A4"
    if base not in ("A4", "A3", "Letter"):
        return cfg.page_size_name
    cand_p = f"{base} Dikey"
    cand_l = f"{base} Yatay"
    c1 = BoardSplitConfig(**{**cfg.__dict__, "page_size_name": cand_p})
    c2 = BoardSplitConfig(**{**cfg.__dict__, "page_size_name": cand_l})
    p1 = compute_board_tile_plan(c1)
    p2 = compute_board_tile_plan(c2)
    return cand_l if len(p2.tiles) < len(p1.tiles) else cand_p


def _load_source_board_image(source_path: str, pdf_page_index: int, render_dpi: int) -> Image.Image:
    """Load an image file or render a PDF page cleanly into RGB PIL Image."""
    if source_path.lower().endswith(".pdf"):
        return render_pdf_page(source_path, pdf_page_index, dpi=max(100, min(600, int(render_dpi))))
    with Image.open(source_path) as raw:
        im = ImageOps.exif_transpose(raw)
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            return bg
        return im.convert("RGB").copy()


def export_board_pdf(
    source_path: str,
    output_pdf_path: str,
    cfg: BoardSplitConfig,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> BoardTilePlan:
    """Export physical multi-page tiled Board/Poster PDF with wrap bleed, overlap & registration crosshairs."""
    plan = compute_board_tile_plan(cfg)
    pw, ph, fmt, ori = resolve_page_size(cfg.page_size_name, cfg.custom_page_w_mm, cfg.custom_page_h_mm)

    # Render PDF sources at target DPI capped sensibly for huge posters; images stay at native resolution until per-tile crop
    src_img = _load_source_board_image(source_path, cfg.pdf_page_index, render_dpi=min(300, cfg.dpi))

    # Apply wrap bleed directly in source pixel coordinates before per-tile crop (fast & low RAM!)
    if plan.wrap_bleed_mm > 0.01:
        wb_px_x = int(round(src_img.size[0] * (plan.wrap_bleed_mm / plan.board_w_mm)))
        wb_px_y = int(round(src_img.size[1] * (plan.wrap_bleed_mm / plan.board_h_mm)))
        wb_px = max(1, int(round((wb_px_x + wb_px_y) / 2.0)))
        src_with_bleed = add_bleed(src_img, wb_px, mode=cfg.wrap_bleed_mode)
    else:
        src_with_bleed = src_img

    sw, sh = src_with_bleed.size
    dpi = max(72, min(600, int(cfg.dpi)))
    px_per_mm = dpi / 25.4

    pdf = create_pdf(pw, ph, fmt, ori)
    total_tiles = len(plan.tiles)

    with tempfile.TemporaryDirectory() as tmpdir:
        for step, tile in enumerate(plan.tiles, start=1):
            # Map tile [x0..x0+w, y0..y0+h] mm cleanly into source_with_bleed pixel coordinates
            u0 = (tile.x0_mm / plan.total_w_mm) * sw
            v0 = (tile.y0_mm / plan.total_h_mm) * sh
            u1 = ((tile.x0_mm + tile.w_mm) / plan.total_w_mm) * sw
            v1 = ((tile.y0_mm + tile.h_mm) / plan.total_h_mm) * sh

            out_w_px = max(16, int(round(tile.w_mm * px_per_mm)))
            out_h_px = max(16, int(round(tile.h_mm * px_per_mm)))
            # Use PIL sub-pixel box resize directly from source -> target tile resolution!
            tile_im = src_with_bleed.resize((out_w_px, out_h_px), Image.LANCZOS, box=(u0, v0, u1, v1))

            tmp_jpg = os.path.join(tmpdir, f"tile_{tile.index:03d}.jpg")
            tile_im.save(tmp_jpg, format="JPEG", quality=93, subsampling=0)

            pdf.add_page()
            # Center tile inside printable area
            ox = (pw - tile.w_mm) / 2.0
            oy = (ph - tile.h_mm) / 2.0
            pdf.image(tmp_jpg, x=ox, y=oy, w=tile.w_mm, h=tile.h_mm)

            # Playable board boundary dashed guide (shows exact wrap fold line when wrap_bleed_mm > 0)
            if cfg.draw_trim_guides and plan.wrap_bleed_mm > 0.01:
                bx0 = plan.wrap_bleed_mm - tile.x0_mm
                by0 = plan.wrap_bleed_mm - tile.y0_mm
                bx1 = plan.wrap_bleed_mm + plan.board_w_mm - tile.x0_mm
                by1 = plan.wrap_bleed_mm + plan.board_h_mm - tile.y0_mm

                pdf.set_draw_color(40, 170, 220)
                pdf.set_line_width(0.22)
                set_pdf_dashed(pdf, dash=2.2, gap=1.8)
                if 0.0 <= bx0 <= tile.w_mm:
                    pdf.line(ox + bx0, max(oy, oy + by0), ox + bx0, min(oy + tile.h_mm, oy + by1))
                if 0.0 <= bx1 <= tile.w_mm:
                    pdf.line(ox + bx1, max(oy, oy + by0), ox + bx1, min(oy + tile.h_mm, oy + by1))
                if 0.0 <= by0 <= tile.h_mm:
                    pdf.line(max(ox, ox + bx0), oy + by0, min(ox + tile.w_mm, ox + bx1), oy + by0)
                if 0.0 <= by1 <= tile.h_mm:
                    pdf.line(max(ox, ox + bx0), oy + by1, min(ox + tile.w_mm, ox + bx1), oy + by1)
                set_pdf_solid(pdf)

            # Outer corner crop ticks around tile frame
            if cfg.draw_trim_guides:
                pdf.set_draw_color(40, 40, 45)
                pdf.set_line_width(0.2)
                tk_len = min(4.5, max(2.0, cfg.margin_mm - 1.5))
                for cx, cy, sx, sy in (
                    (ox, oy, -1, -1),
                    (ox + tile.w_mm, oy, 1, -1),
                    (ox, oy + tile.h_mm, -1, 1),
                    (ox + tile.w_mm, oy + tile.h_mm, 1, 1),
                ):
                    pdf.line(cx + sx * 1.2, cy, cx + sx * (1.2 + tk_len), cy)
                    pdf.line(cx, cy + sy * 1.2, cx, cy + sy * (1.2 + tk_len))

            # Precision registration crosshairs centered on the EXACT shared overlap midpoint of adjacent tiles
            if cfg.draw_crosshairs:
                if tile.has_left_join and tile.ov_left_mm >= 3.0:
                    cx_l = ox + tile.ov_left_mm / 2.0
                    draw_registration_crosshair(pdf, cx_l, oy + min(18.0, tile.h_mm * 0.2), radius=3.0, color_hex="#E02050")
                    draw_registration_crosshair(pdf, cx_l, oy + max(tile.h_mm - 18.0, tile.h_mm * 0.8), radius=3.0, color_hex="#E02050")
                if tile.has_right_join and tile.ov_right_mm >= 3.0:
                    cx_r = ox + tile.w_mm - tile.ov_right_mm / 2.0
                    draw_registration_crosshair(pdf, cx_r, oy + min(18.0, tile.h_mm * 0.2), radius=3.0, color_hex="#E02050")
                    draw_registration_crosshair(pdf, cx_r, oy + max(tile.h_mm - 18.0, tile.h_mm * 0.8), radius=3.0, color_hex="#E02050")
                if tile.has_top_join and tile.ov_top_mm >= 3.0:
                    cy_t = oy + tile.ov_top_mm / 2.0
                    draw_registration_crosshair(pdf, ox + tile.w_mm * 0.5, cy_t, radius=3.0, color_hex="#E02050")
                if tile.has_bottom_join and tile.ov_bottom_mm >= 3.0:
                    cy_b = oy + tile.h_mm - tile.ov_bottom_mm / 2.0
                    draw_registration_crosshair(pdf, ox + tile.w_mm * 0.5, cy_b, radius=3.0, color_hex="#E02050")

            # Clean tile assembly footer tucked in bottom paper margin
            if cfg.draw_labels and cfg.margin_mm >= 4.0:
                pdf.set_font("Helvetica", "B", 7.5)
                pdf.set_text_color(70, 75, 88)
                lbl_y = min(ph - 4.2, oy + tile.h_mm + 1.4)
                txt = (
                    f"{tile.label}  ({tile.index + 1}/{total_tiles})  |  "
                    f"Board: {plan.board_w_mm:.0f}x{plan.board_h_mm:.0f} mm  |  "
                    f"Overlap: {plan.overlap_mm:.0f} mm"
                )
                pdf.set_xy(ox, lbl_y)
                pdf.cell(tile.w_mm, 3.5, txt, align="C")

            if on_progress:
                on_progress(step, total_tiles)

    parent = os.path.dirname(os.path.abspath(output_pdf_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    pdf.output(output_pdf_path)
    return plan
