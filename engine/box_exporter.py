"""High-DPI rendering and PDF / SVG / PNG export engine for Print & Play boxes.

Features:
- Per-face artwork with cover/contain/stretch, rotation, fold-up auto-alignment, zoom & pan
- Per-face background color and customizable spine/title text
- Print-grade bleed that extends strictly outward past cut lines without leaking over fold lines
- Single-page PDF or Multi-page Poster Tiling PDF with overlap & alignment crosshairs
- Vector SVG export (exact mm units with layered cut lines, dashed fold lines, embedded artwork)
- High-DPI PNG export
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import io
import math
import os
from typing import Callable, Optional
from xml.sax.saxutils import escape as xml_escape

from PIL import Image, ImageDraw, ImageFilter

from core.image_utils import fit_image_to_rect, load_truetype_font
from core.pdf_utils import (
    create_pdf,
    draw_polyline_pdf,
    draw_registration_crosshair,
    resolve_page_size,
    set_pdf_dashed,
    set_pdf_solid,
)
from core.theme import hex_to_rgb
from engine.box_geometry import BoxFace, BoxNet


@dataclass
class FaceStyle:
    """Visual customization for one face of a box template."""
    image_path: str = ""
    fit_mode: str = "cover"          # 'cover' | 'contain' | 'stretch'
    rotation: int = 0                # extra manual clockwise degrees (0, 90, 180, 270)
    auto_fold_align: bool = True     # automatically align artwork/text upright when box folds
    zoom: float = 1.0
    pan_x: float = 0.0               # -1.0..1.0
    pan_y: float = 0.0               # -1.0..1.0
    bg_color: str = ""               # empty -> inherit global box bg color
    text: str = ""
    text_size_pt: float = 14.0
    text_color: str = "#FFFFFF"
    text_bold: bool = True

    def to_dict(self) -> dict:
        return {
            "image_path": self.image_path,
            "fit_mode": self.fit_mode,
            "rotation": self.rotation,
            "auto_fold_align": self.auto_fold_align,
            "zoom": self.zoom,
            "pan_x": self.pan_x,
            "pan_y": self.pan_y,
            "bg_color": self.bg_color,
            "text": self.text,
            "text_size_pt": self.text_size_pt,
            "text_color": self.text_color,
            "text_bold": self.text_bold,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "FaceStyle":
        return cls(
            image_path=str(d.get("image_path", "")),
            fit_mode=str(d.get("fit_mode", "cover")),
            rotation=int(d.get("rotation", 0)),
            auto_fold_align=bool(d.get("auto_fold_align", True)),
            zoom=float(d.get("zoom", 1.0)),
            pan_x=float(d.get("pan_x", 0.0)),
            pan_y=float(d.get("pan_y", 0.0)),
            bg_color=str(d.get("bg_color", "")),
            text=str(d.get("text", "")),
            text_size_pt=float(d.get("text_size_pt", 14.0)),
            text_color=str(d.get("text_color", "#FFFFFF")),
            text_bold=bool(d.get("text_bold", True)),
        )


@dataclass
class BoxExportConfig:
    page_size_name: str = "A4 Yatay"
    custom_page_w_mm: float = 297.0
    custom_page_h_mm: float = 210.0
    margin_mm: float = 8.0
    dpi: int = 300
    bleed_mm: float = 2.0
    global_bg_color: str = "#FFFFFF"
    cut_line_color: str = "#000000"
    fold_line_color: str = "#3388CC"
    draw_cut_lines: bool = True
    draw_fold_lines: bool = True
    poster_tiling: bool = False
    tile_overlap_mm: float = 10.0


@dataclass
class TilingPlan:
    fits_single_page: bool
    cols: int
    rows: int
    page_w_mm: float
    page_h_mm: float
    usable_w_mm: float
    usable_h_mm: float
    overlap_mm: float
    total_w_mm: float
    total_h_mm: float
    # List of (row_idx, col_idx, origin_x_mm, origin_y_mm, slice_w_mm, slice_h_mm)
    # where origin is in net-with-bleed coordinate space
    tiles: list[tuple[int, int, float, float, float, float]] = field(default_factory=list)


def calculate_tiling(net: BoxNet, cfg: BoxExportConfig) -> TilingPlan:
    """Compute whether a net fits on one sheet or how it splits across poster tiles."""
    pw, ph, _, _ = resolve_page_size(cfg.page_size_name, cfg.custom_page_w_mm, cfg.custom_page_h_mm)
    margin = max(0.0, float(cfg.margin_mm))
    usable_w = max(20.0, pw - 2.0 * margin)
    usable_h = max(20.0, ph - 2.0 * margin)
    bleed = max(0.0, float(cfg.bleed_mm))
    total_w = net.width_mm + 2.0 * bleed
    total_h = net.height_mm + 2.0 * bleed

    fits = (total_w <= usable_w + 0.05) and (total_h <= usable_h + 0.05)
    if fits or not cfg.poster_tiling:
        return TilingPlan(
            fits_single_page=fits,
            cols=1,
            rows=1,
            page_w_mm=pw,
            page_h_mm=ph,
            usable_w_mm=usable_w,
            usable_h_mm=usable_h,
            overlap_mm=0.0,
            total_w_mm=total_w,
            total_h_mm=total_h,
            tiles=[(0, 0, 0.0, 0.0, total_w, total_h)],
        )

    overlap = max(2.0, min(usable_w * 0.25, usable_h * 0.25, float(cfg.tile_overlap_mm)))
    step_x = max(10.0, usable_w - overlap)
    step_y = max(10.0, usable_h - overlap)

    cols = 1 if total_w <= usable_w else max(1, math.ceil((total_w - overlap) / step_x))
    rows = 1 if total_h <= usable_h else max(1, math.ceil((total_h - overlap) / step_y))

    tiles = []
    for r in range(rows):
        oy = r * step_y
        sh = min(usable_h, total_h - oy)
        for c in range(cols):
            ox = c * step_x
            sw = min(usable_w, total_w - ox)
            if sw > 0.5 and sh > 0.5:
                tiles.append((r, c, ox, oy, sw, sh))

    return TilingPlan(
        fits_single_page=False,
        cols=cols,
        rows=rows,
        page_w_mm=pw,
        page_h_mm=ph,
        usable_w_mm=usable_w,
        usable_h_mm=usable_h,
        overlap_mm=overlap,
        total_w_mm=total_w,
        total_h_mm=total_h,
        tiles=tiles,
    )


def _draw_face_text_layer(
    w_px: int,
    h_px: int,
    text: str,
    text_size_pt: float,
    text_color: str,
    bold: bool,
    dpi: float,
    rotation_deg: int,
) -> Image.Image:
    """Render centered multi-line text onto a transparent RGBA layer respecting fold rotation."""
    rot = int(rotation_deg) % 360
    # Draw text in its natural upright frame, then rotate onto the face frame
    if rot in (90, 270):
        tw, th = h_px, w_px
    else:
        tw, th = w_px, h_px

    layer = Image.new("RGBA", (max(1, tw), max(1, th)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    font_px = max(8, int(round(text_size_pt * dpi / 72.0)))
    font = load_truetype_font(font_px, bold=bold)
    rgb = hex_to_rgb(text_color)

    bbox = draw.multiline_textbbox((0, 0), text, font=font, align="center")
    txt_w = bbox[2] - bbox[0]
    txt_h = bbox[3] - bbox[1]
    tx = (tw - txt_w) / 2.0 - bbox[0]
    ty = (th - txt_h) / 2.0 - bbox[1]
    draw.multiline_text((tx, ty), text, fill=(*rgb, 255), font=font, align="center")

    if rot:
        layer = layer.rotate(-rot, expand=True, resample=Image.BICUBIC)
        if layer.size != (w_px, h_px):
            layer = layer.resize((w_px, h_px), Image.LANCZOS)
    return layer


def _draw_dashed_polyline_pil(
    draw: ImageDraw.ImageDraw,
    pts: list[tuple[float, float]],
    color: tuple[int, int, int],
    width_px: int,
    dash_px: float,
    gap_px: float,
) -> None:
    for i in range(len(pts) - 1):
        x1, y1 = pts[i]
        x2, y2 = pts[i + 1]
        dx, dy = x2 - x1, y2 - y1
        dist = math.hypot(dx, dy)
        if dist < 1e-3:
            continue
        ux, uy = dx / dist, dy / dist
        pos = 0.0
        while pos < dist:
            end = min(dist, pos + dash_px)
            draw.line(
                [(x1 + ux * pos, y1 + uy * pos), (x1 + ux * end, y1 + uy * end)],
                fill=color,
                width=width_px,
            )
            pos += dash_px + gap_px


def render_net_raster(
    net: BoxNet,
    face_styles: dict[str, FaceStyle],
    cfg: BoxExportConfig,
    dpi: Optional[float] = None,
    draw_dielines: bool = False,
    image_loader: Optional[Callable[[str], Image.Image]] = None,
) -> Image.Image:
    """
    Render the box net's artwork + bleed onto an RGB PIL Image.

    Coordinate mapping:
    - Net point (x_mm, y_mm) maps to pixel ((x_mm + bleed_mm) * px_per_mm, (y_mm + bleed_mm) * px_per_mm).
    - Faces bleed strictly outward past outer cut boundaries and NEVER overwrite adjacent panels across folds.
    """
    eff_dpi = float(dpi if dpi is not None else cfg.dpi)
    px_per_mm = eff_dpi / 25.4
    bleed_mm = max(0.0, float(cfg.bleed_mm))
    bleed_px = int(round(bleed_mm * px_per_mm))

    out_w = max(2, int(round((net.width_mm + 2.0 * bleed_mm) * px_per_mm)))
    out_h = max(2, int(round((net.height_mm + 2.0 * bleed_mm) * px_per_mm)))

    def mm_to_px(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
        return [((x + bleed_mm) * px_per_mm, (y + bleed_mm) * px_per_mm) for x, y in pts]

    # 1. Compute inside_mask (exact outer contour) & bleed_ring_mask (strictly outside cuts)
    inside_mask = Image.new("L", (out_w, out_h), 0)
    contour_px = mm_to_px(net.outer_contour)
    ImageDraw.Draw(inside_mask).polygon(contour_px, fill=255)

    if bleed_px > 0:
        # Fast morphological dilation by drawing thick stroke around outer contour + filling
        dilated_mask = inside_mask.copy()
        d_draw = ImageDraw.Draw(dilated_mask)
        stroke_w = max(1, bleed_px * 2)
        d_draw.line(contour_px + [contour_px[0]], fill=255, width=stroke_w, joint="curve")
        # Round off vertices for clean miter-free bleed corners
        for vx, vy in contour_px:
            d_draw.ellipse([vx - bleed_px, vy - bleed_px, vx + bleed_px, vy + bleed_px], fill=255)
        # Bleed ring = pixels in dilated_mask that are NOT in inside_mask
        bleed_ring = Image.composite(
            Image.new("L", (out_w, out_h), 0),
            dilated_mask,
            inside_mask,
        )
    else:
        dilated_mask = inside_mask
        bleed_ring = Image.new("L", (out_w, out_h), 0)

    # 2. Base paper (white outside bleed, global_bg inside bleed contour)
    canvas = Image.new("RGB", (out_w, out_h), (255, 255, 255))
    global_rgb = hex_to_rgb(cfg.global_bg_color)
    canvas.paste(global_rgb, (0, 0, out_w, out_h), dilated_mask)

    # Cache opened full-res images during this render pass
    opened_imgs: dict[str, Optional[Image.Image]] = {}

    def _get_img(path: str) -> Optional[Image.Image]:
        if not path or not os.path.isfile(path):
            return None
        if path in opened_imgs:
            return opened_imgs[path]
        try:
            if image_loader:
                im = image_loader(path)
            else:
                im = Image.open(path).convert("RGBA")
            opened_imgs[path] = im
            return im
        except Exception:
            opened_imgs[path] = None
            return None

    # 3. Composite each face (custom bg + image + text) with fold-safe outer bleed
    for face in net.faces:
        if face.kind == "glue":
            continue
        style = face_styles.get(face.id)
        if style is None:
            continue
        has_bg = bool(style.bg_color)
        has_img = bool(style.image_path and os.path.isfile(style.image_path))
        has_txt = bool(style.text.strip())
        if not (has_bg or has_img or has_txt):
            continue

        fx, fy, fw, fh = face.rect
        px0 = int(round((fx + bleed_mm) * px_per_mm))
        py0 = int(round((fy + bleed_mm) * px_per_mm))
        pw_px = max(1, int(round(fw * px_per_mm)))
        ph_px = max(1, int(round(fh * px_per_mm)))

        # Expanded box covering bleed outward
        ex0 = max(0, px0 - bleed_px)
        ey0 = max(0, py0 - bleed_px)
        ex1 = min(out_w, px0 + pw_px + bleed_px)
        ey1 = min(out_h, py0 + ph_px + bleed_px)
        ew = max(1, ex1 - ex0)
        eh = max(1, ey1 - ey0)

        face_rgb = hex_to_rgb(style.bg_color) if has_bg else global_rgb
        face_patch = Image.new("RGBA", (ew, eh), (*face_rgb, 255))

        eff_rot = (style.rotation + (face.fold_up_deg if style.auto_fold_align else 0)) % 360

        if has_img:
            src_img = _get_img(style.image_path)
            if src_img is not None:
                # Fit artwork to the exact face size + bleed extension so cut edges stay seamless
                fitted = fit_image_to_rect(
                    src_img,
                    ew,
                    eh,
                    mode=style.fit_mode,
                    rotation=eff_rot,
                    zoom=style.zoom,
                    pan_x=style.pan_x,
                    pan_y=style.pan_y,
                    bg_rgba=(*face_rgb, 255),
                )
                face_patch = fitted

        if has_txt:
            txt_layer = _draw_face_text_layer(
                pw_px,
                ph_px,
                style.text.strip(),
                style.text_size_pt,
                style.text_color,
                style.text_bold,
                eff_dpi,
                eff_rot,
            )
            face_patch.alpha_composite(txt_layer, (px0 - ex0, py0 - ey0))

        # Local clip mask = exact face polygon inside net + bleed_ring outside cut edges
        local_mask = Image.new("L", (ew, eh), 0)
        poly_local = [((x + bleed_mm) * px_per_mm - ex0, (y + bleed_mm) * px_per_mm - ey0) for x, y in face.polygon]
        ImageDraw.Draw(local_mask).polygon(poly_local, fill=255)
        if bleed_px > 0:
            ring_crop = bleed_ring.crop((ex0, ey0, ex1, ey1))
            # Union local_mask with ring_crop
            local_mask = Image.composite(
                Image.new("L", (ew, eh), 255),
                local_mask,
                ring_crop,
            )

        canvas.paste(face_patch.convert("RGB"), (ex0, ey0), local_mask)

    # 4. Optional raster die-lines (used for PNG export)
    if draw_dielines:
        draw = ImageDraw.Draw(canvas)
        lw = max(1, int(round(0.22 * px_per_mm)))
        if cfg.draw_fold_lines:
            fc = hex_to_rgb(cfg.fold_line_color)
            dash_px = max(3.0, 2.5 * px_per_mm)
            gap_px = max(2.0, 1.8 * px_per_mm)
            for path in net.fold_paths:
                _draw_dashed_polyline_pil(draw, mm_to_px(path), fc, lw, dash_px, gap_px)
        if cfg.draw_cut_lines:
            cc = hex_to_rgb(cfg.cut_line_color)
            for path in net.cut_paths:
                pts = mm_to_px(path)
                if len(pts) >= 2:
                    draw.line(pts + [pts[0]], fill=cc, width=lw)

    return canvas


def _clip_segment_to_rect(
    x1: float, y1: float, x2: float, y2: float, rx0: float, ry0: float, rx1: float, ry1: float
) -> Optional[tuple[float, float, float, float]]:
    """Liang-Barsky line clipping so poster tiles never draw die-lines outside their page region."""
    dx = x2 - x1
    dy = y2 - y1
    p = [-dx, dx, -dy, dy]
    q = [x1 - rx0, rx1 - x1, y1 - ry0, ry1 - y1]
    u1, u2 = 0.0, 1.0
    for pi, qi in zip(p, q):
        if abs(pi) < 1e-12:
            if qi < 0:
                return None
        else:
            t = qi / pi
            if pi < 0:
                if t > u2:
                    return None
                if t > u1:
                    u1 = t
            else:
                if t < u1:
                    return None
                if t < u2:
                    u2 = t
    return (x1 + u1 * dx, y1 + u1 * dy, x1 + u2 * dx, y1 + u2 * dy)


def _draw_clipped_paths_pdf(
    pdf,
    paths: list[list[tuple[float, float]]],
    bleed_mm: float,
    tile_ox: float,
    tile_oy: float,
    tile_w: float,
    tile_h: float,
    place_x: float,
    place_y: float,
    color_hex: str,
    line_width: float,
    dashed: bool,
    closed: bool = False,
) -> None:
    r, g, b = hex_to_rgb(color_hex)
    pdf.set_draw_color(r, g, b)
    pdf.set_line_width(line_width)
    if dashed:
        set_pdf_dashed(pdf, dash=2.4, gap=1.6)
    else:
        set_pdf_solid(pdf)

    rx0, ry0 = tile_ox, tile_oy
    rx1, ry1 = tile_ox + tile_w, tile_oy + tile_h

    for path in paths:
        if len(path) < 2:
            continue
        pts = [(x + bleed_mm, y + bleed_mm) for x, y in path]
        if closed and pts[0] != pts[-1]:
            pts.append(pts[0])
        for i in range(len(pts) - 1):
            clipped = _clip_segment_to_rect(
                pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], rx0, ry0, rx1, ry1
            )
            if clipped:
                cx1, cy1, cx2, cy2 = clipped
                pdf.line(
                    place_x + (cx1 - tile_ox),
                    place_y + (cy1 - tile_oy),
                    place_x + (cx2 - tile_ox),
                    place_y + (cy2 - tile_oy),
                )

    if dashed:
        set_pdf_solid(pdf)


def export_box_pdf(
    nets: list[BoxNet],
    face_styles: dict[str, FaceStyle],
    cfg: BoxExportConfig,
    output_path: str,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> int:
    """Export one or more box nets to print-ready PDF (supports single-page & multi-page tiling).
    Returns total page count written."""
    pw, ph, fmt, ori = resolve_page_size(cfg.page_size_name, cfg.custom_page_w_mm, cfg.custom_page_h_mm)
    pdf = create_pdf(pw, ph, fmt, ori)
    bleed = max(0.0, float(cfg.bleed_mm))
    margin = max(0.0, float(cfg.margin_mm))
    dpi = float(cfg.dpi)
    px_per_mm = dpi / 25.4

    plans = [(net, calculate_tiling(net, cfg)) for net in nets]
    total_pages = sum(len(p.tiles) for _, p in plans)
    done_pages = 0

    for net, plan in plans:
        if on_progress:
            on_progress(done_pages, max(1, total_pages), f"{net.title} işleniyor ({cfg.dpi} DPI)...")

        raster = render_net_raster(net, face_styles, cfg, dpi=dpi, draw_dielines=False)

        for r_idx, c_idx, ox, oy, sw, sh in plan.tiles:
            pdf.add_page()
            done_pages += 1

            # Center on page for single tile; anchor at margin for multi-tile posters
            if len(plan.tiles) == 1:
                place_x = (pw - sw) / 2.0
                place_y = (ph - sh) / 2.0
            else:
                place_x = margin
                place_y = margin

            # Crop exact tile region from raster
            px0 = max(0, int(round(ox * px_per_mm)))
            py0 = max(0, int(round(oy * px_per_mm)))
            px1 = min(raster.width, max(px0 + 1, int(round((ox + sw) * px_per_mm))))
            py1 = min(raster.height, max(py0 + 1, int(round((oy + sh) * px_per_mm))))
            tile_img = raster.crop((px0, py0, px1, py1))

            buf = io.BytesIO()
            tile_img.save(buf, format="PNG", dpi=(int(dpi), int(dpi)))
            buf.seek(0)
            pdf.image(buf, x=place_x, y=place_y, w=sw, h=sh)

            # Vector fold & cut lines clipped precisely to this tile
            if cfg.draw_fold_lines:
                _draw_clipped_paths_pdf(
                    pdf, net.fold_paths, bleed, ox, oy, sw, sh, place_x, place_y,
                    cfg.fold_line_color, line_width=0.22, dashed=True, closed=False,
                )
            if cfg.draw_cut_lines:
                _draw_clipped_paths_pdf(
                    pdf, net.cut_paths, bleed, ox, oy, sw, sh, place_x, place_y,
                    cfg.cut_line_color, line_width=0.25, dashed=False, closed=True,
                )

            # Registration crosshairs & alignment footer for poster tiling
            if len(plan.tiles) > 1:
                ov = plan.overlap_mm
                # Draw alignment crosshairs inside overlap seams
                if c_idx > 0:
                    draw_registration_crosshair(pdf, place_x + ov / 2.0, place_y + 8.0)
                    draw_registration_crosshair(pdf, place_x + ov / 2.0, place_y + sh - 8.0)
                if c_idx < plan.cols - 1:
                    draw_registration_crosshair(pdf, place_x + sw - ov / 2.0, place_y + 8.0)
                    draw_registration_crosshair(pdf, place_x + sw - ov / 2.0, place_y + sh - 8.0)
                if r_idx > 0:
                    draw_registration_crosshair(pdf, place_x + 8.0, place_y + ov / 2.0)
                    draw_registration_crosshair(pdf, place_x + sw - 8.0, place_y + ov / 2.0)
                if r_idx < plan.rows - 1:
                    draw_registration_crosshair(pdf, place_x + 8.0, place_y + sh - ov / 2.0)
                    draw_registration_crosshair(pdf, place_x + sw - 8.0, place_y + sh - ov / 2.0)

                pdf.set_font("Helvetica", size=7)
                pdf.set_text_color(90, 90, 90)
                label = (
                    f"{net.part_id.upper()} | Tile R{r_idx + 1}-C{c_idx + 1} "
                    f"({plan.rows}x{plan.cols}) | Overlap: {ov:.0f} mm"
                )
                pdf.text(margin, max(4.5, margin - 2.0), label)

            if on_progress:
                on_progress(done_pages, total_pages, f"PDF sayfa {done_pages}/{total_pages} hazırlandı")

    out_dir = os.path.dirname(os.path.abspath(output_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    pdf.output(output_path)
    return total_pages


def export_box_png(
    net: BoxNet,
    face_styles: dict[str, FaceStyle],
    cfg: BoxExportConfig,
    output_path: str,
) -> tuple[int, int]:
    """Export box net with cut/fold lines as a high-DPI PNG. Returns (w_px, h_px)."""
    img = render_net_raster(net, face_styles, cfg, dpi=cfg.dpi, draw_dielines=True)
    out_dir = os.path.dirname(os.path.abspath(output_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    img.save(output_path, format="PNG", dpi=(cfg.dpi, cfg.dpi))
    return img.size


def export_box_svg(
    net: BoxNet,
    face_styles: dict[str, FaceStyle],
    cfg: BoxExportConfig,
    output_path: str,
) -> None:
    """Export box net as a layered mm-scale vector SVG (artwork + fold lines + cut lines)."""
    bleed = max(0.0, float(cfg.bleed_mm))
    total_w = net.width_mm + 2.0 * bleed
    total_h = net.height_mm + 2.0 * bleed

    raster = render_net_raster(net, face_styles, cfg, dpi=min(300, cfg.dpi), draw_dielines=False)
    buf = io.BytesIO()
    raster.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    def fmt_pts(pts: list[tuple[float, float]]) -> str:
        return " ".join(f"{x + bleed:.3f},{y + bleed:.3f}" for x, y in pts)

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="{total_w:.3f}mm" height="{total_h:.3f}mm" '
            f'viewBox="0 0 {total_w:.3f} {total_h:.3f}">'
        ),
        f"  <title>{xml_escape(net.title)}</title>",
        '  <g id="artwork">',
        (
            f'    <image x="0" y="0" width="{total_w:.3f}" height="{total_h:.3f}" '
            f'preserveAspectRatio="none" href="data:image/png;base64,{b64}"/>'
        ),
        "  </g>",
    ]

    if cfg.draw_fold_lines:
        lines.append(
            f'  <g id="fold-lines" fill="none" stroke="{xml_escape(cfg.fold_line_color)}" '
            f'stroke-width="0.25" stroke-dasharray="2.4,1.6">'
        )
        for path in net.fold_paths:
            lines.append(f'    <polyline points="{fmt_pts(path)}"/>')
        lines.append("  </g>")

    if cfg.draw_cut_lines:
        lines.append(
            f'  <g id="cut-lines" fill="none" stroke="{xml_escape(cfg.cut_line_color)}" '
            f'stroke-width="0.28">'
        )
        for path in net.cut_paths:
            lines.append(f'    <polygon points="{fmt_pts(path)}"/>')
        lines.append("  </g>")

    lines.append("</svg>")

    out_dir = os.path.dirname(os.path.abspath(output_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
