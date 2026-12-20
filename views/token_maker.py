"""Module 8: Token, Hex Tile & Foldable Standee Maker view.

Features:
- 3 tabletop component modes: Round Tokens (19/25/32/38/50 mm), Hex Tiles (flat/pointy honeycomb),
  and Foldable Character Standees (auto top-mirrored Back 180° + Front + optional fold base tabs)
- Multi-image item list with per-item copy counts & optional per-item / shared card backs
- Live proportional A4/A3/Letter sheet preview with real masked artwork thumbnails
- Live Printer Calibration Profile sync for mirrored double-sided token/hex back sheets
- Native drag-and-drop images or folders
"""

from __future__ import annotations

import os
import re
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from PIL import Image, ImageDraw, ImageOps, ImageTk

from core import theme
from core.i18n import tr
from core.settings import DEFAULT_PROFILE_NAME, get_settings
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
from engine.token_engine import (
    HEX_PRESETS_MM,
    ROUND_PRESETS_MM,
    STANDEE_PRESETS_MM,
    TokenItem,
    TokenSheetConfig,
    TokenSheetPlan,
    compute_token_layout,
    export_token_pdf,
    hex_vertices_mm,
)


_IMG_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


def _nat_key(p: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", os.path.basename(p).lower())]


class TokenMakerView(tk.Frame):
    """Interactive Round Token, Hex Tile & Foldable Standee PDF sheet creator."""

    def __init__(self, parent: tk.Misc, app_shell=None):
        super().__init__(parent, bg=theme.BG_MAIN)
        self.app_shell = app_shell

        # ── State ────────────────────────────────────────────────────────────
        self._items: list[TokenItem] = []
        self._thumb_cache: dict[str, Image.Image] = {}
        self._canvas_photos: list[ImageTk.PhotoImage] = []
        self._plan: Optional[TokenSheetPlan] = None
        self._active_page_idx: int = 0
        self._busy: bool = False
        self._redraw_after: Optional[str] = None

        self.kind_var = tk.StringVar(value="round")
        self.round_preset_var = tk.StringVar(value='25 mm (1" Standart)')
        self.hex_preset_var = tk.StringVar(value="50 mm (Standart Karo)")
        self.standee_preset_var = tk.StringVar(value="30 × 50 mm (Hero)")

        self.diam_var = tk.DoubleVar(value=25.0)
        self.hex_ori_var = tk.StringVar(value="flat")
        self.pack_honey_var = tk.BooleanVar(value=True)
        self.st_w_var = tk.DoubleVar(value=30.0)
        self.st_h_var = tk.DoubleVar(value=50.0)
        self.st_tab_var = tk.DoubleVar(value=10.0)

        self.item_qty_var = tk.IntVar(value=4)
        self.default_back_var = tk.StringVar(value="")

        self.paper_var = tk.StringVar(value="A4 Dikey")
        self.bleed_var = tk.DoubleVar(value=1.5)
        self.gap_var = tk.DoubleVar(value=2.0)
        self.margin_var = tk.DoubleVar(value=10.0)
        self.dpi_var = tk.IntVar(value=300)
        self.cut_lines_var = tk.BooleanVar(value=True)

        self.profile_var = tk.StringVar(value=DEFAULT_PROFILE_NAME)
        self.back_off_x_var = tk.DoubleVar(value=0.0)
        self.back_off_y_var = tk.DoubleVar(value=0.0)

        self._setup_ui()
        self._bind_traces()
        self._refresh_profiles()
        get_settings().subscribe(self._on_settings_changed)
        self._rebuild_plan_and_preview()

    # ══════════════════════════════════════════════════════════════════════
    #  Lifecycle & External Hooks
    # ══════════════════════════════════════════════════════════════════════
    def on_show(self) -> None:
        self._refresh_profiles()
        self.after(30, self._redraw_canvas)

    def handle_file_drop(self, paths: list[str]) -> None:
        imgs: list[str] = []
        for p in paths:
            if os.path.isdir(p):
                for fn in sorted(os.listdir(p), key=_nat_key):
                    fp = os.path.join(p, fn)
                    if os.path.isfile(fp) and fn.lower().endswith(_IMG_EXTS):
                        imgs.append(fp)
            elif os.path.isfile(p) and p.lower().endswith(_IMG_EXTS):
                imgs.append(p)
        if imgs:
            self._add_image_paths(imgs)

    def handle_mousewheel(self, event) -> bool:
        widget = event.widget
        if isinstance(widget, (tk.Listbox, ttk.Combobox, tk.Text, tk.Spinbox)):
            return False
        w = widget
        while w is not None:
            if w == self.left_frame:
                self.ctrl_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
                return True
            if w == self.preview_canvas:
                if self._plan and len(self._plan.pages) > 1:
                    delta = -1 if event.delta > 0 else 1
                    self._goto_page(self._active_page_idx + delta)
                    return True
                return False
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

        # ── Left Control Panel ───────────────────────────────────────────────
        self.left_frame = tk.Frame(self.paned, bg=theme.BG_MAIN)
        self.paned.add(self.left_frame, minsize=430, width=472)

        # Top KPI Stats
        stats = tk.Frame(
            self.left_frame,
            bg=theme.BG_SURFACE,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
        )
        stats.pack(side="top", fill="x", pady=(0, 8))
        self.stat_vals: dict[str, tk.Label] = {}
        for i, (key, lbl, init) in enumerate(
            [("total", "toplam bileşen", "0"), ("per_page", "adet / sayfa", "0"), ("pages", "PDF sayfası", "0")]
        ):
            col = i * 2
            stats.grid_columnconfigure(col, weight=1, uniform="tkstat")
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
            self.left_frame, bg=theme.BG_SURFACE, highlightbackground=theme.BORDER_COLOR, highlightthickness=1
        )
        dock_wrap.pack(side="bottom", fill="x", pady=(8, 0))
        dock = tk.Frame(dock_wrap, bg=theme.BG_SURFACE, padx=12, pady=10)
        dock.pack(fill="x")

        self.btn_export = make_btn(
            dock, "Token / Hex / Standee PDF Oluştur", self._run_export, kind="primary", font=theme.FONT_CTA, pady=9, radius=9
        )
        self.btn_export.pack(fill="x")
        self.progress = ttk.Progressbar(dock, mode="determinate", style="Studio.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(8, 4))
        self.status_lbl = tk.Label(
            dock,
            text="Hazır — Token, Hex veya Standee görsellerini ekleyin / sürükleyip bırakın.",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            anchor="w",
        )
        self.status_lbl.pack(fill="x")

        # Scrollable Controls
        scroll_outer, self.ctrl_canvas, ctrl = make_scrollable_frame(self.left_frame, bg=theme.BG_PANEL, padx=10, pady=10)
        scroll_outer.pack(side="top", fill="both", expand=True)

        # Card 1: Component Kind & Geometry
        sec_kind = make_card_section(ctrl, "Bileşen Türü & Ölçüleri", hint="Delgeç • Petek • Katlanır")
        self.kind_row = tk.Frame(sec_kind, bg=theme.BG_SURFACE)
        self.kind_row.pack(fill="x", pady=(0, 8))
        Segmented(
            self.kind_row,
            [("Yuvarlak Token", "round"), ("Altıgen Hex", "hex"), ("Standee", "standee")],
            self.kind_var,
            command=self._on_kind_changed,
        ).pack(fill="x")

        # Round Sub-panel
        self.round_panel = tk.Frame(sec_kind, bg=theme.BG_SURFACE)
        make_field_label(self.round_panel, "Delgeç çapı preset'i", pady=(0, 3))
        cb_r = ttk.Combobox(
            self.round_panel, textvariable=self.round_preset_var, values=list(ROUND_PRESETS_MM.keys()), state="readonly"
        )
        cb_r.pack(fill="x", pady=(0, 6))
        cb_r.bind("<<ComboboxSelected>>", self._apply_round_preset)
        rr = make_row(self.round_panel, "Token çapı (mm)", pady=3)
        number_stepper(rr, self.diam_var, 1.0, 8.0, 120.0, width=6).pack(side="right")
        rh = make_row(self.round_panel, "Sıkı petek dizilimi (Honeycomb — +%15 fazla)", pady=3)
        Switch(rh, self.pack_honey_var).pack(side="right")

        # Hex Sub-panel
        self.hex_panel = tk.Frame(sec_kind, bg=theme.BG_SURFACE)
        make_field_label(self.hex_panel, "Hex karo preset'i (kenardan kenara)", pady=(0, 3))
        cb_h = ttk.Combobox(
            self.hex_panel, textvariable=self.hex_preset_var, values=list(HEX_PRESETS_MM.keys()), state="readonly"
        )
        cb_h.pack(fill="x", pady=(0, 6))
        cb_h.bind("<<ComboboxSelected>>", self._apply_hex_preset)
        rhx = make_row(self.hex_panel, "Düz-Düz genişlik (mm)", pady=3)
        number_stepper(rhx, self.diam_var, 1.0, 12.0, 160.0, width=6).pack(side="right")
        make_field_label(self.hex_panel, "Altıgen yönü", pady=(4, 3))
        Segmented(
            self.hex_panel,
            [("Düz Tepe (Flat-Top)", "flat"), ("Sivri Tepe (Pointy-Top)", "pointy")],
            self.hex_ori_var,
        ).pack(fill="x")

        # Standee Sub-panel
        self.standee_panel = tk.Frame(sec_kind, bg=theme.BG_SURFACE)
        make_field_label(self.standee_panel, "Standee boyutu preset'i", pady=(0, 3))
        cb_s = ttk.Combobox(
            self.standee_panel, textvariable=self.standee_preset_var, values=list(STANDEE_PRESETS_MM.keys()), state="readonly"
        )
        cb_s.pack(fill="x", pady=(0, 6))
        cb_s.bind("<<ComboboxSelected>>", self._apply_standee_preset)
        for lbl, var, lo, hi in (
            ("Genişlik (mm)", self.st_w_var, 12.0, 120.0),
            ("Yükseklik — tek yüz (mm)", self.st_h_var, 18.0, 140.0),
            ("Katlanır taban payı (mm, 0=plastik ayak)", self.st_tab_var, 0.0, 25.0),
        ):
            rs = make_row(self.standee_panel, lbl, pady=3)
            number_stepper(rs, var, 1.0, lo, hi, width=6).pack(side="right")

        self.round_panel.pack(fill="x")

        # Card 2: Component Artwork Queue
        sec_items = make_card_section(ctrl, "Bileşen Görselleri & Adetleri", hint="Sürükle-bırak destekli")
        lb_w, self.items_listbox = make_listbox(sec_items, height=5)
        lb_w.pack(fill="x")
        self.items_listbox.bind("<<ListboxSelect>>", self._on_item_selected)

        r_add = tk.Frame(sec_items, bg=theme.BG_SURFACE)
        r_add.pack(fill="x", pady=(6, 4))
        make_btn(r_add, "+ Görsel Ekle", self._add_images_dialog, kind="primary", pady=4, padx=10).pack(
            side="left", fill="x", expand=True, padx=(0, 4)
        )
        make_btn(r_add, "+ Klasör", self._add_folder_dialog, pady=4, padx=10).pack(
            side="left", fill="x", expand=True, padx=(4, 0)
        )

        r_qty = tk.Frame(sec_items, bg=theme.BG_SURFACE)
        r_qty.pack(fill="x", pady=(2, 6))
        tk.Label(r_qty, text="Seçili adet:", font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED).pack(
            side="left", padx=(0, 6)
        )
        number_stepper(r_qty, self.item_qty_var, 1, 1, 200, integer=True, width=4, on_change=self._apply_selected_qty).pack(
            side="left"
        )
        make_btn(r_qty, "Arka Yüz", self._assign_selected_back, pady=3, padx=8, font=theme.FONT_SMALL).pack(
            side="left", padx=(6, 3)
        )
        make_btn(r_qty, "Sil", self._remove_selected_item, kind="danger", pady=3, padx=8, font=theme.FONT_SMALL).pack(
            side="left", padx=(0, 3)
        )
        make_btn(r_qty, "Temizle", self._clear_items, kind="ghost", pady=3, padx=6, font=theme.FONT_SMALL).pack(
            side="right"
        )

        make_field_label(sec_items, "Ortak arka yüz görseli (isteğe bağlı — çift yüzlü)", pady=(2, 3))
        rb = tk.Frame(sec_items, bg=theme.BG_SURFACE)
        rb.pack(fill="x")
        eb = tk.Entry(rb, textvariable=self.default_back_var, font=theme.FONT_SMALL)
        style_entry(eb)
        eb.pack(side="left", fill="x", expand=True, ipady=3, padx=(0, 5))
        make_btn(rb, "Seç", self._pick_default_back, pady=4, padx=9).pack(side="left", padx=(0, 3))
        make_btn(rb, "×", lambda: self.default_back_var.set(""), kind="ghost", pady=4, padx=7).pack(side="left")

        # Card 3: Paper, Bleed & Printer Calibration
        sec_pg = make_card_section(ctrl, "Kağıt, Bleed & Yazıcı Profili")
        make_field_label(sec_pg, "Kağıt boyutu", pady=(0, 3))
        ttk.Combobox(
            sec_pg,
            textvariable=self.paper_var,
            values=["A4 Dikey", "A4 Yatay", "A3 Dikey", "A3 Yatay", "Letter Dikey", "Letter Yatay"],
            state="readonly",
        ).pack(fill="x", pady=(0, 6))

        for lbl, var, step, lo, hi in (
            ("Taşma payı — Bleed (mm)", self.bleed_var, 0.5, 0.0, 6.0),
            ("Parçalar arası boşluk — Gap (mm)", self.gap_var, 0.5, 0.0, 15.0),
            ("Sayfa kenar boşluğu (mm)", self.margin_var, 1.0, 3.0, 25.0),
        ):
            r = make_row(sec_pg, lbl, pady=3)
            number_stepper(r, var, step, lo, hi, width=6).pack(side="right")

        r_dpi = make_row(sec_pg, "Baskı DPI", pady=4)
        Segmented(r_dpi, [("150", 150), ("300", 300), ("600", 600)], self.dpi_var).pack(side="right")

        r_cl = make_row(sec_pg, "Kesim & katlama çizgilerini çiz", pady=3)
        Switch(r_cl, self.cut_lines_var).pack(side="right")

        make_field_label(sec_pg, "Çift yüzlü yazıcı kalibrasyon profili", pady=(6, 3))
        self.profile_combo = ttk.Combobox(sec_pg, textvariable=self.profile_var, state="readonly")
        self.profile_combo.pack(fill="x")
        self.profile_combo.bind("<<ComboboxSelected>>", self._on_profile_selected)

        # ── Right Sheet Preview Canvas ───────────────────────────────────────
        self.right_frame = tk.Frame(
            self.paned, bg=theme.BG_PANEL, highlightbackground=theme.BORDER_COLOR, highlightthickness=1
        )
        self.paned.add(self.right_frame, minsize=480)

        tb = tk.Frame(self.right_frame, bg=theme.BG_PANEL, padx=14, pady=10)
        tb.pack(fill="x")
        self.prev_title_lbl = tk.Label(
            tb, text="Baskı Sayfası Önizleme", font=theme.FONT_H2, bg=theme.BG_PANEL, fg=theme.FG_PRIMARY
        )
        self.prev_title_lbl.pack(side="left")
        self.prev_badge_lbl = tk.Label(
            tb, text="ÖN YÜZ", font=theme.FONT_SMALL, bg=theme.BTN_SECONDARY, fg=theme.ACCENT_BLUE, padx=8, pady=2
        )
        self.prev_badge_lbl.pack(side="left", padx=10)

        nav = tk.Frame(tb, bg=theme.BG_PANEL)
        nav.pack(side="right")
        make_btn(nav, "◀", lambda: self._goto_page(self._active_page_idx - 1), pady=3, padx=9).pack(side="left")
        self.page_nav_lbl = tk.Label(nav, text="0 / 0", font=theme.FONT_MONO_SM, bg=theme.BG_PANEL, fg=theme.FG_PRIMARY, width=8)
        self.page_nav_lbl.pack(side="left", padx=4)
        make_btn(nav, "▶", lambda: self._goto_page(self._active_page_idx + 1), pady=3, padx=9).pack(side="left")

        tk.Frame(self.right_frame, bg=theme.BORDER_COLOR, height=1).pack(fill="x")
        self.preview_canvas = tk.Canvas(self.right_frame, bg=theme.BG_CANVAS, highlightthickness=0, bd=0)
        self.preview_canvas.pack(fill="both", expand=True)
        self.preview_canvas.bind("<Configure>", lambda _e: self._schedule_redraw())

    # ══════════════════════════════════════════════════════════════════════
    #  Traces, Presets & Item Management
    # ══════════════════════════════════════════════════════════════════════
    def _bind_traces(self) -> None:
        for v in (
            self.kind_var,
            self.diam_var,
            self.hex_ori_var,
            self.pack_honey_var,
            self.st_w_var,
            self.st_h_var,
            self.st_tab_var,
            self.default_back_var,
            self.paper_var,
            self.bleed_var,
            self.gap_var,
            self.margin_var,
            self.cut_lines_var,
        ):
            v.trace_add("write", lambda *a: self._rebuild_plan_and_preview())

    def _on_kind_changed(self) -> None:
        k = self.kind_var.get()
        for key, panel in (("round", self.round_panel), ("hex", self.hex_panel), ("standee", self.standee_panel)):
            if key == k:
                panel.pack(fill="x", after=self.kind_row)
            else:
                panel.pack_forget()
        if k == "round":
            self.diam_var.set(ROUND_PRESETS_MM.get(self.round_preset_var.get(), 25.0))
        elif k == "hex":
            self.diam_var.set(HEX_PRESETS_MM.get(self.hex_preset_var.get(), 50.0))
        self._rebuild_plan_and_preview()

    def _apply_round_preset(self, _e=None) -> None:
        self.diam_var.set(ROUND_PRESETS_MM.get(self.round_preset_var.get(), 25.0))

    def _apply_hex_preset(self, _e=None) -> None:
        self.diam_var.set(HEX_PRESETS_MM.get(self.hex_preset_var.get(), 50.0))

    def _apply_standee_preset(self, _e=None) -> None:
        wh = STANDEE_PRESETS_MM.get(self.standee_preset_var.get())
        if wh:
            self.st_w_var.set(wh[0])
            self.st_h_var.set(wh[1])

    def _on_settings_changed(self) -> None:
        try:
            self.after(0, self._refresh_profiles)
        except Exception:
            pass

    def _refresh_profiles(self) -> None:
        if not hasattr(self, "profile_combo"):
            return
        names = [p.name for p in get_settings().list_profiles()]
        self.profile_combo["values"] = names
        if self.profile_var.get() not in names and names:
            self.profile_var.set(names[0])

    def _on_profile_selected(self, _e=None) -> None:
        prof = get_settings().get_profile(self.profile_var.get())
        if prof:
            self.back_off_x_var.set(round(prof.offset_x_mm, 2))
            self.back_off_y_var.set(round(prof.offset_y_mm, 2))
            self._set_status(f"Yazıcı profili uygulandı: {prof.name}")

    def _build_config(self) -> TokenSheetConfig:
        def _f(v: tk.DoubleVar, d: float) -> float:
            try:
                return float(v.get())
            except Exception:
                return d

        return TokenSheetConfig(
            kind=self.kind_var.get(),
            diameter_mm=max(8.0, _f(self.diam_var, 25.0)),
            hex_orientation=self.hex_ori_var.get(),
            standee_w_mm=max(12.0, _f(self.st_w_var, 30.0)),
            standee_h_mm=max(18.0, _f(self.st_h_var, 50.0)),
            standee_base_tab_mm=max(0.0, _f(self.st_tab_var, 10.0)),
            page_size_name=self.paper_var.get(),
            margin_mm=max(2.0, _f(self.margin_var, 10.0)),
            gap_mm=max(0.0, _f(self.gap_var, 2.0)),
            bleed_mm=max(0.0, _f(self.bleed_var, 1.5)),
            pack_honeycomb=bool(self.pack_honey_var.get()),
            dpi=int(self.dpi_var.get()),
            draw_cut_lines=bool(self.cut_lines_var.get()),
            default_back_path=self.default_back_var.get().strip(),
            back_offset_x_mm=_f(self.back_off_x_var, 0.0),
            back_offset_y_mm=_f(self.back_off_y_var, 0.0),
        )

    def _refresh_items_listbox(self) -> None:
        sel = self.items_listbox.curselection()
        keep = sel[0] if sel else 0
        self.items_listbox.delete(0, tk.END)
        for i, it in enumerate(self._items, 1):
            bk_tag = " [Arka✓]" if it.back_path else ""
            self.items_listbox.insert(tk.END, f"{i:02d}. {os.path.basename(it.image_path)}   ×{it.qty}{bk_tag}")
        if self._items:
            idx = max(0, min(len(self._items) - 1, keep))
            self.items_listbox.selection_set(idx)
            self.item_qty_var.set(self._items[idx].qty)
        self._rebuild_plan_and_preview()

    def _add_image_paths(self, paths: list[str]) -> None:
        default_qty = max(1, int(self.item_qty_var.get()))
        added = 0
        for p in paths:
            if p and os.path.isfile(p) and p.lower().endswith(_IMG_EXTS):
                self._items.append(TokenItem(image_path=p, qty=default_qty, label=os.path.splitext(os.path.basename(p))[0]))
                added += 1
        if added:
            get_settings().set_last_dir("token_maker", paths[0])
            self._refresh_items_listbox()
            self._set_status(f"{added} görsel eklendi.")

    def _add_images_dialog(self) -> None:
        init_dir = get_settings().get_last_dir("token_maker")
        paths = filedialog.askopenfilenames(
            title="Token / Hex / Standee Görselleri Seçin",
            initialdir=init_dir or None,
            filetypes=[("Görsel Dosyaları", "*.png *.jpg *.jpeg *.webp *.bmp")],
        )
        if paths:
            self._add_image_paths(list(paths))

    def _add_folder_dialog(self) -> None:
        init_dir = get_settings().get_last_dir("token_maker")
        folder = filedialog.askdirectory(title="Görsel Klasörü Seçin", initialdir=init_dir or None)
        if not folder:
            return
        files = [
            os.path.join(folder, fn)
            for fn in sorted(os.listdir(folder), key=_nat_key)
            if fn.lower().endswith(_IMG_EXTS)
        ]
        if files:
            self._add_image_paths(files)

    def _on_item_selected(self, _e=None) -> None:
        sel = self.items_listbox.curselection()
        if sel and 0 <= sel[0] < len(self._items):
            self.item_qty_var.set(self._items[sel[0]].qty)

    def _apply_selected_qty(self) -> None:
        sel = self.items_listbox.curselection()
        if sel and 0 <= sel[0] < len(self._items):
            self._items[sel[0]].qty = max(1, int(self.item_qty_var.get()))
            self._refresh_items_listbox()

    def _assign_selected_back(self) -> None:
        sel = self.items_listbox.curselection()
        if not sel:
            return
        p = filedialog.askopenfilename(title="Özel Arka Yüz Seç", filetypes=[("Görsel", "*.png *.jpg *.jpeg *.webp")])
        if p:
            self._items[sel[0]].back_path = p
            self._refresh_items_listbox()

    def _remove_selected_item(self) -> None:
        sel = self.items_listbox.curselection()
        if sel:
            del self._items[sel[0]]
            self._refresh_items_listbox()

    def _clear_items(self) -> None:
        self._items.clear()
        self._thumb_cache.clear()
        self._refresh_items_listbox()

    def _pick_default_back(self) -> None:
        p = filedialog.askopenfilename(title="Ortak Arka Yüz Görseli Seç", filetypes=[("Görsel", "*.png *.jpg *.jpeg *.webp")])
        if p:
            self.default_back_var.set(p)

    # ══════════════════════════════════════════════════════════════════════
    #  Live Sheet Preview Renderer
    # ══════════════════════════════════════════════════════════════════════
    def _rebuild_plan_and_preview(self) -> None:
        cfg = self._build_config()
        self._plan = compute_token_layout(self._items, cfg)
        self.stat_vals["total"].config(text=str(self._plan.total_items))
        self.stat_vals["per_page"].config(text=str(self._plan.slots_per_page))
        self.stat_vals["pages"].config(text=str(len(self._plan.pages)))
        if self._plan.pages:
            self._active_page_idx = max(0, min(len(self._plan.pages) - 1, self._active_page_idx))
        else:
            self._active_page_idx = 0
        self._redraw_canvas()

    def _goto_page(self, idx: int) -> None:
        if not self._plan or not self._plan.pages:
            return
        clamped = max(0, min(len(self._plan.pages) - 1, idx))
        if clamped != self._active_page_idx:
            self._active_page_idx = clamped
            self._redraw_canvas()

    def _schedule_redraw(self) -> None:
        if self._redraw_after:
            try:
                self.after_cancel(self._redraw_after)
            except Exception:
                pass
        self._redraw_after = self.after(30, self._redraw_canvas)

    def _get_thumb(self, path: str) -> Optional[Image.Image]:
        if not path or not os.path.isfile(path):
            return None
        if path in self._thumb_cache:
            return self._thumb_cache[path]
        try:
            with Image.open(path) as raw:
                im = ImageOps.exif_transpose(raw).convert("RGB")
                im.thumbnail((220, 220), Image.LANCZOS)
                im = im.copy()
            if len(self._thumb_cache) > 64:
                self._thumb_cache.clear()
            self._thumb_cache[path] = im
            return im
        except Exception:
            return None

    def _redraw_canvas(self) -> None:
        self._redraw_after = None
        cv = self.preview_canvas
        cv.delete("all")
        self._canvas_photos.clear()
        if not self._plan:
            return

        cw = max(240, cv.winfo_width())
        ch = max(240, cv.winfo_height())
        cfg = self._build_config()
        pw, ph = self._plan.page_w_mm, self._plan.page_h_mm

        pad = 28
        scale = min((cw - 2 * pad) / max(1.0, pw), (ch - 2 * pad - 16) / max(1.0, ph))
        dw, dh = pw * scale, ph * scale
        ox = (cw - dw) / 2.0
        oy = (ch - dh - 10) / 2.0

        # Paper shadow + crisp white sheet
        cv.create_rectangle(ox + 5, oy + 5, ox + dw + 5, oy + dh + 5, fill="#08090C", outline="")
        cv.create_rectangle(ox, oy, ox + dw, oy + dh, fill="#FFFFFF", outline=theme.BORDER_LIGHT, width=1)

        # If no items yet, preview the empty layout packing slots live!
        if not self._plan.pages:
            self.prev_title_lbl.config(text=tr("Kapasite Önizleme (Görsel Ekleyin)"))
            self.prev_badge_lbl.config(text=tr(f"{self._plan.slots_per_page} adet / sayfa"))
            self.page_nav_lbl.config(text=tr("Örnek"))
            demo_plan = compute_token_layout([TokenItem(image_path="", qty=self._plan.slots_per_page)], cfg)
            placements = demo_plan.pages[0].placements if demo_plan.pages else []
            is_back = False
        else:
            pg = self._plan.pages[self._active_page_idx]
            placements = pg.placements
            is_back = pg.is_back
            self.prev_title_lbl.config(text=tr(f"Baskı Önizleme — {self.paper_var.get()}"))
            self.prev_badge_lbl.config(
                text=tr("ARKA YÜZ (Aynalı)" if is_back else ("STANDEE (Katlanır)" if cfg.kind == "standee" else "ÖN YÜZ")),
                fg=theme.WARNING_AMBER if is_back else theme.ACCENT_BLUE,
            )
            self.page_nav_lbl.config(text=f"{self._active_page_idx + 1} / {len(self._plan.pages)}")

        for pl in placements:
            scx = ox + pl.cx_mm * scale
            scy = oy + pl.cy_mm * scale
            sw_px = max(4, int(round(pl.w_mm * scale)))
            sh_px = max(4, int(round(pl.h_mm * scale)))
            src_p = pl.back_path if is_back else pl.image_path
            thumb = self._get_thumb(src_p) if src_p else None

            if cfg.kind == "round":
                r_px = sw_px / 2.0
                if thumb is not None and sw_px >= 8:
                    sq = ImageOps.fit(thumb, (sw_px, sw_px), Image.LANCZOS)
                    mask = Image.new("L", (sw_px, sw_px), 0)
                    ImageDraw.Draw(mask).ellipse([0, 0, sw_px - 1, sw_px - 1], fill=255)
                    rgba = sq.convert("RGBA")
                    rgba.putalpha(mask)
                    ph_im = ImageTk.PhotoImage(rgba)
                    self._canvas_photos.append(ph_im)
                    cv.create_image(scx, scy, image=ph_im, anchor="center")
                else:
                    cv.create_oval(scx - r_px, scy - r_px, scx + r_px, scy + r_px, fill="#E7ECF5", outline="")
                if cfg.draw_cut_lines:
                    cv.create_oval(scx - r_px, scy - r_px, scx + r_px, scy + r_px, outline="#3B4254", width=1)

            elif cfg.kind == "hex":
                verts_mm = hex_vertices_mm(pl.cx_mm, pl.cy_mm, cfg.diameter_mm, cfg.hex_orientation)
                pts = [(ox + vx * scale, oy + vy * scale) for vx, vy in verts_mm]
                flat = [coord for pt in pts for coord in pt]
                if thumb is not None and sw_px >= 10 and sh_px >= 10:
                    rect = ImageOps.fit(thumb, (sw_px, sh_px), Image.LANCZOS)
                    local_pts = [(pt[0] - (scx - sw_px / 2.0), pt[1] - (scy - sh_px / 2.0)) for pt in pts]
                    mask = Image.new("L", (sw_px, sh_px), 0)
                    ImageDraw.Draw(mask).polygon(local_pts, fill=255)
                    rgba = rect.convert("RGBA")
                    rgba.putalpha(mask)
                    ph_im = ImageTk.PhotoImage(rgba)
                    self._canvas_photos.append(ph_im)
                    cv.create_image(scx, scy, image=ph_im, anchor="center")
                else:
                    cv.create_polygon(flat, fill="#E7ECF5", outline="")
                if cfg.draw_cut_lines:
                    cv.create_polygon(flat, fill="", outline="#3B4254", width=1)

            else:
                # Standee
                x0 = scx - sw_px / 2.0
                y0 = scy - sh_px / 2.0
                tab_px = int(round(cfg.standee_base_tab_mm * scale))
                face_h_px = max(2, int(round(cfg.standee_h_mm * scale)))
                cv.create_rectangle(x0, y0, x0 + sw_px, y0 + sh_px, fill="#2A2D38", outline="")
                if thumb is not None and sw_px >= 8 and face_h_px >= 8:
                    fr = ImageOps.fit(thumb, (sw_px, face_h_px), Image.LANCZOS)
                    bk = ImageOps.mirror(fr).rotate(180)
                    ph_f = ImageTk.PhotoImage(fr)
                    ph_b = ImageTk.PhotoImage(bk)
                    self._canvas_photos.extend([ph_f, ph_b])
                    cv.create_image(x0, y0 + tab_px, image=ph_b, anchor="nw")
                    cv.create_image(x0, y0 + tab_px + face_h_px, image=ph_f, anchor="nw")
                else:
                    cv.create_rectangle(x0, y0 + tab_px, x0 + sw_px, y0 + tab_px + face_h_px, fill="#DDE7F4", outline="")
                    cv.create_rectangle(x0, y0 + tab_px + face_h_px, x0 + sw_px, y0 + tab_px + 2 * face_h_px, fill="#C7DCF2", outline="")
                if cfg.draw_cut_lines:
                    cv.create_rectangle(x0, y0, x0 + sw_px, y0 + sh_px, outline="#222630", width=1)
                    cv.create_line(x0 - 3, scy, x0 + sw_px + 3, scy, fill=theme.ACCENT_BLUE, dash=(4, 2), width=1.5)
                    if tab_px >= 2:
                        cv.create_line(x0, y0 + tab_px, x0 + sw_px, y0 + tab_px, fill=theme.ACCENT_BLUE, dash=(3, 2))
                        cv.create_line(x0, y0 + sh_px - tab_px, x0 + sw_px, y0 + sh_px - tab_px, fill=theme.ACCENT_BLUE, dash=(3, 2))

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
        if not self._items:
            messagebox.showwarning("Görsel Yok", "Lütfen önce en az 1 bileşen görseli ekleyin.")
            return

        cfg = self._build_config()
        out_path = filedialog.asksaveasfilename(
            title="Bileşen PDF'ini Kaydet",
            initialdir=os.path.dirname(self._items[0].image_path),
            initialfile=f"PnP_{cfg.kind}_sheets.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF Dosyası", "*.pdf")],
        )
        if not out_path:
            return

        items_snap = list(self._items)
        self._busy = True
        self._set_status("Yüksek çözünürlüklü bileşen PDF oluşturuluyor…")
        self._set_progress(0, 1)

        def _worker():
            try:
                plan = export_token_pdf(items_snap, out_path, cfg, on_progress=self._set_progress)
                self.after(0, lambda: self._on_export_done(out_path, plan))
            except Exception as e:
                self.after(0, lambda err=e: self._on_export_error(err))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_export_done(self, out_path: str, plan: TokenSheetPlan) -> None:
        self._busy = False
        self._set_status(f"✓ PDF hazır: {os.path.basename(out_path)} ({plan.total_items} adet, {len(plan.pages)} sayfa)")
        messagebox.showinfo(
            "PDF Hazır",
            f"Bileşen PDF dosyası kaydedildi:\n{out_path}\n\n"
            f"• Toplam bileşen: {plan.total_items}\n"
            f"• Toplam PDF sayfası: {len(plan.pages)}" + (" (Ön + Arka)" if plan.has_backs else ""),
        )

    def _on_export_error(self, err: Exception) -> None:
        self._busy = False
        self._set_progress(0, 1)
        self._set_status(f"HATA: {err}")
        messagebox.showerror("Hata", str(err))
