"""Module 4: PDF Card & Image Extractor view.

Two integrated tabs:
1. Gömülü Görsel Çıkarıcı (Lossless): pulls original embedded graphics straight out of any PDF
   with usage count suffix (_x4) & checkbox gallery preview.
2. Izgaralı PDF Sayfa Kesici (Grid Ripper): renders Letter/A4 PnP PDF pages at high DPI with
   interactive movable/arrow-nudgable cut lines, odd/even/all page batching, and 1-click handoff
   straight into Proxy Card PDF Maker.
"""

from __future__ import annotations

import os
import re
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from PIL import Image, ImageTk

from core import theme
from core.i18n import tr


def _nat_sort_key(text: str) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", text)]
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
from engine.pdf_extractor import (
    ExtractedImageItem,
    export_pdf_grid_cards_multi,
    get_pdf_page_info,
    parse_page_selection,
    render_pdf_page,
    save_embedded_images,
    scan_embedded_images_multi,
)
from engine.sheet_splitter import EXPORT_FORMATS, sanitize_filename


class PdfExtractorView(tk.Frame):
    """Extract embedded artwork or slice card grids from existing Print & Play PDFs."""

    def __init__(self, parent: tk.Misc, app_shell=None):
        super().__init__(parent, bg=theme.BG_MAIN)
        self.app_shell = app_shell

        # ── Shared PDF State (supports 1 or many PDFs) ─────────────────────
        self.pdf_path_var = tk.StringVar(value="")
        self.output_dir_var = tk.StringVar(value="")
        self._pdf_entries: list[dict] = []  # [{"path": str, "pages": int, "sizes": list}]
        self._active_pdf_idx: int = -1
        self._page_count: int = 0
        self._page_sizes: list[tuple[float, float]] = []
        self._last_export_dir: Optional[str] = None
        self._auto_out_dir: str = ""

        # Mode A (Embedded) state
        self.emb_page_mode = tk.StringVar(value="all")
        self.emb_page_custom = tk.StringVar(value="1-5")
        self.emb_min_px = tk.IntVar(value=80)
        self.emb_dedup = tk.BooleanVar(value=True)
        self.emb_add_count = tk.BooleanVar(value=True)
        self.emb_format = tk.StringVar(value="SOURCE")
        self.emb_prefix = tk.StringVar(value="card_")
        self._extracted_items: list[ExtractedImageItem] = []
        self._photo_cache: dict[str, ImageTk.PhotoImage] = {}
        self._item_vars: dict[str, tk.BooleanVar] = {}
        self._name_vars: dict[str, tk.StringVar] = {}
        self._card_widgets: list[dict] = []  # [{"idx": int, "item": ExtractedImageItem, "frame": Frame, ...}]
        self._drag_state: Optional[dict] = None

        # Mode B (Grid Ripper) state
        self.grid_page_mode = tk.StringVar(value="odd")     # common PnP: odd=fronts, even=backs
        self.grid_page_custom = tk.StringVar(value="1,3,5")
        self.grid_rows = tk.IntVar(value=3)
        self.grid_cols = tk.IntVar(value=3)
        self.grid_dpi = tk.IntVar(value=300)
        self.grid_format = tk.StringVar(value="PNG")
        self.grid_prefix = tk.StringVar(value="card_")
        self.grid_auto_empty = tk.BooleanVar(value=True)
        self.grid_margin_x_pct = tk.DoubleVar(value=4.5)
        self.grid_margin_y_pct = tk.DoubleVar(value=5.0)
        self.grid_trim_px = tk.IntVar(value=0)

        self._preview_page_idx: int = 0
        self._preview_pil: Optional[Image.Image] = None
        self._preview_photo: Optional[ImageTk.PhotoImage] = None
        self._x_fracs: list[float] = []
        self._y_fracs: list[float] = []
        self._has_custom_fracs: bool = False
        self._selected_line: Optional[tuple[str, int]] = None
        self._dragging_line: Optional[tuple[str, int]] = None
        self._skipped_slots: set[int] = set()
        self._img_box: tuple[float, float, float, float] = (0, 0, 1, 1)  # sx0, sy0, sw, sh

        self._setup_ui()
        self._bind_grid_traces()
        self.emb_prefix.trace_add("write", lambda *a: self._refresh_embedded_order_labels())
        self.emb_add_count.trace_add("write", lambda *a: self._refresh_embedded_order_labels())

    def handle_file_drop(self, paths: list[str]) -> None:
        pdfs: list[str] = []
        for p in paths:
            if os.path.isdir(p):
                for fn in sorted(os.listdir(p), key=_nat_sort_key):
                    fp = os.path.join(p, fn)
                    if os.path.isfile(fp) and fn.lower().endswith(".pdf"):
                        pdfs.append(fp)
            elif os.path.isfile(p) and p.lower().endswith(".pdf"):
                pdfs.append(p)
        if pdfs:
            self._add_pdfs(pdfs)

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
        self.paned.add(self.left_frame, minsize=430, width=465)

        # Shared Multi-PDF File Picker Card
        sec_file = make_card_section(self.left_frame, "Kaynak PnP PDF dosyaları", hint="Çoklu seçim & sürükle-bırak")
        btn_row = tk.Frame(sec_file, bg=theme.BG_SURFACE)
        btn_row.pack(fill="x", pady=(0, 6))
        make_btn(btn_row, "+ PDF Ekle…", self._browse_pdfs, kind="primary", font=theme.FONT_SMALL, pady=4, padx=10).pack(
            side="left"
        )
        make_btn(btn_row, "+ Klasör", self._browse_pdf_folder, font=theme.FONT_SMALL, pady=4, padx=8).pack(
            side="left", padx=(6, 0)
        )
        make_btn(btn_row, "Temizle", self._clear_pdfs, kind="danger", font=theme.FONT_SMALL, pady=4, padx=8).pack(
            side="right"
        )
        make_btn(btn_row, "Kaldır", self._remove_selected_pdf, font=theme.FONT_SMALL, pady=4, padx=8).pack(
            side="right", padx=(0, 6)
        )

        lb_wrap, self.pdf_listbox = make_listbox(sec_file, height=3)
        lb_wrap.pack(fill="x")
        self.pdf_listbox.bind("<<ListboxSelect>>", self._on_pdf_listbox_select)

        self.lbl_pdf_meta = tk.Label(
            sec_file,
            text=tr("PDF seçilmedi (birden fazla PDF veya klasör sürükleyebilirsiniz)"),
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
        )
        self.lbl_pdf_meta.pack(anchor="w", pady=(5, 0))

        # Bottom Dock
        bottom_dock = tk.Frame(
            self.left_frame, bg=theme.BG_SURFACE, highlightbackground=theme.BORDER_COLOR, highlightthickness=1
        )
        bottom_dock.pack(side="bottom", fill="x", pady=(8, 0))
        dock = tk.Frame(bottom_dock, bg=theme.BG_SURFACE, padx=12, pady=10)
        dock.pack(fill="x")

        make_field_label(dock, "Çıktı klasörü")
        out_r = tk.Frame(dock, bg=theme.BG_SURFACE)
        out_r.pack(fill="x", pady=(2, 8))
        ent_out = tk.Entry(out_r, textvariable=self.output_dir_var)
        style_entry(ent_out)
        ent_out.pack(side="left", fill="x", expand=True, ipady=4)
        make_btn(out_r, "Gözat…", self._browse_out_dir, pady=4, padx=10).pack(side="left", padx=(6, 0))

        if self.app_shell:
            self.btn_handoff = make_btn(
                dock, "Proxy Kart Oluşturucu'da Aç  →", self._handoff_to_proxy, kind="success", pady=6, radius=8
            )
            self.btn_handoff.config(state="disabled")
            self.btn_handoff.pack(fill="x", pady=(0, 6))

        self.progress = ttk.Progressbar(dock, mode="determinate", style="Studio.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(2, 4))
        self.lbl_status = tk.Label(
            dock,
            text=tr("Hazır — bir veya birden fazla PnP PDF seçin / pencereye sürükleyin."),
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            anchor="w",
        )
        self.lbl_status.pack(fill="x")

        # Mode Notebook
        self.notebook = ttk.Notebook(self.left_frame)
        self.notebook.pack(side="top", fill="both", expand=True)
        self.notebook.bind("<<NotebookTabChanged>>", self._on_mode_tab_changed)

        o_emb, self.emb_ctrl_canvas, tab_emb = make_scrollable_frame(self.notebook, bg=theme.BG_PANEL)
        self.notebook.add(o_emb, text="1. Gömülü Görsel Çıkar (Kayıpsız)")

        o_grid, self.grid_ctrl_canvas, tab_grid = make_scrollable_frame(self.notebook, bg=theme.BG_PANEL)
        self.notebook.add(o_grid, text="2. Izgarayla Kart Kes (Letter → A4)")

        self._build_embedded_controls(tab_emb)
        self._build_grid_controls(tab_grid)

        # ── Right Panel: Switches cleanly between Gallery (Mode 1) & Grid Canvas (Mode 2) ──
        self.right_frame = tk.Frame(
            self.paned, bg=theme.BG_PANEL, highlightbackground=theme.BORDER_COLOR, highlightthickness=1
        )
        self.paned.add(self.right_frame, minsize=460)

        self._build_right_embedded_pane()
        self._build_right_grid_pane()
        self._show_right_pane(0)

    def _build_embedded_controls(self, tab: tk.Frame) -> None:
        sec_scan = make_card_section(tab, "Tarama ve filtre")
        make_field_label(sec_scan, "Taranacak sayfalar")
        Segmented(
            sec_scan,
            [("Tümü", "all"), ("Tek (Ön)", "odd"), ("Çift (Arka)", "even"), ("Özel", "custom")],
            self.emb_page_mode,
        ).pack(fill="x", pady=(3, 6))
        ent_rng = tk.Entry(sec_scan, textvariable=self.emb_page_custom)
        style_entry(ent_rng)
        ent_rng.pack(fill="x", pady=(0, 8), ipady=4)

        r_min = make_row(sec_scan, "Min. görsel boyutu (px, küçük ikonları ele)", pady=3)
        number_stepper(r_min, self.emb_min_px, 16, 16, 600, integer=True, width=6).pack(side="right")

        for lbl, var in (
            ("Tekrarlanan görselleri birleştir (adet say)", self.emb_dedup),
            ("Dosya adına kullanım adedi ekle (_x4)", self.emb_add_count),
        ):
            rw = tk.Frame(sec_scan, bg=theme.BG_SURFACE)
            rw.pack(fill="x", pady=3)
            sw = Switch(rw, var)
            sw.pack(side="left")
            tk.Label(rw, text=lbl, font=theme.FONT_UI, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY).pack(side="left", padx=8)

        self.btn_scan_emb = make_btn(
            sec_scan, "PDF Görsellerini Tara", self._scan_embedded_thread, kind="primary", font=theme.FONT_BOLD, pady=8, radius=8
        )
        self.btn_scan_emb.pack(fill="x", pady=(8, 0))

        sec_save = make_card_section(tab, "Kaydetme ayarları")
        make_field_label(sec_save, "Kayıt formatı")
        Segmented(
            sec_save,
            [("Orijinal (Kayıpsız)", "SOURCE"), ("PNG", "PNG"), ("JPG", "JPG"), ("WEBP", "WEBP")],
            self.emb_format,
        ).pack(fill="x", pady=(3, 8))

        make_field_label(sec_save, "Dosya öneki")
        ent_p = tk.Entry(sec_save, textvariable=self.emb_prefix)
        style_entry(ent_p)
        ent_p.pack(fill="x", pady=(3, 10), ipady=4)

        self.btn_save_emb = make_btn(
            sec_save, "Seçili Görselleri Kaydet", self._save_embedded_thread, kind="warn", font=theme.FONT_CTA, pady=8, radius=8
        )
        self.btn_save_emb.pack(fill="x")

    def _build_grid_controls(self, tab: tk.Frame) -> None:
        sec_pg = make_card_section(tab, "Kesilecek PDF sayfaları", hint="Örn. sadece ön yüzler")
        Segmented(
            sec_pg,
            [("Tek (Ön)", "odd"), ("Çift (Arka)", "even"), ("Tümü", "all"), ("Özel", "custom")],
            self.grid_page_mode,
        ).pack(fill="x", pady=(0, 6))
        ent_c = tk.Entry(sec_pg, textvariable=self.grid_page_custom)
        style_entry(ent_c)
        ent_c.pack(fill="x", ipady=4)

        sec_g = make_card_section(tab, "Kart ızgarası & kenar boşlukları")
        p_row = tk.Frame(sec_g, bg=theme.BG_SURFACE)
        p_row.pack(fill="x", pady=(0, 8))
        for lbl, r, c in (("3×3 (9 Kart)", 3, 3), ("4×2 (8 Kart)", 2, 4), ("3×2 (6 Kart)", 2, 3)):
            make_btn(p_row, lbl, lambda rv=r, cv=c: self._apply_grid_preset(rv, cv), font=theme.FONT_SMALL, pady=4, padx=6).pack(
                side="left", fill="x", expand=True, padx=2
            )

        for lbl, var, step, lo, hi, is_int in (
            ("Sütun sayısı (Dikey)", self.grid_cols, 1, 1, 15, True),
            ("Satır sayısı (Yatay)", self.grid_rows, 1, 1, 15, True),
            ("Sol/Sağ dış kenar (%)", self.grid_margin_x_pct, 0.5, 0.0, 25.0, False),
            ("Üst/Alt dış kenar (%)", self.grid_margin_y_pct, 0.5, 0.0, 25.0, False),
            ("Kart içi tıraşlama (px)", self.grid_trim_px, 2, 0, 80, True),
        ):
            rw = make_row(sec_g, lbl, pady=3)
            number_stepper(rw, var, step, lo, hi, integer=is_int, width=6).pack(side="right")

        ae_row = tk.Frame(sec_g, bg=theme.BG_SURFACE)
        ae_row.pack(fill="x", pady=(6, 0))
        sw_ae = Switch(ae_row, self.grid_auto_empty)
        sw_ae.pack(side="left")
        tk.Label(ae_row, text="Boş kart yuvalarını otomatik atla", font=theme.FONT_UI, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY).pack(
            side="left", padx=8
        )

        sec_out = make_card_section(tab, "Çıktı kalitesi & kesim")
        make_field_label(sec_out, "Render çözünürlüğü (DPI)")
        Segmented(sec_out, [("150", 150), ("300", 300), ("600", 600)], self.grid_dpi).pack(fill="x", pady=(3, 8))
        make_field_label(sec_out, "Kayıt uzantısı")
        Segmented(sec_out, [(k, k) for k in EXPORT_FORMATS.keys()], self.grid_format).pack(fill="x", pady=(3, 8))
        make_field_label(sec_out, "Dosya öneki")
        ent_gp = tk.Entry(sec_out, textvariable=self.grid_prefix)
        style_entry(ent_gp)
        ent_gp.pack(fill="x", pady=(3, 10), ipady=4)

        self.btn_run_grid = make_btn(
            sec_out, "Seçili Sayfaları Kartlara Böl", self._run_grid_rip_thread, kind="primary", font=theme.FONT_CTA, pady=9, radius=8
        )
        self.btn_run_grid.pack(fill="x")

    def _build_right_embedded_pane(self) -> None:
        self.pane_embedded = tk.Frame(self.right_frame, bg=theme.BG_PANEL)
        bar = tk.Frame(self.pane_embedded, bg=theme.BG_PANEL, padx=14, pady=10)
        bar.pack(fill="x")
        tk.Label(bar, text="PDF Gömülü Görselleri", font=theme.FONT_H2, bg=theme.BG_PANEL, fg=theme.FG_PRIMARY).pack(side="left")
        self.lbl_emb_count = tk.Label(
            bar, text="0 görsel", font=theme.FONT_SMALL, bg=theme.BTN_SECONDARY, fg=theme.FG_MUTED, padx=8, pady=2
        )
        self.lbl_emb_count.pack(side="left", padx=10)
        make_btn(bar, "Hiçbirini seçme", lambda: self._set_all_emb_selected(False), kind="danger", font=theme.FONT_SMALL, pady=4, padx=10).pack(
            side="right"
        )
        make_btn(bar, "Tümünü seç", lambda: self._set_all_emb_selected(True), font=theme.FONT_SMALL, pady=4, padx=10).pack(
            side="right", padx=(0, 6)
        )
        make_btn(bar, "Adları temizle", self._clear_all_emb_names, kind="ghost", font=theme.FONT_SMALL, pady=4, padx=10).pack(
            side="right", padx=(0, 6)
        )
        tk.Frame(self.pane_embedded, bg=theme.BORDER_COLOR, height=1).pack(fill="x")

        outer, self.emb_gallery_canvas, self.emb_gallery_inner = make_scrollable_frame(self.pane_embedded, bg=theme.BG_PANEL)
        outer.pack(fill="both", expand=True)

        hint = tk.Frame(self.pane_embedded, bg=theme.BG_PANEL, padx=12, pady=5)
        hint.pack(fill="x")
        tk.Label(
            hint,
            text="Kartı tut & sürükle: Sıra değiştir  •  Tıkla: Seç / Kaldır  •  Ad kutusu: Özel dosya adı (boş = önek + sıra)",
            font=theme.FONT_SMALL,
            bg=theme.BG_PANEL,
            fg=theme.FG_MUTED,
        ).pack(side="left")

    def _build_right_grid_pane(self) -> None:
        self.pane_grid = tk.Frame(self.right_frame, bg=theme.BG_PANEL)
        bar = tk.Frame(self.pane_grid, bg=theme.BG_PANEL, padx=14, pady=9)
        bar.pack(fill="x")
        tk.Label(bar, text="PDF Sayfa Izgara Önizleme", font=theme.FONT_H2, bg=theme.BG_PANEL, fg=theme.FG_PRIMARY).pack(side="left")
        make_btn(bar, "Çizgileri Eşitle", self._reset_grid_fracs, kind="ghost", font=theme.FONT_SMALL, pady=3, padx=8).pack(
            side="right"
        )
        make_btn(bar, "Sonraki ▶", lambda: self._step_preview_page(1), font=theme.FONT_SMALL, pady=3, padx=8).pack(
            side="right", padx=(4, 8)
        )
        self.lbl_grid_pg = tk.Label(
            bar, text="Sayfa 0 / 0", font=theme.FONT_BOLD, bg=theme.BG_INPUT, fg=theme.ACCENT_BLUE, padx=10, pady=3
        )
        self.lbl_grid_pg.pack(side="right", padx=2)
        make_btn(bar, "◀ Önceki", lambda: self._step_preview_page(-1), font=theme.FONT_SMALL, pady=3, padx=8).pack(
            side="right", padx=4
        )

        tk.Frame(self.pane_grid, bg=theme.BORDER_COLOR, height=1).pack(fill="x")
        self.grid_cv = tk.Canvas(
            self.pane_grid, bg=theme.BG_CANVAS, highlightthickness=0, bd=0, cursor="crosshair", takefocus=1
        )
        self.grid_cv.pack(fill="both", expand=True)

        hint = tk.Frame(self.pane_grid, bg=theme.BG_PANEL, padx=12, pady=5)
        hint.pack(fill="x")
        tk.Label(
            hint,
            text="Çizgiye tıkla & sürükle veya Ok tuşları: ince hizala  •  Hücreye sağ tık: bu yuvayı tüm sayfalarda atla",
            font=theme.FONT_SMALL,
            bg=theme.BG_PANEL,
            fg=theme.FG_MUTED,
        ).pack(side="left")

        self.grid_cv.bind("<Configure>", lambda e: self._render_grid_canvas())
        self.grid_cv.bind("<ButtonPress-1>", self._on_grid_press)
        self.grid_cv.bind("<B1-Motion>", self._on_grid_drag)
        self.grid_cv.bind("<ButtonRelease-1>", lambda e: setattr(self, "_dragging_line", None))
        self.grid_cv.bind("<Button-3>", self._on_grid_right_click)
        self.grid_cv.bind("<Left>", lambda e: self._nudge_line("v", -0.0015))
        self.grid_cv.bind("<Right>", lambda e: self._nudge_line("v", 0.0015))
        self.grid_cv.bind("<Up>", lambda e: self._nudge_line("h", -0.0015))
        self.grid_cv.bind("<Down>", lambda e: self._nudge_line("h", 0.0015))

    def _show_right_pane(self, idx: int) -> None:
        self.pane_embedded.pack_forget()
        self.pane_grid.pack_forget()
        if idx == 0:
            self.pane_embedded.pack(fill="both", expand=True)
        else:
            self.pane_grid.pack(fill="both", expand=True)
            self._render_grid_canvas()

    def _on_mode_tab_changed(self, _e=None) -> None:
        self._cancel_card_drag()
        idx = self.notebook.index("current")
        self._show_right_pane(idx)
        if idx == 1 and self.pdf_path_var.get() and self._preview_pil is None:
            self._load_grid_preview_page(0)

    def handle_mousewheel(self, event) -> bool:
        w = event.widget
        if isinstance(w, (tk.Text, tk.Listbox, ttk.Combobox)):
            return False
        cur = w
        while cur is not None:
            if cur == self.pane_embedded:
                self.emb_gallery_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
                return True
            if cur == self.notebook:
                idx = self.notebook.index("current")
                (self.emb_ctrl_canvas if idx == 0 else self.grid_ctrl_canvas).yview_scroll(
                    int(-1 * (event.delta / 120)), "units"
                )
                return True
            cur = getattr(cur, "master", None)
        return False

    # ══════════════════════════════════════════════════════════════════════
    #  PDF Loading (Single & Multi-PDF) & Mode A (Embedded Images)
    # ══════════════════════════════════════════════════════════════════════
    def _browse_pdfs(self) -> None:
        paths = filedialog.askopenfilenames(
            title="PnP PDF Dosyalarını Seçin",
            filetypes=[("PDF Dosyası", "*.pdf")],
        )
        if paths:
            self._add_pdfs(list(paths))

    def _browse_pdf_folder(self) -> None:
        folder = filedialog.askdirectory(title="PDF Klasörü Seçin")
        if not folder or not os.path.isdir(folder):
            return
        pdfs = [
            os.path.join(folder, fn)
            for fn in sorted(os.listdir(folder), key=_nat_sort_key)
            if os.path.isfile(os.path.join(folder, fn)) and fn.lower().endswith(".pdf")
        ]
        if not pdfs:
            messagebox.showinfo("Bilgi", "Seçilen klasörde PDF dosyası bulunamadı.")
            return
        self._add_pdfs(pdfs)

    def _browse_out_dir(self) -> None:
        d = filedialog.askdirectory(title="Çıktı Klasörünü Seçin")
        if d:
            self.output_dir_var.set(d)

    def _load_pdf(self, path: str) -> None:
        """Backward-compatible single PDF loader (adds to list & selects it)."""
        self._add_pdfs([path])

    def _add_pdfs(self, paths: list[str]) -> None:
        existing = {os.path.normcase(os.path.abspath(e["path"])) for e in self._pdf_entries}
        added_idx: Optional[int] = None
        added_count = 0
        errors: list[str] = []

        for p in paths:
            if not p or not os.path.isfile(p):
                continue
            norm = os.path.normcase(os.path.abspath(p))
            if norm in existing:
                continue
            try:
                count, sizes = get_pdf_page_info(p)
                self._pdf_entries.append({"path": p, "pages": count, "sizes": sizes})
                existing.add(norm)
                if added_idx is None:
                    added_idx = len(self._pdf_entries) - 1
                added_count += 1
            except Exception as e:
                errors.append(f"{os.path.basename(p)}: {e}")

        if added_count > 0:
            # Auto-set default output folder if untouched by user
            cur_out = self.output_dir_var.get().strip()
            if not cur_out or cur_out == self._auto_out_dir:
                first_p = self._pdf_entries[0]["path"]
                stem = os.path.splitext(os.path.basename(first_p))[0]
                suffix = "_batch_extracted" if len(self._pdf_entries) > 1 else "_extracted"
                self._auto_out_dir = os.path.join(os.path.dirname(os.path.abspath(first_p)), f"{stem}{suffix}")
                self.output_dir_var.set(self._auto_out_dir)

            self._refresh_pdf_listbox(select_idx=added_idx if self._active_pdf_idx < 0 else self._active_pdf_idx)
            total_pg = sum(e["pages"] for e in self._pdf_entries)
            self.lbl_status.config(
                text=f"{len(self._pdf_entries)} PDF yüklendi (toplam {total_pg} sayfa). Taramak veya kesmek için butona basın."
            )

        if errors:
            messagebox.showerror("Hata", "Bazı PDF'ler okunamadı:\n" + "\n".join(errors[:5]))

    def _remove_selected_pdf(self) -> None:
        sel = self.pdf_listbox.curselection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self._pdf_entries):
            self._pdf_entries.pop(idx)
            nxt = min(idx, len(self._pdf_entries) - 1)
            self._refresh_pdf_listbox(select_idx=nxt)

    def _clear_pdfs(self) -> None:
        self._pdf_entries.clear()
        self._active_pdf_idx = -1
        self.pdf_path_var.set("")
        self._page_count = 0
        self._page_sizes = []
        self._preview_pil = None
        self._preview_page_idx = 0
        self._refresh_pdf_listbox(select_idx=-1)
        self.grid_cv.delete("all")
        self.lbl_grid_pg.config(text=tr("Sayfa 0 / 0"))

    def _refresh_pdf_listbox(self, select_idx: int = -1) -> None:
        self.pdf_listbox.delete(0, tk.END)
        for i, entry in enumerate(self._pdf_entries, start=1):
            fname = os.path.basename(entry["path"])
            self.pdf_listbox.insert(tk.END, f"{i}. {fname}  ({entry['pages']} s.)")
        if self._pdf_entries:
            idx = max(0, min(len(self._pdf_entries) - 1, select_idx if select_idx >= 0 else 0))
            self.pdf_listbox.selection_clear(0, tk.END)
            self.pdf_listbox.selection_set(idx)
            self.pdf_listbox.see(idx)
            self._select_active_pdf(idx)
        else:
            self._active_pdf_idx = -1
            self.pdf_path_var.set("")
            self._page_count = 0
            self._page_sizes = []
            self.lbl_pdf_meta.config(text=tr("PDF seçilmedi (birden fazla PDF veya klasör sürükleyebilirsiniz)"))

    def _on_pdf_listbox_select(self, _e=None) -> None:
        sel = self.pdf_listbox.curselection()
        if sel:
            self._select_active_pdf(int(sel[0]))

    def _select_active_pdf(self, idx: int) -> None:
        if not (0 <= idx < len(self._pdf_entries)):
            return
        entry = self._pdf_entries[idx]
        self._active_pdf_idx = idx
        self.pdf_path_var.set(entry["path"])
        self._page_count = entry["pages"]
        self._page_sizes = entry["sizes"]
        sizes = entry["sizes"]
        s0 = f"{sizes[0][0]:.0f}×{sizes[0][1]:.0f} mm" if sizes else "–"
        fname = os.path.basename(entry["path"])
        if len(self._pdf_entries) == 1:
            self.lbl_pdf_meta.config(text=f"{fname}  •  {entry['pages']} sayfa  •  Sayfa 1: {s0}")
        else:
            total_pg = sum(e["pages"] for e in self._pdf_entries)
            self.lbl_pdf_meta.config(
                text=f"{len(self._pdf_entries)} PDF  •  Toplam {total_pg} sayfa  •  Önizleme: {fname} ({s0})"
            )
        self._preview_page_idx = 0
        self._preview_pil = None
        if not self._has_custom_fracs:
            self._reset_grid_fracs()
        if self.notebook.index("current") == 1:
            self._load_grid_preview_page(0)

    def _scan_embedded_thread(self) -> None:
        pdf_paths = [e["path"] for e in self._pdf_entries if os.path.isfile(e["path"])]
        if not pdf_paths:
            messagebox.showwarning("Eksik", "Önce en az bir PDF dosyası ekleyin.")
            return
        page_mode = self.emb_page_mode.get()
        custom_expr = self.emb_page_custom.get()
        min_px = self.emb_min_px.get()
        dedup = self.emb_dedup.get()
        total_est = sum(len(parse_page_selection(page_mode, custom_expr, e["pages"])) for e in self._pdf_entries)
        self.btn_scan_emb.config(state="disabled", text="Taranıyor...")
        self.progress.config(maximum=max(1, total_est), value=0)

        def _worker():
            try:
                items = scan_embedded_images_multi(
                    pdf_paths,
                    page_mode=page_mode,
                    custom_expr=custom_expr,
                    min_dim_px=min_px,
                    deduplicate=dedup,
                    on_progress=lambda d, t: self.after(
                        0, lambda dd=d, tt=t: self.progress.config(maximum=tt, value=dd)
                    ),
                )
                self.after(0, lambda: self._populate_embedded_gallery(items, reset_cache=True))
            except Exception as e:
                self.after(0, lambda err=e: messagebox.showerror("Hata", f"Tarama hatası:\n{err}"))
            finally:
                self.after(0, lambda: self.btn_scan_emb.config(state="normal", text="PDF Görsellerini Tara"))

        threading.Thread(target=_worker, daemon=True).start()

    def _compute_preview_stem(self, item: ExtractedImageItem, active_seq: Optional[int], digits: int) -> str:
        """Compute the live filename stem preview matching save_embedded_images()."""
        if not item.selected or active_seq is None:
            return tr("— Atlandı —")
        suffix = f"_x{item.usage_count}" if (self.emb_add_count.get() and item.usage_count > 1) else ""
        raw_custom = (item.custom_name or "").strip()
        clean_custom = sanitize_filename(raw_custom) if raw_custom else ""
        if clean_custom:
            return f"{clean_custom}{suffix}"
        clean_prefix = sanitize_filename(self.emb_prefix.get())
        return f"{clean_prefix}{str(active_seq).zfill(digits)}{suffix}"

    def _refresh_embedded_order_labels(self) -> None:
        """Update order badges, checkmarks, borders, and output filename previews without rebuilding widgets."""
        if not self._card_widgets:
            return
        active_items = [it for it in self._extracted_items if it.selected]
        digits = max(3, len(str(max(1, len(active_items)))))
        seq_map: dict[str, int] = {it.uid: seq for seq, it in enumerate(active_items, start=1)}

        for idx, rec in enumerate(self._card_widgets):
            it: ExtractedImageItem = rec["item"]
            it.index = idx + 1
            active_seq = seq_map.get(it.uid)
            stem = self._compute_preview_stem(it, active_seq, digits)
            is_sel = bool(it.selected)
            rec["frame"].config(
                highlightbackground=theme.ACCENT_BLUE if is_sel else theme.BORDER_COLOR,
                highlightthickness=2 if is_sel else 1,
            )
            rec["chk_lbl"].config(
                text="✓" if is_sel else " ",
                bg=theme.ACCENT_BLUE if is_sel else theme.BG_INPUT,
                fg=theme.ON_ACCENT if is_sel else theme.FG_DIM,
            )
            rec["order_lbl"].config(
                text=f"#{idx + 1}",
                fg=theme.ACCENT_BLUE if is_sel else theme.FG_DIM,
            )
            rec["stem_lbl"].config(
                text=stem,
                fg=theme.SUCCESS_GREEN if (is_sel and it.custom_name.strip()) else (theme.FG_PRIMARY if is_sel else theme.FG_DIM),
            )

    def _populate_embedded_gallery(self, items: list[ExtractedImageItem], reset_cache: bool = False) -> None:
        self._cancel_card_drag()
        self._extracted_items = items
        if reset_cache:
            self._photo_cache.clear()
        for w in self.emb_gallery_inner.winfo_children():
            w.destroy()
        self._item_vars.clear()
        self._name_vars.clear()
        self._card_widgets.clear()
        self.lbl_emb_count.config(text=tr(f"{len(items)} benzersiz görsel"))

        if not items:
            tk.Label(
                self.emb_gallery_inner,
                text=tr("Gömülü görsel bulunamadı.\n(PDF vektör/sayfa bütünüyse '2. Izgarayla Kart Kes' sekmesini kullanın.)"),
                font=theme.FONT_UI,
                bg=theme.BG_PANEL,
                fg=theme.FG_MUTED,
                justify="center",
            ).pack(pady=40)
            self.lbl_status.config(text=tr("Gömülü görsel bulunamadı — 2. sekmeden ızgarayla kesebilirsiniz."))
            return

        cols = 4
        for c in range(cols):
            self.emb_gallery_inner.grid_columnconfigure(c, weight=1, uniform="eg")

        for i, it in enumerate(items):
            it.index = i + 1
            r, c = divmod(i, cols)
            card = tk.Frame(
                self.emb_gallery_inner,
                bg=theme.BG_SURFACE,
                highlightbackground=theme.ACCENT_BLUE if it.selected else theme.BORDER_COLOR,
                highlightthickness=2 if it.selected else 1,
                padx=6,
                pady=6,
            )
            card.grid(row=r, column=c, sticky="nsew", padx=5, pady=5)

            # ── Card Header: Checkbox + Order # + Usage Count + Drag Grip (⋮⋮) ──
            hdr = tk.Frame(card, bg=theme.BG_SURFACE, cursor="fleur")
            hdr.pack(fill="x", pady=(0, 4))

            chk_lbl = tk.Label(
                hdr,
                text="✓" if it.selected else " ",
                width=2,
                font=theme.FONT_SMALL,
                bg=theme.ACCENT_BLUE if it.selected else theme.BG_INPUT,
                fg=theme.ON_ACCENT if it.selected else theme.FG_DIM,
                highlightbackground=theme.BORDER_COLOR,
                highlightthickness=1,
                cursor="hand2",
            )
            chk_lbl.pack(side="left")

            order_lbl = tk.Label(
                hdr,
                text=f"#{i + 1}",
                font=theme.FONT_BOLD,
                bg=theme.BG_SURFACE,
                fg=theme.ACCENT_BLUE if it.selected else theme.FG_DIM,
                cursor="fleur",
            )
            order_lbl.pack(side="left", padx=(6, 0))

            grip_lbl = tk.Label(
                hdr,
                text="⋮⋮",
                font=theme.FONT_BOLD,
                bg=theme.BG_SURFACE,
                fg=theme.FG_MUTED,
                cursor="fleur",
            )
            grip_lbl.pack(side="right")

            if it.usage_count > 1:
                tk.Label(
                    hdr,
                    text=f"×{it.usage_count}",
                    font=theme.FONT_SMALL,
                    bg=theme.BG_PANEL,
                    fg=theme.WARNING_AMBER,
                    padx=5,
                    pady=0,
                    cursor="fleur",
                ).pack(side="right", padx=(0, 4))

            # ── Cached Thumbnail Preview ──
            ph = self._photo_cache.get(it.uid)
            if ph is None:
                ph = ImageTk.PhotoImage(it.preview_pil)
                self._photo_cache[it.uid] = ph
            lbl_im = tk.Label(card, image=ph, bg=theme.BG_INPUT, cursor="hand2")
            lbl_im.pack(pady=(0, 4))

            # ── Live Filename Preview Label (reflects drag order + prefix + custom name) ──
            stem_lbl = tk.Label(
                card,
                text="",
                font=theme.FONT_SMALL,
                bg=theme.BG_SURFACE,
                fg=theme.FG_PRIMARY,
                cursor="fleur",
            )
            stem_lbl.pack(fill="x")

            # ── Per-Card Custom Name Input ──
            name_row = tk.Frame(card, bg=theme.BG_SURFACE)
            name_row.pack(fill="x", pady=(3, 3))
            tk.Label(
                name_row,
                text=tr("Ad:"),
                font=theme.FONT_SMALL,
                bg=theme.BG_SURFACE,
                fg=theme.FG_MUTED,
            ).pack(side="left", padx=(0, 4))
            nvar = tk.StringVar(value=it.custom_name)
            self._name_vars[it.uid] = nvar
            ent_name = tk.Entry(name_row, textvariable=nvar, width=12)
            style_entry(ent_name)
            ent_name.configure(font=theme.FONT_SMALL)
            ent_name.pack(side="left", fill="x", expand=True, ipady=2)

            def _on_name_write(_n="", _i="", _m="", item=it, v=nvar):
                item.custom_name = v.get()
                self._refresh_embedded_order_labels()

            nvar.trace_add("write", _on_name_write)

            # ── Card Meta (Dimensions + Source/Page + Format) ──
            multi_src = len(self._pdf_entries) > 1 and it.source_name
            sub_txt = (
                f"{it.width}×{it.height} • {it.source_name[:12]} S.{it.first_page}"
                if multi_src
                else f"{it.width}×{it.height} • S.{it.first_page} • {it.ext.upper().lstrip('.')}"
            )
            meta_lbl = tk.Label(
                card,
                text=sub_txt,
                font=theme.FONT_SMALL,
                bg=theme.BG_SURFACE,
                fg=theme.FG_MUTED,
                cursor="fleur",
            )
            meta_lbl.pack()

            bvar = tk.BooleanVar(value=it.selected)
            self._item_vars[it.uid] = bvar

            def _toggle_item(item=it, v=bvar):
                nv = not item.selected
                item.selected = nv
                v.set(nv)
                self._refresh_embedded_order_labels()

            # Checkbox toggles directly on click without drag
            chk_lbl.bind("<Button-1>", lambda e, fn=_toggle_item: (fn(), "break")[1])

            # Drag-to-reorder on card frame, header, thumbnail, stem, and meta (never on name Entry!)
            for drag_w in (card, hdr, order_lbl, grip_lbl, lbl_im, stem_lbl, meta_lbl):
                drag_w.bind("<ButtonPress-1>", lambda e, idx=i, fn=_toggle_item: self._on_card_press(e, idx, fn))
                drag_w.bind("<B1-Motion>", self._on_card_motion)
                drag_w.bind("<ButtonRelease-1>", self._on_card_release)

            self._card_widgets.append(
                {
                    "idx": i,
                    "item": it,
                    "frame": card,
                    "chk_lbl": chk_lbl,
                    "order_lbl": order_lbl,
                    "stem_lbl": stem_lbl,
                }
            )

        self._refresh_embedded_order_labels()
        if reset_cache:
            self.lbl_status.config(
                text=tr(f"✓ {len(items)} gömülü görsel bulundu. Sürükleyerek sıralayabilir veya özel ad yazabilirsiniz.")
            )

    def _on_card_press(self, event, idx: int, toggle_fn) -> None:
        self._cancel_card_drag()
        self._drag_state = {
            "src_idx": idx,
            "x0": event.x_root,
            "y0": event.y_root,
            "active": False,
            "target_idx": None,
            "ghost": None,
            "toggle_fn": toggle_fn,
        }

    def _hit_test_card_index(self, x_root: int, y_root: int) -> Optional[int]:
        for rec in self._card_widgets:
            frm: tk.Frame = rec["frame"]
            try:
                rx, ry = frm.winfo_rootx(), frm.winfo_rooty()
                rw, rh = frm.winfo_width(), frm.winfo_height()
            except Exception:
                continue
            if rx <= x_root <= rx + rw and ry <= y_root <= ry + rh:
                return rec["idx"]
        return None

    def _on_card_motion(self, event) -> None:
        st = self._drag_state
        if not st:
            return
        dx = event.x_root - st["x0"]
        dy = event.y_root - st["y0"]
        if not st["active"]:
            if dx * dx + dy * dy < 64:  # < 8 px threshold distinguishes click vs drag
                return
            st["active"] = True
            src_idx = st["src_idx"]
            it = self._extracted_items[src_idx]
            # Create lightweight floating drag badge
            try:
                ghost = tk.Toplevel(self)
                ghost.overrideredirect(True)
                ghost.attributes("-topmost", True)
                try:
                    ghost.attributes("-alpha", 0.88)
                except Exception:
                    pass
                ghost.configure(bg=theme.WARNING_AMBER)
                box = tk.Frame(ghost, bg=theme.BG_SURFACE, padx=8, pady=5)
                box.pack(padx=2, pady=2)
                lbl_txt = (it.custom_name or "").strip() or f"#{src_idx + 1}"
                tk.Label(
                    box,
                    text=f"⋮⋮  #{src_idx + 1}  {lbl_txt[:22]}",
                    font=theme.FONT_BOLD,
                    bg=theme.BG_SURFACE,
                    fg=theme.WARNING_AMBER,
                ).pack()
                st["ghost"] = ghost
            except Exception:
                st["ghost"] = None
            try:
                self.winfo_toplevel().configure(cursor="fleur")
            except Exception:
                pass

        ghost = st.get("ghost")
        if ghost is not None:
            try:
                ghost.geometry(f"+{event.x_root + 14}+{event.y_root + 14}")
            except Exception:
                pass

        # Gentle auto-scroll when dragging near top/bottom edge of gallery viewport
        try:
            cy0 = self.emb_gallery_canvas.winfo_rooty()
            ch = self.emb_gallery_canvas.winfo_height()
            if event.y_root < cy0 + 34:
                self.emb_gallery_canvas.yview_scroll(-1, "units")
            elif event.y_root > cy0 + ch - 34:
                self.emb_gallery_canvas.yview_scroll(1, "units")
        except Exception:
            pass

        hit = self._hit_test_card_index(event.x_root, event.y_root)
        prev_target = st.get("target_idx")
        if hit != prev_target:
            # Restore previous target card border
            if prev_target is not None and 0 <= prev_target < len(self._card_widgets):
                pit = self._card_widgets[prev_target]["item"]
                self._card_widgets[prev_target]["frame"].config(
                    highlightbackground=theme.ACCENT_BLUE if pit.selected else theme.BORDER_COLOR,
                    highlightthickness=2 if pit.selected else 1,
                )
            st["target_idx"] = hit
            if hit is not None and hit != st["src_idx"] and 0 <= hit < len(self._card_widgets):
                self._card_widgets[hit]["frame"].config(
                    highlightbackground=theme.WARNING_AMBER,
                    highlightthickness=3,
                )

    def _on_card_release(self, event) -> None:
        st = self._drag_state
        if not st:
            return
        was_active = st["active"]
        src_idx = st["src_idx"]
        target_idx = self._hit_test_card_index(event.x_root, event.y_root) if was_active else None
        if target_idx is None:
            target_idx = st.get("target_idx")
        toggle_fn = st["toggle_fn"]
        self._cancel_card_drag()

        if was_active:
            if target_idx is not None and target_idx != src_idx:
                self._reorder_embedded_item(src_idx, target_idx)
            else:
                self._refresh_embedded_order_labels()
        else:
            toggle_fn()

    def _cancel_card_drag(self) -> None:
        st = self._drag_state
        self._drag_state = None
        if not st:
            return
        ghost = st.get("ghost")
        if ghost is not None:
            try:
                ghost.destroy()
            except Exception:
                pass
        try:
            self.winfo_toplevel().configure(cursor="")
        except Exception:
            pass

    def _reorder_embedded_item(self, src_idx: int, dst_idx: int) -> None:
        """Move card from src_idx to dst_idx, preserving scroll offset and updating all sequence numbers."""
        n = len(self._extracted_items)
        if not (0 <= src_idx < n and 0 <= dst_idx < n) or src_idx == dst_idx:
            return
        try:
            scroll_pos = self.emb_gallery_canvas.yview()[0]
        except Exception:
            scroll_pos = 0.0

        moved = self._extracted_items.pop(src_idx)
        self._extracted_items.insert(dst_idx, moved)
        for seq, it in enumerate(self._extracted_items, start=1):
            it.index = seq

        self._populate_embedded_gallery(self._extracted_items, reset_cache=False)
        try:
            self.emb_gallery_canvas.update_idletasks()
            self.emb_gallery_canvas.yview_moveto(scroll_pos)
        except Exception:
            pass
        self.lbl_status.config(text=tr(f"✓ Kart sırası güncellendi (#{src_idx + 1} → #{dst_idx + 1})."))

    def _clear_all_emb_names(self) -> None:
        for it in self._extracted_items:
            it.custom_name = ""
            if it.uid in self._name_vars:
                self._name_vars[it.uid].set("")
        self._refresh_embedded_order_labels()

    def _set_all_emb_selected(self, flag: bool) -> None:
        for it in self._extracted_items:
            it.selected = flag
            if it.uid in self._item_vars:
                self._item_vars[it.uid].set(flag)
        self._refresh_embedded_order_labels()

    def _save_embedded_thread(self) -> None:
        out_dir = self.output_dir_var.get().strip()
        if not self._extracted_items:
            messagebox.showwarning("Uyarı", "Önce PDF görsellerini taratın.")
            return
        if not out_dir:
            messagebox.showwarning("Eksik", "Çıktı klasörü seçin.")
            return
        fmt = self.emb_format.get()
        add_cnt = self.emb_add_count.get()
        pref = self.emb_prefix.get()
        items = list(self._extracted_items)
        self.btn_save_emb.config(state="disabled", text="Kaydediliyor...")

        def _worker():
            try:
                files = save_embedded_images(
                    items,
                    out_dir,
                    format_mode=fmt,
                    add_count_suffix=add_cnt,
                    prefix=pref,
                    on_progress=lambda d, t: self.after(
                        0, lambda dd=d, tt=t: self.progress.config(maximum=tt, value=dd)
                    ),
                )
                self.after(0, lambda: self._on_export_finished(out_dir, len(files)))
            except Exception as e:
                self.after(0, lambda err=e: messagebox.showerror("Hata", f"Kaydedilemedi:\n{err}"))
            finally:
                self.after(0, lambda: self.btn_save_emb.config(state="normal", text="Seçili Görselleri Kaydet"))

        threading.Thread(target=_worker, daemon=True).start()

    # ══════════════════════════════════════════════════════════════════════
    #  Mode B: Interactive PDF Grid Ripper
    # ══════════════════════════════════════════════════════════════════════
    def _bind_grid_traces(self) -> None:
        for var in (self.grid_rows, self.grid_cols, self.grid_margin_x_pct, self.grid_margin_y_pct):
            var.trace_add("write", lambda *a: self._reset_grid_fracs())
        self.grid_trim_px.trace_add("write", lambda *a: self._render_grid_canvas())

    def _apply_grid_preset(self, r: int, c: int) -> None:
        self.grid_rows.set(r)
        self.grid_cols.set(c)
        self._reset_grid_fracs()

    def _reset_grid_fracs(self) -> None:
        try:
            rows = max(1, int(self.grid_rows.get()))
            cols = max(1, int(self.grid_cols.get()))
            mx = max(0.0, min(0.45, float(self.grid_margin_x_pct.get()) / 100.0))
            my = max(0.0, min(0.45, float(self.grid_margin_y_pct.get()) / 100.0))
        except Exception:
            return
        self._x_fracs = [mx + (1.0 - 2.0 * mx) * (i / cols) for i in range(cols + 1)]
        self._y_fracs = [my + (1.0 - 2.0 * my) * (i / rows) for i in range(rows + 1)]
        self._has_custom_fracs = False
        self._selected_line = None
        self._render_grid_canvas()

    def _step_preview_page(self, delta: int) -> None:
        if self._page_count <= 0:
            return
        self._load_grid_preview_page((self._preview_page_idx + delta) % self._page_count)

    def _load_grid_preview_page(self, idx: int) -> None:
        pdf_path = self.pdf_path_var.get().strip()
        if not pdf_path or not os.path.isfile(pdf_path) or self._page_count <= 0:
            return
        self._preview_page_idx = max(0, min(self._page_count - 1, idx))
        self.lbl_grid_pg.config(text=f"Sayfa {self._preview_page_idx + 1} / {self._page_count}")

        def _worker():
            try:
                pil = render_pdf_page(pdf_path, self._preview_page_idx, dpi=130)
                self.after(0, lambda im=pil: self._set_preview_pil(im))
            except Exception as e:
                self.after(0, lambda err=e: self.lbl_status.config(text=f"Önizleme hatası: {err}"))

        threading.Thread(target=_worker, daemon=True).start()

    def _set_preview_pil(self, im: Image.Image) -> None:
        self._preview_pil = im
        if not self._x_fracs:
            self._reset_grid_fracs()
        self._render_grid_canvas()

    def _render_grid_canvas(self) -> None:
        self.grid_cv.delete("all")
        if self._preview_pil is None:
            return
        cw = max(200, self.grid_cv.winfo_width())
        ch = max(200, self.grid_cv.winfo_height())
        iw, ih = self._preview_pil.size
        pad = 24.0
        scale = min((cw - 2 * pad) / max(1, iw), (ch - 2 * pad) / max(1, ih))
        dw, dh = max(2, int(round(iw * scale))), max(2, int(round(ih * scale)))
        ox, oy = (cw - dw) / 2.0, (ch - dh) / 2.0
        self._img_box = (ox, oy, float(dw), float(dh))

        resized = self._preview_pil.resize((dw, dh), Image.BILINEAR)
        self._preview_photo = ImageTk.PhotoImage(resized)
        self.grid_cv.create_image(ox, oy, image=self._preview_photo, anchor="nw")

        if not self._x_fracs or not self._y_fracs:
            return
        rows = len(self._y_fracs) - 1
        cols = len(self._x_fracs) - 1

        # Draw cells & skips
        idx = 0
        for r in range(rows):
            sy0 = oy + self._y_fracs[r] * dh
            sy1 = oy + self._y_fracs[r + 1] * dh
            for c in range(cols):
                sx0 = ox + self._x_fracs[c] * dw
                sx1 = ox + self._x_fracs[c + 1] * dw
                if idx in self._skipped_slots:
                    self.grid_cv.create_rectangle(sx0, sy0, sx1, sy1, fill="#160910", stipple="gray50", outline="")
                    self.grid_cv.create_line(sx0 + 4, sy0 + 4, sx1 - 4, sy1 - 4, fill=theme.DANGER_TEXT, width=2)
                    self.grid_cv.create_line(sx1 - 4, sy0 + 4, sx0 + 4, sy1 - 4, fill=theme.DANGER_TEXT, width=2)
                self.grid_cv.create_rectangle(sx0, sy0, sx1, sy1, outline=theme.DANGER_RED, width=1.4)
                cx, cy = (sx0 + sx1) / 2, sy0 + 13
                self.grid_cv.create_rectangle(cx - 12, cy - 8, cx + 12, cy + 8, fill="#14161D", outline=theme.BORDER_LIGHT)
                self.grid_cv.create_text(cx, cy, text=str(idx + 1), fill=theme.FG_PRIMARY, font=("Segoe UI", 8, "bold"))
                idx += 1

        # Highlight selected cut line
        if self._selected_line:
            orient, li = self._selected_line
            if orient == "v" and 0 <= li < len(self._x_fracs):
                lx = ox + self._x_fracs[li] * dw
                self.grid_cv.create_line(lx, oy, lx, oy + dh, fill=theme.ACCENT_BLUE, width=3)
            elif orient == "h" and 0 <= li < len(self._y_fracs):
                ly = oy + self._y_fracs[li] * dh
                self.grid_cv.create_line(ox, ly, ox + dw, ly, fill=theme.ACCENT_BLUE, width=3)

    def _hit_grid_line(self, sx: float, sy: float) -> Optional[tuple[str, int]]:
        ox, oy, dw, dh = self._img_box
        best, best_d = None, 7.0
        for i, xf in enumerate(self._x_fracs):
            d = abs(sx - (ox + xf * dw))
            if d < best_d:
                best, best_d = ("v", i), d
        for i, yf in enumerate(self._y_fracs):
            d = abs(sy - (oy + yf * dh))
            if d < best_d:
                best, best_d = ("h", i), d
        return best

    def _on_grid_press(self, event) -> None:
        line = self._hit_grid_line(event.x, event.y)
        self._selected_line = line
        self._dragging_line = line
        if line:
            self.grid_cv.focus_set()
        self._render_grid_canvas()

    def _on_grid_drag(self, event) -> None:
        if not self._dragging_line:
            return
        orient, idx = self._dragging_line
        ox, oy, dw, dh = self._img_box
        if orient == "v":
            frac = (event.x - ox) / max(1.0, dw)
            lo = 0.0 if idx == 0 else self._x_fracs[idx - 1] + 0.01
            hi = 1.0 if idx == len(self._x_fracs) - 1 else self._x_fracs[idx + 1] - 0.01
            self._x_fracs[idx] = max(lo, min(hi, frac))
        else:
            frac = (event.y - oy) / max(1.0, dh)
            lo = 0.0 if idx == 0 else self._y_fracs[idx - 1] + 0.01
            hi = 1.0 if idx == len(self._y_fracs) - 1 else self._y_fracs[idx + 1] - 0.01
            self._y_fracs[idx] = max(lo, min(hi, frac))
        self._has_custom_fracs = True
        self._render_grid_canvas()

    def _nudge_line(self, orient: str, df: float):
        if not self._selected_line or self._selected_line[0] != orient:
            return
        idx = self._selected_line[1]
        arr = self._x_fracs if orient == "v" else self._y_fracs
        lo = 0.0 if idx == 0 else arr[idx - 1] + 0.01
        hi = 1.0 if idx == len(arr) - 1 else arr[idx + 1] - 0.01
        arr[idx] = max(lo, min(hi, arr[idx] + df))
        self._has_custom_fracs = True
        self._render_grid_canvas()
        return "break"

    def _on_grid_right_click(self, event) -> None:
        if not self._x_fracs or not self._y_fracs:
            return
        ox, oy, dw, dh = self._img_box
        fx = (event.x - ox) / max(1.0, dw)
        fy = (event.y - oy) / max(1.0, dh)
        rows, cols = len(self._y_fracs) - 1, len(self._x_fracs) - 1
        for r in range(rows):
            if self._y_fracs[r] <= fy <= self._y_fracs[r + 1]:
                for c in range(cols):
                    if self._x_fracs[c] <= fx <= self._x_fracs[c + 1]:
                        slot = r * cols + c
                        if slot in self._skipped_slots:
                            self._skipped_slots.remove(slot)
                        else:
                            self._skipped_slots.add(slot)
                        self._render_grid_canvas()
                        return

    def _run_grid_rip_thread(self) -> None:
        pdf_paths = [e["path"] for e in self._pdf_entries if os.path.isfile(e["path"])]
        out_dir = self.output_dir_var.get().strip()
        if not pdf_paths:
            messagebox.showwarning("Eksik", "Önce en az bir PDF seçin.")
            return
        if not out_dir:
            messagebox.showwarning("Eksik", "Çıktı klasörü seçin.")
            return
        page_mode = self.grid_page_mode.get()
        custom_expr = self.grid_page_custom.get()
        total_pages = sum(len(parse_page_selection(page_mode, custom_expr, e["pages"])) for e in self._pdf_entries)
        if total_pages <= 0:
            messagebox.showwarning("Uyarı", "Seçili sayfa aralığında geçerli sayfa yok.")
            return

        if not self._x_fracs:
            self._reset_grid_fracs()

        dpi = self.grid_dpi.get()
        rows, cols = self.grid_rows.get(), self.grid_cols.get()
        xf, yf = list(self._x_fracs), list(self._y_fracs)
        # Convert preview trim px roughly relative to 300 DPI width (~2500 px)
        trim_f = self.grid_trim_px.get() / 2500.0
        fmt = self.grid_format.get()
        pref = self.grid_prefix.get()
        auto_empty = self.grid_auto_empty.get()
        skips = set(self._skipped_slots)

        self.btn_run_grid.config(state="disabled", text="Kesiliyor...")
        self.progress.config(maximum=max(1, total_pages), value=0)

        def _worker():
            try:
                res = export_pdf_grid_cards_multi(
                    pdf_paths,
                    page_mode=page_mode,
                    custom_expr=custom_expr,
                    output_dir=out_dir,
                    dpi=dpi,
                    rows=rows,
                    cols=cols,
                    x_fracs=xf,
                    y_fracs=yf,
                    trim_x_frac=trim_f,
                    trim_y_frac=trim_f,
                    output_format=fmt,
                    prefix=pref,
                    auto_skip_empty=auto_empty,
                    skipped_slots=skips,
                    on_progress=lambda d, t, msg: self.after(
                        0, lambda dd=d, tt=t, m=msg: (self.progress.config(maximum=tt, value=dd), self.lbl_status.config(text=m))
                    ),
                )
                self.after(0, lambda: self._on_export_finished(out_dir, res.saved_count, res.skipped_count))
            except Exception as e:
                self.after(0, lambda err=e: messagebox.showerror("Hata", f"PDF kesim hatası:\n{err}"))
            finally:
                self.after(0, lambda: self.btn_run_grid.config(state="normal", text="Seçili Sayfaları Kartlara Böl"))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_export_finished(self, out_dir: str, count: int, skipped: int = 0) -> None:
        self._last_export_dir = out_dir
        if hasattr(self, "btn_handoff"):
            self.btn_handoff.config(state="normal" if count > 0 else "disabled")
        extra = f" ({skipped} boş yuva atlandı)" if skipped else ""
        self.lbl_status.config(text=f"✓ {count} görsel kaydedildi{extra} → {out_dir}")
        messagebox.showinfo("Tamamlandı", f"{count} görsel başarıyla çıkarıldı!{extra}\nKlasör: {out_dir}")

    def _handoff_to_proxy(self) -> None:
        if not self.app_shell:
            return
        folder = self._last_export_dir or self.output_dir_var.get().strip()
        if folder and os.path.isdir(folder):
            self.app_shell.handoff_split_to_proxy(folder)
