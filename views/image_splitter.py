"""Module 3: TTS Raw Image / Sprite Sheet Splitter view.

Features:
- Instant vector grid & trim overlay over huge raw sheets (7000×7000+ px supported with zero lag)
- Live row (enlem) & column (boylam) controls + TTS standard presets (10×7, 10×5, 5×4, 4×4, 3×3)
- Click any cell to give it a custom filename (Enter/Tab auto-advances to next cell); unnamed cells default to 1, 2, 3...
- Right-click any cell to exclude/skip + one-click automatic empty-cell detector
- TTS 70th-slot 'card_back' helper + outer margin & per-cell inner trim
- Prefix/suffix, zero-padding, .txt bulk name import
- Parallel ThreadPoolExecutor export (PNG/JPG/WEBP/BMP) + one-click handoff to Proxy Card Maker
"""

from __future__ import annotations

import os
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from PIL import Image, ImageTk

from core import theme
from core.widgets import (
    Segmented,
    Switch,
    make_btn,
    make_card_section,
    make_field_label,
    make_listbox,
    make_row,
    make_scrollable_frame,
    number_stepper,
    style_entry,
)
from engine.pdf_extractor import get_pdf_page_info, render_pdf_page
from engine.sheet_splitter import (
    EXPORT_FORMATS,
    TTS_GRID_PRESETS,
    CellBox,
    SplitConfig,
    compute_cell_boxes,
    compute_uniform_cuts,
    detect_empty_cells,
    export_split_cells,
    resolve_cell_stems,
)
from engine.tts_json import TtsDeckInfo, format_decklist_txt, parse_tts_json_file


