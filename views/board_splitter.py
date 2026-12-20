"""Module 7: Board & Poster Splitter view.

Splits large game boards, battle maps, or posters (image or PDF page) into exact
physical mm/cm multi-page PDF tiles with wrap bleed, overlap bands, registration
crosshairs, and an interactive clickable tile-map preview.
"""

from __future__ import annotations

import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from PIL import Image, ImageOps, ImageTk

from core import theme
from core.i18n import tr
from core.image_utils import estimate_image_dpi
from core.settings import get_settings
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
from engine.board_splitter import (
    BOARD_PRESETS_MM,
    BoardSplitConfig,
    BoardTilePlan,
    choose_optimal_paper_orientation,
    compute_board_tile_plan,
    export_board_pdf,
)
from engine.pdf_extractor import get_pdf_page_info, render_pdf_page


_BOARD_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".pdf")


class BoardSplitterView(tk.Frame):
    """Interactive physical-scale Board & Poster Tiler for Print & Play crafting."""

    def __init__(self, parent: tk.Misc, app_shell=None):
        super().__init__(parent, bg=theme.BG_MAIN)
        self.app_shell = app_shell

        # ── Source State ─────────────────────────────────────────────────────
        self.src_path_var = tk.StringVar(value="")
        self._is_pdf: bool = False
        self._pdf_page_count: int = 0
        self.pdf_page_var = tk.IntVar(value=1)
        self._src_orig_size: tuple[int, int] = (0, 0)
        self._src_proxy_pil: Optional[Image.Image] = None
        self._canvas_photo: Optional[ImageTk.PhotoImage] = None
        self._selected_tile_idx: Optional[int] = None
        self._busy: bool = False

        # ── Physical Board & Paper Settings ──────────────────────────────────
        self.preset_var = tk.StringVar(value="A2 Tahta (420 × 594 mm)")
        self.board_w_var = tk.DoubleVar(value=420.0)
        self.board_h_var = tk.DoubleVar(value=297.0)
        self.lock_ar_var = tk.BooleanVar(value=True)
        self._updating_dim: bool = False

        self.wrap_bleed_var = tk.DoubleVar(value=0.0)
        self.wrap_mode_var = tk.StringVar(value="mirror")
        self.paper_var = tk.StringVar(value="A4 Dikey")
        self.overlap_var = tk.DoubleVar(value=12.0)
        self.margin_var = tk.DoubleVar(value=8.0)
        self.dpi_var = tk.IntVar(value=300)

        self.crosshairs_var = tk.BooleanVar(value=True)
        self.trim_guides_var = tk.BooleanVar(value=True)
        self.labels_var = tk.BooleanVar(value=True)

        self._plan: Optional[BoardTilePlan] = None
        self._tile_rects_screen: list[tuple[int, float, float, float, float]] = []
        self._redraw_after: Optional[str] = None

        self._setup_ui()
        self._bind_traces()
        self._rebuild_plan_and_preview()

    # ══════════════════════════════════════════════════════════════════════
    #  Lifecycle & External Hooks
    # ══════════════════════════════════════════════════════════════════════
    def on_show(self) -> None:
        self.after(30, self._redraw_canvas)

    def handle_file_drop(self, paths: list[str]) -> None:
        for p in paths:
            if os.path.isfile(p) and p.lower().endswith(_BOARD_EXTS):
                self._load_source(p)
                return

    def handle_mousewheel(self, event) -> bool:
        widget = event.widget
        if isinstance(widget, (ttk.Combobox, tk.Listbox, tk.Text, tk.Spinbox)):
            return False
        w = widget
        while w is not None:
            if w == self.left_frame:
                self.ctrl_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
                return True
            w = getattr(w, "master", None)
        return False

    # ══════════════════════════════════════════════════════════════════════
    #  UI Construction
    # ══════════════════════════════════════════════════════════════════════
    def _setup_ui(self) -> None:
        self.paned = tk.PanedWindow(
            self, orient=tk.HORIZONTAL, bg=theme.BG_MAIN, bd=0, sashwidth=10, sashpad=0, sashrelief="flat"
        )
        self.paned.pack(fill="both", expand=True, padx=12, pady=12)

        # ── Left Controls ────────────────────────────────────────────────────
        self.left_frame = tk.Frame(self.paned, bg=theme.BG_MAIN)
        self.paned.add(self.left_frame, minsize=430, width=468)

        # Top KPI Stats Strip
        stats = tk.Frame(
            self.left_frame,
            bg=theme.BG_SURFACE,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
        )
        stats.pack(side="top", fill="x", pady=(0, 8))
        self.stat_vals: dict[str, tk.Label] = {}
        for i, (key, lbl, init) in enumerate(
            [
                ("tiles", "parça / kağıt", "2×2 (4)"),
                ("total", "toplam alan", "420×297 mm"),
                ("dpi", "etkin DPI", "–"),
            ]
        ):
            col = i * 2
            stats.grid_columnconfigure(col, weight=1, uniform="bdstat")
            cell = tk.Frame(stats, bg=theme.BG_SURFACE)
            cell.grid(row=0, column=col, sticky="nsew")
            v = tk.Label(cell, text=init, font=theme.FONT_TITLE, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY)
            v.pack(pady=(8, 0))
            tk.Label(cell, text=lbl, font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED).pack(pady=(0, 7))
            self.stat_vals[key] = v
            if i < 2:
                tk.Frame(stats, bg=theme.BORDER_COLOR, width=1).grid(row=0, column=col + 1, sticky="ns", pady=8)

        # Bottom Export Dock
        dock_wrap = tk.Frame(
            self.left_frame,
            bg=theme.BG_SURFACE,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
        )
        dock_wrap.pack(side="bottom", fill="x", pady=(8, 0))
        dock = tk.Frame(dock_wrap, bg=theme.BG_SURFACE, padx=12, pady=10)
        dock.pack(fill="x")

        self.btn_export = make_btn(
            dock,
            "Parçalı Oyun Tahtası PDF Oluştur",
            self._run_export,
            kind="primary",
            font=theme.FONT_CTA,
            pady=9,
            radius=9,
        )
        self.btn_export.pack(fill="x")

        self.progress = ttk.Progressbar(dock, mode="determinate", style="Studio.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(8, 4))

        self.status_lbl = tk.Label(
            dock,
            text="Hazır — Oyun tahtası görseli veya PDF dosyası seçin / pencereye sürükleyin.",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            anchor="w",
        )
        self.status_lbl.pack(fill="x")

        # Scrollable Middle Panel
        scroll_outer, self.ctrl_canvas, ctrl = make_scrollable_frame(self.left_frame, bg=theme.BG_PANEL, padx=10, pady=10)
        scroll_outer.pack(side="top", fill="both", expand=True)

        # Card 1: Source File
        sec_src = make_card_section(ctrl, "Kaynak Tahta / Harita (Görsel veya PDF)", hint="Sürükle-bırak destekli")
        r_f = tk.Frame(sec_src, bg=theme.BG_SURFACE)
        r_f.pack(fill="x")
        ent = tk.Entry(r_f, textvariable=self.src_path_var, font=theme.FONT_UI)
        style_entry(ent)
        ent.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 6))
        make_btn(r_f, "Dosya Seç…", self._browse_source, kind="primary", pady=5, padx=12).pack(side="left")

        self.pdf_page_row = tk.Frame(sec_src, bg=theme.BG_SURFACE)
        tk.Label(self.pdf_page_row, text="Kaynak PDF sayfası", font=theme.FONT_UI, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY).pack(
            side="left"
        )
        number_stepper(
            self.pdf_page_row, self.pdf_page_var, 1, 1, 999, integer=True, width=5, on_change=self._on_pdf_page_changed
        ).pack(side="right")

        self.src_info_lbl = tk.Label(
            sec_src,
            text="Henüz dosya yüklenmedi — önizleme örnek boyut ızgarasını gösterir.",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            anchor="w",
        )
        self.src_info_lbl.pack(fill="x", pady=(6, 0))

        # Card 2: Physical Board Dimensions & Wrap Bleed
        sec_dim = make_card_section(ctrl, "Fiziksel Tahta Ölçüsü & Mukavva Sarma", hint="Gerçek baskı boyutu (mm)")
        pr_r = tk.Frame(sec_dim, bg=theme.BG_SURFACE)
        pr_r.pack(fill="x", pady=(0, 8))
        cb = ttk.Combobox(pr_r, textvariable=self.preset_var, values=list(BOARD_PRESETS_MM.keys()), state="readonly")
        cb.pack(side="left", fill="x", expand=True, padx=(0, 6))
        cb.bind("<<ComboboxSelected>>", self._apply_board_preset)
        make_btn(pr_r, "Uygula", self._apply_board_preset, pady=4, padx=10).pack(side="left")

        g_wh = tk.Frame(sec_dim, bg=theme.BG_SURFACE)
        g_wh.pack(fill="x", pady=(0, 6))
        g_wh.grid_columnconfigure(0, weight=1)
        g_wh.grid_columnconfigure(1, weight=1)

        fw = tk.Frame(g_wh, bg=theme.BG_SURFACE)
        fw.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        make_field_label(fw, "Genişlik (mm)", pady=(0, 2))
        number_stepper(fw, self.board_w_var, 5.0, 40.0, 2000.0, width=7, on_change=self._on_width_edited).pack(fill="x")

        fh = tk.Frame(g_wh, bg=theme.BG_SURFACE)
        fh.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        make_field_label(fh, "Yükseklik (mm)", pady=(0, 2))
        number_stepper(fh, self.board_h_var, 5.0, 40.0, 2000.0, width=7, on_change=self._on_height_edited).pack(fill="x")

        r_ar = make_row(sec_dim, "Görsel en/boy oranını kilitle", pady=3)
        Switch(r_ar, self.lock_ar_var).pack(side="right")

        r_wb = make_row(sec_dim, "Mukavva sarma payı — Wrap Bleed (mm)", pady=4)
        number_stepper(r_wb, self.wrap_bleed_var, 2.0, 0.0, 25.0, width=6).pack(side="right")

        make_field_label(sec_dim, "Sarma payı kenar uzatma stili", pady=(2, 4))
        Segmented(
            sec_dim,
            [("Ayna Yansıt (Mirror)", "mirror"), ("Kenar Piksel Uzat (Clone)", "clone")],
            self.wrap_mode_var,
        ).pack(fill="x")

        # Card 3: Paper, Overlap & Guides
        sec_pg = make_card_section(ctrl, "Kağıt, Bindirme (Overlap) & Kılavuzlar")
        make_field_label(sec_pg, "Yazıcı kağıt boyutu", pady=(0, 4))
        p_row = tk.Frame(sec_pg, bg=theme.BG_SURFACE)
        p_row.pack(fill="x", pady=(0, 8))
        ttk.Combobox(
            p_row,
            textvariable=self.paper_var,
            values=["A4 Dikey", "A4 Yatay", "A3 Dikey", "A3 Yatay", "Letter Dikey", "Letter Yatay"],
            state="readonly",
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))
        make_btn(p_row, "En Az Kağıt", self._auto_pick_orientation, kind="warn", pady=4, padx=10).pack(side="left")

        r_ov = make_row(sec_pg, "Parçalar arası bindirme payı — Overlap (mm)", pady=3)
        number_stepper(r_ov, self.overlap_var, 2.0, 0.0, 30.0, width=6).pack(side="right")

        r_mg = make_row(sec_pg, "Kağıt kenar boşluğu (mm)", pady=3)
        number_stepper(r_mg, self.margin_var, 1.0, 0.0, 20.0, width=6).pack(side="right")

        r_dpi = make_row(sec_pg, "Çıktı baskı çözünürlüğü (DPI)", pady=4)
        Segmented(r_dpi, [("150", 150), ("200", 200), ("300", 300)], self.dpi_var).pack(side="right")

        for lbl, var in (
            ("Bindirme bölgesine hizalama artıları çiz (+)", self.crosshairs_var),
            ("Kesim ve mukavva katlama kılavuzları çiz", self.trim_guides_var),
            ("Kenara parça kodu yaz (R1-C1, R1-C2…)", self.labels_var),
        ):
            r = make_row(sec_pg, lbl, pady=3)
            Switch(r, var).pack(side="right")

        # ── Right Interactive Tile-Map Workbench ─────────────────────────────
        self.right_frame = tk.Frame(
            self.paned,
            bg=theme.BG_PANEL,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
        )
        self.paned.add(self.right_frame, minsize=480)

        tb = tk.Frame(self.right_frame, bg=theme.BG_PANEL, padx=14, pady=10)
        tb.pack(fill="x")
        tk.Label(tb, text="Canlı Parça Haritası (Tile Map)", font=theme.FONT_H2, bg=theme.BG_PANEL, fg=theme.FG_PRIMARY).pack(
            side="left"
        )
        self.tile_sel_lbl = tk.Label(
            tb,
            text="İncelemek için bir parçaya tıklayın",
            font=theme.FONT_SMALL,
            bg=theme.BTN_SECONDARY,
            fg=theme.FG_MUTED,
            padx=8,
            pady=2,
        )
        self.tile_sel_lbl.pack(side="right")

        tk.Frame(self.right_frame, bg=theme.BORDER_COLOR, height=1).pack(fill="x")

        self.preview_canvas = tk.Canvas(
            self.right_frame, bg=theme.BG_CANVAS, highlightthickness=0, bd=0, cursor="hand2"
        )
        self.preview_canvas.pack(fill="both", expand=True)
        self.preview_canvas.bind("<Configure>", lambda _e: self._schedule_redraw())
        self.preview_canvas.bind("<Button-1>", self._on_canvas_click)

        tk.Frame(self.right_frame, bg=theme.BORDER_COLOR, height=1).pack(fill="x")
        leg = tk.Frame(self.right_frame, bg=theme.BG_SURFACE, padx=14, pady=7)
        leg.pack(fill="x")
        for txt, col in (
            ("━━ Tahta Sınırı", theme.ACCENT_BLUE),
            ("▢ Bindirme Payı (Overlap)", theme.WARNING_AMBER),
            ("✚ Hizalama Artısı", theme.DANGER_TEXT),
            ("┅┅ Mukavva Sarma Payı", theme.SUCCESS_GREEN),
        ):
            tk.Label(leg, text=txt, font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=col).pack(side="left", padx=(0, 14))

    # ══════════════════════════════════════════════════════════════════════
    #  Traces & Presets
    # ══════════════════════════════════════════════════════════════════════
    def _bind_traces(self) -> None:
        for v in (
            self.board_w_var,
            self.board_h_var,
            self.wrap_bleed_var,
            self.paper_var,
            self.overlap_var,
            self.margin_var,
            self.dpi_var,
            self.crosshairs_var,
            self.trim_guides_var,
            self.labels_var,
        ):
            v.trace_add("write", lambda *a: self._rebuild_plan_and_preview())

    def _apply_board_preset(self, _e=None) -> None:
        dims = BOARD_PRESETS_MM.get(self.preset_var.get())
        if not dims:
            return
        self._updating_dim = True
        try:
            self.board_w_var.set(dims[0])
            self.board_h_var.set(dims[1])
        finally:
            self._updating_dim = False
        self._rebuild_plan_and_preview()

    def _on_width_edited(self) -> None:
        if self._updating_dim or not self.lock_ar_var.get() or self._src_orig_size[0] <= 0:
            return
        self._updating_dim = True
        try:
            ar = self._src_orig_size[1] / max(1, self._src_orig_size[0])
            self.board_h_var.set(round(max(20.0, float(self.board_w_var.get()) * ar), 1))
        except Exception:
            pass
        finally:
            self._updating_dim = False

    def _on_height_edited(self) -> None:
        if self._updating_dim or not self.lock_ar_var.get() or self._src_orig_size[1] <= 0:
            return
        self._updating_dim = True
        try:
            ar = self._src_orig_size[0] / max(1, self._src_orig_size[1])
            self.board_w_var.set(round(max(20.0, float(self.board_h_var.get()) * ar), 1))
        except Exception:
            pass
        finally:
            self._updating_dim = False

    def _auto_pick_orientation(self) -> None:
        best = choose_optimal_paper_orientation(self._build_config())
        self.paper_var.set(best)
        self._set_status(f"En az kağıt harcayan yön seçildi: {best}")

    def _build_config(self) -> BoardSplitConfig:
        def _flt(var: tk.DoubleVar, default: float) -> float:
            try:
                return float(var.get())
            except Exception:
                return default

        return BoardSplitConfig(
            board_w_mm=max(20.0, _flt(self.board_w_var, 420.0)),
            board_h_mm=max(20.0, _flt(self.board_h_var, 297.0)),
            wrap_bleed_mm=max(0.0, _flt(self.wrap_bleed_var, 0.0)),
            wrap_bleed_mode=self.wrap_mode_var.get(),
            page_size_name=self.paper_var.get(),
            margin_mm=max(0.0, _flt(self.margin_var, 8.0)),
            overlap_mm=max(0.0, _flt(self.overlap_var, 12.0)),
            dpi=int(self.dpi_var.get()),
            draw_crosshairs=bool(self.crosshairs_var.get()),
            draw_trim_guides=bool(self.trim_guides_var.get()),
            draw_labels=bool(self.labels_var.get()),
            pdf_page_index=max(0, int(self.pdf_page_var.get()) - 1),
        )

    # ══════════════════════════════════════════════════════════════════════
    #  Source Loading (Image or PDF Page)
    # ══════════════════════════════════════════════════════════════════════
    def _browse_source(self) -> None:
        init_dir = get_settings().get_last_dir("board_splitter")
        path = filedialog.askopenfilename(
            title="Oyun Tahtası Görseli veya PDF Seçin",
            initialdir=init_dir or None,
            filetypes=[("Görsel & PDF Dosyaları", "*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff *.pdf")],
        )
        if path:
            self._load_source(path)

    def _load_source(self, path: str) -> None:
        if not path or not os.path.isfile(path):
            return
        get_settings().set_last_dir("board_splitter", path)
        self.src_path_var.set(path)
        self._selected_tile_idx = None

        if path.lower().endswith(".pdf"):
            try:
                n_pages, sizes = get_pdf_page_info(path)
            except Exception as e:
                messagebox.showerror("PDF Hatası", f"PDF okunamadı:\n{e}")
                return
            self._is_pdf = True
            self._pdf_page_count = n_pages
            self.pdf_page_var.set(1)
            if n_pages > 1:
                self.pdf_page_row.pack(fill="x", pady=(8, 0), before=self.src_info_lbl)
            else:
                self.pdf_page_row.pack_forget()
            if sizes:
                self._updating_dim = True
                try:
                    self.board_w_var.set(round(sizes[0][0], 1))
                    self.board_h_var.set(round(sizes[0][1], 1))
                finally:
                    self._updating_dim = False
            self._load_pdf_preview_page(path, 0)
        else:
            self._is_pdf = False
            self._pdf_page_count = 0
            self.pdf_page_row.pack_forget()
            try:
                with Image.open(path) as raw:
                    im = ImageOps.exif_transpose(raw)
                    orig_sz = im.size
                    raw_dpi = im.info.get("dpi")
                    dpi_x = float(raw_dpi[0]) if (isinstance(raw_dpi, (tuple, list)) and len(raw_dpi) >= 2 and 50 <= float(raw_dpi[0]) <= 2400) else 300.0
                    proxy = im.convert("RGB")
                    if max(proxy.size) > 1200:
                        proxy.thumbnail((1200, 1200), Image.LANCZOS)
                    else:
                        proxy = proxy.copy()
                self._src_orig_size = orig_sz
                self._src_proxy_pil = proxy
                # Initialize physical size nicely from image aspect ratio (defaulting width to natural mm clamped 250..600)
                nat_w = orig_sz[0] * 25.4 / dpi_x
                nat_h = orig_sz[1] * 25.4 / dpi_x
                if nat_w < 100.0:
                    scale_up = 420.0 / max(1.0, nat_w)
                    nat_w, nat_h = nat_w * scale_up, nat_h * scale_up
                self._updating_dim = True
                try:
                    self.board_w_var.set(round(nat_w, 1))
                    self.board_h_var.set(round(nat_h, 1))
                finally:
                    self._updating_dim = False
                self.src_info_lbl.config(
                    text=f"✓ {os.path.basename(path)} — {orig_sz[0]}×{orig_sz[1]} px",
                    fg=theme.SUCCESS_GREEN,
                )
                self._rebuild_plan_and_preview()
            except Exception as e:
                messagebox.showerror("Görsel Hatası", f"Görsel açılamadı:\n{e}")

    def _on_pdf_page_changed(self) -> None:
        if not self._is_pdf:
            return
        p = self.src_path_var.get()
        if not p or not os.path.isfile(p):
            return
        idx = max(0, min(max(0, self._pdf_page_count - 1), int(self.pdf_page_var.get()) - 1))
        self.pdf_page_var.set(idx + 1)
        self._load_pdf_preview_page(p, idx)

    def _load_pdf_preview_page(self, path: str, page_idx: int) -> None:
        try:
            pil = render_pdf_page(path, page_idx, dpi=120)
            self._src_orig_size = (int(pil.size[0] * 2.5), int(pil.size[1] * 2.5))  # virtual 300 DPI equivalent
            if max(pil.size) > 1200:
                pil.thumbnail((1200, 1200), Image.LANCZOS)
            self._src_proxy_pil = pil
            self.src_info_lbl.config(
                text=f"✓ {os.path.basename(path)} — Sayfa {page_idx + 1} / {self._pdf_page_count} (PDF)",
                fg=theme.SUCCESS_GREEN,
            )
            self._rebuild_plan_and_preview()
        except Exception as e:
            messagebox.showerror("PDF Önizleme Hatası", str(e))

    # ══════════════════════════════════════════════════════════════════════
    #  Tile-Map Plan & Interactive Canvas Renderer
    # ══════════════════════════════════════════════════════════════════════
    def _rebuild_plan_and_preview(self) -> None:
        cfg = self._build_config()
        self._plan = compute_board_tile_plan(cfg)

        n_tiles = len(self._plan.tiles)
        self.stat_vals["tiles"].config(text=tr(f"{self._plan.cols}×{self._plan.rows} ({n_tiles} s.)"))
        self.stat_vals["total"].config(text=f"{self._plan.total_w_mm:.0f}×{self._plan.total_h_mm:.0f} mm")

        if self._src_orig_size[0] > 0 and not self._is_pdf:
            eff = estimate_image_dpi(
                self._src_orig_size[0], self._src_orig_size[1], self._plan.board_w_mm, self._plan.board_h_mm
            )
            self.stat_vals["dpi"].config(
                text=f"~{eff:.0f} DPI",
                fg=theme.WARNING_AMBER if eff < 150 else theme.SUCCESS_GREEN,
            )
        elif self._is_pdf:
            self.stat_vals["dpi"].config(text=f"{cfg.dpi} DPI (PDF)", fg=theme.SUCCESS_GREEN)
        else:
            self.stat_vals["dpi"].config(text="–", fg=theme.FG_MUTED)

        if self._selected_tile_idx is not None and self._selected_tile_idx >= n_tiles:
            self._selected_tile_idx = None
        self._redraw_canvas()

    def _schedule_redraw(self) -> None:
        if self._redraw_after:
            try:
                self.after_cancel(self._redraw_after)
            except Exception:
                pass
        self._redraw_after = self.after(30, self._redraw_canvas)

    def _on_canvas_click(self, event) -> None:
        for t_idx, x0, y0, x1, y1 in reversed(self._tile_rects_screen):
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                self._selected_tile_idx = t_idx
                if self._plan and 0 <= t_idx < len(self._plan.tiles):
                    t = self._plan.tiles[t_idx]
                    self.tile_sel_lbl.config(
                        text=f"Seçili Parça: {t.label} ({t.w_mm:.1f} × {t.h_mm:.1f} mm)",
                        fg=theme.ACCENT_BLUE,
                    )
                self._redraw_canvas()
                return

    def _redraw_canvas(self) -> None:
        self._redraw_after = None
        cv = self.preview_canvas
        cv.delete("all")
        self._tile_rects_screen.clear()
        if not self._plan:
            return

        cw = max(260, cv.winfo_width())
        ch = max(260, cv.winfo_height())
        plan = self._plan

        pad = 36
        scale = min((cw - 2 * pad) / max(1.0, plan.total_w_mm), (ch - 2 * pad - 20) / max(1.0, plan.total_h_mm))
        tot_w = plan.total_w_mm * scale
        tot_h = plan.total_h_mm * scale
        ox = (cw - tot_w) / 2.0
        oy = (ch - tot_h - 14) / 2.0

        # Outer total area (includes Wrap Bleed rim if > 0)
        cv.create_rectangle(ox + 5, oy + 5, ox + tot_w + 5, oy + tot_h + 5, fill="#08090C", outline="")
        cv.create_rectangle(
            ox, oy, ox + tot_w, oy + tot_h,
            fill="#1D222B",
            outline=theme.SUCCESS_GREEN if plan.wrap_bleed_mm > 0.01 else theme.BORDER_LIGHT,
            dash=(4, 3) if plan.wrap_bleed_mm > 0.01 else (),
            width=1.5,
        )

        # Playable board image area inside Wrap Bleed
        bx0 = ox + plan.wrap_bleed_mm * scale
        by0 = oy + plan.wrap_bleed_mm * scale
        bw_px = max(2, int(round(plan.board_w_mm * scale)))
        bh_px = max(2, int(round(plan.board_h_mm * scale)))

        if self._src_proxy_pil is not None:
            resized = self._src_proxy_pil.resize((bw_px, bh_px), Image.LANCZOS)
            self._canvas_photo = ImageTk.PhotoImage(resized)
            cv.create_image(bx0, by0, image=self._canvas_photo, anchor="nw")
        else:
            cv.create_rectangle(bx0, by0, bx0 + bw_px, by0 + bh_px, fill="#242733", outline="")
            cv.create_text(
                bx0 + bw_px / 2.0,
                by0 + bh_px / 2.0,
                text=f"Oyun Tahtası ({plan.board_w_mm:.0f} × {plan.board_h_mm:.0f} mm)",
                fill=theme.FG_MUTED,
                font=theme.FONT_TITLE,
            )

        # Playable board perimeter outline
        cv.create_rectangle(bx0, by0, bx0 + bw_px, by0 + bh_px, outline=theme.ACCENT_BLUE, width=2)

        # Highlight shared overlap bands in subtle amber stipple
        for t in plan.tiles:
            tx0 = ox + t.x0_mm * scale
            ty0 = oy + t.y0_mm * scale
            tx1 = tx0 + t.w_mm * scale
            ty1 = ty0 + t.h_mm * scale
            if t.has_right_join and t.ov_right_mm > 0.1:
                ov_px = t.ov_right_mm * scale
                cv.create_rectangle(
                    tx1 - ov_px, ty0, tx1, ty1, fill=theme.WARNING_AMBER, stipple="gray25", outline=""
                )
            if t.has_bottom_join and t.ov_bottom_mm > 0.1:
                ov_px = t.ov_bottom_mm * scale
                cv.create_rectangle(
                    tx0, ty1 - ov_px, tx1, ty1, fill=theme.WARNING_AMBER, stipple="gray25", outline=""
                )

        # Draw each tile border, registration crosshair markers, and R-C badge
        show_ch = bool(self.crosshairs_var.get())
        for t in plan.tiles:
            tx0 = ox + t.x0_mm * scale
            ty0 = oy + t.y0_mm * scale
            tx1 = tx0 + t.w_mm * scale
            ty1 = ty0 + t.h_mm * scale
            self._tile_rects_screen.append((t.index, tx0, ty0, tx1, ty1))

            is_sel = (self._selected_tile_idx == t.index)
            cv.create_rectangle(
                tx0,
                ty0,
                tx1,
                ty1,
                outline=theme.ACCENT_BLUE if is_sel else "#E2E6F0",
                width=3 if is_sel else 1.5,
                dash=() if is_sel else (6, 3),
            )

            # Registration crosshairs on overlap midpoints
            if show_ch:
                if t.has_right_join and t.ov_right_mm >= 3.0:
                    cx = tx1 - (t.ov_right_mm / 2.0) * scale
                    for cy in (ty0 + min(18.0, t.h_mm * 0.2) * scale, ty0 + max(t.h_mm - 18.0, t.h_mm * 0.8) * scale):
                        cv.create_line(cx - 5, cy, cx + 5, cy, fill=theme.DANGER_TEXT, width=1.5)
                        cv.create_line(cx, cy - 5, cx, cy + 5, fill=theme.DANGER_TEXT, width=1.5)
                if t.has_bottom_join and t.ov_bottom_mm >= 3.0:
                    cy = ty1 - (t.ov_bottom_mm / 2.0) * scale
                    cx = (tx0 + tx1) / 2.0
                    cv.create_line(cx - 5, cy, cx + 5, cy, fill=theme.DANGER_TEXT, width=1.5)
                    cv.create_line(cx, cy - 5, cx, cy + 5, fill=theme.DANGER_TEXT, width=1.5)

            # Tile coordinate pill
            mx, my = (tx0 + tx1) / 2.0, (ty0 + ty1) / 2.0
            cv.create_rectangle(
                mx - 28, my - 11, mx + 28, my + 11,
                fill=theme.ACCENT_BLUE if is_sel else "#14161D",
                outline=theme.ACCENT_BLUE if is_sel else theme.BORDER_LIGHT,
            )
            cv.create_text(
                mx, my,
                text=t.label,
                fill=theme.ON_ACCENT if is_sel else theme.FG_PRIMARY,
                font=theme.FONT_BOLD,
            )

        cv.create_text(
            cw / 2.0,
            oy + tot_h + 18,
            text=(
                f"Kağıt: {self.paper_var.get()}  •  {plan.cols} sütun × {plan.rows} satır = {len(plan.tiles)} sayfa  •  "
                f"Bindirme: {plan.overlap_mm:.0f} mm  •  Mukavva Sarma: {plan.wrap_bleed_mm:.0f} mm"
            ),
            fill=theme.FG_MUTED,
            font=theme.FONT_SMALL,
        )

    # ══════════════════════════════════════════════════════════════════════
    #  Export Action
    # ══════════════════════════════════════════════════════════════════════
    def _set_status(self, msg: str) -> None:
        if threading.current_thread() is not threading.main_thread():
            try:
                self.after(0, self._set_status, msg)
            except Exception:
                pass
            return
        self.status_lbl.config(text=msg)

    def _set_progress(self, cur: int, total: int) -> None:
        if threading.current_thread() is not threading.main_thread():
            try:
                self.after(0, self._set_progress, cur, total)
            except Exception:
                pass
            return
        self.progress["maximum"] = max(1, total)
        self.progress["value"] = cur

    def _run_export(self) -> None:
        if self._busy:
            return
        src = self.src_path_var.get().strip()
        if not src or not os.path.isfile(src):
            messagebox.showwarning("Dosya Seçilmedi", "Lütfen önce bölünecek bir oyun tahtası görseli veya PDF seçin.")
            return

        cfg = self._build_config()
        stem = os.path.splitext(os.path.basename(src))[0]
        out_path = filedialog.asksaveasfilename(
            title="Parçalı Tahta PDF'ini Kaydet",
            initialdir=os.path.dirname(src),
            initialfile=f"{stem}_{int(cfg.board_w_mm)}x{int(cfg.board_h_mm)}mm_tiled.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF Dosyası", "*.pdf")],
        )
        if not out_path:
            return

        self._busy = True
        self._set_status("Oyun tahtası yüksek çözünürlüklü parçalara bölünüyor…")
        self._set_progress(0, 1)

        def _worker():
            try:
                plan = export_board_pdf(src, out_path, cfg, on_progress=self._set_progress)
                self.after(0, lambda: self._on_export_done(out_path, plan))
            except Exception as e:
                self.after(0, lambda err=e: self._on_export_error(err))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_export_done(self, out_path: str, plan: BoardTilePlan) -> None:
        self._busy = False
        self._set_status(f"✓ Parçalı PDF hazır: {os.path.basename(out_path)} ({len(plan.tiles)} sayfa)")
        messagebox.showinfo(
            "Oyun Tahtası PDF Hazır",
            f"Parçalı tahta PDF kaydedildi:\n{out_path}\n\n"
            f"• Izgara: {plan.cols} sütun × {plan.rows} satır = {len(plan.tiles)} sayfa\n"
            f"• Oyun Tahtası: {plan.board_w_mm:.1f} × {plan.board_h_mm:.1f} mm (+{plan.wrap_bleed_mm:.1f} mm sarma)\n"
            f"• Yazdırırken '%100 Gerçek Boyut' seçeneğini kullanın.",
        )

    def _on_export_error(self, err: Exception) -> None:
        self._busy = False
        self._set_progress(0, 1)
        self._set_status(f"HATA: {err}")
        messagebox.showerror("Bölme Hatası", str(err))
