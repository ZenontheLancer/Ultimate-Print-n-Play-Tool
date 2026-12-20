"""Module 2: Interactive Box Designer view (Card Box & Box with Lid).

Features:
- Real-time parametric die-lines with instant hover/focus dimension arrow highlights (<1ms vector overlay)
- Card Stack Thickness Calculator with standard tabletop card presets & sleeve toggle
- Click-to-select any box face directly on the template canvas
- Per-face artwork (Cover/Contain/Stretch, rotation, fold-up auto-alignment, zoom & pan) + spine text + colors
- Fold-up direction indicators ("ÜST ↑") so artwork/text never prints upside down
- Paper boundary preview + Multi-page Poster Tiling grid preview (with overlap & registration marks)
- Export to high-DPI PDF, layered mm-scale vector SVG, high-DPI PNG, and JSON project save/load
"""

from __future__ import annotations

import json
import math
import os
import threading
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk
from typing import Optional

from PIL import Image, ImageTk

from core import theme
from core.i18n import tr
from core.image_utils import ThumbnailCache
from core.pdf_utils import SAYFA_BOYUTLARI, resolve_page_size
from core.widgets import (
    Segmented,
    Switch,
    make_btn,
    make_card_section,
    make_field_label,
    make_row,
    make_scrollable_frame,
    number_stepper,
    style_entry,
)
from engine.box_3d_preview import (
    build_box_3d_quads,
    build_face_texture_map,
    render_box_3d_image,
)
from engine.box_exporter import (
    BoxExportConfig,
    FaceStyle,
    calculate_tiling,
    export_box_pdf,
    export_box_png,
    export_box_svg,
    render_net_raster,
)
from engine.box_geometry import (
    CARD_SIZE_PRESETS,
    PAPER_GSM_THICKNESS_MM,
    BoxFace,
    BoxNet,
    build_box_with_lid_nets,
    build_card_box_net,
    build_deck_divider_net,
    build_slipcase_net,
    build_token_tray_net,
    calculate_deck_box_dims,
    calculate_foamcore_insert,
    point_in_polygon,
)


