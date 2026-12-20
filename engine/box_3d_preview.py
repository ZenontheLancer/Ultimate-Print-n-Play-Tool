"""Lightweight pure-PIL Interactive 3D Folded Box Preview Renderer.

Zero external 3D engine or numpy dependency (PyInstaller-safe, <12ms drag-to-orbit):
- Projects folded 3D faces for Card Box, Box with Lid (with animated Lid Lift!),
  Slipcase Sleeve, Foldable Token Tray, and Tabbed Deck Divider
- Maps actual per-face uploaded artwork, background colors, and spine/title text
  onto every 3D quad via exact 8-parameter perspective homography (PIL PERSPECTIVE)
- Applies subtle directional Lambertian shading + crisp edge lines + drop shadow
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Optional

from PIL import Image, ImageDraw, ImageEnhance

from core.image_utils import fit_image_to_rect, load_truetype_font
from core.theme import hex_to_rgb
from engine.box_exporter import FaceStyle
from engine.box_geometry import BoxFace, BoxNet


@dataclass
class Quad3D:
    face_id: str
    # 4 vertices in world mm (X right, Y up, Z toward viewer), order: TL, TR, BR, BL matching texture!
    pts: tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]
    fallback_rgb: tuple[int, int, int] = (230, 232, 238)
    double_sided: bool = False
    is_interior: bool = False


def _solve_perspective_coeffs(
    dst_pts: list[tuple[float, float]], src_pts: list[tuple[float, float]]
) -> Optional[tuple[float, float, float, float, float, float, float, float]]:
    """Solve 8x8 linear system for PIL Image.Transform.PERSPECTIVE coefficients (dst -> src)."""
    # Build augmented matrix A * x = b
    matrix: list[list[float]] = []
    for (xd, yd), (xs, ys) in zip(dst_pts, src_pts):
        matrix.append([xd, yd, 1.0, 0.0, 0.0, 0.0, -xs * xd, -xs * yd, xs])
        matrix.append([0.0, 0.0, 0.0, xd, yd, 1.0, -ys * xd, -ys * yd, ys])

    # Gaussian elimination with partial pivoting
    n = 8
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(matrix[r][col]))
        if abs(matrix[piv][col]) < 1e-10:
            return None
        if piv != col:
            matrix[col], matrix[piv] = matrix[piv], matrix[col]
        div = matrix[col][col]
        for j in range(col, n + 1):
            matrix[col][j] /= div
        for r in range(n):
            if r != col:
                factor = matrix[r][col]
                if factor != 0.0:
                    for j in range(col, n + 1):
                        matrix[r][j] -= factor * matrix[col][j]

    return tuple(matrix[i][n] for i in range(n))  # type: ignore[return-value]


def render_face_texture_rgba(
    face: BoxFace,
    style: Optional[FaceStyle],
    global_bg_hex: str = "#FFFFFF",
    max_px: int = 320,
) -> Image.Image:
    """Render one box face (bg + artwork + text) into a crisp RGB texture for 3D mapping."""
    _, _, fw_mm, fh_mm = face.rect
    aspect = max(0.08, fw_mm / max(1.0, fh_mm))
    if aspect >= 1.0:
        w = max(24, max_px)
        h = max(24, int(round(max_px / aspect)))
    else:
        h = max(24, max_px)
        w = max(24, int(round(max_px * aspect)))

    bg_hex = (style.bg_color if (style and style.bg_color) else global_bg_hex) or "#FFFFFF"
    bg_rgb = hex_to_rgb(bg_hex)
    tex = Image.new("RGB", (w, h), bg_rgb)

    if style and style.image_path:
        try:
            with Image.open(style.image_path) as raw:
                src = raw.convert("RGB")
                rot = int(style.rotation) % 360
                fitted = fit_image_to_rect(
                    src,
                    w,
                    h,
                    mode=style.fit_mode,
                    rotation=rot,
                    zoom=style.zoom,
                    pan_x=style.pan_x,
                    pan_y=style.pan_y,
                    bg_rgba=(bg_rgb[0], bg_rgb[1], bg_rgb[2], 255),
                )
                tex.paste(fitted.convert("RGB"), (0, 0))
        except Exception:
            pass

    if style and style.text.strip():
        draw = ImageDraw.Draw(tex)
        px_per_mm = w / max(1.0, fw_mm)
        font_px = max(10, int(round(style.text_size_pt * 0.3528 * px_per_mm)))
        font = load_truetype_font(font_px, bold=style.text_bold)
        txt_rgb = hex_to_rgb(style.text_color)
        bbox = draw.multiline_textbbox((0, 0), style.text, font=font, align="center")
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        draw.multiline_text(
            ((w - tw) / 2.0 - bbox[0], (h - th) / 2.0 - bbox[1]),
            style.text,
            fill=txt_rgb,
            font=font,
            align="center",
        )
    elif not (style and style.image_path):
        # Subtle studio panel label watermark when no artwork is uploaded yet
        draw = ImageDraw.Draw(tex)
        lum = 0.299 * bg_rgb[0] + 0.587 * bg_rgb[1] + 0.114 * bg_rgb[2]
        wm_col = (110, 118, 134) if lum > 128 else (165, 174, 192)
        font = load_truetype_font(max(11, min(20, int(min(w, h) * 0.13))), bold=True)
        lbl = face.label.split("(")[0].strip()
        bbox = draw.textbbox((0, 0), lbl, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        if tw < w - 8 and th < h - 6:
            draw.text(((w - tw) / 2.0, (h - th) / 2.0), lbl, fill=wm_col, font=font)

    return tex


def build_face_texture_map(
    nets: list[BoxNet], styles: dict[str, FaceStyle], global_bg_hex: str = "#FFFFFF"
) -> dict[str, Image.Image]:
    """Pre-render crisp textures for all panel faces across one or more BoxNets."""
    out: dict[str, Image.Image] = {}
    for net in nets:
        for f in net.faces:
            if f.kind != "glue":
                out[f.id] = render_face_texture_rgba(f, styles.get(f.id), global_bg_hex=global_bg_hex, max_px=300)
    return out


def _box_quads(
    cx: float,
    cy: float,
    cz: float,
    w: float,
    h: float,
    d: float,
    face_ids: dict[str, str],
    open_top: bool = False,
    open_bottom: bool = False,
    lid_hinge_deg: float = 0.0,
) -> list[Quad3D]:
    """Build outward-wound 3D quads for an axis-aligned rectangular prism centered at (cx, cy, cz)."""
    hw, hh, hd = w / 2.0, h / 2.0, d / 2.0
    x0, x1 = cx - hw, cx + hw
    y0, y1 = cy - hh, cy + hh
    z0, z1 = cz - hd, cz + hd

    quads: list[Quad3D] = [
        # Front (+Z): TL(x0,y1,z1), TR(x1,y1,z1), BR(x1,y0,z1), BL(x0,y0,z1)
        Quad3D(face_ids.get("front", "front"), ((x0, y1, z1), (x1, y1, z1), (x1, y0, z1), (x0, y0, z1)), double_sided=open_top),
        # Back (-Z): viewed from behind -> TL(x1,y1,z0), TR(x0,y1,z0), BR(x0,y0,z0), BL(x1,y0,z0)
        Quad3D(face_ids.get("back", "back"), ((x1, y1, z0), (x0, y1, z0), (x0, y0, z0), (x1, y0, z0)), double_sided=open_top),
        # Left (-X): viewed from left -> TL(x0,y1,z0), TR(x0,y1,z1), BR(x0,y0,z1), BL(x0,y0,z0)
        Quad3D(face_ids.get("left", "left_side"), ((x0, y1, z0), (x0, y1, z1), (x0, y0, z1), (x0, y0, z0)), double_sided=open_top),
        # Right (+X): viewed from right -> TL(x1,y1,z1), TR(x1,y1,z0), BR(x1,y0,z0), BL(x1,y0,z1)
        Quad3D(face_ids.get("right", "right_side"), ((x1, y1, z1), (x1, y1, z0), (x1, y0, z0), (x1, y0, z1)), double_sided=open_top),
    ]

    if not open_bottom:
        # Bottom (-Y): viewed from underneath -> TL(x0,y0,z1), TR(x1,y0,z1), BR(x1,y0,z0), BL(x0,y0,z0)
        quads.append(
            Quad3D(face_ids.get("bottom", "bottom_flap"), ((x0, y0, z1), (x1, y0, z1), (x1, y0, z0), (x0, y0, z0)), double_sided=open_top)
        )

    if not open_top:
        # Top (+Y): hinged at back top edge (y=y1, z=z0) so Card Box lid can swing open smoothly!
        rad = math.radians(max(0.0, min(115.0, lid_hinge_deg)))
        # Vector from hinge (z0, y1) to front edge is (dz = +d, dy = 0); rotating upward tilts toward +Y, -Z
        dy_front = d * math.sin(rad)
        dz_front = d * math.cos(rad)
        fy = y1 + dy_front
        fz = z0 + dz_front
        quads.append(
            Quad3D(
                face_ids.get("top", "top_flap"),
                ((x0, y1, z0), (x1, y1, z0), (x1, fy, fz), (x0, fy, fz)),
                double_sided=(lid_hinge_deg > 1.0),
            )
        )

    return quads


def build_box_3d_quads(
    box_type: str,
    dims: dict[str, float],
    lid_open_ratio: float = 0.0,
) -> list[Quad3D]:
    """Build 3D folded geometry quads for any Ultimate PnP Studio box/accessory type."""
    ratio = max(0.0, min(1.0, float(lid_open_ratio)))

    if box_type == "lid_box":
        W = max(20.0, dims.get("W", 100.0))
        L = max(20.0, dims.get("L", 140.0))
        Hb = max(8.0, dims.get("base_h", 34.0))
        Hl = max(8.0, dims.get("lid_h", 26.0))
        delta = 2.0 * dims.get("thickness", 0.4) + dims.get("clearance", 1.5)

        # Base sits slightly below center; lid rests over top and lifts cleanly with lid_open_ratio
        base_cy = -Hb * 0.25
        lid_rest_cy = base_cy + (Hb - Hl) * 0.5 + 1.5
        lid_cy = lid_rest_cy + ratio * (Hb * 1.25 + Hl * 0.45)

        q_base = _box_quads(
            0.0, base_cy, 0.0, W, Hb, L,
            face_ids={"front": "base_front", "back": "base_back", "left": "base_left", "right": "base_right", "bottom": "base_center"},
            open_top=True,
        )
        q_lid = _box_quads(
            0.0, lid_cy, 0.0, W + delta, Hl, L + delta,
            face_ids={"front": "lid_front", "back": "lid_back", "left": "lid_left", "right": "lid_right", "top": "lid_center"},
            open_bottom=True,
        )
        return q_base + q_lid

    if box_type == "slipcase":
        W = max(20.0, dims.get("W", 68.0))
        H = max(25.0, dims.get("H", 94.0))
        D = max(8.0, dims.get("D", 24.0))
        closed_bot = bool(dims.get("closed_bottom", True))
        return _box_quads(
            0.0, 0.0, 0.0, W, H, D,
            face_ids={"front": "front", "back": "back", "left": "left_side", "right": "right_side", "bottom": "bottom"},
            open_top=True,
            open_bottom=(not closed_bot),
        )

    if box_type == "token_tray":
        W = max(25.0, dims.get("W", 85.0))
        L = max(25.0, dims.get("L", 85.0))
        H = max(8.0, dims.get("H", 22.0))
        return _box_quads(
            0.0, 0.0, 0.0, W, H, L,
            face_ids={"front": "tray_front", "back": "tray_back", "left": "tray_left", "right": "tray_right", "bottom": "tray_center"},
            open_top=True,
        )

    if box_type == "divider":
        W = max(30.0, dims.get("W", 66.0))
        H = max(35.0, dims.get("H", 91.5))
        th = max(4.0, dims.get("tab_h", 10.0))
        tw = max(12.0, min(W - 4.0, dims.get("tab_w", 26.0)))
        pos = str(dims.get("tab_pos", "left"))
        # Main card body + protruding index tab standing upright as thin double-sided slab
        D = 1.6
        body_q = _box_quads(
            0.0, -th / 2.0, 0.0, W, H, D,
            face_ids={"front": "divider_body", "back": "divider_body", "left": "divider_body", "right": "divider_body", "top": "divider_body", "bottom": "divider_body"},
        )
        if pos == "right":
            tab_cx = (W - tw) / 2.0
        elif pos == "center":
            tab_cx = 0.0
        else:
            tab_cx = -(W - tw) / 2.0
        tab_q = _box_quads(
            tab_cx, H / 2.0, 0.0, tw, th, D,
            face_ids={"front": "divider_tab", "back": "divider_tab", "left": "divider_tab", "right": "divider_tab", "top": "divider_tab", "bottom": "divider_tab"},
        )
        return body_q + tab_q

    # Default: Card Box (Tuck Box)
    W = max(20.0, dims.get("W", 66.0))
    H = max(25.0, dims.get("H", 91.5))
    D = max(8.0, dims.get("D", 22.0))
    return _box_quads(
        0.0, 0.0, 0.0, W, H, D,
        face_ids={
            "front": "front",
            "back": "back",
            "left": "left_side",
            "right": "right_side",
            "top": "top_flap",
            "bottom": "bottom_flap",
        },
        lid_hinge_deg=ratio * 95.0,
    )


def render_box_3d_image(
    quads: list[Quad3D],
    textures: dict[str, Image.Image],
    canvas_w: int,
    canvas_h: int,
    yaw_deg: float = -34.0,
    pitch_deg: float = 22.0,
    zoom: float = 1.0,
    bg_hex: str = "#101115",
) -> Image.Image:
    """Render all 3D quads with perspective texture mapping and studio lighting into an RGB PIL Image."""
    cw = max(120, int(canvas_w))
    ch = max(120, int(canvas_h))
    bg_rgb = hex_to_rgb(bg_hex)
    frame = Image.new("RGBA", (cw, ch), (*bg_rgb, 255))

    if not quads:
        return frame.convert("RGB")

    # Compute bounding radius for auto-fitting cleanly to canvas
    max_r = 1.0
    for q in quads:
        for x, y, z in q.pts:
            r = math.sqrt(x * x + y * y + z * z)
            if r > max_r:
                max_r = r

    cam_dist = max_r * 4.4
    base_scale = (min(cw, ch) * 0.41 / max_r) * max(0.4, min(2.5, zoom))

    cy_a, sy_a = math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg))
    cp_a, sp_a = math.cos(math.radians(pitch_deg)), math.sin(math.radians(pitch_deg))

    # Key directional studio light (top-left-front)
    lx, ly, lz = -0.35, 0.62, 0.70
    l_len = math.sqrt(lx * lx + ly * ly + lz * lz)
    lx, ly, lz = lx / l_len, ly / l_len, lz / l_len

    def _xform(pt: tuple[float, float, float]) -> tuple[float, float, float]:
        x, y, z = pt
        # Yaw around Y
        x1 = x * cy_a + z * sy_a
        z1 = -x * sy_a + z * cy_a
        # Pitch around X
        y2 = y * cp_a - z1 * sp_a
        z2 = y * sp_a + z1 * cp_a
        return x1, y2, z2

    def _proj(pt3: tuple[float, float, float]) -> tuple[float, float]:
        x, y, z = pt3
        persp = cam_dist / max(10.0, cam_dist - z)
        sx = cw * 0.5 + x * base_scale * persp
        sy = ch * 0.52 - y * base_scale * persp
        return sx, sy

    render_list: list[tuple[float, list[tuple[float, float]], Quad3D, float]] = []
    for q in quads:
        t_pts = [_xform(p) for p in q.pts]
        # Outward normal: (p3 - p0) x (p1 - p0) gives +Z for front face!
        ax, ay, az = t_pts[3][0] - t_pts[0][0], t_pts[3][1] - t_pts[0][1], t_pts[3][2] - t_pts[0][2]
        bx, by, bz = t_pts[1][0] - t_pts[0][0], t_pts[1][1] - t_pts[0][1], t_pts[1][2] - t_pts[0][2]
        nx = ay * bz - az * by
        ny = az * bx - ax * bz
        nz = ax * by - ay * bx
        n_len = math.sqrt(nx * nx + ny * ny + nz * nz)
        if n_len < 1e-8:
            continue
        nx, ny, nz = nx / n_len, ny / n_len, nz / n_len

        # View vector from face center to camera at (0, 0, +cam_dist)
        fcx = sum(p[0] for p in t_pts) * 0.25
        fcy = sum(p[1] for p in t_pts) * 0.25
        fcz = sum(p[2] for p in t_pts) * 0.25
        vx, vy, vz = -fcx, -fcy, cam_dist - fcz
        facing = nx * vx + ny * vy + nz * vz

        if facing <= 0.0:
            if not q.double_sided:
                continue
            # Flip normal for interior back-side shading (slightly darker inside!)
            nx, ny, nz = -nx, -ny, -nz
            shade = 0.50 + 0.28 * max(0.0, nx * lx + ny * ly + nz * lz)
        else:
            shade = 0.72 + 0.34 * max(0.0, nx * lx + ny * ly + nz * lz)

        pts_2d = [_proj(p) for p in t_pts]
        render_list.append((fcz, pts_2d, q, shade))

    # Painter's algorithm: farthest faces first, closest faces last
    render_list.sort(key=lambda item: item[0])

    # Subtle ambient ground shadow ellipse beneath box
    all_xs = [pt[0] for _, p2, _, _ in render_list for pt in p2]
    all_ys = [pt[1] for _, p2, _, _ in render_list for pt in p2]
    if all_xs and all_ys:
        sh_layer = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh_layer)
        sx0, sx1 = min(all_xs), max(all_xs)
        sy_bot = max(all_ys)
        pad_x = (sx1 - sx0) * 0.08
        sd.ellipse(
            [sx0 - pad_x, sy_bot - 10, sx1 + pad_x, sy_bot + 22],
            fill=(0, 0, 0, 95),
        )
        frame.alpha_composite(sh_layer)

    edge_draw = ImageDraw.Draw(frame)

    for _depth, pts_2d, q, shade in render_list:
        xs = [p[0] for p in pts_2d]
        ys = [p[1] for p in pts_2d]
        min_x = max(0, int(math.floor(min(xs))))
        min_y = max(0, int(math.floor(min(ys))))
        max_x = min(cw - 1, int(math.ceil(max(xs))))
        max_y = min(ch - 1, int(math.ceil(max(ys))))
        bw = max_x - min_x + 1
        bh = max_y - min_y + 1
        if bw < 2 or bh < 2:
            continue

        tex = textures.get(q.face_id)
        if tex is None:
            tex = Image.new("RGB", (64, 64), q.fallback_rgb)

        tw, th = tex.size
        local_dst = [(p[0] - min_x, p[1] - min_y) for p in pts_2d]
        src_corners = [(0.0, 0.0), (float(tw), 0.0), (float(tw), float(th)), (0.0, float(th))]
        coeffs = _solve_perspective_coeffs(local_dst, src_corners)
        if coeffs is not None:
            warped = tex.transform((bw, bh), Image.Transform.PERSPECTIVE, coeffs, Image.BILINEAR)
            if abs(shade - 1.0) > 0.01:
                warped = ImageEnhance.Brightness(warped).enhance(shade)
            mask = Image.new("L", (bw, bh), 0)
            ImageDraw.Draw(mask).polygon(local_dst, fill=255)
            patch = warped.convert("RGBA")
            patch.putalpha(mask)
            frame.alpha_composite(patch, dest=(min_x, min_y))

        # Crisp crease outline
        poly_closed = pts_2d + [pts_2d[0]]
        edge_draw.line(poly_closed, fill=(28, 32, 42, 210), width=1)

    return frame.convert("RGB")
