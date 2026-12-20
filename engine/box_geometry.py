"""Parametric die-line geometry engine for Print & Play boxes.

Supports:
- Card Box (Tuck Box): single-end or double-end opening with thumb notch, dust flaps,
  rounded tuck flaps, and beveled glue tab.
- Box with Lid (2-piece Telescope / Board Game Box): Base tray + Lid tray with
  configurable paper thickness and lid clearance tolerance.
- Card Stack Thickness Calculator with standard tabletop card presets.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Optional


@dataclass
class BoxFace:
    """A single geometric panel, flap, or glue tab on a box die-line net (all coords in mm)."""
    id: str
    label: str
    rect: tuple[float, float, float, float]  # (x, y, w, h) bounding box in mm
    polygon: list[tuple[float, float]]       # closed polygon points in mm
    fold_up_deg: int = 0                     # clockwise rotation so artwork reads upright when folded
    kind: str = "panel"                      # 'panel' | 'flap' | 'glue'
    part: str = "box"                        # 'box' | 'lid' | 'base'

    @property
    def center(self) -> tuple[float, float]:
        x, y, w, h = self.rect
        return (x + w / 2.0, y + h / 2.0)


@dataclass
class DimAnchor:
    """Visual dimension arrow metadata linking a numeric setting to edges on the template."""
    key: str
    label: str
    p1: tuple[float, float]
    p2: tuple[float, float]
    offset: float = 0.0  # perpendicular offset in mm


@dataclass
class BoxNet:
    """Complete 2D unfolded template for one box piece (all coordinates in mm, origin top-left)."""
    part_id: str
    title: str
    width_mm: float
    height_mm: float
    faces: list[BoxFace] = field(default_factory=list)
    cut_paths: list[list[tuple[float, float]]] = field(default_factory=list)
    fold_paths: list[list[tuple[float, float]]] = field(default_factory=list)
    outer_contour: list[tuple[float, float]] = field(default_factory=list)
    dim_anchors: dict[str, list[DimAnchor]] = field(default_factory=dict)

    def get_face(self, face_id: str) -> Optional[BoxFace]:
        for f in self.faces:
            if f.id == face_id:
                return f
        return None


# ── Card Stack Calculator Presets ────────────────────────────────────────────
CARD_SIZE_PRESETS: dict[str, tuple[float, float]] = {
    "Standart TCG (MTG / Pokémon)": (63.5, 88.9),
    "Bridge (Avrupa Kart)":         (57.0, 89.0),
    "Mini Euro":                    (45.0, 68.0),
    "Mini American":                (41.0, 63.0),
    "Tarot":                        (70.0, 120.0),
    "Kare (70×70)":                 (70.0, 70.0),
}

PAPER_GSM_THICKNESS_MM: dict[str, float] = {
    "250 gsm (~0.28 mm)":      0.28,
    "300 gsm (~0.34 mm)":      0.34,
    "350 gsm (~0.40 mm)":      0.40,
    "Lamineli / Kalın (0.48)": 0.48,
}


def calculate_deck_box_dims(
    card_w_mm: float,
    card_h_mm: float,
    card_count: int,
    gsm_key: str = "300 gsm (~0.34 mm)",
    sleeved: bool = False,
) -> tuple[float, float, float]:
    """Return recommended inner (W, H, D) in mm for a deck of cards."""
    per_card = PAPER_GSM_THICKNESS_MM.get(gsm_key, 0.34)
    if sleeved:
        w = card_w_mm + 5.0
        h = card_h_mm + 5.5
        per_card += 0.16
    else:
        w = card_w_mm + 2.5
        h = card_h_mm + 2.5
    d = max(8.0, card_count * per_card + 2.0)
    return round(w, 1), round(h, 1), round(d, 1)


# ── Geometry Helpers ─────────────────────────────────────────────────────────
def _arc_points(
    cx: float, cy: float, r: float, start_deg: float, end_deg: float, steps: int = 16
) -> list[tuple[float, float]]:
    pts = []
    for i in range(steps + 1):
        ang = math.radians(start_deg + (end_deg - start_deg) * (i / steps))
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


def _rect_poly(x: float, y: float, w: float, h: float) -> list[tuple[float, float]]:
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def point_in_polygon(px: float, py: float, poly: list[tuple[float, float]]) -> bool:
    """Ray-casting point-in-polygon hit test."""
    n = len(poly)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


# ── 1. Card Box (Tuck Box) Generator ─────────────────────────────────────────
def build_card_box_net(
    width_mm: float = 66.0,
    height_mm: float = 91.0,
    depth_mm: float = 22.0,
    paper_thickness_mm: float = 0.3,
    glue_tab_mm: float = 12.0,
    tuck_flap_mm: float = 16.0,
    notch_radius_mm: float = 9.0,
    open_both_ends: bool = False,
) -> BoxNet:
    """Build a complete, physically foldable Card Box (Tuck Box) die-line net."""
    W = max(15.0, float(width_mm))
    H = max(20.0, float(height_mm))
    D = max(6.0, float(depth_mm))
    t = max(0.0, min(2.0, float(paper_thickness_mm)))
    g = max(5.0, min(30.0, float(glue_tab_mm)))
    f = max(6.0, min(H * 0.45, float(tuck_flap_mm)))
    r_n = max(0.0, min(W * 0.32, H * 0.25, float(notch_radius_mm)))

    # Horizontal grid
    x0 = 0.0
    x1 = g
    x2 = x1 + D
    x3 = x2 + W
    x4 = x3 + D
    x5 = x4 + W
    total_w = x5

    # Vertical grid
    lid_h = D + t
    dust_h = max(4.0, min(D * 0.85, W * 0.44))
    y_top = lid_h + f
    y_bot = y_top + H
    total_h = y_bot + lid_h + f

    bev_d = min(3.5, D * 0.2, dust_h * 0.35)
    bev_g = min(4.0, g * 0.45, H * 0.12)
    tuck_inset = min(1.0, max(0.3, t * 1.5))
    r_tuck = min(f * 0.55, (W - 2 * tuck_inset) * 0.22)

    # ── Outer Contour (Single closed clockwise polygon) ──
    contour: list[tuple[float, float]] = []

    # 1. Top-left dust flap (above left_side [x1..x2])
    top_dust_l_poly = [
        (x1, y_top),
        (x1 + bev_d, y_top - dust_h),
        (x2 - bev_d, y_top - dust_h),
        (x2, y_top),
    ]
    contour.extend(top_dust_l_poly)

    # 2. Top edge of Front [x2..x3] with thumb notch dipping down
    front_top_edge: list[tuple[float, float]] = [(x2, y_top)]
    if r_n >= 1.0:
        fcx = (x2 + x3) / 2.0
        # Semicircle from 180 deg (left) through 90 deg (bottom in screen coords: +y) to 0 deg (right)
        front_top_edge.extend(_arc_points(fcx, y_top, r_n, 180.0, 0.0, steps=18))
    front_top_edge.append((x3, y_top))
    contour.extend(front_top_edge[1:])

    # 3. Top-right dust flap (above right_side [x3..x4])
    top_dust_r_poly = [
        (x3, y_top),
        (x3 + bev_d, y_top - dust_h),
        (x4 - bev_d, y_top - dust_h),
        (x4, y_top),
    ]
    contour.extend(top_dust_r_poly[1:])

    # 4. Top lid + rounded top tuck flap (above back [x4..x5])
    tl_x0 = x4 + tuck_inset
    tl_x1 = x5 - tuck_inset
    top_tuck_arc_l = _arc_points(tl_x0 + r_tuck, r_tuck, r_tuck, 180.0, 270.0, steps=10)
    top_tuck_arc_r = _arc_points(tl_x1 - r_tuck, r_tuck, r_tuck, 270.0, 360.0, steps=10)
    top_tuck_poly = (
        [(tl_x0, f)]
        + top_tuck_arc_l
        + top_tuck_arc_r
        + [(tl_x1, f)]
    )
    contour.extend([(x4, f)] + top_tuck_poly + [(x5, f), (x5, y_top)])

    # 5. Right outer edge of Back
    contour.append((x5, y_bot))

    # 6. Bottom edge of Back [x5..x4] (with optional thumb notch if open_both_ends)
    back_bot_edge: list[tuple[float, float]] = [(x5, y_bot)]
    if open_both_ends and r_n >= 1.0:
        bcx = (x4 + x5) / 2.0
        # Dip UP into back (-y): 0 deg -> -90 deg (270) -> -180 deg (180)
        back_bot_edge.extend(_arc_points(bcx, y_bot, r_n, 0.0, -180.0, steps=18))
    back_bot_edge.append((x4, y_bot))
    contour.extend(back_bot_edge[1:])

    # 7. Bottom-right dust flap (below right_side [x4..x3])
    bot_dust_r_poly = [
        (x4, y_bot),
        (x4 - bev_d, y_bot + dust_h),
        (x3 + bev_d, y_bot + dust_h),
        (x3, y_bot),
    ]
    contour.extend(bot_dust_r_poly[1:])

    # 8. Bottom lid + rounded bottom tuck flap (below front [x3..x2])
    bl_x0 = x2 + tuck_inset
    bl_x1 = x3 - tuck_inset
    y_bot_tuck_hinge = y_bot + lid_h
    bot_tuck_arc_r = _arc_points(bl_x1 - r_tuck, total_h - r_tuck, r_tuck, 0.0, 90.0, steps=10)
    bot_tuck_arc_l = _arc_points(bl_x0 + r_tuck, total_h - r_tuck, r_tuck, 90.0, 180.0, steps=10)
    bot_tuck_poly = (
        [(bl_x1, y_bot_tuck_hinge)]
        + bot_tuck_arc_r
        + bot_tuck_arc_l
        + [(bl_x0, y_bot_tuck_hinge)]
    )
    contour.extend([(x3, y_bot_tuck_hinge)] + bot_tuck_poly + [(x2, y_bot_tuck_hinge), (x2, y_bot)])

    # 9. Bottom-left dust flap (below left_side [x2..x1])
    bot_dust_l_poly = [
        (x2, y_bot),
        (x2 - bev_d, y_bot + dust_h),
        (x1 + bev_d, y_bot + dust_h),
        (x1, y_bot),
    ]
    contour.extend(bot_dust_l_poly[1:])

    # 10. Left glue tab [x1..x0]
    glue_poly = [
        (x1, y_bot),
        (x0, y_bot - bev_g),
        (x0, y_top + bev_g),
        (x1, y_top),
    ]
    contour.extend(glue_poly[1:])  # closes back at (x1, y_top)

    # ── Interior Fold Lines (Dashed) ──
    fold_paths: list[list[tuple[float, float]]] = [
        # Vertical body hinges
        [(x1, y_top), (x1, y_bot)],
        [(x2, y_top), (x2, y_bot)],
        [(x3, y_top), (x3, y_bot)],
        [(x4, y_top), (x4, y_bot)],
        # Top hinges
        [(x1, y_top), (x2, y_top)],
        [(x3, y_top), (x4, y_top)],
        [(x4, y_top), (x5, y_top)],
        [(tl_x0, f), (tl_x1, f)],
        # Bottom hinges
        [(x1, y_bot), (x2, y_bot)],
        [(x2, y_bot), (x3, y_bot)],
        [(bl_x0, y_bot_tuck_hinge), (bl_x1, y_bot_tuck_hinge)],
        [(x3, y_bot), (x4, y_bot)],
    ]

    # ── Faces (Designable panels, flaps, and glue tab) ──
    front_poly = list(front_top_edge) + [(x3, y_bot), (x2, y_bot)]
    back_poly = [(x4, y_top), (x5, y_top)] + list(back_bot_edge)

    faces = [
        BoxFace("front", "Ön Yüz", (x2, y_top, W, H), front_poly, fold_up_deg=0, kind="panel", part="box"),
        BoxFace("back", "Arka Yüz", (x4, y_top, W, H), back_poly, fold_up_deg=0, kind="panel", part="box"),
        BoxFace("left_side", "Sol Yan (Sırt)", (x1, y_top, D, H), _rect_poly(x1, y_top, D, H), fold_up_deg=0, kind="panel", part="box"),
        BoxFace("right_side", "Sağ Yan (Sırt)", (x3, y_top, D, H), _rect_poly(x3, y_top, D, H), fold_up_deg=0, kind="panel", part="box"),
        BoxFace("top_lid", "Üst Kapak", (x4, f, W, lid_h), _rect_poly(x4, f, W, lid_h), fold_up_deg=180, kind="panel", part="box"),
        BoxFace("bottom_lid", "Alt Taban", (x2, y_bot, W, lid_h), _rect_poly(x2, y_bot, W, lid_h), fold_up_deg=0, kind="panel", part="box"),
        BoxFace("top_tuck", "Üst Kilit Dili", (tl_x0, 0.0, tl_x1 - tl_x0, f), top_tuck_poly, fold_up_deg=180, kind="flap", part="box"),
        BoxFace("bottom_tuck", "Alt Kilit Dili", (bl_x0, y_bot_tuck_hinge, bl_x1 - bl_x0, f), bot_tuck_poly, fold_up_deg=0, kind="flap", part="box"),
        BoxFace("top_dust_l", "Üst Sol Kulakçık", (x1, y_top - dust_h, D, dust_h), top_dust_l_poly, fold_up_deg=0, kind="flap", part="box"),
        BoxFace("top_dust_r", "Üst Sağ Kulakçık", (x3, y_top - dust_h, D, dust_h), top_dust_r_poly, fold_up_deg=0, kind="flap", part="box"),
        BoxFace("bot_dust_l", "Alt Sol Kulakçık", (x1, y_bot, D, dust_h), bot_dust_l_poly, fold_up_deg=0, kind="flap", part="box"),
        BoxFace("bot_dust_r", "Alt Sağ Kulakçık", (x3, y_bot, D, dust_h), bot_dust_r_poly, fold_up_deg=0, kind="flap", part="box"),
        BoxFace("glue_tab", "Yapıştırma Payı", (x0, y_top, g, H), glue_poly, fold_up_deg=0, kind="glue", part="box"),
    ]

    # ── Live Dimension Anchors (Hover/Focus Highlights) ──
    dim_anchors: dict[str, list[DimAnchor]] = {
        "W": [
            DimAnchor("W", f"Genişlik (W): {W:.1f} mm", (x2, y_top + H * 0.5), (x3, y_top + H * 0.5)),
            DimAnchor("W", f"W: {W:.1f} mm", (x4, y_top + H * 0.5), (x5, y_top + H * 0.5)),
        ],
        "H": [
            DimAnchor("H", f"Yükseklik (H): {H:.1f} mm", (x2 + W * 0.5, y_top), (x2 + W * 0.5, y_bot)),
            DimAnchor("H", f"H: {H:.1f} mm", (x5, y_top), (x5, y_bot), offset=6.0),
        ],
        "D": [
            DimAnchor("D", f"Derinlik (D): {D:.1f} mm", (x1, y_top + H * 0.5), (x2, y_top + H * 0.5)),
            DimAnchor("D", f"D: {D:.1f} mm", (x3, y_top + H * 0.5), (x4, y_top + H * 0.5)),
            DimAnchor("D", f"D+t: {lid_h:.1f} mm", (x4 + W * 0.5, f), (x4 + W * 0.5, y_top)),
        ],
        "glue_tab": [
            DimAnchor("glue_tab", f"Yapıştırma: {g:.1f} mm", (x0, y_top + H * 0.5), (x1, y_top + H * 0.5)),
        ],
        "tuck_len": [
            DimAnchor("tuck_len", f"Kilit Dili: {f:.1f} mm", (x4 + W * 0.5, 0.0), (x4 + W * 0.5, f)),
        ],
        "notch_r": [
            DimAnchor(
                "notch_r",
                f"Parmak Oyuğu R: {r_n:.1f} mm",
                ((x2 + x3) / 2.0, y_top),
                ((x2 + x3) / 2.0, y_top + max(1.0, r_n)),
            ),
        ],
    }

    return BoxNet(
        part_id="tuck_box",
        title="Kart Kutusu (Card Box)",
        width_mm=total_w,
        height_mm=total_h,
        faces=faces,
        cut_paths=[contour],
        fold_paths=fold_paths,
        outer_contour=contour,
        dim_anchors=dim_anchors,
    )


# ── 2. Box with Lid (2-Piece Board Game / Telescope Box) Generator ───────────
def _build_tray_net(
    part_id: str,
    title: str,
    inner_w: float,
    inner_l: float,
    wall_h: float,
    prefix: str,
    floor_label: str,
    dim_w_key: str,
    dim_l_key: str,
    dim_h_key: str,
    extra_clearance_note: str = "",
) -> BoxNet:
    W = max(20.0, float(inner_w))
    L = max(20.0, float(inner_l))
    H = max(8.0, float(wall_h))

    tab_w = min(H * 0.90, max(9.0, min(W, L) * 0.25))
    bev = min(3.0, tab_w * 0.22, H * 0.16)
    trim = min(0.8, H * 0.05)

    x0, x1, x2, x3 = 0.0, H, H + W, 2.0 * H + W
    y0, y1, y2, y3 = 0.0, H, H + L, 2.0 * H + L
    total_w = x3
    total_h = y3

    # Corner glue tab polygons (attached to left & right sides of top & bottom walls)
    tab_tr = [(x2, y0 + trim), (x2 + tab_w, y0 + trim + bev), (x2 + tab_w, y1 - bev), (x2, y1)]
    tab_br = [(x2, y2), (x2 + tab_w, y2 + bev), (x2 + tab_w, y3 - trim - bev), (x2, y3 - trim)]
    tab_bl = [(x1, y3 - trim), (x1 - tab_w, y3 - trim - bev), (x1 - tab_w, y2 + bev), (x1, y2)]
    tab_tl = [(x1, y1), (x1 - tab_w, y1 - bev), (x1 - tab_w, y0 + trim + bev), (x1, y0 + trim)]

    # Single continuous closed outer contour (clockwise)
    contour: list[tuple[float, float]] = [
        (x1, y0),
        (x2, y0),
        *tab_tr,
        (x3, y1),
        (x3, y2),
        *tab_br,
        (x2, y3),
        (x1, y3),
        *tab_bl,
        (x0, y2),
        (x0, y1),
        *tab_tl,
        (x1, y0),
    ]

    fold_paths: list[list[tuple[float, float]]] = [
        # Center floor box folds
        [(x1, y1), (x2, y1)],
        [(x2, y1), (x2, y2)],
        [(x2, y2), (x1, y2)],
        [(x1, y2), (x1, y1)],
        # 4 glue tab folds
        [(x1, y0 + trim), (x1, y1)],
        [(x2, y0 + trim), (x2, y1)],
        [(x1, y2), (x1, y3 - trim)],
        [(x2, y2), (x2, y3 - trim)],
    ]

    # When folded up into a tray/lid, side walls rotate naturally so text reads upright outside
    is_lid = part_id == "lid"
    faces = [
        BoxFace(f"{prefix}_center", floor_label, (x1, y1, W, L), _rect_poly(x1, y1, W, L), fold_up_deg=0, kind="panel", part=part_id),
        BoxFace(f"{prefix}_back", f"{'Kapak' if is_lid else 'Taban'} Arka Yan", (x1, y0, W, H), _rect_poly(x1, y0, W, H), fold_up_deg=180 if is_lid else 0, kind="panel", part=part_id),
        BoxFace(f"{prefix}_front", f"{'Kapak' if is_lid else 'Taban'} Ön Yan", (x1, y2, W, H), _rect_poly(x1, y2, W, H), fold_up_deg=0 if is_lid else 180, kind="panel", part=part_id),
        BoxFace(f"{prefix}_left", f"{'Kapak' if is_lid else 'Taban'} Sol Yan", (x0, y1, H, L), _rect_poly(x0, y1, H, L), fold_up_deg=90 if is_lid else 270, kind="panel", part=part_id),
        BoxFace(f"{prefix}_right", f"{'Kapak' if is_lid else 'Taban'} Sağ Yan", (x2, y1, H, L), _rect_poly(x2, y1, H, L), fold_up_deg=270 if is_lid else 90, kind="panel", part=part_id),
        BoxFace(f"{prefix}_glue_tl", "Köşe Kulakçık", (x1 - tab_w, y0 + trim, tab_w, H - trim), tab_tl, kind="glue", part=part_id),
        BoxFace(f"{prefix}_glue_tr", "Köşe Kulakçık", (x2, y0 + trim, tab_w, H - trim), tab_tr, kind="glue", part=part_id),
        BoxFace(f"{prefix}_glue_bl", "Köşe Kulakçık", (x1 - tab_w, y2, tab_w, H - trim), tab_bl, kind="glue", part=part_id),
        BoxFace(f"{prefix}_glue_br", "Köşe Kulakçık", (x2, y2, tab_w, H - trim), tab_br, kind="glue", part=part_id),
    ]

    w_lbl = f"Genişlik: {W:.1f} mm{extra_clearance_note}"
    l_lbl = f"Uzunluk: {L:.1f} mm{extra_clearance_note}"
    h_lbl = f"{'Kapak' if is_lid else 'Taban'} Yükseklik: {H:.1f} mm"

    dim_anchors: dict[str, list[DimAnchor]] = {
        dim_w_key: [DimAnchor(dim_w_key, w_lbl, (x1, y1 + L * 0.5), (x2, y1 + L * 0.5))],
        dim_l_key: [DimAnchor(dim_l_key, l_lbl, (x1 + W * 0.5, y1), (x1 + W * 0.5, y2))],
        dim_h_key: [
            DimAnchor(dim_h_key, h_lbl, (x1 + W * 0.5, y2), (x1 + W * 0.5, y3)),
            DimAnchor(dim_h_key, f"{H:.1f} mm", (x2, y1 + L * 0.5), (x3, y1 + L * 0.5)),
        ],
    }
    if is_lid:
        dim_anchors["clearance"] = [
            DimAnchor("clearance", f"Kapak İç: {W:.1f}×{L:.1f} mm", (x1, y1 + L * 0.35), (x2, y1 + L * 0.35)),
        ]

    return BoxNet(
        part_id=part_id,
        title=title,
        width_mm=total_w,
        height_mm=total_h,
        faces=faces,
        cut_paths=[contour],
        fold_paths=fold_paths,
        outer_contour=contour,
        dim_anchors=dim_anchors,
    )


def build_box_with_lid_nets(
    width_mm: float = 100.0,
    length_mm: float = 140.0,
    base_height_mm: float = 35.0,
    lid_height_mm: float = 28.0,
    paper_thickness_mm: float = 0.4,
    clearance_mm: float = 1.5,
) -> tuple[BoxNet, BoxNet]:
    """Build (lid_net, base_net) for a 2-piece telescoping Box with Lid."""
    W = max(20.0, float(width_mm))
    L = max(20.0, float(length_mm))
    Hb = max(8.0, float(base_height_mm))
    Hl = max(8.0, float(lid_height_mm))
    t = max(0.0, min(3.0, float(paper_thickness_mm)))
    c = max(0.0, min(10.0, float(clearance_mm)))

    delta = 2.0 * t + c
    lid_net = _build_tray_net(
        part_id="lid",
        title="Üst Kapak (Lid)",
        inner_w=W + delta,
        inner_l=L + delta,
        wall_h=Hl,
        prefix="lid",
        floor_label="Kapak Üstü",
        dim_w_key="W",
        dim_l_key="L",
        dim_h_key="lid_h",
        extra_clearance_note=f" (+{delta:.1f})",
    )
    base_net = _build_tray_net(
        part_id="base",
        title="Alt Taban (Base)",
        inner_w=W,
        inner_l=L,
        wall_h=Hb,
        prefix="base",
        floor_label="Taban Altı",
        dim_w_key="W",
        dim_l_key="L",
        dim_h_key="H",
    )
    return lid_net, base_net


# ── 3. Slipcase / Sliding Sleeve Box Generator ───────────────────────────────
def build_slipcase_net(
    width_mm: float = 68.0,
    height_mm: float = 94.0,
    depth_mm: float = 24.0,
    glue_tab_mm: float = 12.0,
    notch_r_mm: float = 10.0,
    closed_bottom: bool = True,
) -> BoxNet:
    """Build a protective Slipcase / Sliding Sleeve net with thumb cutouts on both open faces.

    Unfolded columns left-to-right:
      [Glue Tab (G)] | [Left Spine (D)] | [Front (W)] | [Right Spine (D)] | [Back (W)]
    Top edge is open with semicircle finger notches on Front & Back; bottom optionally folds closed.
    """
    W = max(20.0, float(width_mm))
    H = max(25.0, float(height_mm))
    D = max(8.0, float(depth_mm))
    G = max(6.0, min(25.0, float(glue_tab_mm)))
    nr = max(0.0, min(W * 0.34, H * 0.22, float(notch_r_mm)))
    bev = min(3.5, G * 0.3, H * 0.1)

    x0 = 0.0
    x1 = G
    x2 = x1 + D
    x3 = x2 + W
    x4 = x3 + D
    x5 = x4 + W
    y0 = 0.0
    y1 = H
    bot_d = D if closed_bottom else 0.0
    dust_h = min(D * 0.72, W * 0.45) if closed_bottom else 0.0
    y2 = y1 + bot_d

    # Top open rim with finger notches centered on Front (x2..x3) and Back (x4..x5)
    top_pts: list[tuple[float, float]] = [(x1, y0), (x2, y0)]
    if nr >= 2.0:
        fcx = (x2 + x3) / 2.0
        top_pts.append((fcx - nr, y0))
        top_pts.extend(_arc_points(fcx, y0, nr, 180.0, 0.0, steps=14))
        top_pts.append((x3, y0))
    else:
        top_pts.append((x3, y0))

    top_pts.append((x4, y0))
    if nr >= 2.0:
        bcx = (x4 + x5) / 2.0
        top_pts.append((bcx - nr, y0))
        top_pts.extend(_arc_points(bcx, y0, nr, 180.0, 0.0, steps=14))
        top_pts.append((x5, y0))
    else:
        top_pts.append((x5, y0))

    # Bottom edge (either straight open sleeve or closed bottom glue flap + side dust flaps)
    bot_pts: list[tuple[float, float]] = [(x5, y1)]
    if closed_bottom:
        b_bev = min(2.5, D * 0.15)
        # Back bottom glue tab (tucks/glues under front bottom flap)
        bot_pts.extend([
            (x5 - b_bev, y1 + dust_h),
            (x4 + b_bev, y1 + dust_h),
            (x4, y1),
            # Right spine dust flap
            (x4 - b_bev, y1 + dust_h),
            (x3 + b_bev, y1 + dust_h),
            (x3, y1),
            # Main bottom floor flap below Front
            (x3, y2),
            (x2, y2),
            (x2, y1),
            # Left spine dust flap
            (x2 - b_bev, y1 + dust_h),
            (x1 + b_bev, y1 + dust_h),
            (x1, y1),
        ])
    else:
        bot_pts.append((x1, y1))

    # Left beveled glue tab
    glue_pts = [(x1, y1), (x0, y1 - bev), (x0, y0 + bev), (x1, y0)]
    contour = top_pts + bot_pts + glue_pts[1:]

    fold_paths: list[list[tuple[float, float]]] = [
        [(x1, y0), (x1, y1)],
        [(x2, y0), (x2, y1)],
        [(x3, y0), (x3, y1)],
        [(x4, y0), (x4, y1)],
    ]
    if closed_bottom:
        fold_paths.append([(x1, y1), (x5, y1)])

    # Front & Back face polygons (respecting notch cutout for clean artwork masking)
    front_poly = [(x2, y0)]
    if nr >= 2.0:
        fcx = (x2 + x3) / 2.0
        front_poly.extend(_arc_points(fcx, y0, nr, 180.0, 0.0, steps=14))
    front_poly.extend([(x3, y0), (x3, y1), (x2, y1)])

    back_poly = [(x4, y0)]
    if nr >= 2.0:
        bcx = (x4 + x5) / 2.0
        back_poly.extend(_arc_points(bcx, y0, nr, 180.0, 0.0, steps=14))
    back_poly.extend([(x5, y0), (x5, y1), (x4, y1)])

    faces: list[BoxFace] = [
        BoxFace("glue", "Yapıştırma Kulakçığı", (x0, y0, G, H), [(x1, y0), (x0, y0 + bev), (x0, y1 - bev), (x1, y1)], kind="glue"),
        BoxFace("left_side", "Sol Sırt (D)", (x1, y0, D, H), _rect_poly(x1, y0, D, H), kind="panel"),
        BoxFace("front", "Ön Yüz (W)", (x2, y0, W, H), front_poly, kind="panel"),
        BoxFace("right_side", "Sağ Sırt (D)", (x3, y0, D, H), _rect_poly(x3, y0, D, H), kind="panel"),
        BoxFace("back", "Arka Yüz (W)", (x4, y0, W, H), back_poly, kind="panel"),
    ]
    if closed_bottom:
        faces.append(BoxFace("bottom", "Alt Taban", (x2, y1, W, bot_d), _rect_poly(x2, y1, W, bot_d), kind="panel"))

    dim_anchors: dict[str, list[DimAnchor]] = {
        "W": [
            DimAnchor("W", f"Genişlik W: {W:.1f} mm", (x2, y0 + H * 0.5), (x3, y0 + H * 0.5)),
            DimAnchor("W", f"{W:.1f} mm", (x4, y0 + H * 0.5), (x5, y0 + H * 0.5)),
        ],
        "H": [DimAnchor("H", f"Yükseklik H: {H:.1f} mm", (x2 + W * 0.5, y0), (x2 + W * 0.5, y1))],
        "D": [
            DimAnchor("D", f"Derinlik D: {D:.1f} mm", (x1, y0 + H * 0.5), (x2, y0 + H * 0.5)),
            DimAnchor("D", f"{D:.1f} mm", (x3, y0 + H * 0.5), (x4, y0 + H * 0.5)),
        ],
        "glue_tab": [DimAnchor("glue_tab", f"Kulakçık: {G:.1f} mm", (x0, y0 + H * 0.5), (x1, y0 + H * 0.5))],
        "notch_r": [DimAnchor("notch_r", f"Çentik r: {nr:.1f} mm", ((x2 + x3) / 2.0 - nr, y0 + nr * 0.5), ((x2 + x3) / 2.0 + nr, y0 + nr * 0.5))],
    }

    return BoxNet(
        part_id="slipcase",
        title="Slipcase / Kayar Kılıf",
        width_mm=x5,
        height_mm=max(y1, y2, y1 + dust_h),
        faces=faces,
        cut_paths=[contour],
        fold_paths=fold_paths,
        outer_contour=contour,
        dim_anchors=dim_anchors,
    )


# ── 4. Foldable Token Tray Generator ─────────────────────────────────────────
def build_token_tray_net(
    width_mm: float = 85.0,
    length_mm: float = 85.0,
    wall_height_mm: float = 22.0,
) -> BoxNet:
    """Build a single-piece foldable tabletop Token & Dice Tray net."""
    return _build_tray_net(
        part_id="tray",
        title="Katlanabilir Token Tepsisi",
        inner_w=max(25.0, float(width_mm)),
        inner_l=max(25.0, float(length_mm)),
        wall_h=max(8.0, float(wall_height_mm)),
        prefix="tray",
        floor_label="Tepsi Tabanı",
        dim_w_key="W",
        dim_l_key="L",
        dim_h_key="H",
    )


# ── 5. Tabbed Deck Divider Generator ─────────────────────────────────────────
def build_deck_divider_net(
    card_w_mm: float = 66.0,
    card_h_mm: float = 91.5,
    tab_w_mm: float = 26.0,
    tab_h_mm: float = 10.0,
    tab_pos: str = "left",      # 'left' | 'center' | 'right'
    corner_r_mm: float = 3.0,
) -> BoxNet:
    """Build a precision Tabbed Deck Divider die-line with rounded index tab & body."""
    W = max(30.0, float(card_w_mm))
    H = max(35.0, float(card_h_mm))
    th = max(4.0, min(25.0, float(tab_h_mm)))
    tw = max(12.0, min(W - 4.0, float(tab_w_mm)))
    r = max(0.5, min(6.0, float(corner_r_mm), th * 0.45, tw * 0.25))
    sh = min(3.0, th * 0.4)  # sloped shoulder transition

    pos = tab_pos.lower().strip()
    if pos == "right":
        tx0 = W - tw
    elif pos == "center":
        tx0 = (W - tw) / 2.0
    else:
        tx0 = 0.0
    tx1 = tx0 + tw

    y_tab = 0.0
    y_body = th
    y_bot = th + H

    # Build smooth clockwise outer contour starting at bottom-left corner
    pts: list[tuple[float, float]] = []
    # Bottom-left rounded corner -> up left edge
    pts.extend(_arc_points(r, y_bot - r, r, 90.0, 180.0, steps=6))
    if tx0 <= 0.5:
        # Left-aligned tab rises straight up left edge
        pts.extend(_arc_points(r, y_tab + r, r, 180.0, 270.0, steps=6))
        pts.extend(_arc_points(tx1 - r, y_tab + r, r, 270.0, 360.0, steps=6))
        pts.append((min(W - r, tx1 + sh), y_body))
        pts.extend(_arc_points(W - r, y_body + r, r, 270.0, 360.0, steps=6))
    elif tx1 >= W - 0.5:
        # Right-aligned tab
        pts.extend(_arc_points(r, y_body + r, r, 180.0, 270.0, steps=6))
        pts.append((max(r, tx0 - sh), y_body))
        pts.extend(_arc_points(tx0 + r, y_tab + r, r, 180.0, 270.0, steps=6))
        pts.extend(_arc_points(W - r, y_tab + r, r, 270.0, 360.0, steps=6))
    else:
        # Center-aligned tab
        pts.extend(_arc_points(r, y_body + r, r, 180.0, 270.0, steps=6))
        pts.append((max(r, tx0 - sh), y_body))
        pts.extend(_arc_points(tx0 + r, y_tab + r, r, 180.0, 270.0, steps=6))
        pts.extend(_arc_points(tx1 - r, y_tab + r, r, 270.0, 360.0, steps=6))
        pts.append((min(W - r, tx1 + sh), y_body))
        pts.extend(_arc_points(W - r, y_body + r, r, 270.0, 360.0, steps=6))

    # Down right edge -> bottom-right rounded corner -> close
    pts.extend(_arc_points(W - r, y_bot - r, r, 0.0, 90.0, steps=6))
    pts.append(pts[0])

    tab_poly = [(tx0, y_tab), (tx1, y_tab), (tx1, y_body), (tx0, y_body)]
    body_poly = _rect_poly(0.0, y_body, W, H)

    faces = [
        BoxFace("divider_tab", "Kulakçık Etiketi", (tx0, y_tab, tw, th), tab_poly, kind="panel", part="divider"),
        BoxFace("divider_body", "Ayırıcı Gövde", (0.0, y_body, W, H), body_poly, kind="panel", part="divider"),
    ]
    fold_paths = [[(tx0, y_body), (tx1, y_body)]]

    dim_anchors: dict[str, list[DimAnchor]] = {
        "W": [DimAnchor("W", f"Genişlik W: {W:.1f} mm", (0.0, y_body + H * 0.5), (W, y_body + H * 0.5))],
        "H": [DimAnchor("H", f"Gövde H: {H:.1f} mm", (W * 0.5, y_body), (W * 0.5, y_bot))],
        "tab_w": [DimAnchor("tab_w", f"Kulakçık W: {tw:.1f} mm", (tx0, y_tab + th * 0.5), (tx1, y_tab + th * 0.5))],
        "tab_h": [DimAnchor("tab_h", f"Kulakçık H: {th:.1f} mm", (tx0 + tw * 0.5, y_tab), (tx0 + tw * 0.5, y_body))],
    }

    return BoxNet(
        part_id="divider",
        title="Kulakçıklı Kart Ayırıcı",
        width_mm=W,
        height_mm=y_bot,
        faces=faces,
        cut_paths=[pts],
        fold_paths=fold_paths,
        outer_contour=pts,
        dim_anchors=dim_anchors,
    )


# ── 6. Foamcore / Chipboard Insert Cut-List Calculator ───────────────────────
@dataclass
class FoamcorePiece:
    name: str
    qty: int
    width_mm: float
    height_mm: float
    notes: str = ""

    @property
    def area_cm2(self) -> float:
        return (self.qty * self.width_mm * self.height_mm) / 100.0


@dataclass
class FoamcoreCutPlan:
    inner_w_mm: float
    inner_l_mm: float
    inner_h_mm: float
    wall_thickness_mm: float
    cols: int
    rows: int
    bay_w_mm: float
    bay_l_mm: float
    bay_h_mm: float
    pieces: list[FoamcorePiece]
    total_area_cm2: float

    def to_text(self) -> str:
        lines = [
            "═══ FOAMCORE / MUKAVVA BÖLME KESİM LİSTESİ ═══",
            f"Kutu İç Ölçüsü : {self.inner_w_mm:.1f} × {self.inner_l_mm:.1f} × {self.inner_h_mm:.1f} mm",
            f"Malzeme Kalınlığı: {self.wall_thickness_mm:.1f} mm  |  Bölme: {self.cols} sütun × {self.rows} satır",
            f"Her Gözün İç Ölçüsü: {self.bay_w_mm:.1f} × {self.bay_l_mm:.1f} × {self.bay_h_mm:.1f} mm",
            "─" * 54,
        ]
        for p in self.pieces:
            note = f"  ({p.notes})" if p.notes else ""
            lines.append(f"• {p.qty}×  {p.width_mm:6.1f} × {p.height_mm:6.1f} mm  —  {p.name}{note}")
        lines.append("─" * 54)
        lines.append(f"Toplam Malzeme Alanı: {self.total_area_cm2:.1f} cm² (~{self.total_area_cm2 / 623.7:.2f} adet A4 levha)")
        return "\n".join(lines)


def calculate_foamcore_insert(
    inner_w_mm: float,
    inner_l_mm: float,
    inner_h_mm: float,
    wall_thickness_mm: float = 3.0,
    cols: int = 2,
    rows: int = 2,
    include_bottom: bool = True,
) -> FoamcoreCutPlan:
    """Calculate exact piece-by-piece cutting list for a foamcore/chipboard box organizer."""
    W = max(30.0, float(inner_w_mm))
    L = max(30.0, float(inner_l_mm))
    H = max(12.0, float(inner_h_mm))
    t = max(1.0, min(10.0, float(wall_thickness_mm)))
    c = max(1, min(8, int(cols)))
    r = max(1, min(8, int(rows)))

    wall_h = max(5.0, H - t) if include_bottom else H
    inner_span_w = max(5.0, W - (c + 1) * t)
    inner_span_l = max(5.0, L - (r + 1) * t)
    bay_w = round(inner_span_w / c, 1)
    bay_l = round(inner_span_l / r, 1)

    pieces: list[FoamcorePiece] = []
    if include_bottom:
        pieces.append(FoamcorePiece("Taban Plakası", 1, round(W, 1), round(L, 1), "Alt zemin"))

    pieces.append(FoamcorePiece("Uzun Dış Duvar", 2, round(L, 1), round(wall_h, 1), "Sol & Sağ dış kenar"))
    pieces.append(FoamcorePiece("Kısa Dış Duvar", 2, round(max(5.0, W - 2 * t), 1), round(wall_h, 1), "Ön & Arka (duvarlar arasına)"))

    if c > 1:
        pieces.append(
            FoamcorePiece("Uzun İç Bölme", c - 1, round(max(5.0, L - 2 * t), 1), round(wall_h, 1), "Boylamasına ayırıcı")
        )
    if r > 1:
        pieces.append(
            FoamcorePiece("Kısa İç Bölme", (r - 1) * c, bay_w, round(wall_h, 1), "Enlemesine göz ayırıcı")
        )

    total_area = round(sum(p.area_cm2 for p in pieces), 1)
    return FoamcoreCutPlan(
        inner_w_mm=W,
        inner_l_mm=L,
        inner_h_mm=H,
        wall_thickness_mm=t,
        cols=c,
        rows=r,
        bay_w_mm=bay_w,
        bay_l_mm=bay_l,
        bay_h_mm=round(wall_h, 1),
        pieces=pieces,
        total_area_cm2=total_area,
    )
