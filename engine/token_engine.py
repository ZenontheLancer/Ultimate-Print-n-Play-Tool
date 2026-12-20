"""Token, Hex Tile & Foldable Standee Layout and High-DPI PDF Engine (Modül 8).

Supports three tabletop Print & Play component families:
1. Round Tokens / Coins (19 / 25 / 32 / 38 / 50 mm punch presets):
   - Tight hexagonal (honeycomb) or grid packing with radial outward bleed & circular cut marks
   - Optional mirrored double-sided back sheet with Printer Profile X/Y duplex offset
2. Hex Tiles (25 / 38 / 50 / 75 mm flat-to-flat, Flat-Top or Pointy-Top):
   - True honeycomb dense nesting + outward bleed + hexagonal vector cut outlines
   - Optional mirrored double-sided back sheet
3. Foldable Character Standees (25×45 / 30×50 / 38×65 mm):
   - Auto top-mirrored Back (rotated 180°) + Front pair with dashed fold spine
   - Optional bottom fold-out self-standing base tabs (or 0 mm for plastic standee clips)
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import os
import tempfile
from typing import Callable, Optional

from PIL import Image, ImageDraw, ImageOps

from core.image_utils import add_bleed, fit_image_to_rect
from core.pdf_utils import (
    create_pdf,
    draw_polyline_pdf,
    resolve_page_size,
    set_pdf_dashed,
    set_pdf_solid,
)
from core.theme import hex_to_rgb


ROUND_PRESETS_MM: dict[str, float] = {
    '19 mm (3/4" Delgeç)':  19.0,
    '25 mm (1" Standart)':  25.0,
    '32 mm (1.25" Büyük)':  32.0,
    '38 mm (1.5" Boss)':    38.0,
    '50 mm (2" Dev)':       50.0,
}

HEX_PRESETS_MM: dict[str, float] = {
    "25 mm (Mini Hex)":     25.0,
    "38 mm (Wargame Hex)":  38.0,
    "50 mm (Standart Karo)": 50.0,
    "75 mm (Büyük Catan)":  75.0,
}

STANDEE_PRESETS_MM: dict[str, tuple[float, float]] = {
    "25 × 45 mm (Standart)": (25.0, 45.0),
    "30 × 50 mm (Hero)":     (30.0, 50.0),
    "38 × 65 mm (Boss)":     (38.0, 65.0),
}


@dataclass
class TokenItem:
    image_path: str
    qty: int = 1
    back_path: str = ""
    label: str = ""


@dataclass
class TokenSheetConfig:
    kind: str = "round"                 # 'round' | 'hex' | 'standee'
    diameter_mm: float = 25.0           # round diameter OR hex flat-to-flat width
    hex_orientation: str = "flat"       # 'flat' | 'pointy'
    standee_w_mm: float = 30.0
    standee_h_mm: float = 50.0
    standee_base_tab_mm: float = 10.0   # 0 = plastic clip; >0 = foldable self-standing tabs
    standee_base_color: str = "#2A2D38"
    page_size_name: str = "A4 Dikey"
    margin_mm: float = 10.0
    gap_mm: float = 2.0
    bleed_mm: float = 1.5
    bleed_mode: str = "mirror"          # 'mirror' | 'clone'
    pack_honeycomb: bool = True         # tight honeycomb packing for round tokens
    dpi: int = 300
    draw_cut_lines: bool = True
    cut_line_color: str = "#1A1C22"
    default_back_path: str = ""
    back_offset_x_mm: float = 0.0
    back_offset_y_mm: float = 0.0


@dataclass
class TokenPlacement:
    """One placed token/hex/standee center & bounding box in page mm coordinates."""
    item_index: int
    image_path: str
    back_path: str
    cx_mm: float
    cy_mm: float
    w_mm: float
    h_mm: float


@dataclass
class TokenPagePlan:
    page_index: int
    is_back: bool
    placements: list[TokenPlacement] = field(default_factory=list)


@dataclass
class TokenSheetPlan:
    page_w_mm: float
    page_h_mm: float
    slots_per_page: int
    total_items: int
    has_backs: bool
    pages: list[TokenPagePlan] = field(default_factory=list)


def hex_vertices_mm(cx: float, cy: float, flat_to_flat_mm: float, orientation: str = "flat") -> list[tuple[float, float]]:
    """Return 6 vertices of a regular hexagon centered at (cx, cy) with given flat-to-flat diameter."""
    r = flat_to_flat_mm / math.sqrt(3.0)  # circumradius (center to vertex)
    base_deg = 0.0 if orientation == "flat" else 30.0
    return [
        (cx + r * math.cos(math.radians(base_deg + 60.0 * k)), cy + r * math.sin(math.radians(base_deg + 60.0 * k)))
        for k in range(6)
    ]


def _compute_single_page_slots(cfg: TokenSheetConfig, pw: float, ph: float) -> list[tuple[float, float, float, float]]:
    """Return list of (cx_mm, cy_mm, w_mm, h_mm) slot centers that fit cleanly inside one page."""
    margin = max(2.0, float(cfg.margin_mm))
    gap = max(0.0, float(cfg.gap_mm))
    bleed = max(0.0, float(cfg.bleed_mm))
    avail_w = max(10.0, pw - 2.0 * margin)
    avail_h = max(10.0, ph - 2.0 * margin)
    slots: list[tuple[float, float, float, float]] = []

    if cfg.kind == "round":
        d = max(8.0, float(cfg.diameter_mm))
        eff_d = d + 2.0 * bleed
        step_x = eff_d + gap
        if cfg.pack_honeycomb:
            step_y = step_x * (math.sqrt(3.0) / 2.0)
        else:
            step_y = step_x

        row = 0
        y = margin + eff_d / 2.0
        while y + eff_d / 2.0 <= ph - margin + 1e-4:
            x_shift = (step_x / 2.0) if (cfg.pack_honeycomb and (row % 2 == 1)) else 0.0
            x = margin + eff_d / 2.0 + x_shift
            while x + eff_d / 2.0 <= pw - margin + 1e-4:
                slots.append((x, y, d, d))
                x += step_x
            row += 1
            y = margin + eff_d / 2.0 + row * step_y

    elif cfg.kind == "hex":
        f = max(12.0, float(cfg.diameter_mm))  # flat-to-flat
        eff_f = f + 2.0 * bleed
        r_eff = eff_f / math.sqrt(3.0)
        r_trim = f / math.sqrt(3.0)

        if cfg.hex_orientation == "flat":
            # Width = 2*r, Height = f; honeycomb step_x = 1.5*r_eff + gap*0.866, step_y = eff_f + gap
            hex_w, hex_h = 2.0 * r_trim, f
            step_x = 1.5 * r_eff + gap * 0.866
            step_y = eff_f + gap
            col = 0
            x = margin + r_eff
            while x + r_eff <= pw - margin + 1e-4:
                y_shift = (step_y / 2.0) if (col % 2 == 1) else 0.0
                y = margin + eff_f / 2.0 + y_shift
                while y + eff_f / 2.0 <= ph - margin + 1e-4:
                    slots.append((x, y, hex_w, hex_h))
                    y += step_y
                col += 1
                x = margin + r_eff + col * step_x
        else:
            # Pointy-top: Width = f, Height = 2*r
            hex_w, hex_h = f, 2.0 * r_trim
            step_x = eff_f + gap
            step_y = 1.5 * r_eff + gap * 0.866
            row = 0
            y = margin + r_eff
            while y + r_eff <= ph - margin + 1e-4:
                x_shift = (step_x / 2.0) if (row % 2 == 1) else 0.0
                x = margin + eff_f / 2.0 + x_shift
                while x + eff_f / 2.0 <= pw - margin + 1e-4:
                    slots.append((x, y, hex_w, hex_h))
                    x += step_x
                row += 1
                y = margin + r_eff + row * step_y

    else:
        # Standee: stacked [BaseTab | Back(180°) | Front | BaseTab]
        sw = max(12.0, float(cfg.standee_w_mm))
        sh = max(18.0, float(cfg.standee_h_mm))
        tab = max(0.0, float(cfg.standee_base_tab_mm))
        total_h = 2.0 * sh + 2.0 * tab
        eff_w = sw + 2.0 * bleed
        eff_h = total_h + 2.0 * bleed
        cols = max(1, int((avail_w + gap) // max(1.0, eff_w + gap)))
        rows = max(1, int((avail_h + gap) // max(1.0, eff_h + gap)))
        grid_w = cols * eff_w + (cols - 1) * gap
        grid_h = rows * eff_h + (rows - 1) * gap
        ox = (pw - grid_w) / 2.0
        oy = (ph - grid_h) / 2.0
        for r in range(rows):
            for c in range(cols):
                cx = ox + c * (eff_w + gap) + eff_w / 2.0
                cy = oy + r * (eff_h + gap) + eff_h / 2.0
                slots.append((cx, cy, sw, total_h))

    # Center packed round/hex cluster neatly on the page so front/back mirroring is symmetric!
    if slots and cfg.kind in ("round", "hex"):
        min_x = min(s[0] - s[2] / 2.0 for s in slots)
        max_x = max(s[0] + s[2] / 2.0 for s in slots)
        min_y = min(s[1] - s[3] / 2.0 for s in slots)
        max_y = max(s[1] + s[3] / 2.0 for s in slots)
        dx = (pw - (max_x - min_x)) / 2.0 - min_x
        dy = (ph - (max_y - min_y)) / 2.0 - min_y
        slots = [(cx + dx, cy + dy, w, h) for (cx, cy, w, h) in slots]

    return slots


def compute_token_layout(items: list[TokenItem], cfg: TokenSheetConfig) -> TokenSheetPlan:
    """Compute complete multi-page placement plan (Fronts + optional mirrored Backs)."""
    pw, ph, _fmt, _ori = resolve_page_size(cfg.page_size_name)
    slots = _compute_single_page_slots(cfg, pw, ph)
    per_page = max(1, len(slots))

    # Expand items by qty
    expanded: list[tuple[int, str, str]] = []
    for idx, it in enumerate(items):
        q = max(1, int(it.qty))
        b_path = it.back_path or cfg.default_back_path
        for _ in range(q):
            expanded.append((idx, it.image_path, b_path))

    has_backs = (cfg.kind in ("round", "hex")) and any(bool(bp) for _, _, bp in expanded)
    pages: list[TokenPagePlan] = []

    if not expanded:
        return TokenSheetPlan(pw, ph, len(slots), 0, has_backs, pages=[])

    n_chunks = int(math.ceil(len(expanded) / per_page))
    page_counter = 0
    for ch_i in range(n_chunks):
        chunk = expanded[ch_i * per_page : (ch_i + 1) * per_page]
        front_pl: list[TokenPlacement] = []
        for s_i, (item_idx, img_p, back_p) in enumerate(chunk):
            cx, cy, w, h = slots[s_i]
            front_pl.append(TokenPlacement(item_idx, img_p, back_p, cx, cy, w, h))
        pages.append(TokenPagePlan(page_index=page_counter, is_back=False, placements=front_pl))
        page_counter += 1

        if has_backs:
            back_pl: list[TokenPlacement] = []
            for pl in front_pl:
                # Mirror horizontally across page center + apply duplex printer profile offset
                bx = (pw - pl.cx_mm) + cfg.back_offset_x_mm
                by = pl.cy_mm + cfg.back_offset_y_mm
                back_pl.append(TokenPlacement(pl.item_index, pl.image_path, pl.back_path, bx, by, pl.w_mm, pl.h_mm))
            pages.append(TokenPagePlan(page_index=page_counter, is_back=True, placements=back_pl))
            page_counter += 1

    return TokenSheetPlan(
        page_w_mm=pw,
        page_h_mm=ph,
        slots_per_page=len(slots),
        total_items=len(expanded),
        has_backs=has_backs,
        pages=pages,
    )


def _load_rgb_clean(path: str) -> Image.Image:
    with Image.open(path) as raw:
        im = ImageOps.exif_transpose(raw)
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            return bg
        return im.convert("RGB").copy()


def _render_token_graphic(
    img_path: str,
    back_path: str,
    cfg: TokenSheetConfig,
    px_per_mm: float,
) -> tuple[Image.Image, float, float]:
    """Render one component (with bleed) into an RGBA PIL image; returns (img, out_w_mm, out_h_mm)."""
    bleed = max(0.0, float(cfg.bleed_mm))
    bleed_px = int(round(bleed * px_per_mm))

    if cfg.kind == "round":
        d = max(8.0, float(cfg.diameter_mm))
        d_px = max(16, int(round(d * px_per_mm)))
        src = _load_rgb_clean(img_path)
        sq = fit_image_to_rect(src, d_px, d_px, mode="cover")
        bled = add_bleed(sq, bleed_px, mode=cfg.bleed_mode)
        tot_px = bled.size[0]
        # Circular alpha mask at outer bleed radius so honeycomb tokens never clip neighbors
        mask = Image.new("L", (tot_px, tot_px), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, tot_px - 1, tot_px - 1], fill=255)
        out = bled.convert("RGBA")
        out.putalpha(mask)
        return out, d + 2.0 * bleed, d + 2.0 * bleed

    if cfg.kind == "hex":
        f = max(12.0, float(cfg.diameter_mm))
        r_trim = f / math.sqrt(3.0)
        w_mm = (2.0 * r_trim) if cfg.hex_orientation == "flat" else f
        h_mm = f if cfg.hex_orientation == "flat" else (2.0 * r_trim)
        w_px = max(16, int(round(w_mm * px_per_mm)))
        h_px = max(16, int(round(h_mm * px_per_mm)))
        src = _load_rgb_clean(img_path)
        rect_im = fit_image_to_rect(src, w_px, h_px, mode="cover")
        bled = add_bleed(rect_im, bleed_px, mode=cfg.bleed_mode)
        bw_px, bh_px = bled.size
        out_w_mm = w_mm + 2.0 * bleed
        out_h_mm = h_mm + 2.0 * bleed
        # Hexagonal outer bleed mask
        eff_f = f + 2.0 * bleed
        verts_mm = hex_vertices_mm(out_w_mm / 2.0, out_h_mm / 2.0, eff_f, cfg.hex_orientation)
        verts_px = [(vx * px_per_mm, vy * px_per_mm) for vx, vy in verts_mm]
        mask = Image.new("L", (bw_px, bh_px), 0)
        ImageDraw.Draw(mask).polygon(verts_px, fill=255)
        out = bled.convert("RGBA")
        out.putalpha(mask)
        return out, out_w_mm, out_h_mm

    # Standee: [Top Base Tab | Back (rotated 180°) | Front (upright) | Bottom Base Tab]
    sw = max(12.0, float(cfg.standee_w_mm))
    sh = max(18.0, float(cfg.standee_h_mm))
    tab = max(0.0, float(cfg.standee_base_tab_mm))
    w_px = max(16, int(round(sw * px_per_mm)))
    h_px = max(16, int(round(sh * px_per_mm)))
    tab_px = int(round(tab * px_per_mm))
    base_rgb = hex_to_rgb(cfg.standee_base_color)

    front_src = _load_rgb_clean(img_path)
    front_im = fit_image_to_rect(front_src, w_px, h_px, mode="cover")
    if back_path and os.path.isfile(back_path):
        back_src = _load_rgb_clean(back_path)
        back_im = fit_image_to_rect(back_src, w_px, h_px, mode="cover").rotate(180)
    else:
        # Mirror horizontally before 180° flip so asymmetric character poses match left/right profile!
        back_im = ImageOps.mirror(front_im).rotate(180)

    strip = Image.new("RGB", (w_px, 2 * h_px + 2 * tab_px), base_rgb)
    strip.paste(back_im, (0, tab_px))
    strip.paste(front_im, (0, tab_px + h_px))
    bled = add_bleed(strip, bleed_px, mode=cfg.bleed_mode)
    return bled.convert("RGBA"), sw + 2.0 * bleed, 2.0 * sh + 2.0 * tab + 2.0 * bleed


def export_token_pdf(
    items: list[TokenItem],
    output_pdf_path: str,
    cfg: TokenSheetConfig,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> TokenSheetPlan:
    """Export high-DPI print-ready PDF for Round Tokens, Hex Tiles, or Foldable Standees."""
    plan = compute_token_layout(items, cfg)
    if not plan.pages:
        raise ValueError("PDF oluşturmak için en az 1 bileşen görseli ekleyin.")

    pw, ph, fmt, ori = resolve_page_size(cfg.page_size_name)
    pdf = create_pdf(pw, ph, fmt, ori)
    dpi = max(100, min(600, int(cfg.dpi)))
    px_per_mm = dpi / 25.4
    cut_rgb = hex_to_rgb(cfg.cut_line_color)

    # Deduplicated rendered graphic cache (key -> (tmp_png_path, w_mm, h_mm))
    cache: dict[tuple[str, str], tuple[str, float, float]] = {}
    total_pages = len(plan.pages)

    with tempfile.TemporaryDirectory() as tmpdir:
        def _get_asset(img_p: str, back_p: str) -> tuple[str, float, float]:
            key = (img_p, back_p if cfg.kind == "standee" else "")
            if key in cache:
                return cache[key]
            im, ow, oh = _render_token_graphic(img_p, back_p, cfg, px_per_mm)
            fname = os.path.join(tmpdir, f"tok_{len(cache):04d}.png")
            im.save(fname, format="PNG")
            cache[key] = (fname, ow, oh)
            return fname, ow, oh

        for p_idx, pg in enumerate(plan.pages, start=1):
            pdf.add_page()
            for pl in pg.placements:
                src_p = pl.back_path if pg.is_back else pl.image_path
                if not src_p or not os.path.isfile(src_p):
                    continue
                asset_path, ow, oh = _get_asset(src_p, pl.back_path)
                pdf.image(asset_path, x=pl.cx_mm - ow / 2.0, y=pl.cy_mm - oh / 2.0, w=ow, h=oh)

            # Vector cut & fold lines
            if cfg.draw_cut_lines:
                pdf.set_draw_color(*cut_rgb)
                pdf.set_line_width(0.18)
                set_pdf_solid(pdf)
                for pl in pg.placements:
                    if cfg.kind == "round":
                        r = cfg.diameter_mm / 2.0
                        pdf.ellipse(pl.cx_mm - r, pl.cy_mm - r, cfg.diameter_mm, cfg.diameter_mm, style="D")
                    elif cfg.kind == "hex":
                        verts = hex_vertices_mm(pl.cx_mm, pl.cy_mm, cfg.diameter_mm, cfg.hex_orientation)
                        draw_polyline_pdf(pdf, verts + [verts[0]], color_hex=cfg.cut_line_color, line_width=0.18)
                    else:
                        # Standee outer cut rectangle + dashed cyan fold lines (spine + base tabs)
                        sw, th = pl.w_mm, pl.h_mm
                        x0 = pl.cx_mm - sw / 2.0
                        y0 = pl.cy_mm - th / 2.0
                        pdf.set_draw_color(*cut_rgb)
                        set_pdf_solid(pdf)
                        pdf.rect(x0, y0, sw, th, style="D")

                        # Dashed cyan fold lines
                        pdf.set_draw_color(40, 165, 220)
                        set_pdf_dashed(pdf, dash=2.0, gap=1.5)
                        # Top center fold spine between Back and Front
                        pdf.line(x0 - 2.0, pl.cy_mm, x0 + sw + 2.0, pl.cy_mm)
                        if cfg.standee_base_tab_mm > 0.5:
                            tb = cfg.standee_base_tab_mm
                            pdf.line(x0, y0 + tb, x0 + sw, y0 + tb)
                            pdf.line(x0, y0 + th - tb, x0 + sw, y0 + th - tb)
                        set_pdf_solid(pdf)

            if on_progress:
                on_progress(p_idx, total_pages)

    parent = os.path.dirname(os.path.abspath(output_pdf_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    pdf.output(output_pdf_path)
    return plan