class ImageSplitterView(tk.Frame):
    """Interactive Tabletop Simulator raw sprite/deck sheet splitter."""

    def __init__(self, parent: tk.Misc, app_shell=None):
        super().__init__(parent, bg=theme.BG_MAIN)
        self.app_shell = app_shell
        self.root = self.winfo_toplevel()

        # ── Source Image State ───────────────────────────────────────────────
        self.image_path_var = tk.StringVar(value="")
        self.output_dir_var = tk.StringVar(value="")
        self._orig_size: Optional[tuple[int, int]] = None
        self._proxy_pil: Optional[Image.Image] = None       # full-res (<=36MP) or 4096px proxy for pixel-sharp zoom
        self._viewport_photo: Optional[ImageTk.PhotoImage] = None
        self._last_export_dir: Optional[str] = None
        self._last_card_back: Optional[str] = None

        # ── Split Settings ───────────────────────────────────────────────────
        self.rows_var = tk.IntVar(value=7)
        self.cols_var = tk.IntVar(value=10)
        self.margin_top = tk.IntVar(value=0)
        self.margin_bottom = tk.IntVar(value=0)
        self.margin_left = tk.IntVar(value=0)
        self.margin_right = tk.IntVar(value=0)
        self.trim_x = tk.IntVar(value=0)
        self.trim_y = tk.IntVar(value=0)

        self.format_var = tk.StringVar(value="PNG")
        self.quality_var = tk.IntVar(value=92)
        self.prefix_var = tk.StringVar(value="")
        self.suffix_var = tk.StringVar(value="")
        self.start_index_var = tk.IntVar(value=1)
        self.zero_pad_var = tk.BooleanVar(value=False)
        self.last_is_back_var = tk.BooleanVar(value=False)

        # ── Per-Cell & Movable Cut-Line State ────────────────────────────────
        self.custom_names: dict[int, str] = {}
        self.skipped_cells: set[int] = set()
        self.selected_cell: Optional[int] = None
        self._cells: list[CellBox] = []
        self._stems: dict[int, str] = {}

        # Movable cut lines in original image pixel coords
        self._x_cuts: list[int] = []
        self._y_cuts: list[int] = []
        self._has_custom_cuts: bool = False
        self._selected_line: Optional[tuple[str, int]] = None   # ('v' | 'h', line_idx)
        self._hovered_line: Optional[tuple[str, int]] = None
        self._dragging_line: Optional[tuple[str, int]] = None

        # Inline cell editor var
        self.cell_name_var = tk.StringVar(value="")
        self._syncing_cell_entry = False

        # Canvas viewport transform
        self._zoom_factor: float = 1.0
        self._auto_fit: bool = True
        self._pan_px_x: float = 0.0
        self._pan_px_y: float = 0.0
        self._drag_last: Optional[tuple[int, int]] = None
        self._pan_throttle_after: Optional[str] = None
        self._img_origin_x: float = 0.0
        self._img_origin_y: float = 0.0
        self._disp_scale: float = 1.0
        self._overlay_after: Optional[str] = None
        self._full_after: Optional[str] = None

        # Faz 2: TTS JSON decks, Multi-Sheet Batch Queue & PDF temp cache
        self._tts_decks: list[TtsDeckInfo] = []
        self.tts_deck_var = tk.StringVar(value="")
        self._batch_sheets: list[str] = []
        self.batch_auto_empty = tk.BooleanVar(value=True)
        self._pdf_temp_files: list[str] = []

        # ── Build UI ─────────────────────────────────────────────────────────
        self._setup_ui()
        self._bind_traces()

    def handle_file_drop(self, paths: list[str]) -> None:
        """Accept dropped images (single -> load, multiple -> batch queue), PDF page, or TTS .json."""
        imgs = [p for p in paths if os.path.isfile(p) and p.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp"))]
        pdfs = [p for p in paths if os.path.isfile(p) and p.lower().endswith(".pdf")]
        jsons = [p for p in paths if os.path.isfile(p) and p.lower().endswith(".json")]

        if jsons:
            self._load_tts_json(jsons[0])
            self.notebook.select(1)
        if len(imgs) > 1:
            for p in imgs:
                if p not in self._batch_sheets:
                    self._batch_sheets.append(p)
            self._refresh_batch_listbox()
            self._load_source_image(imgs[0])
            self.lbl_status.config(text=f"{len(imgs)} sheet toplu bölme kuyruğuna eklendi.")
            return
        if imgs:
            self._load_source_image(imgs[0])
            return
        if pdfs:
            self._import_pdf_page(pdfs[0])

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
        self.paned.add(self.left_frame, minsize=410, width=455)

        # Top stats strip
        stats = tk.Frame(
            self.left_frame,
            bg=theme.BG_SURFACE,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
        )
        stats.pack(side="top", fill="x", pady=(0, 8))
        self.stat_vals: dict[str, tk.Label] = {}
        for i, (key, label, init) in enumerate(
            (("src", "kaynak (px)", "–"), ("cell", "kart boyutu (px)", "–"), ("active", "kaydedilecek", "0 / 0"))
        ):
            col = i * 2
            stats.grid_columnconfigure(col, weight=1, uniform="spstat")
            cell = tk.Frame(stats, bg=theme.BG_SURFACE)
            cell.grid(row=0, column=col, sticky="nsew")
            v = tk.Label(cell, text=init, font=theme.FONT_TITLE, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY)
            v.pack(pady=(8, 0))
            tk.Label(cell, text=label, font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED).pack(
                pady=(0, 8)
            )
            self.stat_vals[key] = v
            if i < 2:
                tk.Frame(stats, bg=theme.BORDER_COLOR, width=1).grid(row=0, column=col + 1, sticky="ns", pady=8)

        # Bottom Export Dock
        bottom_dock = tk.Frame(
            self.left_frame,
            bg=theme.BG_SURFACE,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
        )
        bottom_dock.pack(side="bottom", fill="x", pady=(8, 0))
        dock = tk.Frame(bottom_dock, bg=theme.BG_SURFACE, padx=12, pady=10)
        dock.pack(fill="x")

        btn_row = tk.Frame(dock, bg=theme.BG_SURFACE)
        btn_row.pack(fill="x")
        self.btn_export = make_btn(
            btn_row, "Görselleri Böl ve Kaydet", self._start_export, kind="primary", font=theme.FONT_CTA, pady=9, radius=8
        )
        self.btn_export.pack(side="left", fill="x", expand=True)

        if self.app_shell:
            self.btn_handoff = make_btn(
                dock,
                "Proxy Kart Oluşturucu'da Aç  →",
                self._handoff_to_proxy,
                kind="success",
                font=theme.FONT_BOLD,
                pady=6,
                radius=8,
            )
            self.btn_handoff.config(state="disabled")
            self.btn_handoff.pack(fill="x", pady=(6, 0))

        self.progress = ttk.Progressbar(dock, mode="determinate", style="Studio.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(8, 4))
        self.lbl_status = tk.Label(
            dock,
            text="Başlamak için Tabletop Simulator raw görselini seçin.",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            anchor="w",
        )
        self.lbl_status.pack(fill="x")

        # Notebook (2 scrollable tabs)
        self.notebook = ttk.Notebook(self.left_frame)
        self.notebook.pack(side="top", fill="both", expand=True)

        o_grid, self.grid_canvas, tab_grid = make_scrollable_frame(self.notebook, bg=theme.BG_PANEL)
        self.notebook.add(o_grid, text="Izgara & Kesim")

        o_name, self.name_canvas, tab_name = make_scrollable_frame(self.notebook, bg=theme.BG_PANEL)
        self.notebook.add(o_name, text="İsimlendirme & Çıktı")

        self._build_tab_grid(tab_grid)
        self._build_tab_naming(tab_name)

        # ── Right Panel: Live Grid Preview Workbench ─────────────────────────
        self.right_frame = tk.Frame(
            self.paned, bg=theme.BG_PANEL, highlightbackground=theme.BORDER_COLOR, highlightthickness=1
        )
        self.paned.add(self.right_frame, minsize=460)

        # Toolbar
        wb_bar = tk.Frame(self.right_frame, bg=theme.BG_PANEL, padx=14, pady=9)
        wb_bar.pack(fill="x")
        tk.Label(wb_bar, text="Kesim Önizleme", font=theme.FONT_H2, bg=theme.BG_PANEL, fg=theme.FG_PRIMARY).pack(
            side="left"
        )
        tk.Label(
            wb_bar,
            text="Çizgiye tıkla + Ok tuşları: 1px (Shift: 10px)  •  Hücre tık: İsim  •  Sağ tık: Dışla",
            font=theme.FONT_SMALL,
            bg=theme.BG_PANEL,
            fg=theme.FG_MUTED,
        ).pack(side="left", padx=(12, 0))

        zoom_bar = tk.Frame(wb_bar, bg=theme.BG_PANEL)
        zoom_bar.pack(side="right")
        make_btn(
            zoom_bar, "Çizgileri Eşitle", self._reset_custom_cuts, kind="ghost", font=theme.FONT_SMALL, pady=3, padx=8
        ).pack(side="left", padx=(0, 8))
        make_btn(zoom_bar, "−", lambda: self._step_zoom(0.85), pady=3, padx=9).pack(side="left", padx=2)
        self.lbl_zoom = tk.Label(
            zoom_bar, text="Sığdır", font=theme.FONT_SMALL, bg=theme.BG_INPUT, fg=theme.ACCENT_BLUE, width=7, pady=3
        )
        self.lbl_zoom.pack(side="left", padx=2)
        make_btn(zoom_bar, "+", lambda: self._step_zoom(1.18), pady=3, padx=9).pack(side="left", padx=2)
        make_btn(zoom_bar, "Sığdır", self._reset_view, kind="ghost", font=theme.FONT_SMALL, pady=3, padx=9).pack(
            side="left", padx=(6, 0)
        )

        # Inline Quick-Rename Bar (always accessible above canvas)
        rename_bar = tk.Frame(
            self.right_frame,
            bg=theme.BG_SURFACE,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
            padx=12,
            pady=7,
        )
        rename_bar.pack(fill="x", padx=12, pady=(0, 8))

        self.lbl_sel_cell = tk.Label(
            rename_bar,
            text="Hücre seçilmedi",
            font=theme.FONT_BOLD,
            bg=theme.BG_SURFACE,
            fg=theme.ACCENT_BLUE,
            width=18,
            anchor="w",
        )
        self.lbl_sel_cell.pack(side="left")

        tk.Label(rename_bar, text="Özel ad:", font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED).pack(
            side="left", padx=(4, 6)
        )
        self.ent_cell_name = tk.Entry(rename_bar, textvariable=self.cell_name_var)
        style_entry(self.ent_cell_name)
        self.ent_cell_name.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 8))
        self.ent_cell_name.bind("<KeyRelease>", self._on_cell_name_typed)
        self.ent_cell_name.bind("<Return>", lambda e: self._step_selected_cell(1))
        self.ent_cell_name.bind("<Tab>", self._on_cell_tab_next)

        make_btn(rename_bar, "◀", lambda: self._step_selected_cell(-1), pady=3, padx=8).pack(side="left", padx=2)
        make_btn(rename_bar, "▶", lambda: self._step_selected_cell(1), pady=3, padx=8).pack(side="left", padx=2)
        self.btn_toggle_skip = make_btn(
            rename_bar, "Dışla", self._toggle_selected_skip, kind="danger", font=theme.FONT_SMALL, pady=3, padx=10
        )
        self.btn_toggle_skip.pack(side="left", padx=(6, 4))
        make_btn(
            rename_bar, "Sıfırla", self._clear_selected_name, kind="ghost", font=theme.FONT_SMALL, pady=3, padx=8
        ).pack(side="left")

        # Interactive Preview Canvas (takefocus=1 so arrow keys work when a cut line is selected)
        self.cv = tk.Canvas(
            self.right_frame, bg=theme.BG_CANVAS, highlightthickness=0, bd=0, cursor="crosshair", takefocus=1
        )
        self.cv.pack(fill="both", expand=True)

        self.cv.bind("<Configure>", lambda e: self._schedule_full_render())
        self.cv.bind("<ButtonPress-1>", self._on_canvas_left_press)
        self.cv.bind("<B1-Motion>", self._on_canvas_left_drag)
        self.cv.bind("<ButtonRelease-1>", self._on_canvas_left_release)
        self.cv.bind("<Motion>", self._on_canvas_motion)
        self.cv.bind("<Leave>", self._on_canvas_leave)
        self.cv.bind("<Button-3>", self._on_canvas_right_click)
        self.cv.bind("<ButtonPress-2>", self._on_pan_start)
        self.cv.bind("<B2-Motion>", self._on_pan_move)
        self.cv.bind("<ButtonRelease-2>", self._on_pan_end)
        self.cv.bind("<Shift-ButtonPress-1>", self._on_pan_start)
        self.cv.bind("<Shift-B1-Motion>", self._on_pan_move)
        self.cv.bind("<Shift-ButtonRelease-1>", self._on_pan_end)

        # Arrow-key 1px (Shift: 10px) nudging for selected cut line
        self.cv.bind("<Left>", lambda e: self._nudge_selected_line("v", -1))
        self.cv.bind("<Right>", lambda e: self._nudge_selected_line("v", 1))
        self.cv.bind("<Up>", lambda e: self._nudge_selected_line("h", -1))
        self.cv.bind("<Down>", lambda e: self._nudge_selected_line("h", 1))
        self.cv.bind("<Shift-Left>", lambda e: self._nudge_selected_line("v", -10))
        self.cv.bind("<Shift-Right>", lambda e: self._nudge_selected_line("v", 10))
        self.cv.bind("<Shift-Up>", lambda e: self._nudge_selected_line("h", -10))
        self.cv.bind("<Shift-Down>", lambda e: self._nudge_selected_line("h", 10))
        self.cv.bind("<Escape>", lambda e: self._deselect_line())

        self._build_empty_overlay()
        self._show_empty_overlay(True)

    def _build_empty_overlay(self) -> None:
        f = self.empty_overlay = tk.Frame(self.right_frame, bg=theme.BG_CANVAS)
        tk.Label(f, text="Raw TTS görseli yüklenmedi", font=theme.FONT_H2, bg=theme.BG_CANVAS, fg=theme.FG_PRIMARY).pack(
            pady=(0, 6)
        )
        tk.Label(
            f,
            text="Tabletop Simulator'dan export edilen kart tablosunu seçin.\nSatır/sütun çizgileri ve numaralar anında görünecektir.",
            font=theme.FONT_UI,
            bg=theme.BG_CANVAS,
            fg=theme.FG_MUTED,
            justify="center",
        ).pack()
        make_btn(f, "Raw Görsel Seç…", self._browse_source_image, kind="primary", padx=22, pady=8, radius=9).pack(
            pady=(16, 0)
        )

    def _show_empty_overlay(self, show: bool) -> None:
        if show:
            self.empty_overlay.place(relx=0.5, rely=0.56, anchor="center")
            self.empty_overlay.lift()
        else:
            self.empty_overlay.place_forget()

    def _build_tab_grid(self, tab: tk.Frame) -> None:
        sec_src = make_card_section(tab, "Kaynak görsel (Raw Sheet)")
        s_row = tk.Frame(sec_src, bg=theme.BG_SURFACE)
        s_row.pack(fill="x")
        ent_src = tk.Entry(s_row, textvariable=self.image_path_var, state="readonly")
        style_entry(ent_src)
        ent_src.configure(readonlybackground=theme.BG_INPUT)
        ent_src.pack(side="left", fill="x", expand=True, ipady=5)
        make_btn(s_row, "Görsel seç…", self._browse_source_image, kind="primary").pack(side="left", padx=(8, 0))

        s_sub = tk.Frame(sec_src, bg=theme.BG_SURFACE)
        s_sub.pack(fill="x", pady=(6, 0))
        make_btn(
            s_sub, "PDF Sayfası İçe Aktar…", self._browse_pdf_page, kind="ghost", font=theme.FONT_SMALL, pady=4, padx=10
        ).pack(side="left", fill="x", expand=True, padx=(0, 4))
        make_btn(
            s_sub, "TTS .json Mod Oku…", self._browse_tts_json, kind="ghost", font=theme.FONT_SMALL, pady=4, padx=10
        ).pack(side="left", fill="x", expand=True, padx=(4, 0))

        # TTS Grid Presets + Rows/Cols
        sec_grid = make_card_section(tab, "Satır & Sütun kesim ızgarası")
        make_field_label(sec_grid, "Hızlı TTS preset'leri")
        p_wrap = tk.Frame(sec_grid, bg=theme.BG_SURFACE)
        p_wrap.pack(fill="x", pady=(4, 10))
        for i, (lbl, r_val, c_val) in enumerate(TTS_GRID_PRESETS):
            p_wrap.grid_columnconfigure(i % 3, weight=1)
            make_btn(
                p_wrap,
                lbl,
                lambda rv=r_val, cv=c_val: self._apply_preset(rv, cv),
                font=theme.FONT_SMALL,
                pady=4,
                padx=6,
            ).grid(row=i // 3, column=i % 3, sticky="ew", padx=2, pady=2)

        r1 = make_row(sec_grid, "Sütun sayısı / Boylam (Dikey)", pady=4)
        number_stepper(r1, self.cols_var, 1, 1, 30, integer=True, width=6).pack(side="right")
        r2 = make_row(sec_grid, "Satır sayısı / Enlem (Yatay)", pady=4)
        number_stepper(r2, self.rows_var, 1, 1, 30, integer=True, width=6).pack(side="right")

        # Smart TTS Tools (Auto-skip empty + Card back slot)
        sec_smart = make_card_section(tab, "Akıllı hücre temizleme")
        b_row = tk.Frame(sec_smart, bg=theme.BG_SURFACE)
        b_row.pack(fill="x", pady=(0, 8))
        make_btn(b_row, "Boş hücreleri otomatik atla", self._auto_detect_empty, kind="warn", pady=6).pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        make_btn(b_row, "Tümünü dahil et", self._clear_all_skips, kind="ghost", pady=6, padx=10).pack(side="left")

        cb_row = tk.Frame(sec_smart, bg=theme.BG_SURFACE)
        cb_row.pack(fill="x")
        sw_cb = Switch(cb_row, self.last_is_back_var)
        sw_cb.pack(side="left")
        lbl_cb = tk.Label(
            cb_row,
            text="Son hücreyi 'card_back' (arka yüz) olarak adlandır",
            font=theme.FONT_UI,
            bg=theme.BG_SURFACE,
            fg=theme.FG_PRIMARY,
            cursor="hand2",
        )
        lbl_cb.pack(side="left", padx=8)
        lbl_cb.bind("<Button-1>", lambda e: sw_cb.toggle())

        # Margins & Inner Trim
        sec_trim = make_card_section(tab, "Kenar boşluğu & iç kırpma (px)", hint="İstenmeyen çerçeveyi tıraşla")
        m_grid = tk.Frame(sec_trim, bg=theme.BG_SURFACE)
        m_grid.pack(fill="x", pady=(0, 8))
        for idx, (lbl, var) in enumerate(
            (("Dış Üst", self.margin_top), ("Dış Alt", self.margin_bottom), ("Dış Sol", self.margin_left), ("Dış Sağ", self.margin_right))
        ):
            r, c = divmod(idx, 2)
            m_grid.grid_columnconfigure(c, weight=1, uniform="mg")
            cell = tk.Frame(m_grid, bg=theme.BG_SURFACE)
            cell.grid(row=r, column=c, sticky="ew", padx=(0, 8) if c == 0 else 0, pady=2)
            make_field_label(cell, f"{lbl} (px)")
            number_stepper(cell, var, 2, 0, 1000, integer=True, width=5).pack(fill="x", pady=(2, 0))

        tk.Frame(sec_trim, bg=theme.BORDER_COLOR, height=1).pack(fill="x", pady=6)

        t_grid = tk.Frame(sec_trim, bg=theme.BG_SURFACE)
        t_grid.pack(fill="x", pady=(0, 6))
        for c, (lbl, var) in enumerate((("Kart içi yatay kırp (X px)", self.trim_x), ("Kart içi dikey kırp (Y px)", self.trim_y))):
            t_grid.grid_columnconfigure(c, weight=1, uniform="tr")
            cell = tk.Frame(t_grid, bg=theme.BG_SURFACE)
            cell.grid(row=0, column=c, sticky="ew", padx=(0, 8) if c == 0 else 0)
            make_field_label(cell, lbl)
            number_stepper(cell, var, 1, 0, 300, integer=True, width=5).pack(fill="x", pady=(2, 0))

        make_btn(sec_trim, "Kenar, kırpma ve çizgileri sıfırla", self._reset_margins_trim, kind="ghost", font=theme.FONT_SMALL, pady=4).pack(
            fill="x", pady=(4, 0)
        )

    def _build_tab_naming(self, tab: tk.Frame) -> None:
        sec_nm = make_card_section(tab, "Otomatik isimlendirme kuralı", hint="Özel ad verilmeyenler için")
        p_grid = tk.Frame(sec_nm, bg=theme.BG_SURFACE)
        p_grid.pack(fill="x", pady=(0, 8))
        for c, (lbl, var) in enumerate((("Önek (örn. Hero_)", self.prefix_var), ("Sonek (örn. _front)", self.suffix_var))):
            p_grid.grid_columnconfigure(c, weight=1, uniform="ps")
            cell = tk.Frame(p_grid, bg=theme.BG_SURFACE)
            cell.grid(row=0, column=c, sticky="ew", padx=(0, 8) if c == 0 else 0)
            make_field_label(cell, lbl)
            ent = tk.Entry(cell, textvariable=var)
            style_entry(ent)
            ent.pack(fill="x", pady=(3, 0), ipady=4)

        r_st = make_row(sec_nm, "Başlangıç numarası", pady=4)
        number_stepper(r_st, self.start_index_var, 1, 0, 9999, integer=True, width=6).pack(side="right")

        zp_row = tk.Frame(sec_nm, bg=theme.BG_SURFACE)
        zp_row.pack(fill="x", pady=(6, 0))
        sw_zp = Switch(zp_row, self.zero_pad_var)
        sw_zp.pack(side="left")
        lbl_zp = tk.Label(
            zp_row, text="Sıfır dolgu ekle (01, 02, 03…)", font=theme.FONT_UI, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY, cursor="hand2"
        )
        lbl_zp.pack(side="left", padx=8)
        lbl_zp.bind("<Button-1>", lambda e: sw_zp.toggle())

        # Bulk .txt naming
        sec_bulk = make_card_section(tab, "Toplu hücre isimlendirme (.txt)")
        tk.Label(
            sec_bulk,
            text="Her satırı 1. hücreden başlayarak sırayla atar (boş satırlar varsayılan numarayı korur).",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            wraplength=390,
            justify="left",
        ).pack(anchor="w", pady=(0, 8))
        br = tk.Frame(sec_bulk, bg=theme.BG_SURFACE)
        br.pack(fill="x")
        make_btn(br, ".txt listesi yükle", self._import_names_txt, kind="primary", pady=5).pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        make_btn(br, "Özel adları temizle", self._clear_all_custom_names, kind="danger", pady=5).pack(
            side="left", fill="x", expand=True
        )

        # Output folder & format
        sec_out = make_card_section(tab, "Çıktı klasörü ve görsel uzantısı")
        make_field_label(sec_out, "Çıktı klasörü")
        out_row = tk.Frame(sec_out, bg=theme.BG_SURFACE)
        out_row.pack(fill="x", pady=(3, 10))
        ent_out = tk.Entry(out_row, textvariable=self.output_dir_var)
        style_entry(ent_out)
        ent_out.pack(side="left", fill="x", expand=True, ipady=5)
        make_btn(out_row, "Gözat…", self._browse_output_dir).pack(side="left", padx=(8, 0))

        make_field_label(sec_out, "Kayıt uzantısı")
        Segmented(sec_out, [(k, k) for k in EXPORT_FORMATS.keys()], self.format_var).pack(fill="x", pady=(3, 10))

        rq = make_row(sec_out, "JPG / WEBP Kalitesi (50–100)", pady=2)
        number_stepper(rq, self.quality_var, 2, 50, 100, integer=True, width=6).pack(side="right")

        # Faz 2: TTS .json Mod/Save Deck Reader
        sec_tts = make_card_section(tab, "TTS .json Mod / Save Okuyucu", hint="Izgara + kart isimleri otomatik")
        tk.Label(
            sec_tts,
            text="Tabletop Simulator .json kaydından NumWidth/NumHeight ve tüm kart isimlerini çekin.",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            wraplength=390,
            justify="left",
        ).pack(anchor="w", pady=(0, 6))
        make_btn(sec_tts, "TTS .json Dosyası Seç…", self._browse_tts_json, kind="primary", pady=5).pack(
            fill="x", pady=(0, 6)
        )
        self.tts_deck_combo = ttk.Combobox(sec_tts, textvariable=self.tts_deck_var, state="readonly")
        self.tts_deck_combo.pack(fill="x", pady=(0, 6))
        t_btns = tk.Frame(sec_tts, bg=theme.BG_SURFACE)
        t_btns.pack(fill="x")
        make_btn(t_btns, "Desteyi Uygula", self._apply_selected_tts_deck, kind="warn", pady=5).pack(
            side="left", fill="x", expand=True, padx=(0, 4)
        )
        make_btn(t_btns, "Proxy .txt Kaydet", self._export_tts_decklist_txt, pady=5).pack(
            side="left", fill="x", expand=True, padx=(4, 0)
        )

        # Faz 2: Multi-Sheet Batch Split Queue
        sec_batch = make_card_section(tab, "Çoklu Sheet Kuyruğu (Batch Split)", hint="Sıralı numaralandırma")
        bl_wrap, self.batch_listbox = make_listbox(sec_batch, height=4)
        bl_wrap.pack(fill="x")
        b_ctrl = tk.Frame(sec_batch, bg=theme.BG_SURFACE)
        b_ctrl.pack(fill="x", pady=(6, 6))
        make_btn(b_ctrl, "+ Sheet Ekle", self._batch_add_sheets, kind="primary", pady=4, padx=10).pack(
            side="left", padx=(0, 4)
        )
        make_btn(b_ctrl, "Kaldır", self._batch_remove_sheet, kind="danger", pady=4, padx=8).pack(
            side="left", padx=(0, 4)
        )
        make_btn(b_ctrl, "Temizle", self._batch_clear, kind="ghost", pady=4, padx=8).pack(side="right")

        r_bae = make_row(sec_batch, "Her sheet'te boş hücreleri otomatik atla", pady=2)
        Switch(r_bae, self.batch_auto_empty).pack(side="right")

        self.btn_batch_run = make_btn(
            sec_batch,
            "Kuyruğu Toplu Böl & Kaydet",
            self._start_batch_export,
            kind="warn",
            font=theme.FONT_BOLD,
            pady=7,
            radius=8,
        )
        self.btn_batch_run.pack(fill="x", pady=(6, 0))

    # ══════════════════════════════════════════════════════════════════════
    #  Traces & Source Loading
    # ══════════════════════════════════════════════════════════════════════
    def _bind_traces(self) -> None:
        # Changing grid dimensions or outer margins resets uniform cut lines
        for var in (
            self.rows_var,
            self.cols_var,
            self.margin_top,
            self.margin_bottom,
            self.margin_left,
            self.margin_right,
        ):
            var.trace_add("write", lambda *a: self._on_grid_shape_changed())

        for var in (
            self.trim_x,
            self.trim_y,
            self.prefix_var,
            self.suffix_var,
            self.start_index_var,
            self.zero_pad_var,
            self.last_is_back_var,
        ):
            var.trace_add("write", lambda *a: self._schedule_overlay_update())

    def _on_grid_shape_changed(self) -> None:
        self._has_custom_cuts = False
        self._x_cuts = []
        self._y_cuts = []
        self._selected_line = None
        self._schedule_overlay_update()

    def _ensure_cuts_initialized(self) -> None:
        if self._orig_size is None:
            return
        ow, oh = self._orig_size
        cfg = self._current_config(include_custom_cuts=False)
        if len(self._x_cuts) != cfg.cols + 1 or len(self._y_cuts) != cfg.rows + 1:
            self._x_cuts, self._y_cuts = compute_uniform_cuts(ow, oh, cfg)
            self._has_custom_cuts = False

    def _reset_custom_cuts(self) -> None:
        if self._orig_size is None:
            return
        ow, oh = self._orig_size
        cfg = self._current_config(include_custom_cuts=False)
        self._x_cuts, self._y_cuts = compute_uniform_cuts(ow, oh, cfg)
        self._has_custom_cuts = False
        self._selected_line = None
        self._update_overlay_only()
        self.lbl_status.config(text="Tüm kesim çizgileri eşit aralığa sıfırlandı.")

    def _current_config(self, include_custom_cuts: bool = True) -> SplitConfig:
        def _safe_int(var: tk.IntVar, default: int) -> int:
            try:
                return int(var.get())
            except Exception:
                return default

        rows = max(1, _safe_int(self.rows_var, 1))
        cols = max(1, _safe_int(self.cols_var, 1))
        cx = list(self._x_cuts) if (include_custom_cuts and self._has_custom_cuts and len(self._x_cuts) == cols + 1) else None
        cy = list(self._y_cuts) if (include_custom_cuts and self._has_custom_cuts and len(self._y_cuts) == rows + 1) else None

        return SplitConfig(
            rows=rows,
            cols=cols,
            margin_top=max(0, _safe_int(self.margin_top, 0)),
            margin_bottom=max(0, _safe_int(self.margin_bottom, 0)),
            margin_left=max(0, _safe_int(self.margin_left, 0)),
            margin_right=max(0, _safe_int(self.margin_right, 0)),
            trim_x=max(0, _safe_int(self.trim_x, 0)),
            trim_y=max(0, _safe_int(self.trim_y, 0)),
            output_format=self.format_var.get(),
            quality=_safe_int(self.quality_var, 92),
            prefix=self.prefix_var.get(),
            suffix=self.suffix_var.get(),
            start_index=_safe_int(self.start_index_var, 1),
            zero_pad=bool(self.zero_pad_var.get()),
            last_is_card_back=bool(self.last_is_back_var.get()),
            custom_x_cuts=cx,
            custom_y_cuts=cy,
        )

    def _browse_source_image(self) -> None:
        path = filedialog.askopenfilename(
            title="TTS Raw Görselini Seçin",
            filetypes=[("Görsel Dosyaları", "*.png *.jpg *.jpeg *.webp *.bmp")],
        )
        if not path:
            return
        self._load_source_image(path)

    def _load_source_image(self, path: str) -> None:
        self.image_path_var.set(path)
        stem = os.path.splitext(os.path.basename(path))[0]
        default_out = os.path.join(os.path.dirname(os.path.abspath(path)), f"{stem}_split")
        self.output_dir_var.set(default_out)
        self.lbl_status.config(text=f"Yükleniyor: {os.path.basename(path)}…")

        def _worker():
            try:
                with Image.open(path) as raw:
                    orig_size = raw.size
                    has_alpha = raw.mode in ("RGBA", "LA") or ("transparency" in raw.info)
                    proxy = raw.convert("RGBA" if has_alpha else "RGB")
                    # Keep native pixels up to 36MP for razor-sharp 1px cut-line zoom; cap giant images at 4096px
                    if orig_size[0] * orig_size[1] > 36_000_000 and max(proxy.size) > 4096:
                        proxy.thumbnail((4096, 4096), Image.LANCZOS)
                    else:
                        proxy = proxy.copy()
                self.after(0, lambda: self._on_source_loaded(path, orig_size, proxy))
            except Exception as e:
                self.after(0, lambda err=e: messagebox.showerror("Hata", f"Görsel açılamadı:\n{err}"))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_source_loaded(self, path: str, orig_size: tuple[int, int], proxy: Image.Image) -> None:
        self._orig_size = orig_size
        self._proxy_pil = proxy
        self._viewport_photo = None
        self.custom_names.clear()
        self.skipped_cells.clear()
        self._x_cuts = []
        self._y_cuts = []
        self._has_custom_cuts = False
        self._selected_line = None
        self._hovered_line = None
        self.selected_cell = 0
        self._auto_fit = True
        self._zoom_factor = 1.0
        self._pan_px_x = 0.0
        self._pan_px_y = 0.0

        self._show_empty_overlay(False)
        self.lbl_status.config(text=f"Yüklendi: {os.path.basename(path)} ({orig_size[0]}×{orig_size[1]} px)")
        self._render_full()
        self._select_cell(0, focus_entry=False)

    def _apply_preset(self, rows: int, cols: int) -> None:
        self.rows_var.set(rows)
        self.cols_var.set(cols)
        self.skipped_cells = {i for i in self.skipped_cells if i < rows * cols}
        self._on_grid_shape_changed()

    def _reset_margins_trim(self) -> None:
        for var in (self.margin_top, self.margin_bottom, self.margin_left, self.margin_right, self.trim_x, self.trim_y):
            var.set(0)
        self._reset_custom_cuts()

    def _auto_detect_empty(self) -> None:
        if self._proxy_pil is None or self._orig_size is None:
            messagebox.showinfo("Bilgi", "Önce bir raw görsel yükleyin.")
            return
        cfg = self._current_config()
        # Run detection directly on the fast proxy image scaled cleanly to match cfg
        ow, oh = self._orig_size
        pw, ph = self._proxy_pil.size
        sx, sy = pw / max(1, ow), ph / max(1, oh)
        proxy_cfg = SplitConfig(
            rows=cfg.rows,
            cols=cfg.cols,
            margin_top=int(round(cfg.margin_top * sy)),
            margin_bottom=int(round(cfg.margin_bottom * sy)),
            margin_left=int(round(cfg.margin_left * sx)),
            margin_right=int(round(cfg.margin_right * sx)),
            trim_x=int(round(cfg.trim_x * sx)),
            trim_y=int(round(cfg.trim_y * sy)),
            custom_x_cuts=[int(round(v * sx)) for v in cfg.custom_x_cuts] if cfg.custom_x_cuts else None,
            custom_y_cuts=[int(round(v * sy)) for v in cfg.custom_y_cuts] if cfg.custom_y_cuts else None,
        )
        empties = detect_empty_cells(self._proxy_pil, proxy_cfg)
        self.skipped_cells = set(empties)
        self._update_overlay_only()
        self._sync_selected_cell_bar()
        self.lbl_status.config(
            text=f"{len(empties)} boş/tek renk hücre otomatik tespit edilip dışlandı."
            if empties
            else "Boş hücre bulunamadı."
        )

    def _clear_all_skips(self) -> None:
        self.skipped_cells.clear()
        self._update_overlay_only()
        self._sync_selected_cell_bar()

    def _browse_output_dir(self) -> None:
        d = filedialog.askdirectory(title="Çıktı Klasörünü Seçin")
        if d:
            self.output_dir_var.set(d)

    def _import_names_txt(self) -> None:
        path = filedialog.askopenfilename(title="İsim Listesi (.txt)", filetypes=[("Metin Dosyaları", "*.txt")])
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                lines = f.read().splitlines()
            loaded = 0
            for idx, ln in enumerate(lines):
                name = ln.strip()
                if name:
                    self.custom_names[idx] = name
                    loaded += 1
            self._update_overlay_only()
            self._sync_selected_cell_bar()
            self.lbl_status.config(text=f"{loaded} hücreye .txt listesinden özel ad atandı.")
        except Exception as e:
            messagebox.showerror("Hata", f"Dosya okunamadı:\n{e}")

    def _clear_all_custom_names(self) -> None:
        self.custom_names.clear()
        self._update_overlay_only()
        self._sync_selected_cell_bar()
        self.lbl_status.config(text="Tüm özel hücre adları temizlendi.")

    # ══════════════════════════════════════════════════════════════════════
    #  Fast Two-Layer Canvas Renderer (Image Layer + Instant Vector Grid)
    # ══════════════════════════════════════════════════════════════════════
    def _schedule_full_render(self) -> None:
        if self._full_after:
            try:
                self.after_cancel(self._full_after)
            except Exception:
                pass
        self._full_after = self.after(20, self._render_full)

    def _schedule_overlay_update(self) -> None:
        if self._overlay_after:
            try:
                self.after_cancel(self._overlay_after)
            except Exception:
                pass
        self._overlay_after = self.after(15, self._update_overlay_only)

    def _render_full(self) -> None:
        """Viewport-cropped sub-pixel accurate render: zero drift at ANY zoom level (up to 1600%)."""
        self._full_after = None
        if self._proxy_pil is None or self._orig_size is None:
            return
        cw = max(200, self.cv.winfo_width())
        ch = max(200, self.cv.winfo_height())
        ow, oh = self._orig_size

        pad = 26.0
        base_scale = min((cw - 2 * pad) / max(1, ow), (ch - 2 * pad) / max(1, oh))
        self._disp_scale = max(0.02, base_scale * self._zoom_factor)
        full_w = ow * self._disp_scale
        full_h = oh * self._disp_scale

        self._img_origin_x = (cw - full_w) / 2.0 + self._pan_px_x
        self._img_origin_y = (ch - full_h) / 2.0 + self._pan_px_y
        self.lbl_zoom.config(text="Sığdır" if self._auto_fit else f"{int(self._zoom_factor * 100)}%")

        # Intersect full scaled image rect with visible canvas viewport [0..cw, 0..ch]
        vx0 = max(0.0, self._img_origin_x)
        vy0 = max(0.0, self._img_origin_y)
        vx1 = min(float(cw), self._img_origin_x + full_w)
        vy1 = min(float(ch), self._img_origin_y + full_h)

        self.cv.delete("sheet_img")
        if vx1 - vx0 >= 1.0 and vy1 - vy0 >= 1.0:
            pw, ph = self._proxy_pil.size
            px_sx = pw / max(1, ow)
            px_sy = ph / max(1, oh)
            u0 = (vx0 - self._img_origin_x) / self._disp_scale * px_sx
            v0 = (vy0 - self._img_origin_y) / self._disp_scale * px_sy
            u1 = (vx1 - self._img_origin_x) / self._disp_scale * px_sx
            v1 = (vy1 - self._img_origin_y) / self._disp_scale * px_sy
            out_w = max(1, int(round(vx1 - vx0)))
            out_h = max(1, int(round(vy1 - vy0)))
            # Use NEAREST at high zoom so individual source pixels stay crisp for 1px cut alignment
            resample = Image.NEAREST if self._disp_scale >= 2.0 else Image.BILINEAR
            cropped = self._proxy_pil.resize((out_w, out_h), resample, box=(u0, v0, u1, v1))
            self._viewport_photo = ImageTk.PhotoImage(cropped)
            self.cv.create_image(vx0, vy0, image=self._viewport_photo, anchor="nw", tags="sheet_img")
            self.cv.tag_lower("sheet_img")

        self._update_overlay_only()

    def _orig_to_screen(self, ox: float, oy: float) -> tuple[float, float]:
        return (
            self._img_origin_x + ox * self._disp_scale,
            self._img_origin_y + oy * self._disp_scale,
        )

    def _screen_to_orig(self, sx: float, sy: float) -> tuple[float, float]:
        return (
            (sx - self._img_origin_x) / max(1e-6, self._disp_scale),
            (sy - self._img_origin_y) / max(1e-6, self._disp_scale),
        )

    def _update_overlay_only(self) -> None:
        """Pure Canvas vector redraw (<2ms even for 10x7 = 70 cells)."""
        self._overlay_after = None
        self.cv.delete("grid_overlay")
        if self._orig_size is None:
            return

        ow, oh = self._orig_size
        self._ensure_cuts_initialized()
        cfg = self._current_config()
        self._cells = compute_cell_boxes(ow, oh, cfg)
        total = len(self._cells)
        self.skipped_cells = {i for i in self.skipped_cells if 0 <= i < total}
        self._stems = resolve_cell_stems(total, self.custom_names, self.skipped_cells, cfg)

        # Update top stats strip
        active_cnt = total - len(self.skipped_cells)
        self.stat_vals["src"].config(text=f"{ow} × {oh}")
        if self._cells:
            ref_box = self._cells[self.selected_cell] if (self.selected_cell is not None and self.selected_cell < total) else self._cells[0]
            r0 = ref_box.crop_rect
            self.stat_vals["cell"].config(text=f"{r0[2] - r0[0]} × {r0[3] - r0[1]}")
        self.stat_vals["active"].config(text=f"{active_cnt} / {total}")

        # Draw outer margin dark masks (derived from outer cut lines)
        ix0, iy0 = self._orig_to_screen(0, 0)
        ix1, iy1 = self._orig_to_screen(ow, oh)
        mx0, my0 = self._orig_to_screen(self._x_cuts[0], self._y_cuts[0])
        mx1, my1 = self._orig_to_screen(self._x_cuts[-1], self._y_cuts[-1])

        if self._y_cuts[0] > 0:
            self.cv.create_rectangle(ix0, iy0, ix1, my0, fill="#090A0D", stipple="gray50", outline="", tags="grid_overlay")
        if self._y_cuts[-1] < oh:
            self.cv.create_rectangle(ix0, my1, ix1, iy1, fill="#090A0D", stipple="gray50", outline="", tags="grid_overlay")
        if self._x_cuts[0] > 0:
            self.cv.create_rectangle(ix0, my0, mx0, my1, fill="#090A0D", stipple="gray50", outline="", tags="grid_overlay")
        if self._x_cuts[-1] < ow:
            self.cv.create_rectangle(mx1, my0, ix1, my1, fill="#090A0D", stipple="gray50", outline="", tags="grid_overlay")

        has_trim = cfg.trim_x > 0 or cfg.trim_y > 0

        # Draw cell overlays (skips, inner trim, selection, name pills)
        for box in self._cells:
            rx0, ry0 = self._orig_to_screen(box.raw_rect[0], box.raw_rect[1])
            rx1, ry1 = self._orig_to_screen(box.raw_rect[2], box.raw_rect[3])
            cw_px = rx1 - rx0
            ch_px = ry1 - ry0
            is_skipped = box.index in self.skipped_cells
            is_sel = box.index == self.selected_cell

            if is_skipped:
                self.cv.create_rectangle(
                    rx0, ry0, rx1, ry1, fill="#120A10", stipple="gray50", outline="", tags="grid_overlay"
                )
                self.cv.create_line(rx0 + 4, ry0 + 4, rx1 - 4, ry1 - 4, fill=theme.DANGER_TEXT, width=1.5, tags="grid_overlay")
                self.cv.create_line(rx1 - 4, ry0 + 4, rx0 + 4, ry1 - 4, fill=theme.DANGER_TEXT, width=1.5, tags="grid_overlay")
            else:
                if has_trim:
                    tx0, ty0 = self._orig_to_screen(box.crop_rect[0], box.crop_rect[1])
                    tx1, ty1 = self._orig_to_screen(box.crop_rect[2], box.crop_rect[3])
                    self.cv.create_rectangle(
                        tx0, ty0, tx1, ty1, fill="", outline=theme.WARNING_AMBER, width=1, dash=(3, 3), tags="grid_overlay"
                    )

            # Cell grid border
            self.cv.create_rectangle(
                rx0,
                ry0,
                rx1,
                ry1,
                fill="",
                outline=theme.DANGER_RED if not is_skipped else "#5A3346",
                width=1.2,
                tags="grid_overlay",
            )

            # Selected cell highlight
            if is_sel:
                self.cv.create_rectangle(
                    rx0 + 1, ry0 + 1, rx1 - 1, ry1 - 1, fill="", outline=theme.ACCENT_BLUE, width=3, tags="grid_overlay"
                )

            # Label pill (number or custom name)
            if cw_px >= 24 and ch_px >= 18:
                if is_skipped:
                    lbl = "ATLA"
                    bg_c, fg_c = "#351726", theme.DANGER_TEXT
                else:
                    stem = self._stems.get(box.index, str(box.index + 1))
                    is_custom = bool(self.custom_names.get(box.index, "").strip())
                    is_back = cfg.last_is_card_back and box.index == total - 1 and not is_custom
                    max_chars = max(3, int((cw_px - 10) / 6.5))
                    lbl = stem if len(stem) <= max_chars else stem[: max_chars - 1] + "…"
                    if is_sel:
                        bg_c, fg_c = theme.ACCENT_BLUE, theme.ON_ACCENT
                    elif is_back:
                        bg_c, fg_c = theme.WARNING_AMBER, theme.ON_WARNING
                    elif is_custom:
                        bg_c, fg_c = theme.SUCCESS_SOFT, theme.SUCCESS_GREEN
                    else:
                        bg_c, fg_c = "#14161D", theme.FG_PRIMARY

                pw = min(cw_px - 6, max(20, len(lbl) * 6.4 + 10))
                cx, cy = (rx0 + rx1) / 2.0, ry0 + min(14.0, ch_px / 2.0)
                self.cv.create_rectangle(
                    cx - pw / 2,
                    cy - 8,
                    cx + pw / 2,
                    cy + 8,
                    fill=bg_c,
                    outline=theme.ACCENT_BLUE if is_sel else "#3C404E",
                    tags="grid_overlay",
                )
                self.cv.create_text(
                    cx, cy, text=lbl, fill=fg_c, font=("Segoe UI", 8, "bold"), tags="grid_overlay"
                )

        # Draw interactive cut-line highlights (hovered & selected line with live px badge)
        for orient, cuts in (("v", self._x_cuts), ("h", self._y_cuts)):
            for idx, pos in enumerate(cuts):
                line_id = (orient, idx)
                is_sel_l = line_id == self._selected_line
                is_hov_l = line_id == self._hovered_line and not is_sel_l
                if not (is_sel_l or is_hov_l):
                    continue
                col = theme.ACCENT_BLUE if is_sel_l else theme.WARNING_AMBER
                lw = 3.0 if is_sel_l else 2.2
                if orient == "v":
                    sx, _ = self._orig_to_screen(pos, 0)
                    self.cv.create_line(sx, my0 - 6, sx, my1 + 6, fill=col, width=lw, tags="grid_overlay")
                    badge_txt = f"X={pos}px"
                    bx, by = sx, max(14.0, my0 - 16.0)
                else:
                    _, sy = self._orig_to_screen(0, pos)
                    self.cv.create_line(mx0 - 6, sy, mx1 + 6, sy, fill=col, width=lw, tags="grid_overlay")
                    badge_txt = f"Y={pos}px"
                    bx, by = max(36.0, mx0 - 30.0), sy
                bw = len(badge_txt) * 6.5 + 12
                self.cv.create_rectangle(
                    bx - bw / 2,
                    by - 9,
                    bx + bw / 2,
                    by + 9,
                    fill="#07222B" if is_sel_l else "#261E03",
                    outline=col,
                    width=1.5,
                    tags="grid_overlay",
                )
                self.cv.create_text(
                    bx, by, text=badge_txt, fill=col, font=("Segoe UI", 8, "bold"), tags="grid_overlay"
                )

    # ══════════════════════════════════════════════════════════════════════
    #  Movable Cut Lines (Click / Drag / Arrow-Key 1px Nudging)
    # ══════════════════════════════════════════════════════════════════════
    def _hit_test_cut_line(self, sx: float, sy: float, tol_px: float = 6.5) -> Optional[tuple[str, int]]:
        if not self._x_cuts or not self._y_cuts:
            return None
        mx0, my0 = self._orig_to_screen(self._x_cuts[0], self._y_cuts[0])
        mx1, my1 = self._orig_to_screen(self._x_cuts[-1], self._y_cuts[-1])

        best: Optional[tuple[str, int]] = None
        best_dist = tol_px

        if my0 - tol_px <= sy <= my1 + tol_px:
            for i, x_val in enumerate(self._x_cuts):
                lx, _ = self._orig_to_screen(x_val, 0)
                d = abs(sx - lx)
                if d < best_dist:
                    best_dist = d
                    best = ("v", i)

        if mx0 - tol_px <= sx <= mx1 + tol_px:
            for i, y_val in enumerate(self._y_cuts):
                _, ly = self._orig_to_screen(0, y_val)
                d = abs(sy - ly)
                if d < best_dist:
                    best_dist = d
                    best = ("h", i)

        return best

    def _move_cut_line_to(self, orient: str, idx: int, target_px: int) -> None:
        if self._orig_size is None:
            return
        ow, oh = self._orig_size
        cuts = self._x_cuts if orient == "v" else self._y_cuts
        limit = ow if orient == "v" else oh
        if not (0 <= idx < len(cuts)):
            return
        lo = 0 if idx == 0 else cuts[idx - 1] + 2
        hi = limit if idx == len(cuts) - 1 else cuts[idx + 1] - 2
        new_val = max(lo, min(hi, int(target_px)))
        if cuts[idx] == new_val:
            return
        cuts[idx] = new_val
        self._has_custom_cuts = True
        axis_lbl = "Dikey çizgi" if orient == "v" else "Yatay çizgi"
        coord_lbl = f"X = {new_val} px" if orient == "v" else f"Y = {new_val} px"
        self.lbl_status.config(
            text=f"{axis_lbl} #{idx + 1}: {coord_lbl}  (Ok tuşları: 1 px • Shift+Ok: 10 px • Sürükle)"
        )
        self._update_overlay_only()

    def _nudge_selected_line(self, orient: str, delta_px: int):
        if self._selected_line is None:
            return
        sel_orient, idx = self._selected_line
        if sel_orient != orient:
            return "break"
        cuts = self._x_cuts if orient == "v" else self._y_cuts
        if 0 <= idx < len(cuts):
            self._move_cut_line_to(orient, idx, cuts[idx] + delta_px)
        return "break"

    def _deselect_line(self) -> None:
        if self._selected_line is not None:
            self._selected_line = None
            self._update_overlay_only()

    # ══════════════════════════════════════════════════════════════════════
    #  Cell Selection, Inline Renaming, Skip Toggle, Zoom & Pan
    # ══════════════════════════════════════════════════════════════════════
    def _hit_test_cell(self, sx: float, sy: float) -> Optional[int]:
        if not self._cells:
            return None
        ox, oy = self._screen_to_orig(sx, sy)
        for box in self._cells:
            x0, y0, x1, y1 = box.raw_rect
            if x0 <= ox <= x1 and y0 <= oy <= y1:
                return box.index
        return None

    def _select_cell(self, idx: Optional[int], focus_entry: bool = True) -> None:
        if idx is None or not self._cells:
            self.selected_cell = None
            self._sync_selected_cell_bar()
            self._update_overlay_only()
            return
        idx = max(0, min(len(self._cells) - 1, idx))
        self.selected_cell = idx
        self._sync_selected_cell_bar()
        self._update_overlay_only()
        if focus_entry:
            self.ent_cell_name.focus_set()
            self.ent_cell_name.select_range(0, tk.END)

    def _sync_selected_cell_bar(self) -> None:
        self._syncing_cell_entry = True
        try:
            if self.selected_cell is None or self.selected_cell >= len(self._cells):
                self.lbl_sel_cell.config(text="Hücre seçilmedi")
                self.cell_name_var.set("")
                return
            box = self._cells[self.selected_cell]
            self.lbl_sel_cell.config(
                text=f"Hücre #{box.index + 1} (S{box.row + 1}-K{box.col + 1})"
            )
            self.cell_name_var.set(self.custom_names.get(box.index, ""))
            is_skip = box.index in self.skipped_cells
            self.btn_toggle_skip.config(text="Dahil Et" if is_skip else "Dışla")
        finally:
            self._syncing_cell_entry = False

    def _on_cell_name_typed(self, _e=None) -> None:
        if self._syncing_cell_entry or self.selected_cell is None:
            return
        val = self.cell_name_var.get().strip()
        if val:
            self.custom_names[self.selected_cell] = val
        else:
            self.custom_names.pop(self.selected_cell, None)
        self._schedule_overlay_update()

    def _on_cell_tab_next(self, _e=None):
        self._step_selected_cell(1)
        return "break"

    def _step_selected_cell(self, delta: int) -> None:
        if not self._cells:
            return
        cur = 0 if self.selected_cell is None else self.selected_cell
        nxt = (cur + delta) % len(self._cells)
        # Skip over excluded cells cleanly when stepping through
        tries = 0
        while nxt in self.skipped_cells and tries < len(self._cells):
            nxt = (nxt + (1 if delta >= 0 else -1)) % len(self._cells)
            tries += 1
        self._select_cell(nxt, focus_entry=True)

    def _toggle_selected_skip(self) -> None:
        if self.selected_cell is None:
            return
        if self.selected_cell in self.skipped_cells:
            self.skipped_cells.remove(self.selected_cell)
        else:
            self.skipped_cells.add(self.selected_cell)
        self._sync_selected_cell_bar()
        self._update_overlay_only()

    def _clear_selected_name(self) -> None:
        if self.selected_cell is None:
            return
        self.custom_names.pop(self.selected_cell, None)
        self._sync_selected_cell_bar()
        self._update_overlay_only()

    def _on_canvas_left_press(self, event) -> None:
        # Prioritize cut lines so users can click & nudge/drag any divider effortlessly
        line = self._hit_test_cut_line(event.x, event.y)
        if line is not None:
            self._selected_line = line
            self._dragging_line = line
            self.cv.focus_set()
            orient, idx = line
            cuts = self._x_cuts if orient == "v" else self._y_cuts
            axis_lbl = "Dikey çizgi" if orient == "v" else "Yatay çizgi"
            coord = f"X = {cuts[idx]} px" if orient == "v" else f"Y = {cuts[idx]} px"
            arrow_hint = "←/→" if orient == "v" else "↑/↓"
            self.lbl_status.config(
                text=f"{axis_lbl} #{idx + 1} seçildi ({coord}) — {arrow_hint} ile 1 px, Shift+{arrow_hint} ile 10 px kaydır"
            )
            self._update_overlay_only()
            return

        self._selected_line = None
        self._dragging_line = None
        idx = self._hit_test_cell(event.x, event.y)
        if idx is not None:
            self._select_cell(idx, focus_entry=True)

    def _on_canvas_left_drag(self, event) -> None:
        if self._dragging_line is None:
            return
        orient, idx = self._dragging_line
        ox, oy = self._screen_to_orig(event.x, event.y)
        self._move_cut_line_to(orient, idx, int(round(ox if orient == "v" else oy)))

    def _on_canvas_left_release(self, _event) -> None:
        self._dragging_line = None

    def _on_canvas_motion(self, event) -> None:
        if self._drag_last is not None or self._dragging_line is not None:
            return
        line = self._hit_test_cut_line(event.x, event.y)
        if line != self._hovered_line:
            self._hovered_line = line
            if line is None:
                self.cv.config(cursor="crosshair")
            else:
                self.cv.config(cursor="sb_h_double_arrow" if line[0] == "v" else "sb_v_double_arrow")
            self._update_overlay_only()

    def _on_canvas_leave(self, _event) -> None:
        if self._hovered_line is not None:
            self._hovered_line = None
            self.cv.config(cursor="crosshair")
            self._update_overlay_only()

    def _on_canvas_right_click(self, event) -> None:
        idx = self._hit_test_cell(event.x, event.y)
        if idx is None:
            return
        if idx in self.skipped_cells:
            self.skipped_cells.remove(idx)
        else:
            self.skipped_cells.add(idx)
        if idx == self.selected_cell:
            self._sync_selected_cell_bar()
        self._update_overlay_only()

    def _step_zoom(self, mult: float, anchor_xy: Optional[tuple[float, float]] = None) -> None:
        if self._proxy_pil is None:
            return
        old_zoom = self._zoom_factor
        new_zoom = max(0.3, min(16.0, old_zoom * mult))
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
        self._render_full()

    def _reset_view(self) -> None:
        self._auto_fit = True
        self._zoom_factor = 1.0
        self._pan_px_x = 0.0
        self._pan_px_y = 0.0
        self._render_full()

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
        self._img_origin_x += dx
        self._img_origin_y += dy
        # Instant live visual pan on canvas (<0.2ms) — no waiting for button release!
        self.cv.move("all", dx, dy)
        # Trailing throttle fills newly exposed viewport edges smoothly while dragging
        if self._pan_throttle_after is None:
            self._pan_throttle_after = self.after(45, self._pan_refresh)

    def _pan_refresh(self) -> None:
        self._pan_throttle_after = None
        self._render_full()

    def _on_pan_end(self, _event) -> None:
        self._drag_last = None
        self.cv.config(cursor="crosshair")
        if self._pan_throttle_after:
            try:
                self.after_cancel(self._pan_throttle_after)
            except Exception:
                pass
            self._pan_throttle_after = None
        self._render_full()

    def handle_mousewheel(self, event) -> bool:
        widget = event.widget
        if isinstance(widget, (tk.Text, tk.Listbox, ttk.Combobox, tk.Spinbox)):
            return False
        w = widget
        while w is not None:
            if w == self.cv:
                self._step_zoom(1.16 if event.delta > 0 else 0.86, anchor_xy=(event.x, event.y))
                return True
            if w == self.notebook:
                idx = self.notebook.index("current")
                if idx == 0:
                    self.grid_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
                    return True
                if idx == 1:
                    self.name_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
                    return True
            w = getattr(w, "master", None)
        return False

    # ══════════════════════════════════════════════════════════════════════
    #  Parallel Export & Proxy Handoff
    # ══════════════════════════════════════════════════════════════════════
    def _start_export(self) -> None:
        src_path = self.image_path_var.get().strip()
        out_dir = self.output_dir_var.get().strip()
        if not src_path or not os.path.isfile(src_path):
            messagebox.showwarning("Eksik", "Önce bölünecek raw görseli seçin.")
            return
        if not out_dir:
            messagebox.showwarning("Eksik", "Lütfen çıktı klasörü seçin.")
            return

        cfg = self._current_config()
        total_active = (cfg.rows * cfg.cols) - len(self.skipped_cells)
        if total_active <= 0:
            messagebox.showwarning("Uyarı", "Kaydedilecek aktif hücre yok (tümü dışlanmış).")
            return

        names_copy = dict(self.custom_names)
        skips_copy = set(self.skipped_cells)

        self.btn_export.config(state="disabled", text="Bölünüyor...")
        self.progress.config(maximum=max(1, total_active), value=0)
        self.lbl_status.config(text=f"0 / {total_active} görsel işleniyor...")

        def _worker():
            try:
                res = export_split_cells(
                    src_path,
                    out_dir,
                    cfg,
                    names_copy,
                    skips_copy,
                    on_progress=lambda d, t: self.after(
                        0,
                        lambda dd=d, tt=t: (
                            self.progress.config(maximum=tt, value=dd),
                            self.lbl_status.config(text=f"{dd} / {tt} görsel kaydedildi..."),
                        ),
                    ),
                )
                self.after(0, lambda: self._on_export_done(out_dir, res))
            except Exception as e:
                self.after(
                    0,
                    lambda err=e: (
                        self.btn_export.config(state="normal", text="Görselleri Böl ve Kaydet"),
                        self.lbl_status.config(text=f"HATA: {err}"),
                        messagebox.showerror("Hata", f"Bölme işlemi başarısız:\n{err}"),
                    ),
                )

        threading.Thread(target=_worker, daemon=True).start()

    def _on_export_done(self, out_dir: str, res) -> None:
        self.btn_export.config(state="normal", text="Görselleri Böl ve Kaydet")
        self._last_export_dir = out_dir
        self._last_card_back = res.card_back_file
        if hasattr(self, "btn_handoff"):
            self.btn_handoff.config(state="normal")
        self.lbl_status.config(
            text=f"✓ {res.saved_count} görsel kaydedildi ({res.skipped_count} atlandı) → {out_dir}"
        )
        msg = f"{res.saved_count} görsel başarıyla kaydedildi!\nKlasör: {out_dir}"
        if res.card_back_file:
            msg += f"\nArka yüz: {os.path.basename(res.card_back_file)}"
        if res.errors:
            msg += f"\n\nUyarılar ({len(res.errors)}): " + "; ".join(res.errors[:3])
        messagebox.showinfo("Tamamlandı", msg)

    def _handoff_to_proxy(self) -> None:
        if not self.app_shell:
            return
        folder = self._last_export_dir or self.output_dir_var.get().strip()
        if not folder or not os.path.isdir(folder):
            messagebox.showinfo("Bilgi", "Önce görselleri bölüp kaydedin.")
            return
        self.app_shell.handoff_split_to_proxy(folder, card_back_path=self._last_card_back)

    # ══════════════════════════════════════════════════════════════════════
    #  Faz 2 Upgrades: PDF Page Import, TTS .json Reader & Batch Queue
    # ══════════════════════════════════════════════════════════════════════
    def _browse_pdf_page(self) -> None:
        path = filedialog.askopenfilename(title="PDF Dosyası Seçin", filetypes=[("PDF Dosyası", "*.pdf")])
        if path:
            self._import_pdf_page(path)

    def _import_pdf_page(self, pdf_path: str) -> None:
        try:
            n_pages, _sizes = get_pdf_page_info(pdf_path)
        except Exception as e:
            messagebox.showerror("PDF Hatası", f"PDF okunamadı:\n{e}")
            return
        if n_pages <= 0:
            messagebox.showwarning("Boş PDF", "PDF dosyasında sayfa yok.")
            return

        if n_pages == 1:
            self._render_and_load_pdf_page(pdf_path, 0, dpi=300)
            return

        # Compact modal picker for multi-page PDF page number & DPI
        dlg = tk.Toplevel(self.root)
        dlg.title("PDF Sayfası İçe Aktar")
        dlg.configure(bg=theme.BG_PANEL)
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.grab_set()

        pg_var = tk.IntVar(value=1)
        dpi_var = tk.IntVar(value=300)

        body = tk.Frame(dlg, bg=theme.BG_PANEL, padx=18, pady=16)
        body.pack(fill="both", expand=True)
        tk.Label(
            body,
            text=f"{os.path.basename(pdf_path)} ({n_pages} sayfa)",
            font=theme.FONT_BOLD,
            bg=theme.BG_PANEL,
            fg=theme.FG_PRIMARY,
        ).pack(anchor="w", pady=(0, 10))

        r1 = tk.Frame(body, bg=theme.BG_PANEL)
        r1.pack(fill="x", pady=4)
        tk.Label(r1, text=f"Sayfa (1 – {n_pages})", font=theme.FONT_UI, bg=theme.BG_PANEL, fg=theme.FG_PRIMARY).pack(
            side="left"
        )
        number_stepper(r1, pg_var, 1, 1, n_pages, integer=True, width=6).pack(side="right")

        r2 = tk.Frame(body, bg=theme.BG_PANEL)
        r2.pack(fill="x", pady=(6, 12))
        tk.Label(r2, text="Render DPI", font=theme.FONT_UI, bg=theme.BG_PANEL, fg=theme.FG_PRIMARY).pack(side="left")
        Segmented(r2, [("150", 150), ("200", 200), ("300", 300)], dpi_var).pack(side="right")

        def _confirm():
            p_i = max(0, min(n_pages - 1, int(pg_var.get()) - 1))
            d_i = int(dpi_var.get())
            dlg.destroy()
            self._render_and_load_pdf_page(pdf_path, p_i, dpi=d_i)

        b_row = tk.Frame(body, bg=theme.BG_PANEL)
        b_row.pack(fill="x")
        make_btn(b_row, "İptal", dlg.destroy, kind="ghost", pady=5).pack(side="left", fill="x", expand=True, padx=(0, 6))
        make_btn(b_row, "Sayfayı Aç", _confirm, kind="primary", pady=5).pack(side="left", fill="x", expand=True)
        theme.apply_dark_titlebar(dlg)

    def _render_and_load_pdf_page(self, pdf_path: str, page_idx: int, dpi: int = 300) -> None:
        self.lbl_status.config(text=f"PDF Sayfa {page_idx + 1} ({dpi} DPI) hazırlanıyor…")

        def _worker():
            try:
                pil = render_pdf_page(pdf_path, page_idx, dpi=dpi)
                stem = os.path.splitext(os.path.basename(pdf_path))[0]
                tmp_png = os.path.join(
                    tempfile.gettempdir(), f"pnp_split_{stem}_p{page_idx + 1}_{dpi}dpi.png"
                )
                pil.save(tmp_png, format="PNG")
                self._pdf_temp_files.append(tmp_png)
                default_out = os.path.join(os.path.dirname(os.path.abspath(pdf_path)), f"{stem}_p{page_idx + 1}_split")
                self.after(0, lambda: self._on_pdf_page_ready(tmp_png, default_out, page_idx + 1))
            except Exception as e:
                self.after(0, lambda err=e: messagebox.showerror("PDF Hatası", f"Sayfa render edilemedi:\n{err}"))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_pdf_page_ready(self, tmp_png: str, default_out: str, page_num: int) -> None:
        self._load_source_image(tmp_png)
        self.output_dir_var.set(default_out)
        self.lbl_status.config(text=f"✓ PDF Sayfa {page_num} bölme tuvaline yüklendi.")

    # ── TTS .json Mod Reader ─────────────────────────────────────────────────
    def _browse_tts_json(self) -> None:
        path = filedialog.askopenfilename(
            title="Tabletop Simulator .json Mod / Save Dosyası Seçin",
            filetypes=[("TTS JSON Dosyası", "*.json")],
        )
        if path:
            self._load_tts_json(path)

    def _load_tts_json(self, json_path: str) -> None:
        try:
            decks = parse_tts_json_file(json_path)
        except Exception as e:
            messagebox.showerror("TTS JSON Hatası", f"JSON okunamadı:\n{e}")
            return
        if not decks:
            messagebox.showinfo("Deste Bulunamadı", "Bu JSON dosyasında CustomDeck tanımı bulunamadı.")
            return

        self._tts_decks = decks
        labels = [d.summary_label for d in decks]
        self.tts_deck_combo["values"] = labels
        self.tts_deck_var.set(labels[0])
        self.notebook.select(1)
        self.lbl_status.config(
            text=f"✓ TTS JSON okundu: {len(decks)} deste bulundu — uygulamak için 'Desteyi Uygula'ya basın."
        )
        # If there is exactly 1 deck, apply it immediately for 1-click speed!
        if len(decks) == 1:
            self._apply_selected_tts_deck()

    def _get_selected_tts_deck(self) -> Optional[TtsDeckInfo]:
        sel = self.tts_deck_var.get()
        for d in self._tts_decks:
            if d.summary_label == sel:
                return d
        return self._tts_decks[0] if self._tts_decks else None

    def _apply_selected_tts_deck(self) -> None:
        deck = self._get_selected_tts_deck()
        if not deck:
            messagebox.showinfo("Bilgi", "Önce bir TTS .json dosyası yükleyin.")
            return
        self.cols_var.set(deck.num_width)
        self.rows_var.set(deck.num_height)
        self.custom_names = dict(deck.card_names)
        last_slot = deck.num_width * deck.num_height - 1
        if deck.back_is_hidden and last_slot not in deck.card_names:
            self.last_is_back_var.set(True)
        self._on_grid_shape_changed()
        self.lbl_status.config(
            text=f"✓ TTS Destesi uygulandı: {deck.num_width}×{deck.num_height}, {len(deck.card_names)} özel kart adı."
        )

    def _export_tts_decklist_txt(self) -> None:
        deck = self._get_selected_tts_deck()
        if not deck or not deck.card_counts:
            messagebox.showinfo("Bilgi", "Önce kart adedi içeren bir TTS .json destesi seçin.")
            return
        out = filedialog.asksaveasfilename(
            title="Proxy Maker Deste Listesi Kaydet (.txt)",
            initialfile=f"{deck.title}_decklist.txt",
            defaultextension=".txt",
            filetypes=[("Metin Dosyası", "*.txt")],
        )
        if not out:
            return
        content = format_decklist_txt(deck, fallback_stems=self._stems)
        with open(out, "w", encoding="utf-8") as f:
            f.write(content + "\n")
        self.lbl_status.config(text=f"✓ Proxy deste listesi kaydedildi: {os.path.basename(out)}")

    # ── Multi-Sheet Batch Split Queue ────────────────────────────────────────
    def _refresh_batch_listbox(self) -> None:
        if not hasattr(self, "batch_listbox"):
            return
        self.batch_listbox.delete(0, tk.END)
        for i, p in enumerate(self._batch_sheets, 1):
            self.batch_listbox.insert(tk.END, f"{i:02d}. {os.path.basename(p)}")

    def _batch_add_sheets(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Toplu Bölünecek TTS Sheet Görsellerini Seçin",
            filetypes=[("Görsel Dosyaları", "*.png *.jpg *.jpeg *.webp *.bmp")],
        )
        if not paths:
            return
        for p in paths:
            if p not in self._batch_sheets:
                self._batch_sheets.append(p)
        self._refresh_batch_listbox()
        if not self.image_path_var.get() and self._batch_sheets:
            self._load_source_image(self._batch_sheets[0])

    def _batch_remove_sheet(self) -> None:
        sel = self.batch_listbox.curselection()
        if not sel:
            return
        del self._batch_sheets[sel[0]]
        self._refresh_batch_listbox()

    def _batch_clear(self) -> None:
        self._batch_sheets.clear()
        self._refresh_batch_listbox()

    def _start_batch_export(self) -> None:
        if not self._batch_sheets:
            messagebox.showwarning("Kuyruk Boş", "Önce '+ Sheet Ekle' ile en az 1 raw sheet görseli ekleyin.")
            return
        out_dir = self.output_dir_var.get().strip()
        if not out_dir:
            out_dir = os.path.join(os.path.dirname(os.path.abspath(self._batch_sheets[0])), "batch_split_out")
            self.output_dir_var.set(out_dir)

        base_cfg = self._current_config()
        # Use uniform grid per sheet in batch mode (individual sheets may vary slightly in px)
        base_cfg.custom_x_cuts = None
        base_cfg.custom_y_cuts = None
        sheets_snap = list(self._batch_sheets)
        auto_empty = bool(self.batch_auto_empty.get())

        self.btn_batch_run.config(state="disabled", text="Toplu Bölünüyor…")
        self.progress.config(maximum=len(sheets_snap), value=0)
        self.lbl_status.config(text=f"0 / {len(sheets_snap)} sheet işleniyor…")

        def _worker():
            total_saved = 0
            total_skipped = 0
            next_start = base_cfg.start_index
            last_back: Optional[str] = None
            errors: list[str] = []

            for idx, sp in enumerate(sheets_snap, start=1):
                try:
                    sheet_cfg = SplitConfig(
                        rows=base_cfg.rows,
                        cols=base_cfg.cols,
                        margin_top=base_cfg.margin_top,
                        margin_bottom=base_cfg.margin_bottom,
                        margin_left=base_cfg.margin_left,
                        margin_right=base_cfg.margin_right,
                        trim_x=base_cfg.trim_x,
                        trim_y=base_cfg.trim_y,
                        output_format=base_cfg.output_format,
                        quality=base_cfg.quality,
                        prefix=base_cfg.prefix,
                        suffix=base_cfg.suffix,
                        start_index=next_start,
                        zero_pad=base_cfg.zero_pad,
                        last_is_card_back=(base_cfg.last_is_card_back and idx == 1),
                    )
                    skips: set[int] = set()
                    if auto_empty:
                        with Image.open(sp) as im_chk:
                            skips = detect_empty_cells(im_chk.convert("RGB"), sheet_cfg)
                    res = export_split_cells(sp, out_dir, sheet_cfg, {}, skips)
                    total_saved += res.saved_count
                    total_skipped += res.skipped_count
                    next_start += res.saved_count
                    if res.card_back_file:
                        last_back = res.card_back_file
                    errors.extend(res.errors)
                except Exception as e:
                    errors.append(f"{os.path.basename(sp)}: {e}")

                try:
                    self.after(
                        0,
                        lambda i=idx, tot=len(sheets_snap), sv=total_saved: (
                            self.progress.config(maximum=tot, value=i),
                            self.lbl_status.config(text=f"Batch: {i} / {tot} sheet işlendi ({sv} kart)…"),
                        ),
                    )
                except Exception:
                    pass

            try:
                self.after(0, lambda: self._on_batch_done(out_dir, len(sheets_snap), total_saved, total_skipped, last_back, errors))
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_batch_done(
        self, out_dir: str, sheet_cnt: int, saved: int, skipped: int, last_back: Optional[str], errors: list[str]
    ) -> None:
        self.btn_batch_run.config(state="normal", text="Kuyruğu Toplu Böl & Kaydet")
        self._last_export_dir = out_dir
        self._last_card_back = last_back
        if hasattr(self, "btn_handoff"):
            self.btn_handoff.config(state="normal")
        self.lbl_status.config(
            text=f"✓ Batch tamamlandı: {sheet_cnt} sheet → {saved} kart ({skipped} boş atlandı) → {out_dir}"
        )
        msg = f"{sheet_cnt} sheet toplu olarak bölündü!\n• Kaydedilen kart: {saved}\n• Atlanan boş hücre: {skipped}\n• Klasör: {out_dir}"
        if errors:
            msg += f"\n\nUyarılar ({len(errors)}): " + "; ".join(errors[:3])
        messagebox.showinfo("Toplu Bölme Tamamlandı", msg)