class BoxDesignerView(tk.Frame):
    """Interactive Print & Play Box Designer workbench."""

    def __init__(self, parent: tk.Misc, app_shell=None):
        super().__init__(parent, bg=theme.BG_MAIN)
        self.app_shell = app_shell
        self.root = self.winfo_toplevel()

        # ── State ────────────────────────────────────────────────────────────
        self.box_type = tk.StringVar(value="card_box")      # 'card_box' | 'lid_box'
        self.lid_view_mode = tk.StringVar(value="both")     # 'lid' | 'base' | 'both'

        # Card Box dimensions (mm)
        self.cb_w = tk.DoubleVar(value=66.0)
        self.cb_h = tk.DoubleVar(value=91.5)
        self.cb_d = tk.DoubleVar(value=22.0)
        self.cb_thickness = tk.DoubleVar(value=0.3)
        self.cb_glue = tk.DoubleVar(value=12.0)
        self.cb_tuck = tk.DoubleVar(value=16.0)
        self.cb_notch = tk.DoubleVar(value=9.0)
        self.cb_both_ends = tk.BooleanVar(value=False)

        # Card Stack Calculator vars
        self.calc_preset = tk.StringVar(value="Standart TCG (MTG / Pokémon)")
        self.calc_count = tk.IntVar(value=60)
        self.calc_gsm = tk.StringVar(value="300 gsm (~0.34 mm)")
        self.calc_sleeved = tk.BooleanVar(value=False)

        # Box with Lid dimensions (mm)
        self.lb_w = tk.DoubleVar(value=100.0)
        self.lb_l = tk.DoubleVar(value=140.0)
        self.lb_base_h = tk.DoubleVar(value=34.0)
        self.lb_lid_h = tk.DoubleVar(value=26.0)
        self.lb_clearance = tk.DoubleVar(value=1.5)
        self.lb_thickness = tk.DoubleVar(value=0.4)

        # Slipcase, Token Tray & Deck Divider dimensions (Faz 3)
        self.sc_w = tk.DoubleVar(value=68.0)
        self.sc_h = tk.DoubleVar(value=94.0)
        self.sc_d = tk.DoubleVar(value=24.0)
        self.sc_glue = tk.DoubleVar(value=12.0)
        self.sc_notch = tk.DoubleVar(value=10.0)
        self.sc_closed_bot = tk.BooleanVar(value=True)

        self.tr_w = tk.DoubleVar(value=85.0)
        self.tr_l = tk.DoubleVar(value=85.0)
        self.tr_h = tk.DoubleVar(value=22.0)

        self.dv_w = tk.DoubleVar(value=66.0)
        self.dv_h = tk.DoubleVar(value=91.5)
        self.dv_tab_w = tk.DoubleVar(value=26.0)
        self.dv_tab_h = tk.DoubleVar(value=10.0)
        self.dv_tab_pos = tk.StringVar(value="left")

        # Foamcore Insert Calculator state
        self.fc_w = tk.DoubleVar(value=100.0)
        self.fc_l = tk.DoubleVar(value=140.0)
        self.fc_h = tk.DoubleVar(value=34.0)
        self.fc_t = tk.DoubleVar(value=3.0)
        self.fc_cols = tk.IntVar(value=2)
        self.fc_rows = tk.IntVar(value=2)
        self.fc_bottom = tk.BooleanVar(value=True)

        # Interactive 3D Preview state
        self.preview_mode = tk.StringVar(value="2d")       # '2d' | '3d'
        self._yaw_3d: float = -34.0
        self._pitch_3d: float = 22.0
        self._zoom_3d: float = 1.0
        self.lid_open_3d = tk.DoubleVar(value=0.0)
        self._drag_3d_last: Optional[tuple[int, int]] = None
        self._tex_3d_cache: dict[str, Image.Image] = {}
        self._tex_3d_dirty: bool = True
        self._photo_3d: Optional[ImageTk.PhotoImage] = None

        # Paper & Export settings
        self.page_size_name = tk.StringVar(value="A4 Yatay")
        self.custom_page_w = tk.DoubleVar(value=297.0)
        self.custom_page_h = tk.DoubleVar(value=210.0)
        self.export_dpi = tk.IntVar(value=300)
        self.bleed_mm = tk.DoubleVar(value=2.0)
        self.margin_mm = tk.DoubleVar(value=8.0)
        self.poster_tiling = tk.BooleanVar(value=True)
        self.tile_overlap_mm = tk.DoubleVar(value=10.0)

        self.global_bg_color = tk.StringVar(value="#FFFFFF")
        self.cut_line_color = tk.StringVar(value="#000000")
        self.fold_line_color = tk.StringVar(value="#2B8CBE")
        self.draw_cut_lines = tk.BooleanVar(value=True)
        self.draw_fold_lines = tk.BooleanVar(value=True)
        self.show_fold_arrows = tk.BooleanVar(value=True)

        # Face Styles (face_id -> FaceStyle)
        self.face_styles: dict[str, FaceStyle] = {}
        self.selected_face_id: Optional[str] = "front"
        self.hovered_face_id: Optional[str] = None
        self.hovered_upload_face_id: Optional[str] = None
        self.active_dim_key: Optional[str] = None
        self._upload_btn_rects: list[tuple[str, float, float, float, float]] = []

        # Per-face editor bound variables
        self.face_select_var = tk.StringVar(value="")
        self.face_img_lbl_var = tk.StringVar(value=tr("Görsel seçilmedi"))
        self.face_fit_var = tk.StringVar(value="cover")
        self.face_rot_var = tk.IntVar(value=0)
        self.face_auto_align_var = tk.BooleanVar(value=True)
        self.face_zoom_var = tk.DoubleVar(value=1.0)
        self.face_pan_x_var = tk.DoubleVar(value=0.0)
        self.face_pan_y_var = tk.DoubleVar(value=0.0)
        self.face_bg_var = tk.StringVar(value="")
        self.face_text_var = tk.StringVar(value="")
        self.face_text_size_var = tk.DoubleVar(value=14.0)
        self.face_text_color_var = tk.StringVar(value="#FFFFFF")
        self.face_text_bold_var = tk.BooleanVar(value=True)
        self._syncing_face_ui = False

        # Canvas viewport transform (screen coords = offset + mm * scale)
        self._zoom_factor: float = 1.0
        self._auto_fit: bool = True
        self._pan_px_x: float = 0.0
        self._pan_px_y: float = 0.0
        self._drag_last: Optional[tuple[int, int]] = None
        self._pan_throttle_after: Optional[str] = None

        # Cached geometry & preview artwork
        self._current_nets: list[BoxNet] = []
        # Rendered layout placements: list of (net, origin_x_mm, origin_y_mm)
        self._net_placements: list[tuple[BoxNet, float, float]] = []
        self._world_w_mm: float = 200.0
        self._world_h_mm: float = 160.0
        self._px_per_mm: float = 2.0
        self._origin_px_x: float = 20.0
        self._origin_px_y: float = 20.0

        self._art_cache = ThumbnailCache(max_items=64, max_dim=700)
        self._canvas_photos: list[ImageTk.PhotoImage] = []
        self._redraw_after: Optional[str] = None
        self._face_label_to_id: dict[str, str] = {}
        self._face_id_to_label: dict[str, str] = {}

        # ── Build UI & Initial Render ────────────────────────────────────────
        self._setup_ui()
        self._bind_traces()
        self._rebuild_geometry_and_redraw(fit=True)

    # ══════════════════════════════════════════════════════════════════════
    #  Cross-Module Handoff (from Proxy Card Maker)
    # ══════════════════════════════════════════════════════════════════════
    def apply_deck_handoff(self, card_w_mm: float, card_h_mm: float, card_count: int) -> None:
        """Pre-size Card Box for a deck coming from Proxy Maker."""
        self.box_type.set("card_box")
        self._toggle_box_type_panels()
        self.calc_count.set(max(1, min(400, int(card_count))))
        w, h, d = calculate_deck_box_dims(
            card_w_mm, card_h_mm, card_count, self.calc_gsm.get(), self.calc_sleeved.get()
        )
        self.cb_w.set(w)
        self.cb_h.set(h)
        self.cb_d.set(d)
        self._auto_fit = True
        self._rebuild_geometry_and_redraw(fit=True)
        self._set_status(
            f"Proxy destesi aktarıldı: {card_count} kart ({card_w_mm:.1f}×{card_h_mm:.1f} mm) → Kutu {w}×{h}×{d} mm"
        )

    # ══════════════════════════════════════════════════════════════════════
    #  UI Construction
    # ══════════════════════════════════════════════════════════════════════
    def _setup_ui(self) -> None:
        self.paned = tk.PanedWindow(
            self, orient=tk.HORIZONTAL, bg=theme.BG_MAIN, bd=0, sashwidth=10, sashpad=0, sashrelief="flat"
        )
        self.paned.pack(fill="both", expand=True, padx=12, pady=12)

        # ── Left Control Panel ───────────────────────────────────────────────
        self.left_frame = tk.Frame(self.paned, bg=theme.BG_MAIN)
        self.paned.add(self.left_frame, minsize=430, width=475)

        # Top fit/size summary banner
        summary = tk.Frame(
            self.left_frame,
            bg=theme.BG_SURFACE,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
            padx=12,
            pady=8,
        )
        summary.pack(side="top", fill="x", pady=(0, 8))
        top_sum_row = tk.Frame(summary, bg=theme.BG_SURFACE)
        top_sum_row.pack(fill="x")
        self.lbl_net_dims = tk.Label(
            top_sum_row, text="Şablon: –", font=theme.FONT_BOLD, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY
        )
        self.lbl_net_dims.pack(side="left")
        self.lbl_fit_badge = tk.Label(
            top_sum_row,
            text="✓ Sığıyor",
            font=theme.FONT_SMALL,
            bg=theme.SUCCESS_SOFT,
            fg=theme.SUCCESS_GREEN,
            padx=8,
            pady=2,
        )
        self.lbl_fit_badge.pack(side="right")
        self.lbl_paper_info = tk.Label(
            summary,
            text="Kağıt: A4 Yatay (297 × 210 mm)",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
        )
        self.lbl_paper_info.pack(anchor="w", pady=(3, 0))

        # Bottom Export Dock (always visible)
        bottom_dock = tk.Frame(
            self.left_frame,
            bg=theme.BG_SURFACE,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
        )
        bottom_dock.pack(side="bottom", fill="x", pady=(8, 0))
        dock = tk.Frame(bottom_dock, bg=theme.BG_SURFACE, padx=12, pady=10)
        dock.pack(fill="x")

        r1 = tk.Frame(dock, bg=theme.BG_SURFACE)
        r1.pack(fill="x")
        self.btn_export_pdf = make_btn(
            r1, "PDF olarak kaydet", self._export_pdf_thread, kind="primary", font=theme.FONT_CTA, pady=8, radius=8
        )
        self.btn_export_pdf.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.btn_export_svg = make_btn(
            r1, "SVG", self._export_svg, kind="secondary", font=theme.FONT_BOLD, width=7, pady=8, radius=8
        )
        self.btn_export_svg.pack(side="left", padx=(0, 6))
        self.btn_export_png = make_btn(
            r1, "PNG", self._export_png_thread, kind="warn", font=theme.FONT_BOLD, width=7, pady=8, radius=8
        )
        self.btn_export_png.pack(side="left")

        self.progress = ttk.Progressbar(dock, mode="determinate", style="Studio.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(8, 4))
        self.lbl_status = tk.Label(
            dock,
            text="Hazır — ölçü kutularının üzerine gelerek şablonda neresi olduğunu görebilirsin.",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            anchor="w",
        )
        self.lbl_status.pack(fill="x")

        # Notebook (4 scrollable tabs)
        self.notebook = ttk.Notebook(self.left_frame)
        self.notebook.pack(side="top", fill="both", expand=True)

        o_dim, self.dim_canvas, tab_dim = make_scrollable_frame(self.notebook, bg=theme.BG_PANEL)
        self.notebook.add(o_dim, text="Ölçü & Şablon")

        o_face, self.face_canvas, tab_face = make_scrollable_frame(self.notebook, bg=theme.BG_PANEL)
        self.notebook.add(o_face, text="Yüzey & Tasarım")

        o_paper, self.paper_canvas, tab_paper = make_scrollable_frame(self.notebook, bg=theme.BG_PANEL)
        self.notebook.add(o_paper, text="Kağıt & Çıktı")

        o_fc, self.fc_canvas, tab_fc = make_scrollable_frame(self.notebook, bg=theme.BG_PANEL)
        self.notebook.add(o_fc, text="Foamcore")

        self._build_tab_dimensions(tab_dim)
        self._build_tab_face_design(tab_face)
        self._build_tab_paper_export(tab_paper)
        self._build_tab_foamcore(tab_fc)

        # ── Right Panel: Interactive Die-Line Preview Canvas ─────────────────
        self.right_frame = tk.Frame(
            self.paned, bg=theme.BG_PANEL, highlightbackground=theme.BORDER_COLOR, highlightthickness=1
        )
        self.paned.add(self.right_frame, minsize=460)

        # Workbench toolbar
        wb_bar = tk.Frame(self.right_frame, bg=theme.BG_PANEL, padx=14, pady=9)
        wb_bar.pack(fill="x")

        tk.Label(
            wb_bar, text="Canlı Şablon Önizleme", font=theme.FONT_H2, bg=theme.BG_PANEL, fg=theme.FG_PRIMARY
        ).pack(side="left")

        # Legend chips
        legend = tk.Frame(wb_bar, bg=theme.BG_PANEL)
        legend.pack(side="left", padx=(16, 0))
        for sym, txt, col in (
            ("━", "Kesim", theme.DIE_CUT_COLOR),
            ("╌", "Katlama", theme.DIE_FOLD_COLOR),
            ("▭", "Kağıt", theme.DIE_PAGE_COLOR),
        ):
            tk.Label(legend, text=f"{sym} {txt}", font=theme.FONT_SMALL, bg=theme.BG_PANEL, fg=col).pack(
                side="left", padx=6
            )

        # Mode switcher (2D Die-Line vs 3D Folded) + Zoom controls
        zoom_bar = tk.Frame(wb_bar, bg=theme.BG_PANEL)
        zoom_bar.pack(side="right")
        Segmented(
            zoom_bar,
            [("2D Şablon", "2d"), ("3D Katlanmış", "3d")],
            self.preview_mode,
            command=self._on_preview_mode_changed,
            height=28,
        ).pack(side="left", padx=(0, 10))
        make_btn(zoom_bar, "−", lambda: self._step_zoom(0.85), pady=3, padx=9).pack(side="left", padx=2)
        self.lbl_zoom = tk.Label(
            zoom_bar, text="Sığdır", font=theme.FONT_SMALL, bg=theme.BG_INPUT, fg=theme.ACCENT_BLUE, width=7, pady=3
        )
        self.lbl_zoom.pack(side="left", padx=2)
        make_btn(zoom_bar, "+", lambda: self._step_zoom(1.18), pady=3, padx=9).pack(side="left", padx=2)
        make_btn(zoom_bar, "Sığdır", self._reset_view, kind="ghost", font=theme.FONT_SMALL, pady=3, padx=9).pack(
            side="left", padx=(6, 0)
        )

        self.wb_sep = tk.Frame(self.right_frame, bg=theme.BORDER_COLOR, height=1)
        self.wb_sep.pack(fill="x")

        # Contextual 3D Orbit Toolbar (shown only in 3D mode)
        self.bar_3d = tk.Frame(self.right_frame, bg=theme.BG_SURFACE, padx=12, pady=6)
        tk.Label(self.bar_3d, text="Kamera:", font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED).pack(
            side="left", padx=(0, 6)
        )
        for lbl_v, yw, pt in (
            ("İzometrik", -34.0, 22.0),
            ("Ön", 0.0, 6.0),
            ("Arka", 180.0, 6.0),
            ("Sırt", -90.0, 8.0),
            ("Üst", -25.0, 62.0),
        ):
            make_btn(
                self.bar_3d,
                lbl_v,
                lambda yy=yw, pp=pt: self._set_3d_camera(yy, pp),
                kind="ghost",
                font=theme.FONT_SMALL,
                pady=2,
                padx=8,
            ).pack(side="left", padx=2)

        tk.Label(
            self.bar_3d, text="Kapağı Arala:", font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED
        ).pack(side="left", padx=(14, 4))
        s_lid = tk.Scale(
            self.bar_3d,
            from_=0.0,
            to=1.0,
            resolution=0.05,
            orient="horizontal",
            variable=self.lid_open_3d,
            command=lambda _v: self._render_3d_canvas(),
            showvalue=False,
            length=110,
            bg=theme.BG_SURFACE,
            fg=theme.ACCENT_BLUE,
            troughcolor=theme.BG_INPUT,
            highlightthickness=0,
            bd=0,
        )
        s_lid.pack(side="left")

        # Interactive Canvas
        self.cv = tk.Canvas(
            self.right_frame, bg=theme.BG_CANVAS, highlightthickness=0, bd=0, cursor="crosshair"
        )
        self.cv.pack(fill="both", expand=True)

        # Bottom hint bar under canvas
        hint_bar = tk.Frame(self.right_frame, bg=theme.BG_PANEL, padx=12, pady=5)
        hint_bar.pack(fill="x")
        self.lbl_canvas_hint = tk.Label(
            hint_bar,
            text="Sol tık: Yüzey seç  •  Çift tık / [+ Görsel]: Görsel yükle  •  Tekerlek: Zoom  •  Sağ/Orta tuş: Kaydır",
            font=theme.FONT_SMALL,
            bg=theme.BG_PANEL,
            fg=theme.FG_MUTED,
        )
        self.lbl_canvas_hint.pack(side="left")
        self.lbl_hover_face = tk.Label(
            hint_bar, text="", font=theme.FONT_SMALL, bg=theme.BG_PANEL, fg=theme.ACCENT_BLUE
        )
        self.lbl_hover_face.pack(side="right")

        # Canvas mouse bindings
        self.cv.bind("<Configure>", lambda e: self._schedule_redraw())
        self.cv.bind("<Button-1>", self._on_canvas_click)
        self.cv.bind("<B1-Motion>", self._on_canvas_b1_motion)
        self.cv.bind("<ButtonRelease-1>", self._on_canvas_b1_release)
        self.cv.bind("<Double-Button-1>", self._on_canvas_double_click)
        self.cv.bind("<Motion>", self._on_canvas_motion)
        self.cv.bind("<Leave>", self._on_canvas_leave)
        self.cv.bind("<ButtonPress-2>", self._on_pan_start)
        self.cv.bind("<B2-Motion>", self._on_pan_move)
        self.cv.bind("<ButtonRelease-2>", self._on_pan_end)
        self.cv.bind("<ButtonPress-3>", self._on_pan_start)
        self.cv.bind("<B3-Motion>", self._on_pan_move)
        self.cv.bind("<ButtonRelease-3>", self._on_pan_end)

    def _build_tab_dimensions(self, tab: tk.Frame) -> None:
        # Box type selector (5 parametric PnP templates)
        sec_type = make_card_section(tab, "Kutu & Aksesuar Şablonu", hint="5 parametrik model")
        Segmented(
            sec_type,
            [("Card Box (Kart Kutusu)", "card_box"), ("Box with Lid (Kapaklı)", "lid_box")],
            self.box_type,
            command=self._on_box_type_changed,
        ).pack(fill="x", pady=(0, 4))
        Segmented(
            sec_type,
            [("Slipcase Kılıf", "slipcase"), ("Token Tepsisi", "token_tray"), ("Kart Ayırıcı", "divider")],
            self.box_type,
            command=self._on_box_type_changed,
        ).pack(fill="x")

        # ── Card Box Container ───────────────────────────────────────────────
        self.card_box_container = tk.Frame(tab, bg=theme.BG_PANEL)
        self.card_box_container.pack(fill="x")

        # Card Stack Calculator
        sec_calc = make_card_section(
            self.card_box_container, "Deste kalınlığı hesaplayıcı", hint="Otomatik W×H×D"
        )
        make_field_label(sec_calc, "Kart boyutu preset")
        cb_preset = ttk.Combobox(
            sec_calc, textvariable=self.calc_preset, values=list(CARD_SIZE_PRESETS.keys()), state="readonly"
        )
        cb_preset.pack(fill="x", pady=(3, 8))

        calc_grid = tk.Frame(sec_calc, bg=theme.BG_SURFACE)
        calc_grid.pack(fill="x", pady=(0, 8))
        calc_grid.grid_columnconfigure(0, weight=1)
        calc_grid.grid_columnconfigure(1, weight=1)

        c0 = tk.Frame(calc_grid, bg=theme.BG_SURFACE)
        c0.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        make_field_label(c0, "Kart sayısı")
        number_stepper(c0, self.calc_count, 5, 1, 400, integer=True).pack(fill="x", pady=(3, 0))

        c1 = tk.Frame(calc_grid, bg=theme.BG_SURFACE)
        c1.grid(row=0, column=1, sticky="ew")
        make_field_label(c1, "Kağıt gramajı")
        ttk.Combobox(
            c1, textvariable=self.calc_gsm, values=list(PAPER_GSM_THICKNESS_MM.keys()), state="readonly"
        ).pack(fill="x", pady=(3, 0))

        sl_row = tk.Frame(sec_calc, bg=theme.BG_SURFACE)
        sl_row.pack(fill="x", pady=(2, 8))
        sw_sl = Switch(sl_row, self.calc_sleeved)
        sw_sl.pack(side="left")
        lbl_sl = tk.Label(
            sl_row, text="Kılıflı kartlar (Sleeved)", font=theme.FONT_UI, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY, cursor="hand2"
        )
        lbl_sl.pack(side="left", padx=8)
        lbl_sl.bind("<Button-1>", lambda e: sw_sl.toggle())
        make_btn(sl_row, "Ölçüleri Uygula", self._apply_stack_calculator, kind="primary", pady=5, padx=12).pack(
            side="right"
        )

        # Card Box Numeric Dimensions (with live hover/focus highlight!)
        sec_cb = make_card_section(
            self.card_box_container, "Kart kutusu ölçüleri", hint="Üzerine gel: önizlemede göster"
        )
        for label, var, step, lo, hi, dim_key in (
            ("Genişlik — W (mm)", self.cb_w, 1.0, 20.0, 300.0, "W"),
            ("Yükseklik — H (mm)", self.cb_h, 1.0, 25.0, 350.0, "H"),
            ("Derinlik / Kalınlık — D (mm)", self.cb_d, 1.0, 8.0, 150.0, "D"),
            ("Yapıştırma kulakçığı (mm)", self.cb_glue, 1.0, 6.0, 25.0, "glue_tab"),
            ("Kilit dili uzunluğu (mm)", self.cb_tuck, 1.0, 8.0, 45.0, "tuck_len"),
            ("Parmak oyuğu R (mm, 0=yok)", self.cb_notch, 1.0, 0.0, 25.0, "notch_r"),
            ("Kağıt kalınlığı (mm)", self.cb_thickness, 0.1, 0.0, 2.0, None),
        ):
            hl = (lambda active, k=dim_key: self._set_dim_highlight(k if active else None)) if dim_key else None
            row = make_row(sec_cb, label, pady=4, on_highlight=hl)
            number_stepper(row, var, step, lo, hi, width=7, on_highlight=hl).pack(side="right")

        end_row = tk.Frame(sec_cb, bg=theme.BG_SURFACE)
        end_row.pack(fill="x", pady=(8, 0))
        sw_ends = Switch(end_row, self.cb_both_ends)
        sw_ends.pack(side="left")
        lbl_ends = tk.Label(
            end_row,
            text="İki uçtan açılır (alt parmak oyuğu ekle)",
            font=theme.FONT_UI,
            bg=theme.BG_SURFACE,
            fg=theme.FG_PRIMARY,
            cursor="hand2",
        )
        lbl_ends.pack(side="left", padx=8)
        lbl_ends.bind("<Button-1>", lambda e: sw_ends.toggle())

        # ── Box with Lid Container ───────────────────────────────────────────
        self.lid_box_container = tk.Frame(tab, bg=theme.BG_PANEL)

        sec_lb_view = make_card_section(self.lid_box_container, "Görüntülenecek parça")
        Segmented(
            sec_lb_view,
            [("Üst Kapak", "lid"), ("Alt Taban", "base"), ("İkisi Birden", "both")],
            self.lid_view_mode,
            command=lambda: self._rebuild_geometry_and_redraw(fit=True),
        ).pack(fill="x")

        sec_lb = make_card_section(
            self.lid_box_container, "Kapaklı kutu ölçüleri", hint="Üzerine gel: önizlemede göster"
        )
        for label, var, step, lo, hi, dim_key in (
            ("İç Genişlik — W (mm)", self.lb_w, 2.0, 25.0, 400.0, "W"),
            ("İç Uzunluk — L (mm)", self.lb_l, 2.0, 25.0, 400.0, "L"),
            ("Alt Taban Yüksekliği — H (mm)", self.lb_base_h, 1.0, 10.0, 180.0, "H"),
            ("Üst Kapak Yüksekliği (mm)", self.lb_lid_h, 1.0, 10.0, 180.0, "lid_h"),
            ("Kapak Boşluk Toleransı (mm)", self.lb_clearance, 0.25, 0.0, 8.0, "clearance"),
            ("Karton / Kağıt Kalınlığı (mm)", self.lb_thickness, 0.1, 0.0, 3.0, None),
        ):
            hl = (lambda active, k=dim_key: self._set_dim_highlight(k if active else None)) if dim_key else None
            row = make_row(sec_lb, label, pady=4, on_highlight=hl)
            number_stepper(row, var, step, lo, hi, width=7, on_highlight=hl).pack(side="right")

        # ── Slipcase Container ───────────────────────────────────────────────
        self.slipcase_container = tk.Frame(tab, bg=theme.BG_PANEL)
        sec_sc = make_card_section(
            self.slipcase_container, "Slipcase (Kayar Kılıf) ölçüleri", hint="Üzerine gel: önizlemede göster"
        )
        for label, var, step, lo, hi, dim_key in (
            ("Genişlik — W (mm)", self.sc_w, 1.0, 20.0, 350.0, "W"),
            ("Yükseklik — H (mm)", self.sc_h, 1.0, 25.0, 350.0, "H"),
            ("Derinlik — D (mm)", self.sc_d, 1.0, 8.0, 150.0, "D"),
            ("Yapıştırma kulakçığı (mm)", self.sc_glue, 1.0, 6.0, 25.0, "glue_tab"),
            ("Parmak çentiği R (mm)", self.sc_notch, 1.0, 0.0, 25.0, "notch_r"),
        ):
            hl = (lambda active, k=dim_key: self._set_dim_highlight(k if active else None)) if dim_key else None
            row = make_row(sec_sc, label, pady=4, on_highlight=hl)
            number_stepper(row, var, step, lo, hi, width=7, on_highlight=hl).pack(side="right")
        r_sb = make_row(sec_sc, "Alt tabanı kapalı yap (kılıf altı kapalı)", pady=4)
        Switch(r_sb, self.sc_closed_bot).pack(side="right")

        # ── Foldable Token Tray Container ────────────────────────────────────
        self.tray_container = tk.Frame(tab, bg=theme.BG_PANEL)
        sec_tr = make_card_section(
            self.tray_container, "Katlanabilir Token Tepsisi ölçüleri", hint="Masaüstü token/zar tepsisi"
        )
        for label, var, step, lo, hi, dim_key in (
            ("İç Genişlik — W (mm)", self.tr_w, 2.0, 25.0, 300.0, "W"),
            ("İç Uzunluk — L (mm)", self.tr_l, 2.0, 25.0, 300.0, "L"),
            ("Duvar Yüksekliği — H (mm)", self.tr_h, 1.0, 8.0, 80.0, "H"),
        ):
            hl = (lambda active, k=dim_key: self._set_dim_highlight(k if active else None))
            row = make_row(sec_tr, label, pady=4, on_highlight=hl)
            number_stepper(row, var, step, lo, hi, width=7, on_highlight=hl).pack(side="right")

        # ── Tabbed Deck Divider Container ────────────────────────────────────
        self.divider_container = tk.Frame(tab, bg=theme.BG_PANEL)
        sec_dv = make_card_section(
            self.divider_container, "Kulakçıklı Kart Ayırıcı ölçüleri", hint="Deste / Fraksiyon ayırıcı"
        )
        for label, var, step, lo, hi, dim_key in (
            ("Kart Genişliği — W (mm)", self.dv_w, 1.0, 30.0, 200.0, "W"),
            ("Gövde Yüksekliği — H (mm)", self.dv_h, 1.0, 35.0, 250.0, "H"),
            ("Kulakçık Genişliği (mm)", self.dv_tab_w, 1.0, 12.0, 140.0, "tab_w"),
            ("Kulakçık Yüksekliği (mm)", self.dv_tab_h, 1.0, 4.0, 25.0, "tab_h"),
        ):
            hl = (lambda active, k=dim_key: self._set_dim_highlight(k if active else None))
            row = make_row(sec_dv, label, pady=4, on_highlight=hl)
            number_stepper(row, var, step, lo, hi, width=7, on_highlight=hl).pack(side="right")
        make_field_label(sec_dv, "Kulakçık konumu", pady=(6, 4))
        Segmented(
            sec_dv,
            [("Sol", "left"), ("Orta", "center"), ("Sağ", "right")],
            self.dv_tab_pos,
        ).pack(fill="x")

    def _build_tab_foamcore(self, tab: tk.Frame) -> None:
        sec_in = make_card_section(tab, "Foamcore / Mukavva Kutu İçi Bölme", hint="Kesim listesi hesaplayıcı")
        make_btn(
            sec_in,
            "Mevcut Kutu İç Ölçüsünü Otomatik Al",
            self._sync_foamcore_from_box,
            kind="primary",
            pady=5,
        ).pack(fill="x", pady=(0, 8))

        for lbl, var, step, lo, hi, is_int in (
            ("Kutu İç Genişlik — W (mm)", self.fc_w, 2.0, 30.0, 500.0, False),
            ("Kutu İç Uzunluk — L (mm)", self.fc_l, 2.0, 30.0, 500.0, False),
            ("Kutu İç Yükseklik — H (mm)", self.fc_h, 1.0, 12.0, 200.0, False),
            ("Foamcore / Mukavva Kalınlığı (mm)", self.fc_t, 0.5, 1.0, 10.0, False),
            ("Bölme Sütun Sayısı", self.fc_cols, 1, 1, 8, True),
            ("Bölme Satır Sayısı", self.fc_rows, 1, 1, 8, True),
        ):
            r = make_row(sec_in, lbl, pady=3)
            number_stepper(r, var, step, lo, hi, integer=is_int, width=6, on_change=self._refresh_foamcore_plan).pack(
                side="right"
            )

        r_bt = make_row(sec_in, "Alt taban plakası dahil et", pady=4)
        Switch(r_bt, self.fc_bottom, command=self._refresh_foamcore_plan).pack(side="right")

        sec_out = make_card_section(tab, "Hesaplanan Kesim Listesi")
        self.fc_text = tk.Text(
            sec_out,
            height=13,
            bg=theme.BG_INPUT,
            fg=theme.FG_PRIMARY,
            font=theme.FONT_MONO_SM,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=theme.BORDER_COLOR,
            padx=8,
            pady=8,
        )
        self.fc_text.pack(fill="both", expand=True, pady=(0, 8))

        b_row = tk.Frame(sec_out, bg=theme.BG_SURFACE)
        b_row.pack(fill="x")
        make_btn(b_row, "Panoya Kopyala", self._copy_foamcore_list, pady=5).pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        make_btn(b_row, ".txt Olarak Kaydet", self._save_foamcore_txt, kind="warn", pady=5).pack(
            side="left", fill="x", expand=True
        )
        self._refresh_foamcore_plan()

    def _build_tab_face_design(self, tab: tk.Frame) -> None:
        # Global box color
        sec_global = make_card_section(tab, "Genel kutu rengi")
        g_row = tk.Frame(sec_global, bg=theme.BG_SURFACE)
        g_row.pack(fill="x")
        tk.Label(g_row, text="Varsayılan zemin rengi", font=theme.FONT_UI, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY).pack(
            side="left"
        )
        self.global_bg_swatch = tk.Label(
            g_row,
            width=3,
            bg=self.global_bg_color.get(),
            highlightthickness=1,
            highlightbackground=theme.FG_MUTED,
            cursor="hand2",
        )
        self.global_bg_swatch.pack(side="right", padx=(6, 0), ipady=2)
        self.global_bg_swatch.bind("<Button-1>", lambda e: self._pick_global_bg())
        make_btn(g_row, "Renk seç", self._pick_global_bg, font=theme.FONT_UI, pady=3, padx=10).pack(
            side="right", padx=(6, 0)
        )
        tk.Label(
            g_row, textvariable=self.global_bg_color, font=theme.FONT_MONO_SM, bg=theme.BG_SURFACE, fg=theme.FG_MUTED
        ).pack(side="right")

        # Active face selector
        sec_sel = make_card_section(tab, "Seçili yüzey", hint="Şablondan tıklayarak da seç")
        self.face_combo = ttk.Combobox(sec_sel, textvariable=self.face_select_var, state="readonly")
        self.face_combo.pack(fill="x", pady=(0, 6))
        self.face_combo.bind("<<ComboboxSelected>>", self._on_face_combo_selected)
        self.lbl_face_size = tk.Label(
            sec_sel, text="Boyut: –", font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.ACCENT_BLUE
        )
        self.lbl_face_size.pack(anchor="w")

        # Face artwork controls
        sec_art = make_card_section(tab, "Yüzey görseli ve ince ayar")
        img_row = tk.Frame(sec_art, bg=theme.BG_SURFACE)
        img_row.pack(fill="x", pady=(0, 6))
        make_btn(img_row, "Görsel yükle…", self._load_face_image, kind="primary", pady=5).pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        make_btn(img_row, "Kaldır", self._clear_face_image, kind="danger", pady=5, padx=12).pack(side="left")

        tk.Label(
            sec_art, textvariable=self.face_img_lbl_var, font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED
        ).pack(anchor="w", pady=(0, 8))

        make_field_label(sec_art, "Sığdırma modu")
        Segmented(
            sec_art,
            [("Kapla (Cover)", "cover"), ("Sığdır (Contain)", "contain"), ("Esnet", "stretch")],
            self.face_fit_var,
            command=self._push_ui_to_face_style,
        ).pack(fill="x", pady=(3, 8))

        make_field_label(sec_art, "Ek döndürme")
        Segmented(
            sec_art,
            [("0°", 0), ("90°", 90), ("180°", 180), ("270°", 270)],
            self.face_rot_var,
            command=self._push_ui_to_face_style,
        ).pack(fill="x", pady=(3, 8))

        aa_row = tk.Frame(sec_art, bg=theme.BG_SURFACE)
        aa_row.pack(fill="x", pady=(0, 8))
        sw_aa = Switch(aa_row, self.face_auto_align_var, command=self._push_ui_to_face_style)
        sw_aa.pack(side="left")
        lbl_aa = tk.Label(
            aa_row,
            text="Katlama yönüne otomatik hizala (ÜST ↑)",
            font=theme.FONT_UI,
            bg=theme.BG_SURFACE,
            fg=theme.FG_PRIMARY,
            cursor="hand2",
        )
        lbl_aa.pack(side="left", padx=8)
        lbl_aa.bind("<Button-1>", lambda e: sw_aa.toggle())

        for label, var, step, lo, hi in (
            ("Yakınlaştır (Zoom)", self.face_zoom_var, 0.1, 0.2, 5.0),
            ("Yatay Kaydır (X)", self.face_pan_x_var, 0.05, -1.0, 1.0),
            ("Dikey Kaydır (Y)", self.face_pan_y_var, 0.05, -1.0, 1.0),
        ):
            r = make_row(sec_art, label, pady=3)
            number_stepper(r, var, step, lo, hi, width=6, on_change=self._push_ui_to_face_style).pack(side="right")

        fbg_row = tk.Frame(sec_art, bg=theme.BG_SURFACE)
        fbg_row.pack(fill="x", pady=(8, 0))
        tk.Label(fbg_row, text="Yüzey rengi", font=theme.FONT_UI, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY).pack(
            side="left"
        )
        make_btn(fbg_row, "Konumu sıfırla", self._reset_face_transform, kind="ghost", font=theme.FONT_SMALL, pady=3, padx=8).pack(
            side="right"
        )
        make_btn(fbg_row, "Temizle", self._clear_face_bg, kind="danger", font=theme.FONT_SMALL, pady=3, padx=8).pack(
            side="right", padx=(0, 4)
        )
        make_btn(fbg_row, "Renk", self._pick_face_bg, font=theme.FONT_SMALL, pady=3, padx=8).pack(
            side="right", padx=(0, 4)
        )
        self.face_bg_swatch = tk.Label(
            fbg_row,
            width=3,
            bg=theme.BG_INPUT,
            highlightthickness=1,
            highlightbackground=theme.BORDER_LIGHT,
            cursor="hand2",
        )
        self.face_bg_swatch.pack(side="right", padx=(0, 4), ipady=2)
        self.face_bg_swatch.bind("<Button-1>", lambda e: self._pick_face_bg())

        # Quick Spine / Face Text
        sec_txt = make_card_section(tab, "Hızlı metin / sırt yazısı (Spine)")
        make_field_label(sec_txt, "Yazı (seçili yüzeye ortalanır)")
        ent_txt = tk.Entry(sec_txt, textvariable=self.face_text_var)
        style_entry(ent_txt)
        ent_txt.pack(fill="x", pady=(3, 8), ipady=5)
        ent_txt.bind("<KeyRelease>", lambda e: self._push_ui_to_face_style())

        t_row = tk.Frame(sec_txt, bg=theme.BG_SURFACE)
        t_row.pack(fill="x")
        tk.Label(t_row, text="Boyut (pt)", font=theme.FONT_UI, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY).pack(
            side="left"
        )
        number_stepper(
            t_row, self.face_text_size_var, 2.0, 6.0, 96.0, width=5, on_change=self._push_ui_to_face_style
        ).pack(side="left", padx=(6, 10))
        self.text_color_swatch = tk.Label(
            t_row,
            width=3,
            bg=self.face_text_color_var.get(),
            highlightthickness=1,
            highlightbackground=theme.FG_MUTED,
            cursor="hand2",
        )
        self.text_color_swatch.pack(side="left", ipady=2)
        self.text_color_swatch.bind("<Button-1>", lambda e: self._pick_text_color())
        make_btn(t_row, "Renk", self._pick_text_color, font=theme.FONT_SMALL, pady=3, padx=8).pack(
            side="left", padx=(5, 0)
        )
        sw_bold = Switch(t_row, self.face_text_bold_var, command=self._push_ui_to_face_style)
        sw_bold.pack(side="right")
        tk.Label(t_row, text="Kalın", font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED).pack(
            side="right", padx=(0, 6)
        )

    def _build_tab_paper_export(self, tab: tk.Frame) -> None:
        sec_pg = make_card_section(tab, "Kağıt boyutu ve baskı kalitesi")
        make_field_label(sec_pg, "Kağıt boyutu")
        self.cb_paper = ttk.Combobox(
            sec_pg, textvariable=self.page_size_name, values=list(SAYFA_BOYUTLARI.keys()), state="readonly"
        )
        self.cb_paper.pack(fill="x", pady=(3, 6))

        self.custom_page_frame = tk.Frame(sec_pg, bg=theme.BG_SURFACE)
        for c, (txt, var) in enumerate(
            (("Genişlik (mm)", self.custom_page_w), ("Yükseklik (mm)", self.custom_page_h))
        ):
            self.custom_page_frame.grid_columnconfigure(c, weight=1, uniform="bcp")
            cell = tk.Frame(self.custom_page_frame, bg=theme.BG_SURFACE)
            cell.grid(row=0, column=c, sticky="ew", padx=(0, 8) if c == 0 else 0)
            make_field_label(cell, txt)
            number_stepper(cell, var, 5.0, 60.0, 2000.0).pack(fill="x", pady=(3, 0))

        make_field_label(sec_pg, "Baskı çözünürlüğü (DPI)", pady=(8, 4))
        Segmented(sec_pg, [("150", 150), ("200", 200), ("300", 300), ("600", 600)], self.export_dpi).pack(fill="x")

        r_b = make_row(sec_pg, "Kutu Bleed / Taşma payı (mm)", pady=5)
        number_stepper(r_b, self.bleed_mm, 0.5, 0.0, 6.0, width=6).pack(side="right")
        r_m = make_row(sec_pg, "Sayfa kenar boşluğu (mm)", pady=4)
        number_stepper(r_m, self.margin_mm, 1.0, 0.0, 30.0, width=6).pack(side="right")

        # Multi-page Poster Tiling
        sec_tile = make_card_section(tab, "Çok sayfalı bölme (Poster / Tiling)")
        t_top = tk.Frame(sec_tile, bg=theme.BG_SURFACE)
        t_top.pack(fill="x")
        sw_t = Switch(t_top, self.poster_tiling)
        sw_t.pack(side="left")
        lbl_t = tk.Label(
            t_top,
            text="Kağıda sığmazsa otomatik çok sayfaya böl",
            font=theme.FONT_BOLD,
            bg=theme.BG_SURFACE,
            fg=theme.FG_PRIMARY,
            cursor="hand2",
        )
        lbl_t.pack(side="left", padx=8)
        lbl_t.bind("<Button-1>", lambda e: sw_t.toggle())

        r_ov = make_row(sec_tile, "Bindirme payı / Overlap (mm)", pady=6)
        number_stepper(r_ov, self.tile_overlap_mm, 1.0, 4.0, 25.0, width=6).pack(side="right")
        self.lbl_tiling_detail = tk.Label(
            sec_tile, text="", font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED, wraplength=390, justify="left"
        )
        self.lbl_tiling_detail.pack(anchor="w")

        # Die-line appearance
        sec_lines = make_card_section(tab, "Kesim ve katlama çizgileri")
        for lbl_txt, bvar, cvar, picker in (
            ("Kesim çizgileri (Düz)", self.draw_cut_lines, self.cut_line_color, self._pick_cut_color),
            ("Katlama çizgileri (Kesikli)", self.draw_fold_lines, self.fold_line_color, self._pick_fold_color),
        ):
            lr = tk.Frame(sec_lines, bg=theme.BG_SURFACE)
            lr.pack(fill="x", pady=4)
            sw = Switch(lr, bvar)
            sw.pack(side="left")
            tk.Label(lr, text=lbl_txt, font=theme.FONT_UI, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY).pack(
                side="left", padx=8
            )
            make_btn(lr, "Renk", picker, font=theme.FONT_SMALL, pady=2, padx=9).pack(side="right")
            sw_box = tk.Label(lr, width=3, bg=cvar.get(), highlightthickness=1, highlightbackground=theme.FG_MUTED)
            sw_box.pack(side="right", padx=(0, 6), ipady=2)
            if cvar is self.cut_line_color:
                self.cut_swatch = sw_box
            else:
                self.fold_swatch = sw_box

        ar = tk.Frame(sec_lines, bg=theme.BG_SURFACE)
        ar.pack(fill="x", pady=(6, 0))
        sw_arr = Switch(ar, self.show_fold_arrows)
        sw_arr.pack(side="left")
        tk.Label(
            ar, text='Önizlemede katlama yönü oklarını ("ÜST ↑") göster', font=theme.FONT_UI, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY
        ).pack(side="left", padx=8)

        # JSON Project Save / Load
        sec_proj = make_card_section(tab, "Kutu projesi (.json)")
        pr = tk.Frame(sec_proj, bg=theme.BG_SURFACE)
        pr.pack(fill="x")
        make_btn(pr, "Projeyi kaydet", self._save_project_json, pady=6).pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        make_btn(pr, "Proje yükle", self._load_project_json, pady=6).pack(side="left", fill="x", expand=True)

    # ══════════════════════════════════════════════════════════════════════
    #  Event Binding & Geometry Lifecycle
    # ══════════════════════════════════════════════════════════════════════
    def _bind_traces(self) -> None:
        geom_vars = (
            self.cb_w,
            self.cb_h,
            self.cb_d,
            self.cb_thickness,
            self.cb_glue,
            self.cb_tuck,
            self.cb_notch,
            self.cb_both_ends,
            self.lb_w,
            self.lb_l,
            self.lb_base_h,
            self.lb_lid_h,
            self.lb_clearance,
            self.lb_thickness,
            self.sc_w,
            self.sc_h,
            self.sc_d,
            self.sc_glue,
            self.sc_notch,
            self.sc_closed_bot,
            self.tr_w,
            self.tr_l,
            self.tr_h,
            self.dv_w,
            self.dv_h,
            self.dv_tab_w,
            self.dv_tab_h,
            self.dv_tab_pos,
            self.page_size_name,
            self.custom_page_w,
            self.custom_page_h,
            self.bleed_mm,
            self.margin_mm,
            self.poster_tiling,
            self.tile_overlap_mm,
            self.draw_cut_lines,
            self.draw_fold_lines,
            self.show_fold_arrows,
        )
        for var in geom_vars:
            var.trace_add("write", lambda *a: self._schedule_geometry_rebuild())

    def _on_box_type_changed(self) -> None:
        self._toggle_box_type_panels()
        self._tex_3d_dirty = True
        self._auto_fit = True
        self._rebuild_geometry_and_redraw(fit=True)

    def _toggle_box_type_panels(self) -> None:
        bt = self.box_type.get()
        for key, frame in (
            ("card_box", self.card_box_container),
            ("lid_box", self.lid_box_container),
            ("slipcase", self.slipcase_container),
            ("token_tray", self.tray_container),
            ("divider", self.divider_container),
        ):
            if key == bt:
                frame.pack(fill="x")
            else:
                frame.pack_forget()

    def _apply_stack_calculator(self) -> None:
        cw, ch = CARD_SIZE_PRESETS.get(self.calc_preset.get(), (63.5, 88.9))
        w, h, d = calculate_deck_box_dims(cw, ch, self.calc_count.get(), self.calc_gsm.get(), self.calc_sleeved.get())
        self.cb_w.set(w)
        self.cb_h.set(h)
        self.cb_d.set(d)
        self._set_status(f"Hesaplandı: {self.calc_count.get()} kart → W={w} mm, H={h} mm, D={d} mm")

    def _build_export_config(self) -> BoxExportConfig:
        return BoxExportConfig(
            page_size_name=self.page_size_name.get(),
            custom_page_w_mm=self.custom_page_w.get(),
            custom_page_h_mm=self.custom_page_h.get(),
            margin_mm=self.margin_mm.get(),
            dpi=self.export_dpi.get(),
            bleed_mm=self.bleed_mm.get(),
            global_bg_color=self.global_bg_color.get(),
            cut_line_color=self.cut_line_color.get(),
            fold_line_color=self.fold_line_color.get(),
            draw_cut_lines=self.draw_cut_lines.get(),
            draw_fold_lines=self.draw_fold_lines.get(),
            poster_tiling=self.poster_tiling.get(),
            tile_overlap_mm=self.tile_overlap_mm.get(),
        )

    def _schedule_geometry_rebuild(self) -> None:
        if self._redraw_after:
            try:
                self.after_cancel(self._redraw_after)
            except Exception:
                pass
        self._redraw_after = self.after(30, lambda: self._rebuild_geometry_and_redraw(fit=False))

    def _schedule_redraw(self) -> None:
        if self._redraw_after:
            try:
                self.after_cancel(self._redraw_after)
            except Exception:
                pass
        self._redraw_after = self.after(25, self._render_canvas)

    def _rebuild_geometry_and_redraw(self, fit: bool = False) -> None:
        self._redraw_after = None
        # Toggle custom page inputs visibility
        if self.page_size_name.get() == "Özel":
            if not self.custom_page_frame.winfo_ismapped():
                self.custom_page_frame.pack(fill="x", pady=(0, 6), after=self.cb_paper)
        else:
            self.custom_page_frame.pack_forget()

        try:
            bt = self.box_type.get()
            if bt == "card_box":
                net = build_card_box_net(
                    width_mm=self.cb_w.get(),
                    height_mm=self.cb_h.get(),
                    depth_mm=self.cb_d.get(),
                    paper_thickness_mm=self.cb_thickness.get(),
                    glue_tab_mm=self.cb_glue.get(),
                    tuck_flap_mm=self.cb_tuck.get(),
                    notch_radius_mm=self.cb_notch.get(),
                    open_both_ends=self.cb_both_ends.get(),
                )
                self._current_nets = [net]
            elif bt == "slipcase":
                net = build_slipcase_net(
                    width_mm=self.sc_w.get(),
                    height_mm=self.sc_h.get(),
                    depth_mm=self.sc_d.get(),
                    glue_tab_mm=self.sc_glue.get(),
                    notch_r_mm=self.sc_notch.get(),
                    closed_bottom=self.sc_closed_bot.get(),
                )
                self._current_nets = [net]
            elif bt == "token_tray":
                net = build_token_tray_net(
                    width_mm=self.tr_w.get(),
                    length_mm=self.tr_l.get(),
                    wall_height_mm=self.tr_h.get(),
                )
                self._current_nets = [net]
            elif bt == "divider":
                net = build_deck_divider_net(
                    card_w_mm=self.dv_w.get(),
                    card_h_mm=self.dv_h.get(),
                    tab_w_mm=self.dv_tab_w.get(),
                    tab_h_mm=self.dv_tab_h.get(),
                    tab_pos=self.dv_tab_pos.get(),
                )
                self._current_nets = [net]
            else:
                lid_net, base_net = build_box_with_lid_nets(
                    width_mm=self.lb_w.get(),
                    length_mm=self.lb_l.get(),
                    base_height_mm=self.lb_base_h.get(),
                    lid_height_mm=self.lb_lid_h.get(),
                    paper_thickness_mm=self.lb_thickness.get(),
                    clearance_mm=self.lb_clearance.get(),
                )
                mode = self.lid_view_mode.get()
                if mode == "lid":
                    self._current_nets = [lid_net]
                elif mode == "base":
                    self._current_nets = [base_net]
                else:
                    self._current_nets = [lid_net, base_net]
        except Exception:
            return
        self._tex_3d_dirty = True

        # Compute world layout for 1 or 2 nets side-by-side
        gap_between = 18.0
        placements: list[tuple[BoxNet, float, float]] = []
        cursor_x = 0.0
        max_h = 0.0
        for n in self._current_nets:
            placements.append((n, cursor_x, 0.0))
            cursor_x += n.width_mm + gap_between
            max_h = max(max_h, n.height_mm)
        self._net_placements = placements
        self._world_w_mm = max(10.0, cursor_x - gap_between)
        self._world_h_mm = max(10.0, max_h)

        # Refresh face combo list
        self._refresh_face_selector()
        self._update_fit_summary()

        if fit:
            self._auto_fit = True
            self._zoom_factor = 1.0
            self._pan_px_x = 0.0
            self._pan_px_y = 0.0
        self._render_canvas()

    def _refresh_face_selector(self) -> None:
        self._face_label_to_id.clear()
        self._face_id_to_label.clear()
        labels = []
        for net in self._current_nets:
            for face in net.faces:
                if face.kind == "glue":
                    continue
                lbl = f"{face.label}  ({face.rect[2]:.1f}×{face.rect[3]:.1f} mm)"
                self._face_label_to_id[lbl] = face.id
                self._face_id_to_label[face.id] = lbl
                labels.append(lbl)
        self.face_combo["values"] = labels
        if self.selected_face_id not in self._face_id_to_label:
            self.selected_face_id = next(iter(self._face_id_to_label.keys()), None)
        if self.selected_face_id:
            self._sync_face_ui_from_style(self.selected_face_id)

    def _update_fit_summary(self) -> None:
        cfg = self._build_export_config()
        pw, ph, _, _ = resolve_page_size(cfg.page_size_name, cfg.custom_page_w_mm, cfg.custom_page_h_mm)
        primary = self._current_nets[0]
        plan = calculate_tiling(primary, cfg)

        if len(self._current_nets) == 1:
            self.lbl_net_dims.config(text=tr(f"Şablon: {primary.width_mm:.1f} × {primary.height_mm:.1f} mm"))
        else:
            n0, n1 = self._current_nets[0], self._current_nets[1]
            self.lbl_net_dims.config(
                text=tr(f"Kapak: {n0.width_mm:.0f}×{n0.height_mm:.0f}  |  Taban: {n1.width_mm:.0f}×{n1.height_mm:.0f} mm")
            )

        self.lbl_paper_info.config(text=tr(f"Kağıt: {cfg.page_size_name} ({pw:.0f} × {ph:.0f} mm)  •  Bleed: {cfg.bleed_mm:.1f} mm"))

        all_plans = [calculate_tiling(n, cfg) for n in self._current_nets]
        total_pages = sum(len(p.tiles) for p in all_plans)
        all_fit = all(p.fits_single_page for p in all_plans)

        if all_fit:
            self.lbl_fit_badge.config(
                text=tr(f"✓ Sığıyor ({total_pages} sayfa)"), bg=theme.SUCCESS_SOFT, fg=theme.SUCCESS_GREEN
            )
            self.lbl_tiling_detail.config(text=tr("Şablon seçili kağıda tek parça halinde sığıyor."))
        elif cfg.poster_tiling:
            self.lbl_fit_badge.config(
                text=tr(f"Poster Bölme ({total_pages} sayfa)"), bg="#3A3114", fg=theme.WARNING_AMBER
            )
            self.lbl_tiling_detail.config(
                text=tr(f"Şablon tek sayfadan büyük — {plan.cols}×{plan.rows} poster parçasına bölünecek ({plan.overlap_mm:.0f} mm bindirme + hizalama artıları).")
            )
        else:
            self.lbl_fit_badge.config(
                text=tr("⚠ Kağıttan taşıyor!"), bg=theme.DANGER_SOFT, fg=theme.DANGER_TEXT
            )
            self.lbl_tiling_detail.config(
                text=tr("Şablon seçili kağıda sığmıyor. Daha büyük kağıt (A3) seçin veya Poster Bölme'yi açın.")
            )

    # ══════════════════════════════════════════════════════════════════════
    #  Face Style Synchronization
    # ══════════════════════════════════════════════════════════════════════
    def _get_or_create_style(self, face_id: str) -> FaceStyle:
        if face_id not in self.face_styles:
            self.face_styles[face_id] = FaceStyle()
        return self.face_styles[face_id]

    def _find_face_by_id(self, face_id: Optional[str]) -> Optional[BoxFace]:
        if not face_id:
            return None
        for net in self._current_nets:
            f = net.get_face(face_id)
            if f:
                return f
        return None

    def _sync_face_ui_from_style(self, face_id: str) -> None:
        self._syncing_face_ui = True
        try:
            self.selected_face_id = face_id
            lbl = self._face_id_to_label.get(face_id, "")
            self.face_select_var.set(lbl)
            face = self._find_face_by_id(face_id)
            if face:
                self.lbl_face_size.config(
                    text=f"{face.label}  •  {face.rect[2]:.1f} × {face.rect[3]:.1f} mm  •  Katlama yönü: {face.fold_up_deg}°"
                )
            st = self.face_styles.get(face_id, FaceStyle())
            self.face_img_lbl_var.set(os.path.basename(st.image_path) if st.image_path else tr("Görsel seçilmedi"))
            self.face_fit_var.set(st.fit_mode)
            self.face_rot_var.set(st.rotation)
            self.face_auto_align_var.set(st.auto_fold_align)
            self.face_zoom_var.set(round(st.zoom, 2))
            self.face_pan_x_var.set(round(st.pan_x, 2))
            self.face_pan_y_var.set(round(st.pan_y, 2))
            self.face_bg_var.set(st.bg_color)
            self.face_bg_swatch.config(bg=st.bg_color if st.bg_color else theme.BG_INPUT)
            self.face_text_var.set(st.text)
            self.face_text_size_var.set(st.text_size_pt)
            self.face_text_color_var.set(st.text_color)
            self.text_color_swatch.config(bg=st.text_color)
            self.face_text_bold_var.set(st.text_bold)
        finally:
            self._syncing_face_ui = False

    def _push_ui_to_face_style(self) -> None:
        if self._syncing_face_ui or not self.selected_face_id:
            return
        st = self._get_or_create_style(self.selected_face_id)
        st.fit_mode = self.face_fit_var.get()
        st.rotation = int(self.face_rot_var.get())
        st.auto_fold_align = bool(self.face_auto_align_var.get())
        st.zoom = float(self.face_zoom_var.get())
        st.pan_x = float(self.face_pan_x_var.get())
        st.pan_y = float(self.face_pan_y_var.get())
        st.bg_color = self.face_bg_var.get()
        st.text = self.face_text_var.get()
        st.text_size_pt = float(self.face_text_size_var.get())
        st.text_color = self.face_text_color_var.get()
        st.text_bold = bool(self.face_text_bold_var.get())
        self._tex_3d_dirty = True
        self._schedule_redraw()

    def _on_face_combo_selected(self, _e=None) -> None:
        fid = self._face_label_to_id.get(self.face_select_var.get())
        if fid:
            self._sync_face_ui_from_style(fid)
            self._render_canvas()

    def _load_face_image(self) -> None:
        if not self.selected_face_id:
            return
        path = filedialog.askopenfilename(
            title="Yüzey Görseli Seç", filetypes=[("Görseller", "*.png *.jpg *.jpeg *.webp *.bmp")]
        )
        if not path:
            return
        self._assign_face_image_path(path)

    def _assign_face_image_path(self, path: str) -> None:
        if not self.selected_face_id:
            self.selected_face_id = "front"
        st = self._get_or_create_style(self.selected_face_id)
        st.image_path = path
        self.face_img_lbl_var.set(os.path.basename(path))
        self._tex_3d_dirty = True
        self._schedule_redraw()
        self._set_status(f"Görsel atandı: {os.path.basename(path)}")

    def handle_file_drop(self, paths: list[str]) -> None:
        """Assign dropped artwork image to currently selected box face."""
        for p in paths:
            if os.path.isfile(p) and p.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
                self._assign_face_image_path(p)
                return

    def _clear_face_image(self) -> None:
        if not self.selected_face_id:
            return
        st = self._get_or_create_style(self.selected_face_id)
        st.image_path = ""
        self.face_img_lbl_var.set(tr("Görsel seçilmedi"))
        self._tex_3d_dirty = True
        self._schedule_redraw()

    def _reset_face_transform(self) -> None:
        self.face_zoom_var.set(1.0)
        self.face_pan_x_var.set(0.0)
        self.face_pan_y_var.set(0.0)
        self.face_rot_var.set(0)
        self._push_ui_to_face_style()

    def _pick_global_bg(self) -> None:
        res = colorchooser.askcolor(initialcolor=self.global_bg_color.get())
        if res[1]:
            self.global_bg_color.set(res[1])
            self.global_bg_swatch.config(bg=res[1])
            self._tex_3d_dirty = True
            self._schedule_redraw()

    def _pick_face_bg(self) -> None:
        if not self.selected_face_id:
            return
        init = self.face_bg_var.get() or self.global_bg_color.get()
        res = colorchooser.askcolor(initialcolor=init)
        if res[1]:
            self.face_bg_var.set(res[1])
            self.face_bg_swatch.config(bg=res[1])
            self._push_ui_to_face_style()

    def _clear_face_bg(self) -> None:
        self.face_bg_var.set("")
        self.face_bg_swatch.config(bg=theme.BG_INPUT)
        self._push_ui_to_face_style()

    def _pick_text_color(self) -> None:
        res = colorchooser.askcolor(initialcolor=self.face_text_color_var.get())
        if res[1]:
            self.face_text_color_var.set(res[1])
            self.text_color_swatch.config(bg=res[1])
            self._push_ui_to_face_style()

    def _pick_cut_color(self) -> None:
        res = colorchooser.askcolor(initialcolor=self.cut_line_color.get())
        if res[1]:
            self.cut_line_color.set(res[1])
            self.cut_swatch.config(bg=res[1])
            self._schedule_redraw()

    def _pick_fold_color(self) -> None:
        res = colorchooser.askcolor(initialcolor=self.fold_line_color.get())
        if res[1]:
            self.fold_line_color.set(res[1])
            self.fold_swatch.config(bg=res[1])
            self._schedule_redraw()

    # ══════════════════════════════════════════════════════════════════════
    #  High-Speed Vector + Proxy-Art Canvas Renderer
    # ══════════════════════════════════════════════════════════════════════
    def _mm_to_screen(self, x_mm: float, y_mm: float) -> tuple[float, float]:
        return (
            self._origin_px_x + x_mm * self._px_per_mm,
            self._origin_px_y + y_mm * self._px_per_mm,
        )

    def _screen_to_mm(self, sx: float, sy: float) -> tuple[float, float]:
        return (
            (sx - self._origin_px_x) / max(1e-6, self._px_per_mm),
            (sy - self._origin_px_y) / max(1e-6, self._px_per_mm),
        )

    def _render_canvas(self) -> None:
        self._redraw_after = None
        if self.preview_mode.get() == "3d":
            self._render_3d_canvas()
            return
        if not self._net_placements:
            return
        cw = max(200, self.cv.winfo_width())
        ch = max(200, self.cv.winfo_height())

        cfg = self._build_export_config()
        bleed = max(0.0, float(cfg.bleed_mm))
        pw, ph, _, _ = resolve_page_size(cfg.page_size_name, cfg.custom_page_w_mm, cfg.custom_page_h_mm)

        # Compute display bounding box (include paper frame when showing 1 net)
        if len(self._net_placements) == 1:
            disp_w = max(self._world_w_mm + 2 * bleed, pw)
            disp_h = max(self._world_h_mm + 2 * bleed, ph)
        else:
            disp_w = self._world_w_mm + 2 * bleed
            disp_h = self._world_h_mm + 2 * bleed

        pad_px = 44.0
        base_scale = min((cw - 2 * pad_px) / max(10.0, disp_w), (ch - 2 * pad_px) / max(10.0, disp_h))
        self._px_per_mm = max(0.2, base_scale * self._zoom_factor)

        self._origin_px_x = (cw - self._world_w_mm * self._px_per_mm) / 2.0 + self._pan_px_x
        self._origin_px_y = (ch - self._world_h_mm * self._px_per_mm) / 2.0 + self._pan_px_y
        self.lbl_zoom.config(text="Sığdır" if self._auto_fit else f"{int(self._zoom_factor * 100)}%")

        self.cv.delete("all")
        self._canvas_photos.clear()

        # Subtle dot/grid background
        grid_step = max(24, int(20 * self._px_per_mm))
        if grid_step >= 18:
            for gx in range(int(self._origin_px_x) % grid_step, cw, grid_step):
                self.cv.create_line(gx, 0, gx, ch, fill="#171920")
            for gy in range(int(self._origin_px_y) % grid_step, ch, grid_step):
                self.cv.create_line(0, gy, cw, gy, fill="#171920")

        # Cap screen render DPI for guaranteed 60fps responsiveness
        preview_dpi = min(130.0, max(36.0, self._px_per_mm * 25.4))

        for net, off_x, off_y in self._net_placements:
            # 1. Paper / Poster Tiling boundary frame
            plan = calculate_tiling(net, cfg)
            if len(plan.tiles) == 1:
                px0_mm = off_x + (net.width_mm - pw) / 2.0
                py0_mm = off_y + (net.height_mm - ph) / 2.0
                sx0, sy0 = self._mm_to_screen(px0_mm, py0_mm)
                sx1, sy1 = self._mm_to_screen(px0_mm + pw, py0_mm + ph)
                outline_col = theme.DIE_PAGE_COLOR if plan.fits_single_page else theme.DIE_OVERFLOW_COL
                self.cv.create_rectangle(sx0, sy0, sx1, sy1, fill="#161820", outline=outline_col, width=1.5, dash=(6, 4))
                self.cv.create_text(
                    sx0 + 6,
                    sy0 - 8,
                    text=f"{net.title}  •  {cfg.page_size_name} ({pw:.0f}×{ph:.0f} mm)",
                    fill=outline_col,
                    font=theme.FONT_SMALL,
                    anchor="sw",
                )
            else:
                # Multi-page poster tile rectangles
                for r_i, c_i, ox, oy, sw, sh in plan.tiles:
                    tx0, ty0 = self._mm_to_screen(off_x + ox - bleed, off_y + oy - bleed)
                    tx1, ty1 = self._mm_to_screen(off_x + ox + sw - bleed, off_y + oy + sh - bleed)
                    self.cv.create_rectangle(tx0, ty0, tx1, ty1, fill="", outline=theme.WARNING_AMBER, width=1.2, dash=(5, 4))
                    self.cv.create_text(
                        tx0 + 6,
                        ty0 + 6,
                        text=f"S{r_i + 1}-{c_i + 1}",
                        fill=theme.WARNING_AMBER,
                        font=("Segoe UI", 8, "bold"),
                        anchor="nw",
                    )

            # 2. Render artwork + bleed composite (viewport-cropped so high zoom stays fast & exact)
            raster = render_net_raster(
                net,
                self.face_styles,
                cfg,
                dpi=preview_dpi,
                draw_dielines=False,
                image_loader=lambda p: self._art_cache.get_preview(p).convert("RGBA"),
            )
            img_sx0, img_sy0 = self._mm_to_screen(off_x - bleed, off_y - bleed)
            img_sx1, img_sy1 = self._mm_to_screen(off_x + net.width_mm + bleed, off_y + net.height_mm + bleed)
            vx0, vy0 = max(0.0, img_sx0), max(0.0, img_sy0)
            vx1, vy1 = min(float(cw), img_sx1), min(float(ch), img_sy1)
            if vx1 - vx0 >= 2.0 and vy1 - vy0 >= 2.0:
                full_sw = max(1e-6, img_sx1 - img_sx0)
                full_sh = max(1e-6, img_sy1 - img_sy0)
                u0 = (vx0 - img_sx0) / full_sw * raster.width
                v0 = (vy0 - img_sy0) / full_sh * raster.height
                u1 = (vx1 - img_sx0) / full_sw * raster.width
                v1 = (vy1 - img_sy0) / full_sh * raster.height
                out_w = max(2, int(round(vx1 - vx0)))
                out_h = max(2, int(round(vy1 - vy0)))
                cropped = raster.resize((out_w, out_h), Image.BILINEAR, box=(u0, v0, u1, v1))
                photo = ImageTk.PhotoImage(cropped)
                self._canvas_photos.append(photo)
                self.cv.create_image(vx0, vy0, image=photo, anchor="nw", tags="art_layer")

        # 3. Draw fast vector overlays (faces, upload badges, fold/cut lines, dimensions)
        self._render_vector_overlays()

    def _render_vector_overlays(self) -> None:
        """Fast (<1ms) pure-Canvas redraw of face highlights, [+ Görsel] badges, die-lines & dims."""
        self.cv.delete("face_overlay")
        self._upload_btn_rects.clear()
        if not self._net_placements:
            return
        cfg = self._build_export_config()

        for net, off_x, off_y in self._net_placements:
            # Glue tab shading & clickable face overlays
            for face in net.faces:
                pts_flat = []
                for fx, fy in face.polygon:
                    sx, sy = self._mm_to_screen(off_x + fx, off_y + fy)
                    pts_flat.extend((sx, sy))

                if face.kind == "glue":
                    self.cv.create_polygon(
                        pts_flat, fill=theme.DIE_GLUE_FILL, stipple="gray50", outline="", tags="face_overlay"
                    )
                    cx, cy = self._mm_to_screen(off_x + face.center[0], off_y + face.center[1])
                    if face.rect[2] * self._px_per_mm > 16:
                        self.cv.create_text(
                            cx, cy, text="YAPIŞTIR", fill=theme.FG_MUTED, font=("Segoe UI", 7, "bold"), tags="face_overlay"
                        )
                    continue

                is_sel = face.id == self.selected_face_id
                is_hov = face.id == self.hovered_face_id and not is_sel
                if is_sel:
                    self.cv.create_polygon(
                        pts_flat,
                        fill=theme.ACCENT_BLUE,
                        stipple="gray12",
                        outline=theme.ACCENT_BLUE,
                        width=2.5,
                        tags="face_overlay",
                    )
                elif is_hov:
                    self.cv.create_polygon(
                        pts_flat,
                        fill=theme.FG_PRIMARY,
                        stipple="gray12",
                        outline=theme.WARNING_AMBER,
                        width=1.8,
                        tags="face_overlay",
                    )

                # Face label + clickable [+ Görsel] button + fold-up arrow
                fw_px = face.rect[2] * self._px_per_mm
                fh_px = face.rect[3] * self._px_per_mm
                cx, cy = self._mm_to_screen(off_x + face.center[0], off_y + face.center[1])
                if fw_px > 34 and fh_px > 20:
                    st = self.face_styles.get(face.id)
                    has_img = bool(st and st.image_path)
                    has_art = bool(st and (st.image_path or st.text.strip()))
                    lbl_txt = face.label if face.kind == "panel" else ""
                    show_btn = (
                        (face.kind == "panel" and fw_px >= 54 and fh_px >= 46)
                        or ((is_sel or is_hov) and fw_px >= 46 and fh_px >= 34)
                    )
                    lbl_y = cy - 11 if (lbl_txt and show_btn) else cy

                    if lbl_txt:
                        pill_w = min(fw_px - 6, max(44, len(lbl_txt) * 6.2 + 12))
                        self.cv.create_rectangle(
                            cx - pill_w / 2,
                            lbl_y - 9,
                            cx + pill_w / 2,
                            lbl_y + 9,
                            fill="#14161D" if not is_sel else "#0B2C38",
                            outline=theme.ACCENT_BLUE if is_sel else "#383C4A",
                            tags="face_overlay",
                        )
                        self.cv.create_text(
                            cx,
                            lbl_y,
                            text=lbl_txt,
                            fill=theme.ACCENT_BLUE if is_sel else ("#D4F7E8" if has_art else theme.FG_PRIMARY),
                            font=("Segoe UI", 8, "bold" if is_sel else "normal"),
                            tags="face_overlay",
                        )

                    # Direct clickable image-upload pill button on face
                    if show_btn:
                        btn_y = cy + 12 if lbl_txt else cy
                        btn_txt = "Görsel Değiştir" if has_img else "+ Görsel"
                        if fw_px < 92 and has_img:
                            btn_txt = "Değiştir"
                        bw = min(fw_px - 8, max(48, len(btn_txt) * 6.0 + 12))
                        bx0, by0, bx1, by1 = cx - bw / 2, btn_y - 9, cx + bw / 2, btn_y + 9
                        btn_hov = self.hovered_upload_face_id == face.id
                        b_fill = theme.ACCENT_BLUE if btn_hov else ("#163542" if is_sel else "#1E222E")
                        b_fg = theme.ON_ACCENT if btn_hov else (theme.ACCENT_BLUE if (is_sel or is_hov) else theme.FG_MUTED)
                        b_out = theme.ACCENT_BLUE if (btn_hov or is_sel or is_hov) else theme.BORDER_LIGHT
                        self.cv.create_rectangle(
                            bx0, by0, bx1, by1, fill=b_fill, outline=b_out, width=1.2, tags="face_overlay"
                        )
                        self.cv.create_text(
                            cx, btn_y, text=btn_txt, fill=b_fg, font=("Segoe UI", 7, "bold"), tags="face_overlay"
                        )
                        self._upload_btn_rects.append((face.id, bx0, by0, bx1, by1))

                    # Fold-up direction arrow ("ÜST ↑")
                    if self.show_fold_arrows.get() and face.kind == "panel" and min(fw_px, fh_px) > 40:
                        self._draw_fold_up_arrow(cx, cy, face.fold_up_deg, fw_px, fh_px)

            # Crisp Die-Lines (Dashed Fold + Solid Cut)
            if cfg.draw_fold_lines:
                for path in net.fold_paths:
                    coords = []
                    for fx, fy in path:
                        sx, sy = self._mm_to_screen(off_x + fx, off_y + fy)
                        coords.extend((sx, sy))
                    self.cv.create_line(coords, fill=theme.DIE_FOLD_COLOR, width=1.5, dash=(5, 4), tags="face_overlay")

            if cfg.draw_cut_lines:
                for path in net.cut_paths:
                    coords = []
                    for fx, fy in path:
                        sx, sy = self._mm_to_screen(off_x + fx, off_y + fy)
                        coords.extend((sx, sy))
                    if len(coords) >= 4:
                        coords.extend(coords[:2])
                        self.cv.create_line(coords, fill=theme.DIE_CUT_COLOR, width=1.8, tags="face_overlay")

        # Re-apply active dimension highlight overlay (if any)
        self._draw_dimension_overlay()

    def _draw_fold_up_arrow(self, cx: float, cy: float, deg: int, fw_px: float, fh_px: float) -> None:
        """Draw a subtle directional arrow showing which edge points UP once the box is folded."""
        rad = math.radians(deg - 90)  # 0 deg => pointing up (-y on screen)
        dist = min(fw_px, fh_px) * 0.28
        ux, uy = math.cos(rad), math.sin(rad)
        ax = cx + ux * max(16.0, min(26.0, dist))
        ay = cy + uy * max(16.0, min(26.0, dist))
        bx = ax - ux * 11.0
        by = ay - uy * 11.0
        self.cv.create_line(
            bx, by, ax, ay, fill=theme.WARNING_AMBER, width=2, arrow=tk.LAST, arrowshape=(7, 8, 3), tags="face_overlay"
        )

    # ── Instant (<1ms) Vector Dimension Highlight Overlay ────────────────────
    def _set_dim_highlight(self, dim_key: Optional[str]) -> None:
        if self.active_dim_key == dim_key:
            return
        self.active_dim_key = dim_key
        self._draw_dimension_overlay()

    def _draw_dimension_overlay(self) -> None:
        self.cv.delete("dim_overlay")
        if not self.active_dim_key or not self._net_placements:
            return
        for net, off_x, off_y in self._net_placements:
            anchors = net.dim_anchors.get(self.active_dim_key, [])
            for anc in anchors:
                x1, y1 = anc.p1
                x2, y2 = anc.p2
                dx, dy = x2 - x1, y2 - y1
                length = math.hypot(dx, dy)
                if length < 0.01:
                    continue
                nx, ny = -dy / length, dx / length
                ox, oy = nx * anc.offset, ny * anc.offset

                sx1, sy1 = self._mm_to_screen(off_x + x1 + ox, off_y + y1 + oy)
                sx2, sy2 = self._mm_to_screen(off_x + x2 + ox, off_y + y2 + oy)

                # Extension ticks
                tick = 8.0
                self.cv.create_line(
                    sx1 - nx * tick, sy1 - ny * tick, sx1 + nx * tick, sy1 + ny * tick,
                    fill=theme.DIE_DIM_COLOR, width=2, tags="dim_overlay",
                )
                self.cv.create_line(
                    sx2 - nx * tick, sy2 - ny * tick, sx2 + nx * tick, sy2 + ny * tick,
                    fill=theme.DIE_DIM_COLOR, width=2, tags="dim_overlay",
                )
                # Double-headed glowing amber arrow
                self.cv.create_line(
                    sx1, sy1, sx2, sy2,
                    fill=theme.DIE_DIM_COLOR, width=3, arrow=tk.BOTH, arrowshape=(9, 11, 4), tags="dim_overlay",
                )
                # Dimension pill badge
                mx, my = (sx1 + sx2) / 2.0, (sy1 + sy2) / 2.0
                bw = max(58, len(anc.label) * 6.5 + 14)
                self.cv.create_rectangle(
                    mx - bw / 2, my - 11, mx + bw / 2, my + 11,
                    fill="#261E03", outline=theme.DIE_DIM_COLOR, width=1.5, tags="dim_overlay",
                )
                self.cv.create_text(
                    mx, my, text=anc.label, fill=theme.DIE_DIM_COLOR, font=("Segoe UI", 8, "bold"), tags="dim_overlay"
                )

    # ══════════════════════════════════════════════════════════════════════
    #  Canvas Interactions (Click Select, Hover, Zoom, Pan)
    # ══════════════════════════════════════════════════════════════════════
    def _hit_test_face(self, sx: float, sy: float) -> Optional[BoxFace]:
        mx, my = self._screen_to_mm(sx, sy)
        for net, off_x, off_y in self._net_placements:
            lx, ly = mx - off_x, my - off_y
            for face in net.faces:
                if face.kind == "glue":
                    continue
                if point_in_polygon(lx, ly, face.polygon):
                    return face
        return None

    def _hit_test_upload_btn(self, sx: float, sy: float) -> Optional[str]:
        for fid, x0, y0, x1, y1 in self._upload_btn_rects:
            if x0 <= sx <= x1 and y0 <= sy <= y1:
                return fid
        return None

    def _on_canvas_click(self, event) -> None:
        if self.preview_mode.get() == "3d":
            self._drag_3d_last = (event.x, event.y)
            self.cv.config(cursor="fleur")
            return
        # Direct click on [+ Görsel] badge opens image picker immediately
        btn_fid = self._hit_test_upload_btn(event.x, event.y)
        if btn_fid:
            self._sync_face_ui_from_style(btn_fid)
            self.notebook.select(1)
            self._render_vector_overlays()
            self._load_face_image()
            return

        face = self._hit_test_face(event.x, event.y)
        if face:
            self._sync_face_ui_from_style(face.id)
            self.notebook.select(1)  # Switch neatly to Yüzey & Tasarım tab
            self._render_vector_overlays()

    def _on_canvas_b1_motion(self, event) -> None:
        if self.preview_mode.get() != "3d" or not self._drag_3d_last:
            return
        dx = event.x - self._drag_3d_last[0]
        dy = event.y - self._drag_3d_last[1]
        self._drag_3d_last = (event.x, event.y)
        self._yaw_3d = (self._yaw_3d + dx * 0.65) % 360.0
        self._pitch_3d = max(-80.0, min(80.0, self._pitch_3d + dy * 0.55))
        self._render_3d_canvas()

    def _on_canvas_b1_release(self, _event) -> None:
        if self.preview_mode.get() == "3d":
            self._drag_3d_last = None
            self.cv.config(cursor="hand2")

    def _on_canvas_double_click(self, event) -> None:
        if self.preview_mode.get() == "3d":
            self._set_3d_camera(-34.0, 22.0)
            return
        face = self._hit_test_face(event.x, event.y)
        if face:
            self._sync_face_ui_from_style(face.id)
            self.notebook.select(1)
            self._render_vector_overlays()
            self._load_face_image()

    def _on_canvas_motion(self, event) -> None:
        if self.preview_mode.get() == "3d":
            return
        btn_fid = self._hit_test_upload_btn(event.x, event.y)
        face = self._hit_test_face(event.x, event.y)
        new_id = face.id if face else None
        if new_id != self.hovered_face_id or btn_fid != self.hovered_upload_face_id:
            self.hovered_face_id = new_id
            self.hovered_upload_face_id = btn_fid
            self.cv.config(cursor="hand2" if btn_fid else "crosshair")
            self.lbl_hover_face.config(
                text=f"Yüzey: {face.label} ({face.rect[2]:.1f}×{face.rect[3]:.1f} mm) — Çift tık: Görsel yükle"
                if face
                else ""
            )
            self._render_vector_overlays()

    def _on_canvas_leave(self, _event) -> None:
        if self.hovered_face_id is not None or self.hovered_upload_face_id is not None:
            self.hovered_face_id = None
            self.hovered_upload_face_id = None
            self.cv.config(cursor="crosshair")
            self.lbl_hover_face.config(text="")
            self._render_vector_overlays()

    def _step_zoom(self, mult: float, anchor_xy: Optional[tuple[float, float]] = None) -> None:
        if self.preview_mode.get() == "3d":
            self._zoom_3d = max(0.45, min(2.4, self._zoom_3d * mult))
            self._render_3d_canvas()
            return
        old_zoom = self._zoom_factor
        new_zoom = max(0.3, min(8.0, old_zoom * mult))
        if abs(new_zoom - old_zoom) < 1e-6:
            return
        self._auto_fit = False
        if anchor_xy is not None:
            ax, ay = anchor_xy
            cw = max(200, self.cv.winfo_width())
            ch = max(200, self.cv.winfo_height())
            ratio = new_zoom / old_zoom
            self._pan_px_x = (ax - cw / 2.0) * (1.0 - ratio) + self._pan_px_x * ratio
            self._pan_px_y = (ay - ch / 2.0) * (1.0 - ratio) + self._pan_px_y * ratio
        self._zoom_factor = new_zoom
        self._render_canvas()

    def _reset_view(self) -> None:
        if self.preview_mode.get() == "3d":
            self._zoom_3d = 1.0
            self._yaw_3d = -34.0
            self._pitch_3d = 22.0
            self._render_3d_canvas()
            return
        self._auto_fit = True
        self._zoom_factor = 1.0
        self._pan_px_x = 0.0
        self._pan_px_y = 0.0
        self._render_canvas()

    # ── 3D Preview & Foamcore Helpers ────────────────────────────────────────
    def _on_preview_mode_changed(self) -> None:
        if self.preview_mode.get() == "3d":
            self._tex_3d_dirty = True
            if not self.bar_3d.winfo_ismapped():
                self.bar_3d.pack(fill="x", after=self.wb_sep)
            self.cv.config(cursor="hand2")
            self.lbl_canvas_hint.config(
                text="Sol tuş sürükle: 3D döndür  •  Çift tık: İzometrik sıfırla  •  Tekerlek: Yakınlaştır"
            )
            self._render_3d_canvas()
        else:
            self.bar_3d.pack_forget()
            self.cv.config(cursor="crosshair")
            self.lbl_canvas_hint.config(
                text="Sol tık: Yüzey seç  •  Çift tık / [+ Görsel]: Görsel yükle  •  Tekerlek: Zoom  •  Sağ/Orta tuş: Kaydır"
            )
            self._render_canvas()

    def _set_3d_camera(self, yaw: float, pitch: float) -> None:
        self._yaw_3d = yaw
        self._pitch_3d = pitch
        self._render_3d_canvas()

    def _collect_3d_dims(self) -> dict[str, float]:
        bt = self.box_type.get()
        if bt == "lid_box":
            return {
                "W": self.lb_w.get(),
                "L": self.lb_l.get(),
                "base_h": self.lb_base_h.get(),
                "lid_h": self.lb_lid_h.get(),
                "clearance": self.lb_clearance.get(),
                "thickness": self.lb_thickness.get(),
            }
        if bt == "slipcase":
            return {
                "W": self.sc_w.get(),
                "H": self.sc_h.get(),
                "D": self.sc_d.get(),
                "closed_bottom": 1.0 if self.sc_closed_bot.get() else 0.0,
            }
        if bt == "token_tray":
            return {"W": self.tr_w.get(), "L": self.tr_l.get(), "H": self.tr_h.get()}
        if bt == "divider":
            return {
                "W": self.dv_w.get(),
                "H": self.dv_h.get(),
                "tab_w": self.dv_tab_w.get(),
                "tab_h": self.dv_tab_h.get(),
                "tab_pos": self.dv_tab_pos.get(),
            }
        return {"W": self.cb_w.get(), "H": self.cb_h.get(), "D": self.cb_d.get()}

    def _render_3d_canvas(self) -> None:
        cw = max(220, self.cv.winfo_width())
        ch = max(220, self.cv.winfo_height())
        bt = self.box_type.get()

        if self._tex_3d_dirty:
            # Ensure both lid & base nets have textures for Box with Lid
            nets = list(self._current_nets)
            if bt == "lid_box" and len(nets) < 2:
                try:
                    lid_n, base_n = build_box_with_lid_nets(
                        self.lb_w.get(), self.lb_l.get(), self.lb_base_h.get(), self.lb_lid_h.get(),
                        self.lb_thickness.get(), self.lb_clearance.get(),
                    )
                    nets = [lid_n, base_n]
                except Exception:
                    pass
            self._tex_3d_cache = build_face_texture_map(nets, self.face_styles, self.global_bg_color.get())
            self._tex_3d_dirty = False

        quads = build_box_3d_quads(bt, self._collect_3d_dims(), lid_open_ratio=float(self.lid_open_3d.get()))
        img = render_box_3d_image(
            quads,
            self._tex_3d_cache,
            cw,
            ch,
            yaw_deg=self._yaw_3d,
            pitch_deg=self._pitch_3d,
            zoom=self._zoom_3d,
            bg_hex=theme.BG_CANVAS,
        )
        self._photo_3d = ImageTk.PhotoImage(img)
        self.cv.delete("all")
        self.cv.create_image(0, 0, image=self._photo_3d, anchor="nw")
        self.lbl_zoom.config(text=f"3D {int(self._zoom_3d * 100)}%")

    def _sync_foamcore_from_box(self) -> None:
        bt = self.box_type.get()
        if bt == "lid_box":
            self.fc_w.set(self.lb_w.get())
            self.fc_l.set(self.lb_l.get())
            self.fc_h.set(self.lb_base_h.get())
        elif bt == "token_tray":
            self.fc_w.set(self.tr_w.get())
            self.fc_l.set(self.tr_l.get())
            self.fc_h.set(self.tr_h.get())
        elif bt == "slipcase":
            self.fc_w.set(self.sc_w.get())
            self.fc_l.set(self.sc_h.get())
            self.fc_h.set(self.sc_d.get())
        else:
            self.fc_w.set(self.cb_w.get())
            self.fc_l.set(self.cb_h.get())
            self.fc_h.set(self.cb_d.get())
        self._refresh_foamcore_plan()

    def _refresh_foamcore_plan(self) -> None:
        if not hasattr(self, "fc_text"):
            return
        try:
            plan = calculate_foamcore_insert(
                self.fc_w.get(),
                self.fc_l.get(),
                self.fc_h.get(),
                self.fc_t.get(),
                self.fc_cols.get(),
                self.fc_rows.get(),
                self.fc_bottom.get(),
            )
            txt = plan.to_text()
        except Exception as e:
            txt = f"Hesaplama hatası: {e}"
        self.fc_text.config(state="normal")
        self.fc_text.delete("1.0", tk.END)
        self.fc_text.insert("1.0", txt)
        self.fc_text.config(state="disabled")

    def _copy_foamcore_list(self) -> None:
        txt = self.fc_text.get("1.0", tk.END).strip()
        self.clipboard_clear()
        self.clipboard_append(txt)
        self._set_status("✓ Foamcore kesim listesi panoya kopyalandı.")

    def _save_foamcore_txt(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Foamcore Kesim Listesini Kaydet",
            initialfile="foamcore_kesim_listesi.txt",
            defaultextension=".txt",
            filetypes=[("Metin Dosyası", "*.txt")],
        )
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.fc_text.get("1.0", tk.END).strip() + "\n")
        self._set_status(f"✓ Kesim listesi kaydedildi: {os.path.basename(path)}")

    def _on_pan_start(self, event) -> None:
        self._drag_last = (event.x, event.y)
        self.cv.config(cursor="fleur")

    def _on_pan_move(self, event) -> None:
        if not self._drag_last:
            return
        dx = event.x - self._drag_last[0]
        dy = event.y - self._drag_last[1]
        if dx == 0 and dy == 0:
            return
        self._drag_last = (event.x, event.y)
        self._auto_fit = False
        self._pan_px_x += dx
        self._pan_px_y += dy
        self._origin_px_x += dx
        self._origin_px_y += dy
        # Instant live visual pan on canvas (<0.2ms)
        self.cv.move("all", dx, dy)
        # Shift cached upload button hit boxes too
        self._upload_btn_rects = [
            (fid, x0 + dx, y0 + dy, x1 + dx, y1 + dy) for fid, x0, y0, x1, y1 in self._upload_btn_rects
        ]
        # Trailing throttle (never cancels an in-flight refresh) so clipped edges fill in smoothly
        if self._pan_throttle_after is None:
            self._pan_throttle_after = self.after(60, self._pan_refresh)

    def _pan_refresh(self) -> None:
        self._pan_throttle_after = None
        self._render_canvas()

    def _on_pan_end(self, _event) -> None:
        self._drag_last = None
        self.cv.config(cursor="crosshair")
        if self._pan_throttle_after:
            try:
                self.after_cancel(self._pan_throttle_after)
            except Exception:
                pass
            self._pan_throttle_after = None
        self._render_canvas()

    def handle_mousewheel(self, event) -> bool:
        widget = event.widget
        if isinstance(widget, (tk.Text, tk.Listbox, ttk.Combobox, tk.Spinbox)):
            return False
        w = widget
        while w is not None:
            if w == self.cv:
                self._step_zoom(1.14 if event.delta > 0 else 0.88, anchor_xy=(event.x, event.y))
                return True
            if w == self.notebook:
                idx = self.notebook.index("current")
                canvases = (self.dim_canvas, self.face_canvas, self.paper_canvas, self.fc_canvas)
                if 0 <= idx < len(canvases):
                    canvases[idx].yview_scroll(int(-1 * (event.delta / 120)), "units")
                    return True
            w = getattr(w, "master", None)
        return False

    # ══════════════════════════════════════════════════════════════════════
    #  Exports (PDF, SVG, PNG) & Project JSON Save/Load
    # ══════════════════════════════════════════════════════════════════════
    def _set_status(self, text: str) -> None:
        try:
            self.after(0, lambda: self.lbl_status.config(text=text))
        except Exception:
            pass

    def _set_progress(self, val: float, maximum: float = 100.0) -> None:
        try:
            self.after(0, lambda: self.progress.config(maximum=max(1.0, maximum), value=val))
        except Exception:
            pass

    def _export_pdf_thread(self) -> None:
        if not self._current_nets:
            return
        name_map = {
            "card_box": "kart_kutusu.pdf",
            "lid_box": "kapakli_kutu.pdf",
            "slipcase": "slipcase_kilif.pdf",
            "token_tray": "token_tepsisi.pdf",
            "divider": "kart_ayirici.pdf",
        }
        default_name = name_map.get(self.box_type.get(), "kutu_sablon.pdf")
        out_path = filedialog.asksaveasfilename(
            title="Kutu Şablonunu PDF Kaydet",
            initialfile=default_name,
            defaultextension=".pdf",
            filetypes=[("PDF Dosyası", "*.pdf")],
        )
        if not out_path:
            return

        cfg = self._build_export_config()
        nets = list(self._current_nets)
        styles = {k: FaceStyle.from_dict(v.to_dict()) for k, v in self.face_styles.items()}

        self.btn_export_pdf.config(state="disabled", text="Hazırlanıyor...")
        self._set_progress(0, 100)

        def _worker():
            try:
                pages = export_box_pdf(
                    nets,
                    styles,
                    cfg,
                    out_path,
                    on_progress=lambda d, t, msg: (self._set_progress(d, t), self._set_status(msg)),
                )
                self._set_progress(100, 100)
                self._set_status(f"✓ PDF kaydedildi ({pages} sayfa): {os.path.basename(out_path)}")
                self.after(
                    0,
                    lambda: messagebox.showinfo(
                        "Başarılı", f"Kutu PDF şablonu kaydedildi!\n({pages} sayfa)\n{out_path}"
                    ),
                )
            except Exception as e:
                self._set_status(f"HATA: {e}")
                self.after(0, lambda err=e: messagebox.showerror("Hata", f"PDF oluşturulamadı:\n{err}"))
            finally:
                self.after(0, lambda: self.btn_export_pdf.config(state="normal", text="PDF olarak kaydet"))

        threading.Thread(target=_worker, daemon=True).start()

    def _export_svg(self) -> None:
        if not self._current_nets:
            return
        out_path = filedialog.asksaveasfilename(
            title="Vektörel SVG Kaydet",
            initialfile="kutu_sablon.svg",
            defaultextension=".svg",
            filetypes=[("SVG Vektör Dosyası", "*.svg")],
        )
        if not out_path:
            return
        cfg = self._build_export_config()
        try:
            if len(self._current_nets) == 1:
                export_box_svg(self._current_nets[0], self.face_styles, cfg, out_path)
                msg = f"SVG kaydedildi:\n{out_path}"
            else:
                base, ext = os.path.splitext(out_path)
                p_lid = f"{base}_kapak{ext}"
                p_base = f"{base}_taban{ext}"
                export_box_svg(self._current_nets[0], self.face_styles, cfg, p_lid)
                export_box_svg(self._current_nets[1], self.face_styles, cfg, p_base)
                msg = f"2 SVG dosyası kaydedildi:\n• {os.path.basename(p_lid)}\n• {os.path.basename(p_base)}"
            self._set_status("✓ SVG başarıyla kaydedildi.")
            messagebox.showinfo("Başarılı", msg)
        except Exception as e:
            messagebox.showerror("Hata", f"SVG kaydedilemedi:\n{e}")

    def _export_png_thread(self) -> None:
        if not self._current_nets:
            return
        out_path = filedialog.asksaveasfilename(
            title="Yüksek DPI PNG Kaydet",
            initialfile="kutu_sablon.png",
            defaultextension=".png",
            filetypes=[("PNG Görseli", "*.png")],
        )
        if not out_path:
            return
        cfg = self._build_export_config()
        nets = list(self._current_nets)
        styles = {k: FaceStyle.from_dict(v.to_dict()) for k, v in self.face_styles.items()}
        self.btn_export_png.config(state="disabled")
        self._set_status(f"PNG ({cfg.dpi} DPI) işleniyor...")

        def _worker():
            try:
                if len(nets) == 1:
                    w, h = export_box_png(nets[0], styles, cfg, out_path)
                    msg = f"PNG kaydedildi ({w}×{h} px, {cfg.dpi} DPI):\n{out_path}"
                else:
                    base, ext = os.path.splitext(out_path)
                    p_lid = f"{base}_kapak{ext}"
                    p_base = f"{base}_taban{ext}"
                    export_box_png(nets[0], styles, cfg, p_lid)
                    export_box_png(nets[1], styles, cfg, p_base)
                    msg = f"2 PNG dosyası kaydedildi ({cfg.dpi} DPI):\n• {os.path.basename(p_lid)}\n• {os.path.basename(p_base)}"
                self._set_status("✓ PNG başarıyla kaydedildi.")
                self.after(0, lambda: messagebox.showinfo("Başarılı", msg))
            except Exception as e:
                self._set_status(f"HATA: {e}")
                self.after(0, lambda err=e: messagebox.showerror("Hata", f"PNG kaydedilemedi:\n{err}"))
            finally:
                self.after(0, lambda: self.btn_export_png.config(state="normal"))

        threading.Thread(target=_worker, daemon=True).start()

    def _save_project_json(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Kutu Projesini Kaydet",
            defaultextension=".json",
            filetypes=[("Kutu Proje Dosyası", "*.json")],
        )
        if not path:
            return
        data = {
            "app": "UltimatePnPStudio.BoxDesigner",
            "version": 1,
            "box_type": self.box_type.get(),
            "lid_view_mode": self.lid_view_mode.get(),
            "card_box": {
                "w": self.cb_w.get(),
                "h": self.cb_h.get(),
                "d": self.cb_d.get(),
                "thickness": self.cb_thickness.get(),
                "glue": self.cb_glue.get(),
                "tuck": self.cb_tuck.get(),
                "notch": self.cb_notch.get(),
                "both_ends": self.cb_both_ends.get(),
            },
            "lid_box": {
                "w": self.lb_w.get(),
                "l": self.lb_l.get(),
                "base_h": self.lb_base_h.get(),
                "lid_h": self.lb_lid_h.get(),
                "clearance": self.lb_clearance.get(),
                "thickness": self.lb_thickness.get(),
            },
            "slipcase": {
                "w": self.sc_w.get(),
                "h": self.sc_h.get(),
                "d": self.sc_d.get(),
                "glue": self.sc_glue.get(),
                "notch": self.sc_notch.get(),
                "closed_bottom": self.sc_closed_bot.get(),
            },
            "token_tray": {
                "w": self.tr_w.get(),
                "l": self.tr_l.get(),
                "h": self.tr_h.get(),
            },
            "divider": {
                "w": self.dv_w.get(),
                "h": self.dv_h.get(),
                "tab_w": self.dv_tab_w.get(),
                "tab_h": self.dv_tab_h.get(),
                "tab_pos": self.dv_tab_pos.get(),
            },
            "export": {
                "page_size_name": self.page_size_name.get(),
                "custom_page_w": self.custom_page_w.get(),
                "custom_page_h": self.custom_page_h.get(),
                "dpi": self.export_dpi.get(),
                "bleed_mm": self.bleed_mm.get(),
                "margin_mm": self.margin_mm.get(),
                "poster_tiling": self.poster_tiling.get(),
                "tile_overlap_mm": self.tile_overlap_mm.get(),
                "global_bg_color": self.global_bg_color.get(),
                "cut_line_color": self.cut_line_color.get(),
                "fold_line_color": self.fold_line_color.get(),
                "draw_cut_lines": self.draw_cut_lines.get(),
                "draw_fold_lines": self.draw_fold_lines.get(),
            },
            "face_styles": {fid: st.to_dict() for fid, st in self.face_styles.items()},
        }
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            self._set_status(f"✓ Proje kaydedildi: {os.path.basename(path)}")
        except Exception as e:
            messagebox.showerror("Hata", f"Proje kaydedilemedi:\n{e}")

    def _load_project_json(self) -> None:
        path = filedialog.askopenfilename(title="Kutu Projesi Yükle", filetypes=[("Kutu Proje Dosyası", "*.json")])
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            messagebox.showerror("Hata", f"Proje okunamadı:\n{e}")
            return

        self.box_type.set(data.get("box_type", "card_box"))
        self.lid_view_mode.set(data.get("lid_view_mode", "both"))
        self._toggle_box_type_panels()

        cb = data.get("card_box", {})
        self.cb_w.set(cb.get("w", self.cb_w.get()))
        self.cb_h.set(cb.get("h", self.cb_h.get()))
        self.cb_d.set(cb.get("d", self.cb_d.get()))
        self.cb_thickness.set(cb.get("thickness", self.cb_thickness.get()))
        self.cb_glue.set(cb.get("glue", self.cb_glue.get()))
        self.cb_tuck.set(cb.get("tuck", self.cb_tuck.get()))
        self.cb_notch.set(cb.get("notch", self.cb_notch.get()))
        self.cb_both_ends.set(cb.get("both_ends", self.cb_both_ends.get()))

        lb = data.get("lid_box", {})
        self.lb_w.set(lb.get("w", self.lb_w.get()))
        self.lb_l.set(lb.get("l", self.lb_l.get()))
        self.lb_base_h.set(lb.get("base_h", self.lb_base_h.get()))
        self.lb_lid_h.set(lb.get("lid_h", self.lb_lid_h.get()))
        self.lb_clearance.set(lb.get("clearance", self.lb_clearance.get()))
        self.lb_thickness.set(lb.get("thickness", self.lb_thickness.get()))

        sc = data.get("slipcase", {})
        self.sc_w.set(sc.get("w", self.sc_w.get()))
        self.sc_h.set(sc.get("h", self.sc_h.get()))
        self.sc_d.set(sc.get("d", self.sc_d.get()))
        self.sc_glue.set(sc.get("glue", self.sc_glue.get()))
        self.sc_notch.set(sc.get("notch", self.sc_notch.get()))
        self.sc_closed_bot.set(sc.get("closed_bottom", self.sc_closed_bot.get()))

        tr = data.get("token_tray", {})
        self.tr_w.set(tr.get("w", self.tr_w.get()))
        self.tr_l.set(tr.get("l", self.tr_l.get()))
        self.tr_h.set(tr.get("h", self.tr_h.get()))

        dv = data.get("divider", {})
        self.dv_w.set(dv.get("w", self.dv_w.get()))
        self.dv_h.set(dv.get("h", self.dv_h.get()))
        self.dv_tab_w.set(dv.get("tab_w", self.dv_tab_w.get()))
        self.dv_tab_h.set(dv.get("tab_h", self.dv_tab_h.get()))
        self.dv_tab_pos.set(dv.get("tab_pos", self.dv_tab_pos.get()))

        ex = data.get("export", {})
        self.page_size_name.set(ex.get("page_size_name", self.page_size_name.get()))
        self.custom_page_w.set(ex.get("custom_page_w", self.custom_page_w.get()))
        self.custom_page_h.set(ex.get("custom_page_h", self.custom_page_h.get()))
        self.export_dpi.set(ex.get("dpi", self.export_dpi.get()))
        self.bleed_mm.set(ex.get("bleed_mm", self.bleed_mm.get()))
        self.margin_mm.set(ex.get("margin_mm", self.margin_mm.get()))
        self.poster_tiling.set(ex.get("poster_tiling", self.poster_tiling.get()))
        self.tile_overlap_mm.set(ex.get("tile_overlap_mm", self.tile_overlap_mm.get()))
        self.global_bg_color.set(ex.get("global_bg_color", self.global_bg_color.get()))
        self.global_bg_swatch.config(bg=self.global_bg_color.get())
        self.cut_line_color.set(ex.get("cut_line_color", self.cut_line_color.get()))
        self.cut_swatch.config(bg=self.cut_line_color.get())
        self.fold_line_color.set(ex.get("fold_line_color", self.fold_line_color.get()))
        self.fold_swatch.config(bg=self.fold_line_color.get())
        self.draw_cut_lines.set(ex.get("draw_cut_lines", self.draw_cut_lines.get()))
        self.draw_fold_lines.set(ex.get("draw_fold_lines", self.draw_fold_lines.get()))

        self.face_styles = {
            fid: FaceStyle.from_dict(st) for fid, st in data.get("face_styles", {}).items()
        }
        self._rebuild_geometry_and_redraw(fit=True)
        self._set_status(f"✓ Proje yüklendi: {os.path.basename(path)}")
