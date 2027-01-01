"""Module 1: Optimized Proxy Card PDF Maker view.

Preserves 100% of TCG Proxy Studio functionality while resolving all UI and PDF bottlenecks:
- Bounded LRU ThumbnailCache (max ~380px previews, never holds full-res cards in RAM)
- Async background thumbnail generation + chunked main-thread insertion (zero UI freezes)
- 200ms debounced search & cached PhotoImage reuse
- Event-driven live statistics (no 350ms polling loop)
- O(1) card path index, deduplicated card PDF processing, shared corner mask, determinate progress
- Cross-module handoff to Box Designer & from TTS Image Splitter
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import math
import os
import re
import tempfile
import threading
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk
from typing import Optional

from PIL import Image, ImageDraw, ImageTk

from core import theme
from core.i18n import tr
from core.image_utils import (
    ThumbnailCache,
    add_bleed,
    add_card_border,
    adjust_print_brightness_gamma,
    estimate_image_dpi,
    rotate_image_cw,
    whiten_card_corners,
)
from core.pdf_utils import (
    DPI_SECENEKLERI,
    PROXY_SAYFA_BOYUTLARI,
    create_pdf,
    resolve_page_size,
    set_pdf_dashed,
    set_pdf_solid,
)
from core.settings import DEFAULT_PROFILE_NAME, get_settings
from core.widgets import (
    Segmented,
    StepperBox,
    Switch,
    make_btn,
    make_card_section,
    make_field_label,
    make_listbox,
    make_row,
    make_scrollable_frame,
    make_text,
    number_stepper,
    rr_photo,
    style_entry,
)

# Standard TCG card: 2.5 × 3.5 inch
KART_GENISLIK_MM = 2.5 * 25.4   # 63.5 mm
KART_YUKSEKLIK_MM = 3.5 * 25.4  # 88.9 mm
DEFAULT_DPI = 600
DEFAULT_THUMB_W = 120
DEFAULT_THUMB_H = 168
THUMB_PADDING = 12
TILE_M = 12
SEARCH_DEBOUNCE_MS = 200
SCALE_DEBOUNCE_MS = 220
GALLERY_CHUNK_SIZE = 12
TEMPLATE_VERSION = 2

# Quick card-size presets (cm) for custom size mode
PROXY_CARD_PRESETS_CM: dict[str, tuple[float, float]] = {
    "Standart TCG (6.35×8.89 cm)": (6.35, 8.89),
    "Yu-Gi-Oh / Mini JP (5.9×8.6 cm)": (5.90, 8.60),
    "Bridge (5.7×8.9 cm)": (5.70, 8.90),
    "Mini Euro (4.5×6.8 cm)": (4.50, 6.80),
    "Mini American (4.1×6.3 cm)": (4.10, 6.30),
    "Tarot (7.0×12.0 cm)": (7.00, 12.00),
    "Dixit (8.0×12.0 cm)": (8.00, 12.00),
}


def natural_sort_key(text: str) -> list:
    """Sort '1.png, 2.png, 10.png' in natural numeric order instead of '1, 10, 2'."""
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def compute_full_grid_cut_segments(
    offset_x: float,
    offset_y: float,
    page_w: float,
    page_h: float,
    gap: float,
    rows: int,
    cols: int,
    kart_w: float,
    kart_h: float,
    actual_count: Optional[int] = None,
    mirror: bool = False,
    overhang_mm: float = 16.0,
) -> list[tuple[float, float, float, float]]:
    """Compute (x1, y1, x2, y2) mm segments for full-grid cut lines.

    Each grid line only spans the cards touching it plus a short overhang (~1.6 cm),
    preventing cut lines from crossing empty areas on partially filled pages.
    """
    n = rows * cols if actual_count is None else max(0, min(rows * cols, int(actual_count)))
    if n == 0:
        return []

    occupied: set[tuple[int, int]] = set()
    for idx in range(n):
        r = idx // cols
        c = idx % cols
        draw_c = (cols - 1 - c) if mirror else c
        occupied.add((r, draw_c))

    total_w = cols * kart_w + (cols - 1) * gap
    total_h = rows * kart_h + (rows - 1) * gap
    segments: list[tuple[float, float, float, float]] = []

    for ci in range(cols + 1):
        touching_rows = [r for r in range(rows) if (r, ci) in occupied or (r, ci - 1) in occupied]
        if not touching_rows:
            continue
        if ci == 0:
            x = offset_x
        elif ci == cols:
            x = offset_x + total_w
        else:
            x = offset_x + ci * kart_w + (ci - 1) * gap + gap / 2.0

        r_min, r_max = min(touching_rows), max(touching_rows)
        y_top = offset_y + r_min * (kart_h + gap)
        y_bot = offset_y + r_max * (kart_h + gap) + kart_h
        segments.append((x, max(0.0, y_top - overhang_mm), x, min(page_h, y_bot + overhang_mm)))

    for ri in range(rows + 1):
        touching_cols = [c for c in range(cols) if (ri, c) in occupied or (ri - 1, c) in occupied]
        if not touching_cols:
            continue
        if ri == 0:
            y = offset_y
        elif ri == rows:
            y = offset_y + total_h
        else:
            y = offset_y + ri * kart_h + (ri - 1) * gap + gap / 2.0

        c_min, c_max = min(touching_cols), max(touching_cols)
        x_left = offset_x + c_min * (kart_w + gap)
        x_right = offset_x + c_max * (kart_w + gap) + kart_w
        segments.append((max(0.0, x_left - overhang_mm), y, min(page_w, x_right + overhang_mm), y))

    return segments


def compute_outer_corner_cut_segments(
    offset_x: float,
    offset_y: float,
    page_w: float,
    page_h: float,
    gap: float,
    cols: int,
    kart_w: float,
    kart_h: float,
    actual_count: Optional[int] = None,
    mirror: bool = False,
    mark_len_mm: float = 3.0,
    overhang_mm: float = 16.0,
) -> list[tuple[float, float, float, float]]:
    """Compute (x1, y1, x2, y2) mm segments for 'Sadece Dış Köşeler' mode.

    Draws:
    1. Classic 3 mm inward corner ticks on every outer corner of the occupied card block.
    2. Outward ~1.6 cm extension lines from every exposed outer edge into empty margin/space
       (never crossing over card interiors), making ruler/guillotine alignment effortless.
    """
    if not actual_count or actual_count <= 0:
        return []

    occupied: set[tuple[int, int]] = set()
    for idx in range(actual_count):
        r = idx // cols
        c = idx % cols
        draw_c = (cols - 1 - c) if mirror else c
        occupied.add((r, draw_c))

    raw_segs: list[tuple[float, float, float, float]] = []

    for row, col in occupied:
        has_above = (row - 1, col) in occupied
        has_below = (row + 1, col) in occupied
        has_left = (row, col - 1) in occupied
        has_right = (row, col + 1) in occupied

        x0 = offset_x + col * (kart_w + gap)
        x1 = x0 + kart_w
        y0 = offset_y + row * (kart_h + gap)
        y1 = y0 + kart_h

        # 1. Existing 3 mm inward corner ticks on outer corners
        corners: set[str] = set()
        if not has_above:
            corners.update(("tl", "tr"))
        if not has_below:
            corners.update(("bl", "br"))
        if not has_left:
            corners.update(("tl", "bl"))
        if not has_right:
            corners.update(("tr", "br"))

        for corner in corners:
            if corner == "tl":
                px, py, dx, dy = x0, y0, 1.0, 1.0
            elif corner == "tr":
                px, py, dx, dy = x1, y0, -1.0, 1.0
            elif corner == "bl":
                px, py, dx, dy = x0, y1, 1.0, -1.0
            else:
                px, py, dx, dy = x1, y1, -1.0, -1.0
            raw_segs.append((px, py, px + dx * mark_len_mm, py))
            raw_segs.append((px, py, px, py + dy * mark_len_mm))

        # 2. Outward ~1.6 cm extension lines into empty space along exposed outer edges
        if not has_above:
            ty = max(0.0, y0 - overhang_mm)
            raw_segs.append((x0, y0, x0, ty))
            raw_segs.append((x1, y0, x1, ty))
        if not has_below:
            by = min(page_h, y1 + overhang_mm)
            raw_segs.append((x0, y1, x0, by))
            raw_segs.append((x1, y1, x1, by))
        if not has_left:
            lx = max(0.0, x0 - overhang_mm)
            raw_segs.append((x0, y0, lx, y0))
            raw_segs.append((x0, y1, lx, y1))
        if not has_right:
            rx = min(page_w, x1 + overhang_mm)
            raw_segs.append((x1, y0, rx, y0))
            raw_segs.append((x1, y1, rx, y1))

    # Deduplicate overlapping segments cleanly
    seen: set[tuple[float, float, float, float]] = set()
    unique: list[tuple[float, float, float, float]] = []
    for a, b, c, d in raw_segs:
        if abs(a - c) < 1e-4 and abs(b - d) < 1e-4:
            continue
        p1, p2 = (round(a, 3), round(b, 3)), (round(c, 3), round(d, 3))
        key = (*p1, *p2) if p1 <= p2 else (*p2, *p1)
        if key not in seen:
            seen.add(key)
            unique.append((a, b, c, d))
    return unique


class CardTile:
    """Single card tile in the gallery: shows cyan crop marks, magenta count badge, and 90° rotate button."""

    def __init__(
        self,
        parent: tk.Misc,
        photo: ImageTk.PhotoImage,
        name: str,
        on_add,
        on_remove,
        on_rotate=None,
        rotation_deg: int = 0,
        bg: str = theme.BG_PANEL,
    ):
        self.name, self.photo, self.count, self.hover = name, photo, 0, False
        self.rotation_deg = int(rotation_deg) % 360
        self.pw, self.ph = photo.width(), photo.height()
        self._bg = bg
        M = TILE_M
        self.frame = tk.Frame(parent, bg=bg)
        self.cv = tk.Canvas(
            self.frame,
            width=self.pw + 2 * M,
            height=self.ph + 2 * M,
            bg=bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.cv.pack()
        self.back_img = None
        self.badge_img = None
        self.back_id = self.cv.create_image(M - 4, M - 4, anchor="nw")
        self.img_id = self.cv.create_image(M, M, image=photo, anchor="nw")

        footer = tk.Frame(self.frame, bg=bg)
        footer.pack(fill="x", padx=4, pady=(0, 4))

        short = name if len(name) <= 15 else name[:14] + "…"
        self.lbl = tk.Label(
            footer,
            text=short,
            font=theme.FONT_SMALL,
            bg=bg,
            fg=theme.FG_MUTED,
            anchor="w",
        )
        self.lbl.pack(side="left", fill="x", expand=True)

        self.rot_btn = tk.Label(
            footer,
            text="↻",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            padx=5,
            pady=1,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
            cursor="hand2",
        )
        self.rot_btn.pack(side="right", padx=(4, 0))
        if on_rotate is not None:
            self.rot_btn.bind("<Button-1>", lambda e: on_rotate(90))
            self.rot_btn.bind("<Button-3>", lambda e: on_rotate(-90))
        self.rot_btn.bind("<Enter>", lambda e: self._style_rot_btn(hover=True))
        self.rot_btn.bind("<Leave>", lambda e: self._style_rot_btn(hover=False))

        self.cv.bind("<Enter>", lambda e: self._set_hover(True))
        self.cv.bind("<Leave>", lambda e: self._set_hover(False))
        self.cv.bind("<Button-1>", lambda e: on_add())
        self.cv.bind("<Double-Button-1>", lambda e: on_add())
        self.cv.bind("<Button-3>", lambda e: on_remove())
        self._paint()
        self._style_rot_btn(hover=False)

    def _style_rot_btn(self, hover: bool = False) -> None:
        deg = self.rotation_deg
        if deg:
            self.rot_btn.config(
                text=f"↻ {deg}°",
                bg="#3A3114" if not hover else "#4B3F1A",
                fg=theme.WARNING_AMBER,
                highlightbackground=theme.WARNING_AMBER,
            )
        else:
            self.rot_btn.config(
                text="↻",
                bg=theme.BTN_SEC_HOVER if hover else theme.BG_SURFACE,
                fg=theme.FG_PRIMARY if hover else theme.FG_MUTED,
                highlightbackground=theme.ACCENT_BLUE if hover else theme.BORDER_COLOR,
            )

    def update_photo(self, photo: ImageTk.PhotoImage, rotation_deg: int) -> None:
        """Replace tile thumbnail in-place after rotating 90° without rebuilding the gallery."""
        self.photo = photo
        self.rotation_deg = int(rotation_deg) % 360
        self.pw, self.ph = photo.width(), photo.height()
        M = TILE_M
        self.cv.config(width=self.pw + 2 * M, height=self.ph + 2 * M)
        self.cv.itemconfig(self.img_id, image=photo)
        self._paint()
        self._style_rot_btn(hover=False)

    def _set_hover(self, v: bool) -> None:
        if self.hover != v:
            self.hover = v
            self._paint()

    def set_count(self, n: int) -> None:
        if self.count != n or n > 0:
            self.count = n
            self._paint()

    def _paint(self) -> None:
        cv, M = self.cv, TILE_M
        cv.delete("dyn")
        sel = self.count > 0
        outline = theme.ACCENT_BLUE if sel else (theme.FG_DIM if self.hover else theme.BORDER_COLOR)
        self.back_img = rr_photo(self.pw + 8, self.ph + 8, 8, theme.BG_SURFACE, outline)
        cv.itemconfig(self.back_id, image=self.back_img)
        self.lbl.config(fg=theme.FG_PRIMARY if (sel or self.hover) else theme.FG_MUTED)
        if not sel:
            return
        x0, y0, x1, y1 = M, M, M + self.pw, M + self.ph
        g, L = 5, 6
        for cx, cy, dx, dy in (
            (x0, y0, -1, -1),
            (x1, y0, 1, -1),
            (x0, y1, -1, 1),
            (x1, y1, 1, 1),
        ):
            cv.create_line(cx + dx * g, cy, cx + dx * (g + L), cy, fill=theme.ACCENT_BLUE, width=2, tags="dyn")
            cv.create_line(cx, cy + dy * g, cx, cy + dy * (g + L), fill=theme.ACCENT_BLUE, width=2, tags="dyn")
        txt = str(self.count)
        bw = max(22, 8 * len(txt) + 12)
        self.badge_img = rr_photo(bw, 20, 10, theme.DANGER_RED)
        cv.create_image(x1 - 4, y0 + 4, image=self.badge_img, anchor="ne", tags="dyn")
        cv.create_text(
            x1 - 4 - bw / 2,
            y0 + 14,
            text=txt,
            fill="white",
            font=("Segoe UI", 9, "bold"),
            tags="dyn",
        )


class ProxyMakerView(tk.Frame):
    """Optimized Proxy Card PDF Maker module embedded inside UltimatePnPApp."""

    _EMPTY_TEXTS = {
        "start": ("Henüz kart eklenmedi", "Kart görsellerinin bulunduğu klasörü ekleyin. Alt klasörler de taranır.", True),
        "scanning": ("Klasör taranıyor…", "Görseller okunuyor, birazdan galeride görünecek.", False),
        "none": ("Klasörde görsel bulunamadı", "PNG, JPG ve JPEG dosyaları aranır. Başka bir klasör deneyin.", True),
        "nomatch": ("Eşleşen kart yok", "Arama ifadesini değiştirin veya temizleyin.", False),
    }

    def __init__(self, parent: tk.Misc, app_shell=None):
        super().__init__(parent, bg=theme.BG_MAIN)
        self.app_shell = app_shell
        self.root = self.winfo_toplevel()

        # ── State ────────────────────────────────────────────────────────────
        self.images_path: list[str] = []
        self.images_path_display = tk.StringVar(value="Henüz klasör taranmadı.")
        self.output_path = tk.StringVar(value="hazir_kartlar.pdf")

        self.card_back_paths: list[str] = []
        self.default_back_index: int = -1
        self.card_back_map: dict[str, str] = {}
        self.card_rotations: dict[str, int] = {}  # card_name -> clockwise degrees (90 | 180 | 270)

        self.current_folder_files: list[str] = []
        self.file_index: dict[str, str] = {}  # O(1) lookup: card_name -> full_path
        self._image_dims_cache: dict[str, tuple[int, int]] = {}  # O(1) header-only size cache for DPI preflight
        self.thumb_cache = ThumbnailCache(max_items=450, max_dim=380)
        self.thumb_images: list[ImageTk.PhotoImage] = []
        self.card_tiles: dict[str, CardTile] = {}

        self._render_gen: int = 0
        self._layout_after: Optional[str] = None
        self._search_after: Optional[str] = None
        self._scale_after: Optional[str] = None
        self._stats_after: Optional[str] = None
        self._gallery_cols_last: int = 0
        self._thumb_pool = ThreadPoolExecutor(max_workers=min(6, max(2, os.cpu_count() or 4)))

        self.search_query = tk.StringVar()
        self.only_selected_var = tk.BooleanVar(value=False)
        self.log_area: Optional[tk.Text] = None

        self._undo_stack: list[str] = [""]
        self._redo_stack: list[str] = []
        self._ignore_text_change = False

        # ── Control Variables ────────────────────────────────────────────────
        self.gap_mm = tk.DoubleVar(value=0.0)
        self.margin_mm = tk.DoubleVar(value=0.0)
        self.card_print_scale = tk.DoubleVar(value=1.0)
        self.bleed_mm = tk.DoubleVar(value=0.0)
        self.bleed_mode = tk.StringVar(value="clone")              # 'clone' | 'mirror'
        self.border_mm = tk.DoubleVar(value=0.0)                   # optional solid inner card border
        self.border_color = tk.StringVar(value="#000000")
        self.print_brightness_pct = tk.DoubleVar(value=0.0)        # -25..+35 % inkjet brightness compensation

        self.layout_mode = tk.StringVar(value="duplex")            # 'duplex' | 'gutterfold'
        self.gutterfold_dir = tk.StringVar(value="horizontal")     # 'horizontal' | 'vertical'

        self.card_w_cm = tk.DoubleVar(value=round(KART_GENISLIK_MM / 10.0, 2))
        self.card_h_cm = tk.DoubleVar(value=round(KART_YUKSEKLIK_MM / 10.0, 2))
        self.use_custom_card_size = tk.BooleanVar(value=False)

        self.thumb_scale = tk.DoubleVar(value=1.4)
        self.page_size_name = tk.StringVar(value="A4 Dikey")
        self.custom_page_w_mm = tk.DoubleVar(value=210.0)
        self.custom_page_h_mm = tk.DoubleVar(value=297.0)
        self.selected_dpi = tk.IntVar(value=DEFAULT_DPI)

        self.draw_cut_lines = tk.BooleanVar(value=True)
        self.cut_line_target = tk.StringVar(value="Sadece Arka")
        self.cut_line_color = tk.StringVar(value="#000000")
        self.cut_line_mode = tk.StringVar(value="Sadece Dış Köşeler")
        self.corner_radius_mm = tk.DoubleVar(value=0.0)

        # Duplex printer alignment compensation & saved profiles
        self.printer_profile_var = tk.StringVar(value=DEFAULT_PROFILE_NAME)
        self.back_offset_x_mm = tk.DoubleVar(value=0.0)
        self.back_offset_y_mm = tk.DoubleVar(value=0.0)
        self.card_preset_var = tk.StringVar(value="Standart TCG (6.35×8.89 cm)")

        self.page_width_mm = 210.0
        self.page_height_mm = 297.0
        self.pdf_format_name: Optional[str] = "A4"
        self.pdf_orientation_char = "P"

        # ── Build UI ─────────────────────────────────────────────────────────
        self._setup_ui()
        self._refresh_printer_profiles()
        get_settings().subscribe(lambda: self.after(0, self._refresh_printer_profiles))
        self._bind_event_driven_stats()
        self.after(60, lambda: self._set_page_dimensions(self.page_size_name.get(), silent=True))
        self.right_frame.bind("<Configure>", self._update_gallery_layout)

        self.text_input.bind("<Control-z>", self._undo)
        self.text_input.bind("<Control-y>", self._redo)
        self.text_input.bind("<Control-Z>", self._undo)
        self.text_input.bind("<Control-Y>", self._redo)
        self.text_input.bind("<<Modified>>", self._on_text_modified)

        self.log_yaz("Proxy Kart PDF modülü hazır.")

    # ══════════════════════════════════════════════════════════════════════
    #  Cross-Module Entry Points
    # ══════════════════════════════════════════════════════════════════════
    def load_external_folder(self, folder_path: str, card_back_path: Optional[str] = None) -> None:
        """Called by TTS Splitter handoff to immediately load newly sliced cards."""
        if folder_path and os.path.isdir(folder_path):
            self.sec_klasor_ve_tara(path=folder_path, append=False)
            if card_back_path and os.path.isfile(card_back_path):
                if card_back_path not in self.card_back_paths:
                    self.card_back_paths.append(card_back_path)
                self.default_back_index = self.card_back_paths.index(card_back_path)
                self._refresh_back_listbox()
                self._schedule_stats_refresh()
                self.log_yaz(f"TTS arka yüzü otomatik atandı: {os.path.basename(card_back_path)}")

    def _handoff_to_box_designer(self) -> None:
        if not self.app_shell:
            return
        kw, kh = self._get_card_mm()
        raw = self.text_input.get("1.0", tk.END)
        total = len(self.listeyi_parse_et(raw))
        if total <= 0:
            total = max(1, len(self.current_folder_files)) or 60
        self.app_shell.handoff_proxy_to_box(kw, kh, total)

    def handle_file_drop(self, paths: list[str]) -> None:
        """Accept dragged folders, images, or .txt decklists from Windows Explorer."""
        folders: list[str] = []
        txt_file: Optional[str] = None
        for p in paths:
            if os.path.isdir(p):
                folders.append(p)
            elif p.lower().endswith(".txt") and txt_file is None:
                txt_file = p
            elif p.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                parent = os.path.dirname(os.path.abspath(p))
                if parent not in folders:
                    folders.append(parent)
        if folders:
            for idx, fd in enumerate(folders):
                self.sec_klasor_ve_tara(path=fd, append=(idx > 0 or bool(self.images_path)))
        if txt_file:
            try:
                with open(txt_file, "r", encoding="utf-8") as f:
                    content = f.read()
                self.text_input.delete("1.0", tk.END)
                self.text_input.insert("1.0", content)
                self._update_all_count_labels()
                self._schedule_stats_refresh()
                self.log_yaz(f"Sürükle-bırak liste yüklendi: {os.path.basename(txt_file)}")
            except Exception as e:
                self.log_yaz(f"HATA: Liste okunamadı: {e}")

    def _slot_size_mm(self) -> tuple[float, float]:
        """Return single layout slot size in mm (card size for duplex, paired fold size for gutterfold)."""
        kw, kh = self._get_card_mm()
        if self.layout_mode.get() == "gutterfold":
            if self.gutterfold_dir.get() == "vertical":
                return kw, kh * 2.0
            return kw * 2.0, kh
        return kw, kh

    # ══════════════════════════════════════════════════════════════════════
    #  Event-Driven Live Stats (zero continuous polling)
    # ══════════════════════════════════════════════════════════════════════
    def _bind_event_driven_stats(self) -> None:
        for var in (
            self.gap_mm,
            self.margin_mm,
            self.card_print_scale,
            self.card_w_cm,
            self.card_h_cm,
            self.use_custom_card_size,
            self.page_size_name,
            self.custom_page_w_mm,
            self.custom_page_h_mm,
            self.layout_mode,
            self.gutterfold_dir,
        ):
            var.trace_add("write", lambda *a: self._schedule_stats_refresh())
        self._schedule_stats_refresh()

    def _schedule_stats_refresh(self) -> None:
        if self._stats_after:
            try:
                self.after_cancel(self._stats_after)
            except Exception:
                pass
        self._stats_after = self.after(90, self._refresh_stats)

    def _check_low_dpi_count(self, unique_names: list[str], kw: float, kh: float) -> tuple[int, float]:
        """Fast header-only DPI preflight check (returns low_dpi_count, lowest_dpi)."""
        low_cnt = 0
        min_dpi = 9999.0
        for name in unique_names:
            fp = self.file_index.get(name)
            if not fp or not os.path.isfile(fp):
                continue
            dims = self._image_dims_cache.get(fp)
            if dims is None:
                try:
                    with Image.open(fp) as im:
                        dims = im.size
                    self._image_dims_cache[fp] = dims
                except Exception:
                    continue
            rot_deg = self.card_rotations.get(name, 0)
            dw, dh = (dims[1], dims[0]) if rot_deg in (90, 270) else dims
            eff = estimate_image_dpi(dw, dh, kw, kh)
            if eff < min_dpi:
                min_dpi = eff
            if eff < 200.0:
                low_cnt += 1
        return low_cnt, (0.0 if min_dpi == 9999.0 else min_dpi)

    def _refresh_stats(self) -> None:
        self._stats_after = None
        try:
            raw = self.text_input.get("1.0", tk.END)
            pw, ph, _, _ = resolve_page_size(
                self.page_size_name.get(),
                self.custom_page_w_mm.get(),
                self.custom_page_h_mm.get(),
            )
            kw, kh = self._get_card_mm()
            sw, sh = self._slot_size_mm()
            gap = self.gap_mm.get()
            margin = self.margin_mm.get()
            is_gf = self.layout_mode.get() == "gutterfold"
            has_back = bool(self.card_back_paths)
            kartlar = self.listeyi_parse_et(raw)
            total = len(kartlar)
            cols = max(1, int((pw - 2 * margin + gap) / max(1.0, sw + gap)))
            rows = max(1, int((ph - 2 * margin + gap) / max(1.0, sh + gap)))
            pages = math.ceil(total / (cols * rows)) if total else 0
            if not is_gf and has_back:
                pages *= 2
            self.stat_vals["cards"].config(text=str(total))
            self.stat_vals["layout"].config(text=f"{cols}×{rows}")
            self.stat_vals["pages"].config(text=str(pages))
            if is_gf:
                self.stat_labels["pages"].config(text=tr("sayfa (Gutterfold)"))
            else:
                self.stat_labels["pages"].config(text=tr("sayfa (ön + arka)" if has_back else "sayfa"))
            lines = sum(1 for ln in raw.splitlines() if ln.strip())
            self.list_count_lbl.config(text=tr(f"{lines} satır"))

            # Low-DPI Preflight warning banner
            if hasattr(self, "preflight_bar"):
                unique = list(dict.fromkeys(kartlar))
                low_cnt, min_dpi = self._check_low_dpi_count(unique, kw, kh)
                if low_cnt > 0:
                    self.preflight_lbl.config(
                        text=f"⚠ Preflight: {low_cnt} kart 200 DPI altında (en düşük ~{min_dpi:.0f} DPI) — baskıda bulanık olabilir."
                    )
                    if not self.preflight_bar.winfo_ismapped():
                        self.preflight_bar.pack(side="top", fill="x", pady=(0, 8), after=self.stats_frame)
                else:
                    self.preflight_bar.pack_forget()
        except Exception:
            pass

    # ══════════════════════════════════════════════════════════════════════
    #  Logging & Progress
    # ══════════════════════════════════════════════════════════════════════
    def log_yaz(self, msg: str) -> None:
        if threading.current_thread() is not threading.main_thread():
            try:
                self.after(0, self.log_yaz, msg)
            except Exception:
                pass
            return
        if self.log_area:
            m = msg.strip()
            if m.startswith("HATA"):
                tag = "err"
            elif m.startswith("✓"):
                tag = "ok"
            elif m.startswith(("EKSİK", "UYARI")):
                tag = "warn"
            elif m.startswith("───"):
                tag = "head"
            else:
                tag = "info"
            self.log_area.config(state="normal")
            self.log_area.insert(tk.END, f"› {msg}\n", tag)
            self.log_area.see(tk.END)
            self.log_area.config(state="disabled")

    def _set_progress(self, value: float, maximum: float = 100.0) -> None:
        def _upd():
            try:
                self.progress.config(mode="determinate", maximum=max(1.0, maximum), value=value)
            except Exception:
                pass
        try:
            self.after(0, _upd)
        except Exception:
            pass

    def _clear_log(self) -> None:
        if self.log_area:
            self.log_area.config(state="normal")
            self.log_area.delete("1.0", tk.END)
            self.log_area.config(state="disabled")

    # ══════════════════════════════════════════════════════════════════════
    #  Undo / Redo
    # ══════════════════════════════════════════════════════════════════════
    def _on_text_modified(self, _event=None) -> None:
        if self._ignore_text_change:
            self.text_input.edit_modified(False)
            return
        content = self.text_input.get("1.0", tk.END)
        if not self._undo_stack or self._undo_stack[-1] != content:
            self._undo_stack.append(content)
            self._redo_stack.clear()
            if len(self._undo_stack) > 100:
                self._undo_stack.pop(0)
        self.text_input.edit_modified(False)
        self._schedule_stats_refresh()
        self._update_all_count_labels()

    def _undo(self, _event=None):
        if len(self._undo_stack) <= 1:
            return "break"
        self._redo_stack.append(self._undo_stack.pop())
        self._ignore_text_change = True
        self.text_input.delete("1.0", tk.END)
        self.text_input.insert("1.0", self._undo_stack[-1])
        self._ignore_text_change = False
        self._update_all_count_labels()
        self._schedule_stats_refresh()
        return "break"

    def _redo(self, _event=None):
        if not self._redo_stack:
            return "break"
        state = self._redo_stack.pop()
        self._undo_stack.append(state)
        self._ignore_text_change = True
        self.text_input.delete("1.0", tk.END)
        self.text_input.insert("1.0", state)
        self._ignore_text_change = False
        self._update_all_count_labels()
        self._schedule_stats_refresh()
        return "break"

    def _update_all_count_labels(self) -> None:
        counts = self._get_current_card_counts()
        for kart_adi, tile in self.card_tiles.items():
            tile.set_count(counts.get(kart_adi, 0))

    # ══════════════════════════════════════════════════════════════════════
    #  Page & Card Dimensions
    # ══════════════════════════════════════════════════════════════════════
    def _set_page_dimensions(self, size_name: str, silent: bool = False) -> None:
        pw, ph, fmt, ori = resolve_page_size(
            size_name, self.custom_page_w_mm.get(), self.custom_page_h_mm.get()
        )
        self.page_width_mm = pw
        self.page_height_mm = ph
        self.pdf_format_name = fmt
        self.pdf_orientation_char = ori
        if not silent:
            self.log_yaz(f"Sayfa: {size_name} → {pw:.1f}×{ph:.1f} mm")

        if hasattr(self, "custom_page_frame") and hasattr(self, "pg_row"):
            if size_name == "Özel":
                self.custom_page_frame.pack(fill="x", pady=(6, 2), after=self.pg_row)
            else:
                self.custom_page_frame.pack_forget()

    def _update_page_settings(self, *_args) -> None:
        self._set_page_dimensions(self.page_size_name.get())

    def _get_card_mm(self) -> tuple[float, float]:
        if self.use_custom_card_size.get():
            return max(5.0, self.card_w_cm.get() * 10.0), max(5.0, self.card_h_cm.get() * 10.0)
        scale = max(0.2, self.card_print_scale.get())
        return KART_GENISLIK_MM * scale, KART_YUKSEKLIK_MM * scale

    def _get_bleed_px(self) -> int:
        return int(round(self.bleed_mm.get() / 25.4 * self.selected_dpi.get()))

    def _get_card_px(self) -> tuple[int, int]:
        dpi = self.selected_dpi.get()
        w_mm, h_mm = self._get_card_mm()
        return max(1, int(w_mm / 25.4 * dpi)), max(1, int(h_mm / 25.4 * dpi))

    def _update_color_display(self, hex_code: str) -> None:
        self.cut_line_color.set(hex_code)
        if hasattr(self, "color_display_box"):
            self.color_display_box.config(bg=hex_code)

    def _open_color_picker(self) -> None:
        result = colorchooser.askcolor(initialcolor=self.cut_line_color.get())
        if result[1]:
            self._update_color_display(result[1])
            self.log_yaz(f"Kesim çizgisi rengi: {result[1]}")

    # ══════════════════════════════════════════════════════════════════════
    #  UI Construction
    # ══════════════════════════════════════════════════════════════════════
    def _setup_ui(self) -> None:
        self.paned_window = tk.PanedWindow(
            self, orient=tk.HORIZONTAL, bg=theme.BG_MAIN, bd=0, sashwidth=10, sashpad=0, sashrelief="flat"
        )
        self.paned_window.pack(fill="both", expand=True, padx=12, pady=12)

        # ── Left Panel ───────────────────────────────────────────────────────
        self.left_frame = tk.Frame(self.paned_window, bg=theme.BG_MAIN)
        self.paned_window.add(self.left_frame, minsize=440, width=490)

        # Live stats strip + low-DPI preflight warning bar
        stats = self.stats_frame = tk.Frame(
            self.left_frame,
            bg=theme.BG_SURFACE,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
        )
        stats.pack(side="top", fill="x", pady=(0, 8))
        self.preflight_bar = tk.Frame(
            self.left_frame, bg="#32280E", highlightbackground=theme.WARNING_AMBER, highlightthickness=1, padx=10, pady=5
        )
        self.preflight_lbl = tk.Label(
            self.preflight_bar,
            text="",
            font=theme.FONT_SMALL,
            bg="#32280E",
            fg=theme.WARNING_AMBER,
            anchor="w",
            wraplength=440,
            justify="left",
        )
        self.preflight_lbl.pack(fill="x")
        self.stat_vals: dict[str, tk.Label] = {}
        self.stat_labels: dict[str, tk.Label] = {}
        cells = [("cards", "kart", "0"), ("layout", "düzen (sütun × satır)", "–"), ("pages", "sayfa", "0")]
        for i, (key, label, init) in enumerate(cells):
            col = i * 2
            stats.grid_columnconfigure(col, weight=1, uniform="stat")
            cell = tk.Frame(stats, bg=theme.BG_SURFACE)
            cell.grid(row=0, column=col, sticky="nsew")
            v = tk.Label(cell, text=init, font=theme.FONT_STAT, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY)
            v.pack(pady=(7, 0))
            l = tk.Label(cell, text=label, font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED)
            l.pack(pady=(0, 7))
            self.stat_vals[key], self.stat_labels[key] = v, l
            if i < len(cells) - 1:
                tk.Frame(stats, bg=theme.BORDER_COLOR, width=1).grid(row=0, column=col + 1, sticky="ns", pady=8)

        # Bottom Dock (packed before notebook so it is never clipped)
        bottom_dock = tk.Frame(
            self.left_frame,
            bg=theme.BG_SURFACE,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
        )
        bottom_dock.pack(side="bottom", fill="x", pady=(8, 0))
        dock = tk.Frame(bottom_dock, bg=theme.BG_SURFACE)
        dock.pack(fill="x", padx=12, pady=10)

        btn_row = tk.Frame(dock, bg=theme.BG_SURFACE)
        btn_row.pack(fill="x")
        self.btn_baslat = make_btn(
            btn_row, "PDF oluştur", self.baslat_thread, kind="primary", font=theme.FONT_CTA, pady=9, radius=9
        )
        self.btn_baslat.pack(side="left", fill="x", expand=True, padx=(0, 6))
        make_btn(
            btn_row, "Önizleme", self._show_preview, kind="warn", font=theme.FONT_CTA, width=10, pady=9, radius=9
        ).pack(side="left", padx=(0, 6))
        if self.app_shell:
            make_btn(
                btn_row,
                "Kutu Tasarla →",
                self._handoff_to_box_designer,
                kind="ghost",
                font=theme.FONT_BOLD,
                pady=9,
                padx=10,
                radius=9,
            ).pack(side="left")

        self.progress = ttk.Progressbar(dock, mode="determinate", style="Studio.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(8, 0))

        con_hdr = tk.Frame(dock, bg=theme.BG_SURFACE)
        con_hdr.pack(fill="x", pady=(7, 3))
        tk.Label(con_hdr, text="İşlem durumu", font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED).pack(
            side="left"
        )
        clr = tk.Label(con_hdr, text="Temizle", font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED, cursor="hand2")
        clr.pack(side="right")
        clr.bind("<Button-1>", lambda e: self._clear_log())
        clr.bind("<Enter>", lambda e: clr.config(fg=theme.FG_PRIMARY))
        clr.bind("<Leave>", lambda e: clr.config(fg=theme.FG_MUTED))

        log_wrap, self.log_area = make_text(dock, height=5, state="disabled", font=theme.FONT_MONO_SM)
        log_wrap.pack(fill="x")
        self.log_area.tag_config("info", foreground="#A9B0C0")
        self.log_area.tag_config("ok", foreground=theme.SUCCESS_GREEN)
        self.log_area.tag_config("err", foreground=theme.DANGER_TEXT)
        self.log_area.tag_config("warn", foreground=theme.WARNING_AMBER)
        self.log_area.tag_config("head", foreground=theme.ACCENT_BLUE)

        # Notebook tabs
        self.notebook = ttk.Notebook(self.left_frame)
        self.notebook.pack(side="top", fill="both", expand=True)

        tab_deck = tk.Frame(self.notebook, bg=theme.BG_PANEL, padx=12, pady=12)
        self.notebook.add(tab_deck, text="Deste & klasör")

        outer_print, self.print_canvas, tab_print = make_scrollable_frame(self.notebook, bg=theme.BG_PANEL)
        self.notebook.add(outer_print, text="Baskı & boyut")

        outer_backs, self.backs_canvas, tab_backs = make_scrollable_frame(self.notebook, bg=theme.BG_PANEL)
        self.notebook.add(outer_backs, text="Arka yüz & şablon")

        # ── Tab 1: Deck & Folders ────────────────────────────────────────────
        sec_folders = make_card_section(tab_deck, "Görseller ve çıktı")
        make_field_label(sec_folders, "Kart klasörleri")
        folder_frame = tk.Frame(sec_folders, bg=theme.BG_SURFACE)
        folder_frame.pack(fill="x", pady=(4, 10))
        ent_folder = tk.Entry(folder_frame, textvariable=self.images_path_display, state="readonly")
        style_entry(ent_folder)
        ent_folder.configure(readonlybackground=theme.BG_INPUT)
        ent_folder.pack(side="left", fill="x", expand=True, ipady=5)
        make_btn(
            folder_frame, "Klasör ekle", lambda: self.sec_klasor_ve_tara(append=True), kind="primary"
        ).pack(side="left", padx=(8, 0))
        make_btn(
            folder_frame, "Temizle", lambda: self.sec_klasor_ve_tara(clear_all=True), kind="danger"
        ).pack(side="left", padx=(6, 0))

        make_field_label(sec_folders, "PDF kayıt yeri")
        out_frame = tk.Frame(sec_folders, bg=theme.BG_SURFACE)
        out_frame.pack(fill="x", pady=(4, 0))
        ent_out = tk.Entry(out_frame, textvariable=self.output_path)
        style_entry(ent_out)
        ent_out.pack(side="left", fill="x", expand=True, ipady=5)
        make_btn(out_frame, "Gözat…", self.sec_cikti).pack(side="left", padx=(8, 0))

        sec_list = make_card_section(
            tab_deck, "Basılacak kartlar", hint="Galeride sol tık +1, sağ tık −1", expand=True
        )
        list_wrap, self.text_input = make_text(sec_list, height=10, font=theme.FONT_MONO, undo=True)
        list_wrap.pack(fill="both", expand=True)

        info_row = tk.Frame(sec_list, bg=theme.BG_SURFACE)
        info_row.pack(fill="x", pady=(4, 8))
        tk.Label(
            info_row,
            text="Her satır: adet ve kart adı  (örn. 3 Kart Adı)",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
        ).pack(side="left")
        self.list_count_lbl = tk.Label(
            info_row, text="0 satır", font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED
        )
        self.list_count_lbl.pack(side="right")

        io_frame = tk.Frame(sec_list, bg=theme.BG_SURFACE)
        io_frame.pack(fill="x", pady=(0, 6))
        make_btn(io_frame, "Listeyi yükle (.txt)", self._import_list, pady=5).pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        make_btn(io_frame, "Listeyi kaydet (.txt)", self._export_list, pady=5).pack(
            side="left", fill="x", expand=True
        )

        undo_frame = tk.Frame(sec_list, bg=theme.BG_SURFACE)
        undo_frame.pack(fill="x")
        make_btn(undo_frame, "↩  Geri al  (Ctrl+Z)", self._undo, kind="ghost", font=theme.FONT_UI, pady=4).pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        make_btn(undo_frame, "↪  İleri al  (Ctrl+Y)", self._redo, kind="ghost", font=theme.FONT_UI, pady=4).pack(
            side="left", fill="x", expand=True
        )

        # ── Tab 2: Print & Dimensions ────────────────────────────────────────
        sec_page = make_card_section(tab_print, "Kağıt ve çözünürlük")
        self.pg_row = tk.Frame(sec_page, bg=theme.BG_SURFACE)
        self.pg_row.pack(fill="x")
        make_field_label(self.pg_row, "Kağıt boyutu")
        Segmented(self.pg_row, [(k, k) for k in PROXY_SAYFA_BOYUTLARI], self.page_size_name).pack(
            fill="x", pady=(4, 0)
        )
        self.page_size_name.trace_add("write", self._update_page_settings)

        self.custom_page_frame = tk.Frame(sec_page, bg=theme.BG_SURFACE)
        for c, (txt, var) in enumerate(
            (("Genişlik (mm)", self.custom_page_w_mm), ("Yükseklik (mm)", self.custom_page_h_mm))
        ):
            self.custom_page_frame.grid_columnconfigure(c, weight=1, uniform="cp")
            cell = tk.Frame(self.custom_page_frame, bg=theme.BG_SURFACE)
            cell.grid(row=0, column=c, sticky="ew", padx=(0, 8) if c == 0 else 0)
            make_field_label(cell, txt)
            number_stepper(cell, var, 1, 50, 2000, on_change=self._update_page_settings).pack(
                fill="x", pady=(4, 0)
            )

        make_field_label(sec_page, "Baskı çözünürlüğü (DPI)", pady=(12, 4))
        Segmented(sec_page, [(str(d), d) for d in DPI_SECENEKLERI], self.selected_dpi).pack(fill="x")

        make_field_label(sec_page, "Baskı düzeni", pady=(12, 4))
        self.layout_mode_row = tk.Frame(sec_page, bg=theme.BG_SURFACE)
        self.layout_mode_row.pack(fill="x")
        Segmented(
            self.layout_mode_row,
            [("Çift Yüzlü (Izgara)", "duplex"), ("Gutterfold (Katla-Yapıştır)", "gutterfold")],
            self.layout_mode,
            command=self._toggle_gutterfold_ui,
        ).pack(fill="x")

        self.gutterfold_frame = tk.Frame(sec_page, bg=theme.BG_SURFACE)
        make_field_label(self.gutterfold_frame, "Katlama yönü (tek yüz bas • sıfır kayma)", pady=(6, 3))
        Segmented(
            self.gutterfold_frame,
            [("Yan Yana (Yatay)", "horizontal"), ("Alt Alta (Dikey • Arka 180°)", "vertical")],
            self.gutterfold_dir,
        ).pack(fill="x")

        sec_dims = make_card_section(tab_print, "Kart boyutu ve yerleşim")
        self.size_toggle_frame = tk.Frame(sec_dims, bg=theme.BG_SURFACE)
        self.size_toggle_frame.pack(fill="x", pady=(0, 8))
        Segmented(
            self.size_toggle_frame,
            [("Standart (% ölçek)", False), ("Özel boyut (cm)", True)],
            self.use_custom_card_size,
            command=self._toggle_card_size_mode,
        ).pack(fill="x")

        self.scale_frame = tk.Frame(sec_dims, bg=theme.BG_SURFACE)
        self.scale_frame.pack(fill="x", pady=2)
        tk.Label(self.scale_frame, text="PDF kart ölçeği", font=theme.FONT_UI, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY).pack(
            side="left"
        )
        sbox = StepperBox(
            self.scale_frame,
            lambda: self._adjust_print_scale(-0.05),
            lambda: self._adjust_print_scale(0.05),
            repeat=False,
        )
        sbox.pack(side="right")
        self.print_scale_display = tk.Label(
            sbox.center,
            text=f"{self.card_print_scale.get()*100:.0f} %",
            font=theme.FONT_BOLD,
            bg=theme.BG_INPUT,
            fg=theme.ACCENT_BLUE,
            width=7,
        )
        self.print_scale_display.pack(fill="both", expand=True)
        self.card_print_scale.trace_add(
            "write", lambda *a: self.print_scale_display.config(text=f"{self.card_print_scale.get()*100:.0f} %")
        )

        self.custom_size_frame = tk.Frame(sec_dims, bg=theme.BG_SURFACE)
        preset_row = tk.Frame(self.custom_size_frame, bg=theme.BG_SURFACE)
        preset_row.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        make_field_label(preset_row, "Hazır kart boyutu")
        cb_card_preset = ttk.Combobox(
            preset_row,
            textvariable=self.card_preset_var,
            values=list(PROXY_CARD_PRESETS_CM.keys()),
            state="readonly",
        )
        cb_card_preset.pack(fill="x", pady=(3, 0))
        cb_card_preset.bind("<<ComboboxSelected>>", self._apply_card_preset)

        for c, (txt, var) in enumerate((("En (cm)", self.card_w_cm), ("Boy (cm)", self.card_h_cm))):
            self.custom_size_frame.grid_columnconfigure(c, weight=1, uniform="cs")
            cell = tk.Frame(self.custom_size_frame, bg=theme.BG_SURFACE)
            cell.grid(row=1, column=c, sticky="ew", padx=(0, 8) if c == 0 else 0)
            make_field_label(cell, txt)
            number_stepper(cell, var, 0.1, 1.0, 30.0).pack(fill="x", pady=(4, 0))

        tk.Frame(sec_dims, bg=theme.BORDER_COLOR, height=1).pack(fill="x", pady=10)

        for label, var, step, lo, hi, integer in (
            ("Kartlar arası boşluk (mm)", self.gap_mm, 0.5, 0.0, 20.0, False),
            ("Bleed / taşma payı (mm)", self.bleed_mm, 0.5, 0.0, 10.0, False),
            ("Sayfa kenar boşluğu (mm)", self.margin_mm, 1.0, 0.0, 100.0, False),
            ("Köşe yuvarlama (mm, 0 = kapalı)", self.corner_radius_mm, 0.25, 0.0, 10.0, False),
            ("Baskı parlaklık telafisi (%)", self.print_brightness_pct, 2.0, -25.0, 35.0, False),
        ):
            row = make_row(sec_dims, label, pady=4)
            number_stepper(row, var, step, lo, hi, integer=integer, width=7).pack(side="right")

        make_field_label(sec_dims, "Bleed (taşma) stili", pady=(6, 3))
        Segmented(
            sec_dims,
            [("Kenar Uzat (Clone)", "clone"), ("Ayna Yansıt (Mirror)", "mirror")],
            self.bleed_mode,
        ).pack(fill="x", pady=(0, 6))

        brd_row = make_row(sec_dims, "Kart kenarlığı (mm, 0=yok)", pady=4)
        self.border_swatch = tk.Label(
            brd_row,
            width=3,
            bg=self.border_color.get(),
            highlightthickness=1,
            highlightbackground=theme.FG_MUTED,
            cursor="hand2",
        )
        self.border_swatch.pack(side="right", padx=(6, 0), ipady=2)
        self.border_swatch.bind("<Button-1>", lambda e: self._pick_border_color())
        number_stepper(brd_row, self.border_mm, 0.25, 0.0, 5.0, width=6).pack(side="right")

        sec_cut = make_card_section(tab_print, "Kesim kılavuz çizgileri")
        cut_top = tk.Frame(sec_cut, bg=theme.BG_SURFACE)
        cut_top.pack(fill="x")
        sw = Switch(cut_top, self.draw_cut_lines)
        sw.pack(side="left")
        sw_lbl = tk.Label(
            cut_top, text="Kesim çizgilerini çiz", font=theme.FONT_BOLD, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY, cursor="hand2"
        )
        sw_lbl.pack(side="left", padx=8)
        sw_lbl.bind("<Button-1>", lambda e: sw.toggle())

        color_frame = tk.Frame(cut_top, bg=theme.BG_SURFACE)
        color_frame.pack(side="right")
        self.color_display_box = tk.Label(
            color_frame,
            width=3,
            bg=self.cut_line_color.get(),
            relief=tk.FLAT,
            highlightthickness=1,
            highlightbackground=theme.FG_MUTED,
            cursor="hand2",
        )
        self.color_display_box.pack(side="left", pady=2, ipady=2)
        self.color_display_box.bind("<Button-1>", lambda e: self._open_color_picker())
        tk.Label(
            color_frame, textvariable=self.cut_line_color, font=theme.FONT_MONO_SM, bg=theme.BG_SURFACE, fg=theme.FG_MUTED
        ).pack(side="left", padx=(6, 8))
        make_btn(color_frame, "Renk seç", self._open_color_picker, font=theme.FONT_UI, pady=3, padx=10).pack(
            side="left"
        )

        make_field_label(sec_cut, "Uygulanacak yüz", pady=(12, 4))
        Segmented(
            sec_cut,
            [("İkisi de", "İkisi de"), ("Sadece ön", "Sadece Ön"), ("Sadece arka", "Sadece Arka")],
            self.cut_line_target,
        ).pack(fill="x")
        make_field_label(sec_cut, "Kılavuz stili", pady=(10, 4))
        Segmented(
            sec_cut,
            [("Tam ızgara", "Tam Izgara"), ("Sadece dış köşeler", "Sadece Dış Köşeler")],
            self.cut_line_mode,
        ).pack(fill="x")

        # ── Tab 3: Backs & Template ──────────────────────────────────────────
        sec_backs = make_card_section(tab_backs, "Arka yüz görselleri")
        tk.Label(
            sec_backs,
            text="Listeden bir görsele çift tıklayarak varsayılan (★) yapın.",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
        ).pack(anchor="w", pady=(0, 6))

        bl_wrap, self.back_listbox = make_listbox(sec_backs, height=4)
        bl_wrap.pack(fill="x")
        self.back_listbox.bind("<Double-Button-1>", lambda e: self._set_default_back())

        back_btn_frame = tk.Frame(sec_backs, bg=theme.BG_SURFACE)
        back_btn_frame.pack(fill="x", pady=(8, 0))
        make_btn(back_btn_frame, "+ Görsel ekle", self._add_back_image, kind="primary", pady=5, padx=8).pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        make_btn(back_btn_frame, "★ Varsayılan yap", self._set_default_back, pady=5, padx=8).pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        make_btn(back_btn_frame, "Sil", self._remove_back_image, kind="danger", pady=5, padx=12).pack(side="left")

        sec_map = make_card_section(tab_backs, "Karta özel arka yüz")
        tk.Label(
            sec_map,
            text="Çift yüzlü gibi özel kartlara farklı bir arka yüz atayın.",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
        ).pack(anchor="w", pady=(0, 6))

        assign = tk.Frame(sec_map, bg=theme.BG_SURFACE)
        assign.pack(fill="x")
        assign.grid_columnconfigure(0, weight=1)
        assign.grid_columnconfigure(1, weight=1)
        tk.Label(assign, text="Kart", font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED).grid(
            row=0, column=0, sticky="w"
        )
        tk.Label(assign, text="Arka yüz", font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED).grid(
            row=0, column=1, sticky="w", padx=(6, 0)
        )
        self.map_card_combo = ttk.Combobox(assign, state="readonly", width=8)
        self.map_card_combo.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        self.map_back_combo = ttk.Combobox(assign, state="readonly", width=8)
        self.map_back_combo.grid(row=1, column=1, sticky="ew", padx=6, pady=(2, 0))
        make_btn(assign, "Ata", self._assign_card_back, kind="primary", pady=5).grid(row=1, column=2, pady=(2, 0))

        ml_wrap, self.map_listbox = make_listbox(sec_map, height=4)
        ml_wrap.pack(fill="x", pady=(8, 8))
        make_btn(sec_map, "Seçili atamayı kaldır", self._remove_card_back_mapping, pady=5).pack(fill="x")

        sec_duplex = make_card_section(
            tab_backs, "Çift yönlü yazıcı hizalama (Duplex)", hint="Arka sayfa kaymasını düzelt"
        )
        prof_row = tk.Frame(sec_duplex, bg=theme.BG_SURFACE)
        prof_row.pack(fill="x", pady=(0, 6))
        self.printer_profile_combo = ttk.Combobox(
            prof_row, textvariable=self.printer_profile_var, state="readonly"
        )
        self.printer_profile_combo.pack(side="left", fill="x", expand=True)
        self.printer_profile_combo.bind("<<ComboboxSelected>>", self._on_printer_profile_selected)
        if self.app_shell:
            make_btn(
                prof_row,
                "Kalibre Et →",
                lambda: self.app_shell.open_module("pdf_tools"),
                kind="ghost",
                font=theme.FONT_SMALL,
                pady=4,
                padx=8,
            ).pack(side="left", padx=(6, 0))

        tk.Label(
            sec_duplex,
            text="Yazıcı profili seçin veya manuel mm telafisi girin (0 = kapalı).",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            wraplength=390,
            justify="left",
        ).pack(anchor="w", pady=(0, 6))
        for lbl_d, var_d in (
            ("Arka yüz yatay kaydırma X (mm)", self.back_offset_x_mm),
            ("Arka yüz dikey kaydırma Y (mm)", self.back_offset_y_mm),
        ):
            rd = make_row(sec_duplex, lbl_d, pady=3)
            number_stepper(rd, var_d, 0.25, -15.0, 15.0, width=7).pack(side="right")

        sec_tmpl = make_card_section(tab_backs, "Proje ve ayar şablonu (.json)")
        tmpl_frame = tk.Frame(sec_tmpl, bg=theme.BG_SURFACE)
        tmpl_frame.pack(fill="x")
        make_btn(tmpl_frame, "Şablonu kaydet", self._save_template, pady=6).pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        make_btn(tmpl_frame, "Şablonu yükle", self._load_template, pady=6).pack(
            side="left", fill="x", expand=True
        )

        # ── Right Panel: Gallery ─────────────────────────────────────────────
        self.right_frame = tk.Frame(
            self.paned_window, bg=theme.BG_PANEL, highlightbackground=theme.BORDER_COLOR, highlightthickness=1
        )
        self.paned_window.add(self.right_frame, minsize=400)

        toolbar = tk.Frame(self.right_frame, bg=theme.BG_PANEL, padx=14, pady=12)
        toolbar.pack(fill="x")

        top_bar = tk.Frame(toolbar, bg=theme.BG_PANEL)
        top_bar.pack(fill="x", pady=(0, 10))
        tk.Label(top_bar, text="Kart galerisi", font=theme.FONT_H2, bg=theme.BG_PANEL, fg=theme.FG_PRIMARY).pack(
            side="left"
        )
        self.gallery_count_lbl = tk.Label(
            top_bar, text="0 kart", font=theme.FONT_SMALL, bg=theme.BTN_SECONDARY, fg=theme.FG_MUTED, padx=8, pady=2
        )
        self.gallery_count_lbl.pack(side="left", padx=10)

        sel_filter_box = tk.Frame(top_bar, bg=theme.BG_PANEL)
        sel_filter_box.pack(side="left", padx=(6, 0))
        sw_only = Switch(sel_filter_box, self.only_selected_var, command=self._filter_gallery)
        sw_only.pack(side="left")
        lbl_only = tk.Label(
            sel_filter_box,
            text="Sadece seçililer",
            font=theme.FONT_SMALL,
            bg=theme.BG_PANEL,
            fg=theme.FG_MUTED,
            cursor="hand2",
        )
        lbl_only.pack(side="left", padx=(6, 0))
        lbl_only.bind("<Button-1>", lambda e: sw_only.toggle())

        make_btn(
            top_bar,
            "↻ Sıfırla",
            self._reset_all_rotations,
            kind="ghost",
            font=theme.FONT_SMALL,
            pady=3,
            padx=8,
            radius=6,
        ).pack(side="left", padx=(10, 0))

        zoom_box = tk.Frame(top_bar, bg=theme.BG_PANEL)
        zoom_box.pack(side="right")
        tk.Label(zoom_box, text="Önizleme boyutu", font=theme.FONT_SMALL, bg=theme.BG_PANEL, fg=theme.FG_MUTED).pack(
            side="left", padx=(0, 8)
        )
        zbox = StepperBox(
            zoom_box, lambda: self._adjust_scale(-0.1), lambda: self._adjust_scale(0.1), repeat=False
        )
        zbox.pack(side="left")
        self.scale_lbl = tk.Label(
            zbox.center,
            text=f"x{self.thumb_scale.get():.1f}",
            font=theme.FONT_BOLD,
            bg=theme.BG_INPUT,
            fg=theme.ACCENT_BLUE,
            width=5,
        )
        self.scale_lbl.pack(fill="both", expand=True)

        search_frame = tk.Frame(toolbar, bg=theme.BG_PANEL)
        search_frame.pack(fill="x")
        sbox_wrap = tk.Frame(
            search_frame, bg=theme.BG_INPUT, highlightbackground=theme.BORDER_COLOR, highlightthickness=1
        )
        sbox_wrap.pack(side="left", fill="x", expand=True, padx=(0, 10))
        mag = tk.Canvas(sbox_wrap, width=22, height=18, bg=theme.BG_INPUT, highlightthickness=0)
        mag.create_oval(5, 3, 13, 11, outline=theme.FG_MUTED, width=2)
        mag.create_line(12, 10, 17, 15, fill=theme.FG_MUTED, width=2)
        mag.pack(side="left", padx=(8, 0))
        self.search_entry = tk.Entry(
            sbox_wrap,
            textvariable=self.search_query,
            bg=theme.BG_INPUT,
            fg=theme.FG_PRIMARY,
            insertbackground=theme.FG_PRIMARY,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=theme.FONT_UI,
        )
        self.search_entry.pack(side="left", fill="x", expand=True, padx=6, ipady=6)
        self.search_entry.bind("<KeyRelease>", self._on_search_key)
        self.search_entry.bind("<FocusIn>", lambda e: sbox_wrap.config(highlightbackground=theme.ACCENT_BLUE))
        self.search_entry.bind("<FocusOut>", lambda e: sbox_wrap.config(highlightbackground=theme.BORDER_COLOR))
        clear_x = tk.Label(sbox_wrap, text="×", font=("Segoe UI", 12), bg=theme.BG_INPUT, fg=theme.FG_MUTED, cursor="hand2")
        clear_x.bind("<Button-1>", lambda e: (self.search_query.set(""), self._filter_gallery()))
        self.search_query.trace_add(
            "write",
            lambda *a: (
                clear_x.pack(side="right", padx=(0, 8)) if self.search_query.get() else clear_x.pack_forget()
            ),
        )

        make_btn(search_frame, "+ Tümünü ekle (1x)", lambda: self._add_all_cards(1), pady=6, padx=14).pack(
            side="right"
        )
        make_btn(search_frame, "Tümünü kaldır", self._remove_all_cards, kind="danger", pady=6, padx=14).pack(
            side="right", padx=(0, 8)
        )

        tk.Frame(self.right_frame, bg=theme.BORDER_COLOR, height=1).pack(fill="x")

        self.canvas = tk.Canvas(self.right_frame, bg=theme.BG_PANEL, highlightthickness=0, bd=0)
        self.scrollbar = ttk.Scrollbar(self.right_frame, orient="vertical", command=self.canvas.yview)
        self.scrollable_frame = tk.Frame(self.canvas, bg=theme.BG_PANEL, padx=8, pady=8)
        self.scrollable_frame.bind(
            "<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        )
        self.canvas.create_window((0, 0), window=self.scrollable_frame, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")

        self._build_empty_state()
        self._show_empty("start")

    def _build_empty_state(self) -> None:
        f = self.empty_frame = tk.Frame(self.right_frame, bg=theme.BG_PANEL)
        ill = tk.Canvas(f, width=132, height=168, bg=theme.BG_PANEL, highlightthickness=0)
        ill.pack()
        x0, y0, x1, y1 = 28, 28, 104, 140
        ill.create_rectangle(x0, y0, x1, y1, outline=theme.FG_DIM, dash=(4, 4))
        for cx, cy, dx, dy in ((x0, y0, -1, -1), (x1, y0, 1, -1), (x0, y1, -1, 1), (x1, y1, 1, 1)):
            ill.create_line(cx + dx * 6, cy, cx + dx * 20, cy, fill=theme.ACCENT_BLUE, width=2)
            ill.create_line(cx, cy + dy * 6, cx, cy + dy * 20, fill=theme.ACCENT_BLUE, width=2)
        ill.create_line(56, 84, 76, 84, fill=theme.FG_DIM, width=2)
        ill.create_line(66, 74, 66, 94, fill=theme.FG_DIM, width=2)
        self.empty_title = tk.Label(f, font=theme.FONT_H2, bg=theme.BG_PANEL, fg=theme.FG_PRIMARY)
        self.empty_title.pack(pady=(4, 4))
        self.empty_text = tk.Label(
            f, font=theme.FONT_UI, bg=theme.BG_PANEL, fg=theme.FG_MUTED, wraplength=320, justify="center"
        )
        self.empty_text.pack()
        self.empty_btn = make_btn(
            f, "Klasör ekle", lambda: self.sec_klasor_ve_tara(append=True), kind="primary", padx=22, pady=8, radius=9
        )

    def _show_empty(self, kind: str) -> None:
        title, text, with_btn = self._EMPTY_TEXTS[kind]
        self.empty_title.config(text=title)
        self.empty_text.config(text=text)
        self.empty_btn.pack_forget()
        if with_btn:
            self.empty_btn.pack(pady=(16, 0))
        self.empty_frame.place(relx=0.5, rely=0.56, anchor="center")
        self.empty_frame.lift()

    def _hide_empty(self) -> None:
        self.empty_frame.place_forget()

    def _empty_kind(self) -> str:
        if not self.images_path:
            return "start"
        if not self.current_folder_files:
            return "none"
        return "nomatch"

    def handle_mousewheel(self, event) -> bool:
        widget = event.widget
        if isinstance(widget, (tk.Text, tk.Listbox, ttk.Combobox, tk.Spinbox)):
            return False
        w = widget
        while w is not None:
            if w == self.right_frame:
                self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
                return True
            if w == self.notebook:
                idx = self.notebook.index("current")
                if idx == 1:
                    self.print_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
                    return True
                if idx == 2:
                    self.backs_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
                    return True
                return False
            w = getattr(w, "master", None)
        return False

    # ══════════════════════════════════════════════════════════════════════
    #  Card Backs & Templates
    # ══════════════════════════════════════════════════════════════════════
    def _refresh_back_listbox(self) -> None:
        self.back_listbox.delete(0, tk.END)
        for i, p in enumerate(self.card_back_paths):
            marker = "★ " if i == self.default_back_index else "   "
            self.back_listbox.insert(tk.END, f"{marker}{os.path.basename(p)}")
        self.map_back_combo["values"] = [os.path.basename(p) for p in self.card_back_paths]

    def _add_back_image(self) -> None:
        filenames = filedialog.askopenfilenames(
            title="Arka Yüz Görsellerini Seçin",
            filetypes=[("Görsel Dosyaları", "*.jpg *.jpeg *.png *.webp")],
        )
        if not filenames:
            return
        for f in filenames:
            if f not in self.card_back_paths:
                self.card_back_paths.append(f)
        if self.default_back_index == -1 and self.card_back_paths:
            self.default_back_index = 0
        self._refresh_back_listbox()
        self._schedule_stats_refresh()
        self.log_yaz(f"{len(filenames)} arka yüz görseli eklendi.")

    def _remove_back_image(self) -> None:
        sel = self.back_listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        removed = self.card_back_paths.pop(idx)
        self.card_back_map = {k: v for k, v in self.card_back_map.items() if v != removed}
        if self.default_back_index == idx:
            self.default_back_index = 0 if self.card_back_paths else -1
        elif self.default_back_index > idx:
            self.default_back_index -= 1
        self._refresh_back_listbox()
        self._refresh_mapping_listbox()
        self._schedule_stats_refresh()
        self.log_yaz(f"Arka yüz kaldırıldı: {os.path.basename(removed)}")

    def _set_default_back(self) -> None:
        sel = self.back_listbox.curselection()
        if not sel:
            messagebox.showinfo("Bilgi", "Önce listeden bir arka yüz seçin.")
            return
        self.default_back_index = sel[0]
        self._refresh_back_listbox()
        self.log_yaz(f"Varsayılan arka yüz: {os.path.basename(self.card_back_paths[sel[0]])}")

    def _refresh_card_combo(self) -> None:
        names = sorted(self.file_index.keys())
        self.map_card_combo["values"] = names
        if names:
            self.map_card_combo.current(0)

    def _refresh_mapping_listbox(self) -> None:
        self.map_listbox.delete(0, tk.END)
        for kart_adi, back_path in self.card_back_map.items():
            self.map_listbox.insert(tk.END, f"{kart_adi}  →  {os.path.basename(back_path)}")

    def _assign_card_back(self) -> None:
        kart_adi = self.map_card_combo.get().strip()
        back_name = self.map_back_combo.get().strip()
        if not kart_adi or not back_name:
            messagebox.showinfo("Bilgi", "Kart ve arka yüz görseli seçmelisiniz.")
            return
        back_path = next((p for p in self.card_back_paths if os.path.basename(p) == back_name), None)
        if not back_path:
            return
        self.card_back_map[kart_adi] = back_path
        self._refresh_mapping_listbox()
        self.log_yaz(f"Kart bazlı arka yüz atandı: {kart_adi} → {back_name}")

    def _remove_card_back_mapping(self) -> None:
        sel = self.map_listbox.curselection()
        if not sel:
            return
        kart_adi = list(self.card_back_map.keys())[sel[0]]
        del self.card_back_map[kart_adi]
        self._refresh_mapping_listbox()
        self.log_yaz(f"Kart bazlı atama kaldırıldı: {kart_adi}")

    def _get_back_for_card(self, kart_adi: str) -> Optional[str]:
        if kart_adi in self.card_back_map:
            return self.card_back_map[kart_adi]
        if 0 <= self.default_back_index < len(self.card_back_paths):
            return self.card_back_paths[self.default_back_index]
        return None

    def _save_template(self) -> None:
        filename = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("Şablon Dosyası", "*.json")])
        if not filename:
            return
        data = {
            "version": TEMPLATE_VERSION,
            "gap_mm": self.gap_mm.get(),
            "margin_mm": self.margin_mm.get(),
            "card_print_scale": self.card_print_scale.get(),
            "bleed_mm": self.bleed_mm.get(),
            "bleed_mode": self.bleed_mode.get(),
            "border_mm": self.border_mm.get(),
            "border_color": self.border_color.get(),
            "print_brightness_pct": self.print_brightness_pct.get(),
            "layout_mode": self.layout_mode.get(),
            "gutterfold_dir": self.gutterfold_dir.get(),
            "card_w_cm": self.card_w_cm.get(),
            "card_h_cm": self.card_h_cm.get(),
            "use_custom_card_size": self.use_custom_card_size.get(),
            "page_size_name": self.page_size_name.get(),
            "custom_page_w_mm": self.custom_page_w_mm.get(),
            "custom_page_h_mm": self.custom_page_h_mm.get(),
            "selected_dpi": self.selected_dpi.get(),
            "draw_cut_lines": self.draw_cut_lines.get(),
            "cut_line_target": self.cut_line_target.get(),
            "cut_line_color": self.cut_line_color.get(),
            "cut_line_mode": self.cut_line_mode.get(),
            "corner_radius_mm": self.corner_radius_mm.get(),
            "back_offset_x_mm": self.back_offset_x_mm.get(),
            "back_offset_y_mm": self.back_offset_y_mm.get(),
            "output_path": self.output_path.get(),
            "card_back_paths": self.card_back_paths,
            "default_back_index": self.default_back_index,
            "card_back_map": self.card_back_map,
            "card_rotations": self.card_rotations,
            "card_list_text": self.text_input.get("1.0", tk.END).strip(),
        }
        try:
            with open(filename, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            self.log_yaz(f"Şablon kaydedildi: {os.path.basename(filename)}")
        except Exception as e:
            messagebox.showerror("Hata", f"Şablon kaydedilemedi: {e}")

    def _load_template(self) -> None:
        filename = filedialog.askopenfilename(filetypes=[("Şablon Dosyası", "*.json")])
        if not filename:
            return
        try:
            with open(filename, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            messagebox.showerror("Hata", f"Şablon okunamadı: {e}")
            return

        g = data.get
        self.gap_mm.set(g("gap_mm", self.gap_mm.get()))
        self.margin_mm.set(g("margin_mm", self.margin_mm.get()))
        self.card_print_scale.set(g("card_print_scale", self.card_print_scale.get()))
        self.bleed_mm.set(g("bleed_mm", self.bleed_mm.get()))
        self.bleed_mode.set(g("bleed_mode", "clone"))
        self.border_mm.set(g("border_mm", 0.0))
        self.border_color.set(g("border_color", "#000000"))
        if hasattr(self, "border_swatch"):
            self.border_swatch.config(bg=self.border_color.get())
        self.print_brightness_pct.set(g("print_brightness_pct", 0.0))
        self.layout_mode.set(g("layout_mode", "duplex"))
        self.gutterfold_dir.set(g("gutterfold_dir", "horizontal"))
        self._toggle_gutterfold_ui()
        self.card_w_cm.set(g("card_w_cm", self.card_w_cm.get()))
        self.card_h_cm.set(g("card_h_cm", self.card_h_cm.get()))
        self.use_custom_card_size.set(g("use_custom_card_size", self.use_custom_card_size.get()))
        self._toggle_card_size_mode()
        self.page_size_name.set(g("page_size_name", self.page_size_name.get()))
        self.custom_page_w_mm.set(g("custom_page_w_mm", self.custom_page_w_mm.get()))
        self.custom_page_h_mm.set(g("custom_page_h_mm", self.custom_page_h_mm.get()))
        self.selected_dpi.set(g("selected_dpi", self.selected_dpi.get()))
        self.draw_cut_lines.set(g("draw_cut_lines", self.draw_cut_lines.get()))
        self.cut_line_target.set(g("cut_line_target", self.cut_line_target.get()))
        self._update_color_display(g("cut_line_color", self.cut_line_color.get()))
        self.cut_line_mode.set(g("cut_line_mode", self.cut_line_mode.get()))
        if "corner_radius_mm" in data:
            self.corner_radius_mm.set(g("corner_radius_mm", 0.0))
        elif "corner_radius_pct" in data:
            self.corner_radius_mm.set(round(float(data["corner_radius_pct"]) * 3.175, 2))
        self.back_offset_x_mm.set(g("back_offset_x_mm", 0.0))
        self.back_offset_y_mm.set(g("back_offset_y_mm", 0.0))
        self.output_path.set(g("output_path", self.output_path.get()))

        self.card_back_paths = [p for p in g("card_back_paths", []) if os.path.isfile(p)]
        self.default_back_index = g("default_back_index", -1)
        if not (0 <= self.default_back_index < len(self.card_back_paths)):
            self.default_back_index = 0 if self.card_back_paths else -1
        self.card_back_map = {k: v for k, v in g("card_back_map", {}).items() if v in self.card_back_paths}
        self.card_rotations = {
            str(k): int(v) % 360
            for k, v in g("card_rotations", {}).items()
            if int(v) % 360 in (90, 180, 270)
        }
        self._refresh_back_listbox()
        self._refresh_mapping_listbox()
        if self.current_folder_files:
            self._filter_gallery()

        card_list_text = g("card_list_text", None)
        if card_list_text is not None:
            self._ignore_text_change = True
            self.text_input.delete("1.0", tk.END)
            self.text_input.insert("1.0", card_list_text + "\n")
            self._ignore_text_change = False
            self._undo_stack.append(self.text_input.get("1.0", tk.END))
            self._update_all_count_labels()

        self._set_page_dimensions(self.page_size_name.get())
        self._schedule_stats_refresh()
        self.log_yaz(f"Şablon yüklendi: {os.path.basename(filename)}")

    # ══════════════════════════════════════════════════════════════════════
    #  Adjusters & File Dialogs
    # ══════════════════════════════════════════════════════════════════════
    def _toggle_card_size_mode(self) -> None:
        if self.use_custom_card_size.get():
            self.scale_frame.pack_forget()
            self.custom_size_frame.pack(fill="x", pady=2, after=self.size_toggle_frame)
        else:
            self.custom_size_frame.pack_forget()
            self.scale_frame.pack(fill="x", pady=2, after=self.size_toggle_frame)

    def _toggle_gutterfold_ui(self) -> None:
        if hasattr(self, "gutterfold_frame") and hasattr(self, "layout_mode_row"):
            if self.layout_mode.get() == "gutterfold":
                self.gutterfold_frame.pack(fill="x", after=self.layout_mode_row)
            else:
                self.gutterfold_frame.pack_forget()

    def _pick_border_color(self) -> None:
        res = colorchooser.askcolor(initialcolor=self.border_color.get())
        if res[1]:
            self.border_color.set(res[1])
            self.border_swatch.config(bg=res[1])

    def _refresh_printer_profiles(self) -> None:
        if not hasattr(self, "printer_profile_combo"):
            return
        profs = get_settings().list_profiles()
        names = [p.name for p in profs]
        self.printer_profile_combo["values"] = names
        if self.printer_profile_var.get() not in names and names:
            self.printer_profile_var.set(names[0])

    def _on_printer_profile_selected(self, _e=None) -> None:
        prof = get_settings().get_profile(self.printer_profile_var.get())
        if prof:
            self.back_offset_x_mm.set(prof.offset_x_mm)
            self.back_offset_y_mm.set(prof.offset_y_mm)
            self.log_yaz(
                f"Yazıcı profili uygulandı: {prof.name} (X={prof.offset_x_mm:+.2f}, Y={prof.offset_y_mm:+.2f} mm)"
            )

    def _apply_card_preset(self, _e=None) -> None:
        dims = PROXY_CARD_PRESETS_CM.get(self.card_preset_var.get())
        if dims:
            self.card_w_cm.set(dims[0])
            self.card_h_cm.set(dims[1])
            self.log_yaz(f"Kart boyutu preset: {self.card_preset_var.get()}")

    def _adjust_print_scale(self, delta: float) -> None:
        new = round(max(0.5, min(2.0, self.card_print_scale.get() + delta)), 2)
        self.card_print_scale.set(new)
        self.log_yaz(f"Baskı ölçeği: {new*100:.0f} %")

    def _adjust_scale(self, delta: float) -> None:
        new = round(max(0.5, min(3.0, self.thumb_scale.get() + delta)), 1)
        self.thumb_scale.set(new)
        self.scale_lbl.config(text=f"x{new:.1f}")
        if self.current_folder_files:
            if self._scale_after:
                self.after_cancel(self._scale_after)
            self._scale_after = self.after(SCALE_DEBOUNCE_MS, self._filter_gallery)

    def sec_cikti(self) -> None:
        filename = filedialog.asksaveasfilename(defaultextension=".pdf", filetypes=[("PDF Dosyası", "*.pdf")])
        if filename:
            self.output_path.set(filename)

    def _import_list(self) -> None:
        filename = filedialog.askopenfilename(filetypes=[("Metin Dosyaları", "*.txt")])
        if filename:
            try:
                with open(filename, "r", encoding="utf-8") as f:
                    content = f.read()
                self.text_input.delete("1.0", tk.END)
                self.text_input.insert("1.0", content)
                self.log_yaz(f"Liste yüklendi: {os.path.basename(filename)}")
                self._update_all_count_labels()
                self._schedule_stats_refresh()
            except Exception as e:
                messagebox.showerror("Hata", f"Dosya yüklenemedi: {e}")

    def _export_list(self) -> None:
        filename = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Metin Dosyaları", "*.txt")])
        if filename:
            try:
                with open(filename, "w", encoding="utf-8") as f:
                    f.write(self.text_input.get("1.0", tk.END).strip())
                self.log_yaz(f"Liste kaydedildi: {os.path.basename(filename)}")
            except Exception as e:
                messagebox.showerror("Hata", f"Kaydedilemedi: {e}")

    # ══════════════════════════════════════════════════════════════════════
    #  Async Chunked Gallery (Never Freezes UI!)
    # ══════════════════════════════════════════════════════════════════════
    def _add_all_cards(self, count: int) -> None:
        if not self.current_folder_files:
            messagebox.showwarning("Uyarı", "Önce bir klasör taratın.")
            return
        current = self._get_current_card_counts()
        back_norm = {os.path.normcase(os.path.abspath(p)) for p in self.card_back_paths}
        new_lines = []
        added = 0
        skipped_backs = 0
        for fp in self.current_folder_files:
            name = os.path.splitext(os.path.basename(fp))[0]
            if name in current:
                new_lines.append(f"{current[name]} {name}")
            elif os.path.normcase(os.path.abspath(fp)) in back_norm:
                skipped_backs += 1
            else:
                new_lines.append(f"{count} {name}")
                added += 1
        self._ignore_text_change = True
        self.text_input.delete("1.0", tk.END)
        self.text_input.insert("1.0", "\n".join(new_lines) + "\n")
        self._ignore_text_change = False
        self._undo_stack.append(self.text_input.get("1.0", tk.END))
        self._redo_stack.clear()
        self._update_all_count_labels()
        self._schedule_stats_refresh()
        extra = f" ({skipped_backs} arka yüz atlandı)" if skipped_backs else ""
        self.log_yaz(f"{added} yeni kart eklendi{extra}.")

    def _remove_all_cards(self) -> None:
        counts = self._get_current_card_counts()
        if not self.text_input.get("1.0", tk.END).strip():
            return
        if not messagebox.askyesno(
            "Tümünü kaldır",
            f"Listedeki tüm kartlar kaldırılsın mı?\n({sum(counts.values())} kart)\n\nCtrl+Z ile geri alabilirsiniz.",
        ):
            return
        self._ignore_text_change = True
        self.text_input.delete("1.0", tk.END)
        self._ignore_text_change = False
        self._undo_stack.append(self.text_input.get("1.0", tk.END))
        self._redo_stack.clear()
        self._update_all_count_labels()
        self._schedule_stats_refresh()
        self.log_yaz("Tüm kartlar listeden kaldırıldı.")

    def _on_search_key(self, _event=None) -> None:
        if self._search_after:
            self.after_cancel(self._search_after)
        self._search_after = self.after(SEARCH_DEBOUNCE_MS, self._filter_gallery)

    def _filter_gallery(self, _event=None) -> None:
        self._search_after = None
        if not self.current_folder_files:
            return
        query = self.search_query.get().strip().lower()
        only_sel = bool(self.only_selected_var.get())
        counts = self._get_current_card_counts() if only_sel else {}

        filtered = []
        for f in self.current_folder_files:
            stem = os.path.splitext(os.path.basename(f))[0]
            if query and query not in stem.lower():
                continue
            if only_sel and counts.get(stem, 0) <= 0:
                continue
            filtered.append(f)
        self._start_chunked_gallery_render(filtered)

    def _gallery_cols(self) -> int:
        panel_w = max(self.right_frame.winfo_width(), 440)
        thumb_w = int(DEFAULT_THUMB_W * self.thumb_scale.get())
        return max(1, (panel_w - 44) // (thumb_w + 2 * TILE_M + THUMB_PADDING))

    def _update_gallery_layout(self, event) -> None:
        if event.widget == self.right_frame and self.current_folder_files:
            if self._layout_after:
                self.after_cancel(self._layout_after)

            def _go():
                self._layout_after = None
                if self._gallery_cols() != self._gallery_cols_last:
                    self._filter_gallery()

            self._layout_after = self.after(140, _go)

    def _start_chunked_gallery_render(self, files: list[str]) -> None:
        """Render gallery tiles in non-blocking chunks with background LRU pre-warming."""
        self._render_gen += 1
        gen = self._render_gen

        for widget in self.scrollable_frame.winfo_children():
            widget.destroy()
        self.thumb_images.clear()
        self.card_tiles.clear()

        self.right_frame.update_idletasks()
        thumb_w = int(DEFAULT_THUMB_W * self.thumb_scale.get())
        thumb_h = int(DEFAULT_THUMB_H * self.thumb_scale.get())
        max_cols = self._gallery_cols()
        self._gallery_cols_last = max_cols

        total = len(self.current_folder_files)
        self.gallery_count_lbl.config(
            text=f"{len(files)} kart" if len(files) == total else f"{len(files)} / {total} kart"
        )

        if not files:
            self._show_empty(self._empty_kind())
            self.canvas.yview_moveto(0)
            self.canvas.config(scrollregion=(0, 0, 1, 1))
            return
        self._hide_empty()

        # Pre-warm LRU preview PIL images in background worker threads
        def _prewarm(batch_paths: list[str]):
            for p in batch_paths:
                if gen != self._render_gen:
                    return
                try:
                    self.thumb_cache.get_preview(p)
                except Exception:
                    pass

        self._thumb_pool.submit(_prewarm, list(files))

        card_counts = self._get_current_card_counts()
        state = {"idx": 0}

        def _render_next_chunk():
            if gen != self._render_gen:
                return
            start = state["idx"]
            end = min(len(files), start + GALLERY_CHUNK_SIZE)
            for i in range(start, end):
                full_path = files[i]
                row, col = divmod(i, max_cols)
                try:
                    kart_adi = os.path.splitext(os.path.basename(full_path))[0]
                    rot_deg = self.card_rotations.get(kart_adi, 0)
                    photo = self.thumb_cache.get_photo(
                        full_path, thumb_w, thumb_h, rounded=True, rotate_cw=rot_deg
                    )
                    self.thumb_images.append(photo)
                    tile = CardTile(
                        self.scrollable_frame,
                        photo,
                        kart_adi,
                        on_add=lambda k=kart_adi: self.kart_miktari_degistir(k, 1),
                        on_remove=lambda k=kart_adi: self.kart_miktari_degistir(k, -1),
                        on_rotate=lambda delta, k=kart_adi: self.rotate_card(k, delta),
                        rotation_deg=rot_deg,
                    )
                    tile.frame.grid(
                        row=row,
                        column=col,
                        sticky="n",
                        padx=THUMB_PADDING // 2,
                        pady=THUMB_PADDING // 2,
                    )
                    tile.set_count(card_counts.get(kart_adi, 0))
                    self.card_tiles[kart_adi] = tile
                except Exception as e:
                    self.log_yaz(f"UYARI: '{os.path.basename(full_path)}' yüklenemedi: {e}")

            state["idx"] = end
            self.scrollable_frame.update_idletasks()
            self.canvas.config(scrollregion=self.canvas.bbox("all"))
            if end < len(files) and gen == self._render_gen:
                self.after(8, _render_next_chunk)

        _render_next_chunk()

    def _get_current_card_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for line in self.text_input.get("1.0", tk.END).strip().split("\n"):
            line = line.strip()
            if not line:
                continue
            parts = line.split(" ", 1)
            try:
                counts[parts[1].strip()] = int(parts[0])
            except Exception:
                pass
        return counts

    # ══════════════════════════════════════════════════════════════════════
    #  Folder Scanning
    # ══════════════════════════════════════════════════════════════════════
    def rotate_card(self, kart_adi: str, delta_deg: int = 90) -> int:
        """Rotate a specific card in the gallery by delta_deg (default +90° CW) and update its tile."""
        new_deg = (self.card_rotations.get(kart_adi, 0) + int(delta_deg)) % 360
        if new_deg:
            self.card_rotations[kart_adi] = new_deg
        else:
            self.card_rotations.pop(kart_adi, None)

        tile = self.card_tiles.get(kart_adi)
        fp = self.file_index.get(kart_adi)
        if tile is not None and fp and os.path.isfile(fp):
            thumb_w = int(DEFAULT_THUMB_W * self.thumb_scale.get())
            thumb_h = int(DEFAULT_THUMB_H * self.thumb_scale.get())
            try:
                photo = self.thumb_cache.get_photo(fp, thumb_w, thumb_h, rounded=True, rotate_cw=new_deg)
                self.thumb_images.append(photo)
                tile.update_photo(photo, new_deg)
                self.scrollable_frame.update_idletasks()
                self.canvas.config(scrollregion=self.canvas.bbox("all"))
            except Exception as e:
                self.log_yaz(f"UYARI: '{kart_adi}' döndürülemedi: {e}")
        self._schedule_stats_refresh()
        return new_deg

    def _reset_all_rotations(self) -> None:
        if not self.card_rotations:
            return
        names = list(self.card_rotations.keys())
        self.card_rotations.clear()
        thumb_w = int(DEFAULT_THUMB_W * self.thumb_scale.get())
        thumb_h = int(DEFAULT_THUMB_H * self.thumb_scale.get())
        for kart_adi in names:
            tile = self.card_tiles.get(kart_adi)
            fp = self.file_index.get(kart_adi)
            if tile is not None and fp and os.path.isfile(fp):
                try:
                    photo = self.thumb_cache.get_photo(fp, thumb_w, thumb_h, rounded=True, rotate_cw=0)
                    self.thumb_images.append(photo)
                    tile.update_photo(photo, 0)
                except Exception:
                    pass
        self.scrollable_frame.update_idletasks()
        self.canvas.config(scrollregion=self.canvas.bbox("all"))
        self._schedule_stats_refresh()
        self.log_yaz(f"{len(names)} kartın döndürme açısı sıfırlandı (0°).")

    def sec_klasor_ve_tara(self, path: Optional[str] = None, append: bool = False, clear_all: bool = False) -> None:
        if clear_all:
            self._render_gen += 1
            self.images_path = []
            self.thumb_cache.clear_all()
            self.current_folder_files = []
            self.file_index.clear()
            self.card_rotations.clear()
            self.images_path_display.set("Henüz klasör taranmadı.")
            self.log_yaz("Klasör listesi temizlendi.")
            self._start_chunked_gallery_render([])
            return
        selected = path or filedialog.askdirectory()
        if selected:
            if append:
                if selected not in self.images_path:
                    self.images_path.append(selected)
            else:
                self.images_path = [selected]
            self.images_path_display.set(f"{len(self.images_path)} Klasör Aktif")
            self.log_yaz(f"Klasörler: {'; '.join(self.images_path)}")
            self.galeri_yukle_thread()

    def galeri_yukle_thread(self) -> None:
        if not self.images_path:
            return
        self._render_gen += 1
        for widget in self.scrollable_frame.winfo_children():
            widget.destroy()
        self.thumb_images.clear()
        self.card_tiles.clear()
        self.current_folder_files = []
        self.file_index.clear()
        self.search_query.set("")
        self.log_yaz("Klasör taranıyor...")
        self._show_empty("scanning")
        threading.Thread(target=self._galeri_yukle_islem, daemon=True).start()

    def _galeri_yukle_islem(self) -> None:
        all_files: dict[str, str] = {}
        for root_folder in self.images_path:
            if not os.path.isdir(root_folder):
                self.after(0, lambda p=root_folder: self.log_yaz(f"UYARI: {p} bulunamadı"))
                continue
            for root, _dirs, files in os.walk(root_folder):
                for filename in sorted(files, key=natural_sort_key):
                    if filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                        full_path = os.path.join(root, filename)
                        key = os.path.splitext(filename)[0]
                        if key not in all_files:
                            all_files[key] = full_path
        self.file_index = all_files
        self.current_folder_files = sorted(
            all_files.values(), key=lambda p: natural_sort_key(os.path.basename(p))
        )
        def _safe_after(fn):
            try:
                self.after(0, fn)
            except Exception:
                pass

        if not self.current_folder_files:
            _safe_after(lambda: self.log_yaz("Hiçbir görsel bulunamadı."))
            _safe_after(lambda: self._start_chunked_gallery_render([]))
            return
        _safe_after(
            lambda: self.log_yaz(
                f"Tarama tamamlandı: {len(self.current_folder_files)} benzersiz kart. Galeri yükleniyor..."
            )
        )
        _safe_after(lambda: self._start_chunked_gallery_render(self.current_folder_files))
        _safe_after(self._refresh_card_combo)

    def kart_miktari_degistir(self, kart_adi: str, miktar: int) -> None:
        content = self.text_input.get("1.0", tk.END).strip()
        lines = content.split("\n")
        found = False
        new_lines = []
        new_count = 0

        for line in lines:
            if not line.strip():
                continue
            parts = line.split(" ", 1)
            try:
                adet = int(parts[0])
                isim = parts[1].strip()
            except Exception:
                new_lines.append(line)
                continue
            if isim == kart_adi:
                new_count = adet + miktar
                found = True
                if new_count > 0:
                    new_lines.append(f"{new_count} {kart_adi}")
            else:
                new_lines.append(line)

        if not found and miktar > 0:
            new_lines.append(f"1 {kart_adi}")
            new_count = 1

        self._ignore_text_change = True
        self.text_input.delete("1.0", tk.END)
        self.text_input.insert("1.0", "\n".join(new_lines) + "\n")
        self._ignore_text_change = False

        self._undo_stack.append(self.text_input.get("1.0", tk.END))
        self._redo_stack.clear()
        self.text_input.see(tk.END)

        tile = self.card_tiles.get(kart_adi)
        if tile:
            tile.set_count(new_count)
        self._schedule_stats_refresh()

    # ══════════════════════════════════════════════════════════════════════
    #  Card Image Processing & Parsing
    # ══════════════════════════════════════════════════════════════════════
    def _apply_bleed_and_rounding(self, img: Image.Image, w_px: int, h_px: int) -> Image.Image:
        bleed_px = self._get_bleed_px()
        img = add_bleed(img, bleed_px)
        try:
            r_mm = float(self.corner_radius_mm.get())
        except Exception:
            r_mm = 0.0
        if r_mm > 0:
            radius_px = r_mm / 25.4 * self.selected_dpi.get()
            img = whiten_card_corners(img, bleed_px, w_px, h_px, radius_px, ss=2)
        return img

    def kart_gorsel_yukle(self, kart_adi: str) -> Optional[Image.Image]:
        target_path = self.file_index.get(kart_adi)
        if not target_path or not os.path.isfile(target_path):
            return None
        try:
            w_px, h_px = self._get_card_px()
            rot_deg = self.card_rotations.get(kart_adi, 0)
            with Image.open(target_path) as raw:
                img = raw.convert("RGB")
                if rot_deg:
                    img = rotate_image_cw(img, rot_deg)
                img = img.resize((w_px, h_px), Image.LANCZOS)
            return self._apply_bleed_and_rounding(img, w_px, h_px)
        except Exception as e:
            self.log_yaz(f"HATA: {kart_adi} yüklenemedi: {e}")
            return None

    def kart_arka_yukle(self, dosya_yolu: str) -> Optional[Image.Image]:
        try:
            w_px, h_px = self._get_card_px()
            with Image.open(dosya_yolu) as raw:
                img = raw.convert("RGB").resize((w_px, h_px), Image.LANCZOS)
            return self._apply_bleed_and_rounding(img, w_px, h_px)
        except Exception as e:
            self.log_yaz(f"HATA: Arka yüz yüklenemedi: {e}")
            return None

    def listeyi_parse_et(self, raw_text: str) -> list[str]:
        kartlar: list[str] = []
        for line in raw_text.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split(" ", 1)
            adet = 1
            isim = line
            if parts[0].isdigit():
                try:
                    adet = int(parts[0])
                    isim = parts[1].strip() if len(parts) > 1 else ""
                    if isim.lower().startswith("x "):
                        isim = isim[2:]
                except Exception:
                    pass
            if isim:
                kartlar.extend([isim] * adet)
        return kartlar

    # ══════════════════════════════════════════════════════════════════════
    #  Live PDF Preview Dialog (uses O(1) lookup + LRU preview cache)
    # ══════════════════════════════════════════════════════════════════════
    def _render_preview_page(
        self,
        pg_idx,
        kartlar,
        cols,
        rows,
        per_page,
        kart_w_mm,
        kart_h_mm,
        gap,
        PREV_W,
        PREV_H,
        scale,
        is_back=False,
        is_gutterfold=False,
        gf_dir="horizontal",
    ) -> Image.Image:
        start = pg_idx * per_page
        page_kartlar = kartlar[start : start + per_page]

        page_img = Image.new("RGB", (PREV_W, PREV_H), (255, 255, 255))
        draw = ImageDraw.Draw(page_img)
        draw.rectangle([0, 0, PREV_W - 1, PREV_H - 1], outline=(200, 200, 200))

        margin = self.margin_mm.get()
        slot_w = (kart_w_mm * 2.0 if gf_dir == "horizontal" else kart_w_mm) if is_gutterfold else kart_w_mm
        slot_h = (kart_h_mm * 2.0 if gf_dir == "vertical" else kart_h_mm) if is_gutterfold else kart_h_mm
        total_w = cols * slot_w + (cols - 1) * gap
        total_h = rows * slot_h + (rows - 1) * gap
        bx_shift = self.back_offset_x_mm.get() if (is_back and not is_gutterfold) else 0.0
        by_shift = self.back_offset_y_mm.get() if (is_back and not is_gutterfold) else 0.0
        cx_off = max(margin, (self.page_width_mm - total_w) / 2) + bx_shift
        cy_off = max(margin, (self.page_height_mm - total_h) / 2) + by_shift

        try:
            r_mm_prev = float(self.corner_radius_mm.get())
        except Exception:
            r_mm_prev = 0.0
        try:
            border_mm_prev = float(self.border_mm.get())
        except Exception:
            border_mm_prev = 0.0
        border_rgb = theme.hex_to_rgb(self.border_color.get())
        try:
            bright_pct = float(self.print_brightness_pct.get())
        except Exception:
            bright_pct = 0.0

        def _paste_card_thumb(
            src_path: Optional[str],
            rx1: int,
            ry1: int,
            rx2: int,
            ry2: int,
            label_fallback: str = "",
            rotate180: bool = False,
            rotate_cw: int = 0,
        ):
            tw, th = max(1, rx2 - rx1), max(1, ry2 - ry1)
            thumb = None
            if src_path and os.path.isfile(src_path):
                try:
                    orig = self.thumb_cache.get_preview(src_path)
                    if rotate_cw:
                        orig = rotate_image_cw(orig, rotate_cw)
                    thumb = orig.resize((tw, th), Image.LANCZOS)
                    if rotate180:
                        thumb = thumb.rotate(180)
                    if abs(bright_pct) >= 0.5:
                        thumb = adjust_print_brightness_gamma(thumb, bright_pct)
                    if border_mm_prev > 0:
                        thumb = add_card_border(thumb, max(1, int(round(border_mm_prev * scale))), border_rgb)
                except Exception:
                    thumb = None
            if thumb:
                if r_mm_prev > 0 and not is_gutterfold:
                    thumb = whiten_card_corners(thumb, 0, thumb.width, thumb.height, r_mm_prev * scale, ss=2)
                page_img.paste(thumb, (rx1, ry1))
            else:
                fill_c = (242, 245, 250) if (is_gutterfold and not label_fallback) else (180, 210, 255)
                draw.rectangle([rx1, ry1, rx2, ry2], fill=fill_c, outline=(120, 160, 210))
                if label_fallback:
                    draw.text((rx1 + 4, ry1 + 4), label_fallback[:12], fill=(50, 50, 80))

        fold_lines_px: list[tuple[int, int, int, int]] = []

        for idx, kart_adi in enumerate(page_kartlar):
            c = idx % cols
            r = idx // cols
            if is_back and not is_gutterfold:
                c = cols - 1 - c
            ax = cx_off + c * (slot_w + gap)
            ay = cy_off + r * (slot_h + gap)
            card_rot = self.card_rotations.get(kart_adi, 0)

            if is_gutterfold:
                fx1, fy1 = round(ax * scale), round(ay * scale)
                fx2, fy2 = round((ax + kart_w_mm) * scale), round((ay + kart_h_mm) * scale)
                _paste_card_thumb(
                    self.file_index.get(kart_adi), fx1, fy1, fx2, fy2, label_fallback=kart_adi, rotate_cw=card_rot
                )

                back_path = self._get_back_for_card(kart_adi)
                if gf_dir == "vertical":
                    bx1, by1 = fx1, fy2
                    bx2, by2 = fx2, round((ay + slot_h) * scale)
                    _paste_card_thumb(back_path, bx1, by1, bx2, by2, rotate180=True)
                    fold_lines_px.append((fx1, fy2, fx2, fy2))
                else:
                    bx1, by1 = fx2, fy1
                    bx2, by2 = round((ax + slot_w) * scale), fy2
                    _paste_card_thumb(back_path, bx1, by1, bx2, by2, rotate180=False)
                    fold_lines_px.append((fx2, fy1, fx2, fy2))
            else:
                x1 = round(ax * scale)
                y1 = round(ay * scale)
                x2 = round((ax + kart_w_mm + (gap if gap * scale < 1.0 else 0)) * scale)
                y2 = round((ay + kart_h_mm + (gap if gap * scale < 1.0 else 0)) * scale)
                src_path = self._get_back_for_card(kart_adi) if is_back else self.file_index.get(kart_adi)
                _paste_card_thumb(
                    src_path,
                    x1,
                    y1,
                    x2,
                    y2,
                    label_fallback="" if is_back else kart_adi,
                    rotate_cw=0 if is_back else card_rot,
                )

        # Draw dashed cyan fold lines on Gutterfold preview
        for fx1, fy1, fx2, fy2 in fold_lines_px:
            if fx1 == fx2:
                y = fy1
                while y < fy2:
                    draw.line([(fx1, y), (fx1, min(fy2, y + 6))], fill=(40, 165, 220), width=1)
                    y += 10
            else:
                x = fx1
                while x < fx2:
                    draw.line([(x, fy1), (min(fx2, x + 6), fy1)], fill=(40, 165, 220), width=1)
                    x += 10

        cut_target = self.cut_line_target.get()
        show_cuts = self.draw_cut_lines.get() and (
            is_gutterfold
            or (is_back and cut_target in ("İkisi de", "Sadece Arka"))
            or (not is_back and cut_target in ("İkisi de", "Sadece Ön"))
        )
        if show_cuts:
            lc = theme.hex_to_rgb(self.cut_line_color.get())
            if self.cut_line_mode.get() == "Sadece Dış Köşeler":
                segs = compute_outer_corner_cut_segments(
                    cx_off,
                    cy_off,
                    self.page_width_mm,
                    self.page_height_mm,
                    gap,
                    cols,
                    slot_w,
                    slot_h,
                    actual_count=len(page_kartlar),
                    mirror=(is_back and not is_gutterfold),
                )
            else:
                segs = compute_full_grid_cut_segments(
                    cx_off,
                    cy_off,
                    self.page_width_mm,
                    self.page_height_mm,
                    gap,
                    rows,
                    cols,
                    slot_w,
                    slot_h,
                    actual_count=len(page_kartlar),
                    mirror=(is_back and not is_gutterfold),
                )
            for x1_mm, y1_mm, x2_mm, y2_mm in segs:
                draw.line(
                    [(round(x1_mm * scale), round(y1_mm * scale)), (round(x2_mm * scale), round(y2_mm * scale))],
                    fill=lc,
                    width=1,
                )

        return page_img

    def _show_preview(self) -> None:
        raw_text = self.text_input.get("1.0", tk.END).strip()
        if not raw_text:
            messagebox.showwarning("Uyarı", "Kart listesi boş.")
            return

        self._set_page_dimensions(self.page_size_name.get(), silent=True)
        kart_w_mm, kart_h_mm = self._get_card_mm()
        slot_w, slot_h = self._slot_size_mm()
        is_gf = self.layout_mode.get() == "gutterfold"
        gf_dir = self.gutterfold_dir.get()
        gap = self.gap_mm.get()
        margin = self.margin_mm.get()

        usable_w = self.page_width_mm - 2 * margin
        usable_h = self.page_height_mm - 2 * margin
        cols = max(1, int((usable_w + gap) / max(1.0, slot_w + gap)))
        rows = max(1, int((usable_h + gap) / max(1.0, slot_h + gap)))
        per_page = cols * rows

        kartlar = self.listeyi_parse_et(raw_text)
        total = len(kartlar)
        front_pages = max(1, math.ceil(total / per_page))
        has_back = bool(self.card_back_paths) and not is_gf
        total_pages = front_pages * 2 if has_back else front_pages

        max_h = int(self.root.winfo_screenheight() * 0.70)
        PREV_W = max(360, min(620, int(max_h * self.page_width_mm / self.page_height_mm)))
        scale = PREV_W / self.page_width_mm
        PREV_H = int(self.page_height_mm * scale)

        prev_win = tk.Toplevel(self.root)
        prev_win.title("PDF baskı önizleme")
        prev_win.configure(bg=theme.BG_MAIN)
        prev_win.resizable(True, True)
        prev_win.transient(self.root)

        head = tk.Frame(prev_win, bg=theme.BG_MAIN)
        head.pack(fill="x", padx=16, pady=(14, 2))
        chips = [
            "Gutterfold (Katla-Yapıştır)" if is_gf else "Çift Yüzlü",
            f"{cols} × {rows} düzen",
            f"{per_page} kart / sayfa",
            f"{total} kart",
        ]
        if self.bleed_mm.get() > 0:
            chips.append(f"Bleed {self.bleed_mm.get():.1f} mm ({self.bleed_mode.get()})")
        for txt in chips:
            tk.Label(
                head,
                text=txt,
                font=theme.FONT_SMALL,
                bg=theme.BG_SURFACE,
                fg=theme.FG_MUTED,
                padx=8,
                pady=3,
                highlightbackground=theme.BORDER_COLOR,
                highlightthickness=1,
            ).pack(side="left", padx=(0, 6))

        page_lbl = tk.Label(prev_win, text="", font=theme.FONT_TITLE, bg=theme.BG_MAIN, fg=theme.ACCENT_BLUE, pady=8)
        page_lbl.pack()

        desk = tk.Frame(prev_win, bg="#0F1014", highlightbackground=theme.BORDER_COLOR, highlightthickness=1)
        desk.pack(padx=16, pady=(0, 4), fill="both", expand=True)
        img_lbl = tk.Label(desk, bg="#0F1014", bd=0)
        img_lbl.pack(padx=20, pady=16)

        state = {"pg": 0}

        def show_page(pg: int):
            pg = max(0, min(total_pages - 1, pg))
            state["pg"] = pg
            front_idx = pg // 2 if has_back else pg
            is_back = (pg % 2 == 1) if has_back else False

            img = self._render_preview_page(
                front_idx,
                kartlar,
                cols,
                rows,
                per_page,
                kart_w_mm,
                kart_h_mm,
                gap,
                PREV_W,
                PREV_H,
                scale,
                is_back=is_back,
                is_gutterfold=is_gf,
                gf_dir=gf_dir,
            )
            photo = ImageTk.PhotoImage(img)
            img_lbl.config(image=photo)
            img_lbl.image = photo  # type: ignore[attr-defined]
            if is_gf:
                page_lbl.config(text=f"Sayfa {pg + 1} / {total_pages}   •   Gutterfold (Ön + Arka Katlama)")
            else:
                page_lbl.config(
                    text=f"Sayfa {pg + 1} / {total_pages}   •   {'Arka yüz' if is_back else 'Ön yüz'} #{front_idx + 1}"
                )
            btn_prev.config(state="normal" if pg > 0 else "disabled")
            btn_next.config(state="normal" if pg < total_pages - 1 else "disabled")

        nav_frame = tk.Frame(prev_win, bg=theme.BG_MAIN)
        nav_frame.pack(pady=(8, 14))
        btn_prev = make_btn(nav_frame, "◀  Önceki", lambda: show_page(state["pg"] - 1), width=12, pady=7)
        btn_prev.pack(side="left", padx=6)
        make_btn(nav_frame, "Kapat", prev_win.destroy, kind="danger", width=10, pady=7).pack(side="left", padx=6)
        btn_next = make_btn(nav_frame, "Sonraki  ▶", lambda: show_page(state["pg"] + 1), width=12, pady=7)
        btn_next.pack(side="left", padx=6)

        prev_win.bind("<Left>", lambda e: show_page(state["pg"] - 1))
        prev_win.bind("<Right>", lambda e: show_page(state["pg"] + 1))
        prev_win.bind("<Escape>", lambda e: prev_win.destroy())

        show_page(0)
        prev_win.update_idletasks()
        w, h = prev_win.winfo_reqwidth(), prev_win.winfo_reqheight()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - w) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - h) // 2
        prev_win.geometry(f"+{max(0, x)}+{max(0, y)}")
        theme.apply_dark_titlebar(prev_win)
        prev_win.focus_set()

    # ══════════════════════════════════════════════════════════════════════
    #  Deduplicated, High-Speed PDF Export
    # ══════════════════════════════════════════════════════════════════════
    def baslat_thread(self) -> None:
        raw_text = self.text_input.get("1.0", tk.END).strip()
        if not raw_text:
            messagebox.showwarning("Eksik", "Kart listesini doldurun.")
            return
        if not self.images_path:
            messagebox.showwarning("Eksik", "En az bir klasör taratın.")
            return
        if not self.output_path.get():
            messagebox.showwarning("Eksik", "Kayıt yeri seçin.")
            return

        self.btn_baslat.config(state="disabled", text="İşleniyor...")
        self._set_progress(0, 100)
        self._clear_log()
        threading.Thread(target=self.pdf_olustur_islem, args=(raw_text,), daemon=True).start()

    def _draw_corner_cut_marks(
        self, pdf, offset_x, offset_y, mark_len=3.0, actual_count=None, cols=1, kart_w=None, kart_h=None, gap=0, mirror=False
    ) -> None:
        if not self.draw_cut_lines.get() or not actual_count:
            return
        r, g, b = theme.hex_to_rgb(self.cut_line_color.get())
        pdf.set_draw_color(r=r, g=g, b=b)
        pdf.set_line_width(0.1)

        segs = compute_outer_corner_cut_segments(
            offset_x,
            offset_y,
            self.page_width_mm,
            self.page_height_mm,
            gap,
            cols,
            kart_w,
            kart_h,
            actual_count=actual_count,
            mirror=mirror,
            mark_len_mm=mark_len,
        )
        for x1, y1, x2, y2 in segs:
            pdf.line(x1, y1, x2, y2)
        pdf.set_draw_color(r=0, g=0, b=0)

    def _draw_cut_lines(
        self, pdf, offset_x, offset_y, total_w, total_h, gap, rows, cols, kart_w, kart_h, actual_count=None, mirror=False
    ) -> None:
        if not self.draw_cut_lines.get():
            return
        if self.cut_line_mode.get() == "Sadece Dış Köşeler":
            self._draw_corner_cut_marks(
                pdf, offset_x, offset_y, actual_count=actual_count, cols=cols, kart_w=kart_w, kart_h=kart_h, gap=gap, mirror=mirror
            )
            return
        r, g, b = theme.hex_to_rgb(self.cut_line_color.get())
        pdf.set_draw_color(r=r, g=g, b=b)
        pdf.set_line_width(0.1)
        segs = compute_full_grid_cut_segments(
            offset_x,
            offset_y,
            self.page_width_mm,
            self.page_height_mm,
            gap,
            rows,
            cols,
            kart_w,
            kart_h,
            actual_count=actual_count,
            mirror=mirror,
        )
        for x1, y1, x2, y2 in segs:
            pdf.line(x1, y1, x2, y2)
        pdf.set_draw_color(r=0, g=0, b=0)

    def pdf_olustur_islem(self, raw_text: str) -> None:
        output_file = self.output_path.get()
        dpi = self.selected_dpi.get()
        gap = self.gap_mm.get()
        margin = self.margin_mm.get()
        bleed = self.bleed_mm.get()
        bleed_mode = self.bleed_mode.get()
        is_gf = self.layout_mode.get() == "gutterfold"
        gf_dir = self.gutterfold_dir.get()
        kartlar = self.listeyi_parse_et(raw_text)
        has_backs = bool(self.card_back_paths) and not is_gf

        output_dir = os.path.dirname(os.path.abspath(output_file)) or os.getcwd()
        os.makedirs(output_dir, exist_ok=True)

        with tempfile.TemporaryDirectory(prefix="pnp_proxy_") as tmp_dir:
            front_tmp_cache: dict[str, str] = {}
            back_tmp_cache: dict[str, Optional[str]] = {}
            back_off_x = float(self.back_offset_x_mm.get())
            back_off_y = float(self.back_offset_y_mm.get())

            # Snapshot all Tk variable values cleanly BEFORE entering worker threads (Tcl is single-threaded)
            w_px, h_px = self._get_card_px()
            bleed_px = self._get_bleed_px()
            try:
                r_mm = float(self.corner_radius_mm.get())
            except Exception:
                r_mm = 0.0
            radius_px = (r_mm / 25.4 * dpi) if r_mm > 0 else 0.0
            try:
                border_px = int(round(float(self.border_mm.get()) / 25.4 * dpi))
            except Exception:
                border_px = 0
            border_rgb = theme.hex_to_rgb(self.border_color.get())
            try:
                bright_pct = float(self.print_brightness_pct.get())
            except Exception:
                bright_pct = 0.0
            file_index_snap = dict(self.file_index)
            back_map_snap = {k: self._get_back_for_card(k) for k in set(kartlar)}
            rotations_snap = dict(self.card_rotations)

            def _load_face_base(src_path: str, rotate_cw: int = 0) -> Image.Image:
                with Image.open(src_path) as raw:
                    im = raw.convert("RGB")
                    if rotate_cw:
                        im = rotate_image_cw(im, rotate_cw)
                    im = im.resize((w_px, h_px), Image.LANCZOS)
                if abs(bright_pct) >= 0.5:
                    im = adjust_print_brightness_gamma(im, bright_pct)
                if border_px > 0:
                    im = add_card_border(im, border_px, border_rgb)
                return im

            def _process_image_pure(src_path: str, rotate_cw: int = 0) -> Image.Image:
                im = _load_face_base(src_path, rotate_cw=rotate_cw)
                im = add_bleed(im, bleed_px, mode=bleed_mode)
                if radius_px > 0:
                    im = whiten_card_corners(im, bleed_px, w_px, h_px, radius_px, ss=2)
                return im

            def build_front_tmp(idx_key: int, kart_adi: str) -> tuple[str, str, Optional[str]]:
                target_path = file_index_snap.get(kart_adi)
                rot_deg = rotations_snap.get(kart_adi, 0)
                missing_note: Optional[str] = None
                img: Optional[Image.Image] = None

                if is_gf:
                    # Gutterfold: join Front + Back first, then apply outer bleed ONLY around pair perimeter
                    front_im: Optional[Image.Image] = None
                    if target_path and os.path.isfile(target_path):
                        try:
                            front_im = _load_face_base(target_path, rotate_cw=rot_deg)
                        except Exception as e:
                            missing_note = f"HATA: {kart_adi} yüklenemedi: {e}"
                    if front_im is None:
                        front_im = Image.new("RGB", (w_px, h_px), (220, 50, 50))
                        ImageDraw.Draw(front_im).text((20, 20), f"YOK:\n{kart_adi}", fill=(255, 255, 255))
                        if missing_note is None:
                            missing_note = f"  EKSİK: {kart_adi}"

                    b_path = back_map_snap.get(kart_adi)
                    if b_path and os.path.isfile(b_path):
                        try:
                            back_im = _load_face_base(b_path)
                        except Exception:
                            back_im = Image.new("RGB", (w_px, h_px), (255, 255, 255))
                    else:
                        back_im = Image.new("RGB", (w_px, h_px), (255, 255, 255))

                    if gf_dir == "vertical":
                        back_im = back_im.rotate(180)
                        pair = Image.new("RGB", (w_px, h_px * 2), (255, 255, 255))
                        pair.paste(front_im, (0, 0))
                        pair.paste(back_im, (0, h_px))
                    else:
                        pair = Image.new("RGB", (w_px * 2, h_px), (255, 255, 255))
                        pair.paste(front_im, (0, 0))
                        pair.paste(back_im, (w_px, 0))

                    img = add_bleed(pair, bleed_px, mode=bleed_mode)
                else:
                    if target_path and os.path.isfile(target_path):
                        try:
                            img = _process_image_pure(target_path, rotate_cw=rot_deg)
                        except Exception as e:
                            missing_note = f"HATA: {kart_adi} yüklenemedi: {e}"
                    if img is None:
                        img = Image.new("RGB", (w_px + 2 * bleed_px, h_px + 2 * bleed_px), (220, 50, 50))
                        draw = ImageDraw.Draw(img)
                        draw.text((20 + bleed_px, 20 + bleed_px), f"YOK:\n{kart_adi}", fill=(255, 255, 255))
                        if missing_note is None:
                            missing_note = f"  EKSİK: {kart_adi}"

                tmp = os.path.join(tmp_dir, f"f_{idx_key}.jpg")
                img.save(tmp, dpi=(dpi, dpi), quality=92)
                return kart_adi, tmp, missing_note

            def get_back_tmp(back_path: str) -> Optional[str]:
                if back_path in back_tmp_cache:
                    return back_tmp_cache[back_path]
                try:
                    img = _process_image_pure(back_path)
                except Exception as e:
                    self.log_yaz(f"HATA: Arka yüz yüklenemedi: {e}")
                    back_tmp_cache[back_path] = None
                    return None
                tmp = os.path.join(tmp_dir, f"b_{len(back_tmp_cache)}.jpg")
                img.save(tmp, dpi=(dpi, dpi), quality=92)
                back_tmp_cache[back_path] = tmp
                return tmp

            try:
                self.log_yaz("─── PDF Oluşturma Başladı ───")
                self._set_page_dimensions(self.page_size_name.get(), silent=True)
                kart_w_mm, kart_h_mm = self._get_card_mm()
                slot_w, slot_h = self._slot_size_mm()
                mode_lbl = f"Gutterfold ({'Yatay' if gf_dir == 'horizontal' else 'Dikey'})" if is_gf else "Çift Yüzlü"
                self.log_yaz(f"Mod: {mode_lbl}  |  Kart: {kart_w_mm:.2f}×{kart_h_mm:.2f} mm  |  DPI: {dpi}")
                if bleed > 0:
                    self.log_yaz(f"Bleed: {bleed:.1f} mm ({'Ayna' if bleed_mode == 'mirror' else 'Kenar Uzat'})")
                if abs(bright_pct) >= 0.5:
                    self.log_yaz(f"Baskı parlaklık telafisi: {bright_pct:+.0f}%")
                if has_backs and (abs(back_off_x) > 1e-4 or abs(back_off_y) > 1e-4):
                    self.log_yaz(f"Duplex arka yüz telafisi: X={back_off_x:+.2f} mm, Y={back_off_y:+.2f} mm")

                if not kartlar:
                    self.log_yaz("HATA: Kart listesi boş.")
                    self.islem_bitir(False)
                    return

                unique_cards = list(dict.fromkeys(kartlar))
                self.log_yaz(
                    f"Toplam {len(kartlar)} kart ({len(unique_cards)} benzersiz görsel — paralel önbellekli işleme)."
                )

                usable_w = self.page_width_mm - 2 * margin
                usable_h = self.page_height_mm - 2 * margin
                max_cols = max(1, int((usable_w + gap) / max(1.0, slot_w + gap)))
                max_rows = max(1, int((usable_h + gap) / max(1.0, slot_h + gap)))
                per_page = max_cols * max_rows
                self.log_yaz(f"Düzen: {max_cols} sütun × {max_rows} satır = {per_page} kart/sayfa")

                pages = [kartlar[i : i + per_page] for i in range(0, len(kartlar), per_page)]
                pdf = create_pdf(
                    self.page_width_mm,
                    self.page_height_mm,
                    self.pdf_format_name,
                    self.pdf_orientation_char,
                )

                toplam_sayfa = len(pages) * (2 if has_backs else 1)
                total_steps = len(unique_cards) + toplam_sayfa + 1
                step = 0

                workers = min(6, max(1, os.cpu_count() or 2), max(1, len(unique_cards)))
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = [pool.submit(build_front_tmp, i, name) for i, name in enumerate(unique_cards)]
                    for fut in as_completed(futures):
                        k_name, tmp_path, note = fut.result()
                        if note:
                            self.log_yaz(note)
                        front_tmp_cache[k_name] = tmp_path
                        step += 1
                        self._set_progress(step, total_steps)

                sayfa_no = 0
                for pg_idx, page in enumerate(pages, start=1):
                    n = len(page)
                    total_w = max_cols * slot_w + (max_cols - 1) * gap
                    total_h = max_rows * slot_h + (max_rows - 1) * gap
                    off_x = max(margin, (self.page_width_mm - total_w) / 2)
                    off_y = max(margin, (self.page_height_mm - total_h) / 2)

                    sayfa_no += 1
                    lbl_pg = "Gutterfold" if is_gf else "Ön yüzler"
                    self.log_yaz(f"Sayfa {sayfa_no}/{toplam_sayfa}: {lbl_pg} (blok {pg_idx})...")
                    pdf.add_page()
                    for idx, kart_adi in enumerate(page):
                        c, r = idx % max_cols, idx // max_cols
                        x = off_x + c * (slot_w + gap) - bleed
                        y = off_y + r * (slot_h + gap) - bleed
                        pdf.image(front_tmp_cache[kart_adi], x=x, y=y, w=slot_w + 2 * bleed, h=slot_h + 2 * bleed)

                    if is_gf:
                        # Crisp dashed cyan fold lines down the center of every Gutterfold pair
                        pdf.set_draw_color(40, 155, 215)
                        pdf.set_line_width(0.18)
                        set_pdf_dashed(pdf, dash=2.2, gap=1.6)
                        for idx in range(n):
                            c, r = idx % max_cols, idx // max_cols
                            ax = off_x + c * (slot_w + gap)
                            ay = off_y + r * (slot_h + gap)
                            if gf_dir == "vertical":
                                fy = ay + kart_h_mm
                                pdf.line(max(0.0, ax - 8.0), fy, min(self.page_width_mm, ax + slot_w + 8.0), fy)
                            else:
                                fx = ax + kart_w_mm
                                pdf.line(fx, max(0.0, ay - 8.0), fx, min(self.page_height_mm, ay + slot_h + 8.0))
                        set_pdf_solid(pdf)
                        pdf.set_draw_color(0, 0, 0)

                        if self.draw_cut_lines.get():
                            self._draw_cut_lines(
                                pdf, off_x, off_y, total_w, total_h, gap, max_rows, max_cols, slot_w, slot_h, actual_count=n
                            )
                    elif self.cut_line_target.get() in ("İkisi de", "Sadece Ön"):
                        self._draw_cut_lines(
                            pdf, off_x, off_y, total_w, total_h, gap, max_rows, max_cols, kart_w_mm, kart_h_mm, actual_count=n
                        )
                    step += 1
                    self._set_progress(step, total_steps)

                    if has_backs:
                        sayfa_no += 1
                        self.log_yaz(f"Sayfa {sayfa_no}/{toplam_sayfa}: Arka yüzler (blok {pg_idx})...")
                        pdf.add_page()
                        b_off_x = off_x + back_off_x
                        b_off_y = off_y + back_off_y
                        for idx, kart_adi in enumerate(page):
                            back_path = self._get_back_for_card(kart_adi)
                            tmp_back = get_back_tmp(back_path) if back_path else None
                            if not tmp_back:
                                continue
                            c, r = idx % max_cols, idx // max_cols
                            c_mirror = max_cols - 1 - c
                            x = b_off_x + c_mirror * (kart_w_mm + gap) - bleed
                            y = b_off_y + r * (kart_h_mm + gap) - bleed
                            pdf.image(tmp_back, x=x, y=y, w=kart_w_mm + 2 * bleed, h=kart_h_mm + 2 * bleed)
                        if self.cut_line_target.get() in ("İkisi de", "Sadece Arka"):
                            self._draw_cut_lines(
                                pdf, b_off_x, b_off_y, total_w, total_h, gap, max_rows, max_cols, kart_w_mm, kart_h_mm, actual_count=n, mirror=True
                            )
                        step += 1
                        self._set_progress(step, total_steps)

                self.log_yaz("PDF kaydediliyor...")
                pdf.output(output_file)
                self._set_progress(total_steps, total_steps)
                self.log_yaz(f"✓ BAŞARILI: {output_file}")
                self.islem_bitir(True, output_file)
            except Exception as e:
                self.log_yaz(f"HATA: {e}")
                self.islem_bitir(False)

    def islem_bitir(self, basari: bool, output_file: Optional[str] = None) -> None:
        def _ui():
            self.btn_baslat.config(state="normal", text="PDF oluştur")
            if basari:
                if output_file and os.path.isfile(output_file):
                    if messagebox.askyesno(
                        "Başarılı", f"PDF başarıyla oluşturuldu!\n{output_file}\n\nPDF dosyasını şimdi açmak ister misiniz?"
                    ):
                        try:
                            os.startfile(output_file)
                        except Exception:
                            pass
                else:
                    messagebox.showinfo("Başarılı", "PDF başarıyla oluşturuldu!")
            else:
                messagebox.showerror("Hata", "Hata oluştu — logları inceleyin.")
                self._set_progress(0, 100)

        self.after(0, _ui)
