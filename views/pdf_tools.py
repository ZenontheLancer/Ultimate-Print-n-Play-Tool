"""Module 6: Duplex Calibration & Lossless PDF Toolkit view.

Three cohesive studio tabs paired with a live PDF & Calibration preview workbench:
1. Duplex Kalibrasyon: 1-click 2-page precision calibration PDF + live interactive mm visualizer
   + persistent Printer Profile manager synced live with Proxy Card Maker.
2. Dış PDF Hizala (BackAlign): Lossless X/Y vector shifting on odd/even/all/custom pages of
   external PnP PDFs using saved printer profiles or manual mm steppers + live offset overlay.
3. PDF Araçları: Front+Back Interleaver, Multi-PDF Merger, Page Rotate / Reverse / Delete /
   Extract, and ink-saving Grayscale Playtest converter.
"""

from __future__ import annotations

import os
import re
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from PIL import Image, ImageOps, ImageTk

from core import theme
from core.i18n import tr
from core.settings import DEFAULT_PROFILE_NAME, PrinterProfile, get_settings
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
from engine.pdf_extractor import get_pdf_page_info, parse_page_selection, render_pdf_page
from engine.pdf_tools import (
    ImageToPdfConfig,
    compute_image_page_layout,
    generate_duplex_calibration_pdf,
    images_to_pdf,
    interleave_front_back_pdfs,
    merge_pdfs,
    read_image_dpi,
    shift_pdf_pages,
    transform_pdf_pages,
)


_IMG_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff")


def _nat_sort_key(path: str):
    base = os.path.basename(path).lower()
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", base)]


class PdfToolsView(tk.Frame):
    """Duplex printer calibration, saved printer profiles, BackAlign & PDF PnP utilities."""

    def __init__(self, parent: tk.Misc, app_shell=None):
        super().__init__(parent, bg=theme.BG_MAIN)
        self.app_shell = app_shell

        # ── Tab 1: Calibration & Profiles State ──────────────────────────────
        self.cal_paper_var = tk.StringVar(value="A4 Dikey")
        self.prof_name_var = tk.StringVar(value="Ev Yazıcım")
        self.prof_x_var = tk.DoubleVar(value=0.0)
        self.prof_y_var = tk.DoubleVar(value=0.0)
        self.prof_notes_var = tk.StringVar(value="")

        # ── Tab 2: External PDF X/Y Shift (BackAlign) State ──────────────────
        self.active_pdf_var = tk.StringVar(value="")
        self.align_profile_var = tk.StringVar(value=DEFAULT_PROFILE_NAME)
        self.align_x_var = tk.DoubleVar(value=0.0)
        self.align_y_var = tk.DoubleVar(value=0.0)
        self.align_page_mode = tk.StringVar(value="even")
        self.align_page_custom = tk.StringVar(value="2,4,6")

        # ── Tab 3: Toolkit State ─────────────────────────────────────────────
        self.inter_front_var = tk.StringVar(value="")
        self.inter_back_var = tk.StringVar(value="")
        self.inter_reverse_backs = tk.BooleanVar(value=False)
        self.inter_repeat_single = tk.BooleanVar(value=True)

        self._merge_files: list[str] = []

        self.ops_page_mode = tk.StringVar(value="all")
        self.ops_page_custom = tk.StringVar(value="1-3")
        self.ops_rotate_deg = tk.IntVar(value=90)
        self.ops_gray_dpi = tk.IntVar(value=200)

        # ── Tab 4: Images -> PDF Packager State ──────────────────────────────
        self._img_files: list[str] = []
        self._img_preview_idx: int = 0
        self._img_preview_cache_path: str = ""
        self._img_preview_pil: Optional[Image.Image] = None
        self._img_preview_orig_size: tuple[int, int] = (1, 1)
        self._img_preview_dpi: tuple[float, float] = (300.0, 300.0)

        self.img_size_family = tk.StringVar(value="fixed")      # 'fixed' | 'native'
        self.img_fixed_paper = tk.StringVar(value="A4 Dikey")
        self.img_native_cap = tk.StringVar(value="Kendi Boyutu (Maks. A4 Oto)")
        self.img_fit_mode = tk.StringVar(value="contain")
        self.img_margin_mm = tk.DoubleVar(value=0.0)
        self.img_auto_orient = tk.BooleanVar(value=False)
        self.img_default_dpi = tk.IntVar(value=300)
        self.img_use_meta_dpi = tk.BooleanVar(value=True)
        self.img_compression = tk.StringVar(value="jpeg_high")
        self.img_grayscale = tk.BooleanVar(value=False)

        # ── Right Preview Workbench State ────────────────────────────────────
        self._preview_pdf_path: str = ""
        self._page_count: int = 0
        self._page_sizes: list[tuple[float, float]] = []
        self._preview_page_idx: int = 0
        self._preview_pil: Optional[Image.Image] = None
        self._preview_photo: Optional[ImageTk.PhotoImage] = None
        self._busy: bool = False

        self._tab_canvases: list[tk.Canvas] = []

        self._setup_ui()
        self._bind_live_traces()
        self._refresh_profiles_ui()
        get_settings().subscribe(self._on_settings_changed)
        self.after(120, self._redraw_preview)

    # ══════════════════════════════════════════════════════════════════════
    #  Lifecycle & External Hooks
    # ══════════════════════════════════════════════════════════════════════
    def on_show(self) -> None:
        self._refresh_profiles_ui()
        self.after(30, self._redraw_preview)

    def handle_file_drop(self, paths: list[str]) -> None:
        pdfs = [p for p in paths if p.lower().endswith(".pdf") and os.path.isfile(p)]
        imgs: list[str] = []
        for p in paths:
            if os.path.isdir(p):
                for fn in sorted(os.listdir(p), key=_nat_sort_key):
                    fp = os.path.join(p, fn)
                    if os.path.isfile(fp) and fn.lower().endswith(_IMG_EXTS):
                        imgs.append(fp)
            elif os.path.isfile(p) and p.lower().endswith(_IMG_EXTS):
                imgs.append(p)

        cur_tab = self.notebook.index("current")
        if imgs and (cur_tab == 3 or not pdfs):
            self._add_images_to_list(imgs)
            self.notebook.select(3)
            return

        if not pdfs:
            return
        if cur_tab == 2 and len(pdfs) > 1:
            for p in pdfs:
                if p not in self._merge_files:
                    self._merge_files.append(p)
            self._refresh_merge_listbox()
            self._set_status(f"{len(pdfs)} PDF birleştirme listesine eklendi.")
            return
        # Load first PDF as active document for BackAlign & Page Ops
        self._load_active_pdf(pdfs[0])
        if cur_tab in (0, 3):
            self.notebook.select(1)

    def handle_mousewheel(self, event) -> bool:
        widget = event.widget
        if isinstance(widget, (tk.Listbox, ttk.Combobox, tk.Text, tk.Spinbox)):
            return False
        w = widget
        while w is not None:
            if w == self.left_frame:
                idx = self.notebook.index("current")
                if 0 <= idx < len(self._tab_canvases):
                    self._tab_canvases[idx].yview_scroll(int(-1 * (event.delta / 120)), "units")
                    return True
            if w == self.preview_canvas:
                delta = -1 if event.delta > 0 else 1
                if self.notebook.index("current") == 3:
                    if len(self._img_files) > 1:
                        self._goto_page(self._img_preview_idx + delta)
                        return True
                    return False
                if self._page_count > 1:
                    self._goto_page(self._preview_page_idx + delta)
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
        self.paned.add(self.left_frame, minsize=450, width=495)

        self.notebook = ttk.Notebook(self.left_frame)
        self.notebook.pack(fill="both", expand=True)
        self.notebook.bind("<<NotebookTabChanged>>", lambda _e: self._redraw_preview())

        o1, c1, tab1 = make_scrollable_frame(self.notebook, bg=theme.BG_PANEL, padx=10, pady=10)
        o2, c2, tab2 = make_scrollable_frame(self.notebook, bg=theme.BG_PANEL, padx=10, pady=10)
        o3, c3, tab3 = make_scrollable_frame(self.notebook, bg=theme.BG_PANEL, padx=10, pady=10)
        o4, c4, tab4 = make_scrollable_frame(self.notebook, bg=theme.BG_PANEL, padx=10, pady=10)
        self.notebook.add(o1, text=" Kalibrasyon ")
        self.notebook.add(o2, text=" Dış PDF Hizala ")
        self.notebook.add(o3, text=" PDF Araçları ")
        self.notebook.add(o4, text=" Görseller → PDF ")
        self._tab_canvases = [c1, c2, c3, c4]

        self._build_tab_calibration(tab1)
        self._build_tab_backalign(tab2)
        self._build_tab_toolkit(tab3)
        self._build_tab_images_to_pdf(tab4)

        # ── Right Preview Workbench ──────────────────────────────────────────
        self.right_frame = tk.Frame(
            self.paned,
            bg=theme.BG_PANEL,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
        )
        self.paned.add(self.right_frame, minsize=460)
        self._build_right_workbench()

    def _build_tab_calibration(self, parent: tk.Frame) -> None:
        # Step 1: Generate Calibration Sheet
        sec1 = make_card_section(
            parent,
            "1. Adım — Kalibrasyon Test Sayfası",
            hint="Çift yüzlü (100%) basın",
        )
        tk.Label(
            sec1,
            text=(
                "2 sayfalık hassas milimetre cetvelli test PDF'i üretir. Yazıcınızdan "
                "'Gerçek Boyut (%100)' ve 'Çift Yüzlü (Uzun Kenar)' basıp ışığa tutarak "
                "kırmızı arka hedefin (X, Y) sapmasını doğrudan okuyun."
            ),
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            wraplength=420,
            justify="left",
        ).pack(anchor="w", pady=(0, 10))

        make_field_label(sec1, "Kağıt boyutu", pady=(0, 4))
        Segmented(
            sec1,
            [("A4 Dikey", "A4 Dikey"), ("Letter Dikey", "Letter Dikey"), ("A3 Dikey", "A3 Dikey")],
            self.cal_paper_var,
        ).pack(fill="x", pady=(0, 10))

        make_btn(
            sec1,
            "Kalibrasyon Test PDF'i Oluştur & Önizle",
            self._generate_calibration_pdf,
            kind="primary",
            font=theme.FONT_BOLD,
            pady=8,
            radius=8,
        ).pack(fill="x")

        # Step 2: Save Printer Profile
        sec2 = make_card_section(
            parent,
            "2. Adım — Yazıcı Profilini Kaydet",
            hint="Tüm araçlarla otomatik paylaşılır",
        )
        make_field_label(sec2, "Yazıcı profil adı", pady=(0, 4))
        e_name = tk.Entry(sec2, textvariable=self.prof_name_var, font=theme.FONT_UI)
        style_entry(e_name)
        e_name.pack(fill="x", ipady=4, pady=(0, 8))

        grid_xy = tk.Frame(sec2, bg=theme.BG_SURFACE)
        grid_xy.pack(fill="x", pady=(0, 8))
        grid_xy.grid_columnconfigure(0, weight=1)
        grid_xy.grid_columnconfigure(1, weight=1)

        f_x = tk.Frame(grid_xy, bg=theme.BG_SURFACE)
        f_x.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        make_field_label(f_x, "X Kayma (mm)  [+ Sağ / - Sol]", pady=(0, 3))
        number_stepper(f_x, self.prof_x_var, 0.1, -25.0, 25.0, width=7).pack(fill="x")

        f_y = tk.Frame(grid_xy, bg=theme.BG_SURFACE)
        f_y.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        make_field_label(f_y, "Y Kayma (mm)  [+ Aşağı / - Yukarı]", pady=(0, 3))
        number_stepper(f_y, self.prof_y_var, 0.1, -25.0, 25.0, width=7).pack(fill="x")

        make_field_label(sec2, "Not (isteğe bağlı — kağıt gramajı vb.)", pady=(2, 3))
        e_note = tk.Entry(sec2, textvariable=self.prof_notes_var, font=theme.FONT_SMALL)
        style_entry(e_note)
        e_note.pack(fill="x", ipady=3, pady=(0, 10))

        act_row = tk.Frame(sec2, bg=theme.BG_SURFACE)
        act_row.pack(fill="x")
        make_btn(
            act_row,
            "Profili Kaydet",
            self._save_printer_profile,
            kind="primary",
            font=theme.FONT_BOLD,
            pady=7,
            radius=8,
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))
        if self.app_shell:
            make_btn(
                act_row,
                "Proxy Maker'a Uygula →",
                self._apply_profile_to_proxy,
                kind="warn",
                font=theme.FONT_BOLD,
                pady=7,
                radius=8,
            ).pack(side="left", fill="x", expand=True)

        # Step 3: Saved Profiles List
        sec3 = make_card_section(
            parent,
            "Kayıtlı Yazıcı Profilleri",
            hint="Düzenlemek için seçin",
        )
        lb_wrap, self.profile_listbox = make_listbox(sec3, height=5)
        lb_wrap.pack(fill="x")
        self.profile_listbox.bind("<<ListboxSelect>>", self._on_profile_list_select)

        p_btns = tk.Frame(sec3, bg=theme.BG_SURFACE)
        p_btns.pack(fill="x", pady=(8, 0))
        make_btn(p_btns, "Formu Sıfırla (0, 0)", self._reset_profile_form, pady=5).pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        make_btn(p_btns, "Seçili Profili Sil", self._delete_selected_profile, kind="danger", pady=5, padx=14).pack(
            side="left"
        )

    def _build_tab_backalign(self, parent: tk.Frame) -> None:
        sec_file = make_card_section(
            parent,
            "Dış PnP PDF Dosyası (BackAlign)",
            hint="Sürükle-bırak destekli",
        )
        r_pdf = tk.Frame(sec_file, bg=theme.BG_SURFACE)
        r_pdf.pack(fill="x")
        e_pdf = tk.Entry(r_pdf, textvariable=self.active_pdf_var, font=theme.FONT_UI)
        style_entry(e_pdf)
        e_pdf.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 6))
        make_btn(r_pdf, "PDF Seç...", self._browse_active_pdf, kind="primary", pady=5, padx=12).pack(side="left")

        self.align_pdf_info_lbl = tk.Label(
            sec_file,
            text="Henüz PDF seçilmedi (pencereye sürükleyip bırakabilirsiniz).",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            anchor="w",
        )
        self.align_pdf_info_lbl.pack(fill="x", pady=(6, 0))

        sec_off = make_card_section(
            parent,
            "Kayıpsız Vektör X / Y Kaydırma",
            hint="Görüntü kalitesi bozulmaz",
        )
        make_field_label(sec_off, "Kayıtlı yazıcı profilinden doldur", pady=(0, 4))
        self.align_profile_combo = ttk.Combobox(
            sec_off, textvariable=self.align_profile_var, state="readonly"
        )
        self.align_profile_combo.pack(fill="x", pady=(0, 10))
        self.align_profile_combo.bind("<<ComboboxSelected>>", self._on_align_profile_selected)

        grid_xy = tk.Frame(sec_off, bg=theme.BG_SURFACE)
        grid_xy.pack(fill="x", pady=(0, 10))
        grid_xy.grid_columnconfigure(0, weight=1)
        grid_xy.grid_columnconfigure(1, weight=1)

        f_x = tk.Frame(grid_xy, bg=theme.BG_SURFACE)
        f_x.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        make_field_label(f_x, "Yatay Kaydırma X (mm)", pady=(0, 3))
        number_stepper(f_x, self.align_x_var, 0.1, -30.0, 30.0, width=7).pack(fill="x")

        f_y = tk.Frame(grid_xy, bg=theme.BG_SURFACE)
        f_y.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        make_field_label(f_y, "Dikey Kaydırma Y (mm)", pady=(0, 3))
        number_stepper(f_y, self.align_y_var, 0.1, -30.0, 30.0, width=7).pack(fill="x")

        make_field_label(sec_off, "Kaydırılacak hedef sayfalar", pady=(2, 4))
        Segmented(
            sec_off,
            [("Çift (Arka)", "even"), ("Tek (Ön)", "odd"), ("Tümü", "all"), ("Özel", "custom")],
            self.align_page_mode,
            command=self._toggle_align_custom_pages,
        ).pack(fill="x")

        self.align_custom_frame = tk.Frame(sec_off, bg=theme.BG_SURFACE)
        make_field_label(self.align_custom_frame, "Özel sayfa aralığı (örn: 2,4,6-10)", pady=(6, 3))
        e_ac = tk.Entry(self.align_custom_frame, textvariable=self.align_page_custom, font=theme.FONT_MONO_SM)
        style_entry(e_ac)
        e_ac.pack(fill="x", ipady=3)

        tk.Label(
            sec_off,
            text=(
                "Not: +X içeriği SAĞA, +Y içeriği AŞAĞI kaydırır. Sağdaki önizlemede seçili "
                "sayfalar için mavi kesikli önizleme çerçevesi canlı gösterilir."
            ),
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            wraplength=420,
            justify="left",
        ).pack(anchor="w", pady=(10, 10))

        make_btn(
            sec_off,
            "Hizalanmış PDF Kaydet",
            self._run_backalign,
            kind="primary",
            font=theme.FONT_CTA,
            pady=9,
            radius=9,
        ).pack(fill="x")

    def _build_tab_toolkit(self, parent: tk.Frame) -> None:
        # Card 1: Front + Back Interleaver
        sec_int = make_card_section(
            parent,
            "Ön + Arka PDF Karıştır (Interleave)",
            hint="F1, B1, F2, B2...",
        )
        make_field_label(sec_int, "Ön Yüzler PDF (Fronts)", pady=(0, 3))
        rf = tk.Frame(sec_int, bg=theme.BG_SURFACE)
        rf.pack(fill="x", pady=(0, 6))
        ef = tk.Entry(rf, textvariable=self.inter_front_var, font=theme.FONT_SMALL)
        style_entry(ef)
        ef.pack(side="left", fill="x", expand=True, ipady=3, padx=(0, 6))
        make_btn(rf, "Seç", self._pick_inter_front, pady=4, padx=10).pack(side="left")

        make_field_label(sec_int, "Arka Yüzler PDF (Backs)", pady=(0, 3))
        rb = tk.Frame(sec_int, bg=theme.BG_SURFACE)
        rb.pack(fill="x", pady=(0, 8))
        eb = tk.Entry(rb, textvariable=self.inter_back_var, font=theme.FONT_SMALL)
        style_entry(eb)
        eb.pack(side="left", fill="x", expand=True, ipady=3, padx=(0, 6))
        make_btn(rb, "Seç", self._pick_inter_back, pady=4, padx=10).pack(side="left")

        r_sw1 = make_row(sec_int, "Arka sayfaları ters sırayla eşle (Bn..B1)", pady=3)
        Switch(r_sw1, self.inter_reverse_backs).pack(side="right")

        r_sw2 = make_row(sec_int, "Tek sayfalık arka yüzü tüm önlere tekrarla", pady=3)
        Switch(r_sw2, self.inter_repeat_single).pack(side="right")

        make_btn(
            sec_int,
            "Karıştır & Duplex PDF Kaydet",
            self._run_interleave,
            kind="primary",
            font=theme.FONT_BOLD,
            pady=7,
            radius=8,
        ).pack(fill="x", pady=(8, 0))

        # Card 2: Multi-PDF Merge
        sec_mrg = make_card_section(
            parent,
            "Çoklu PDF Birleştir (Merge)",
            hint="Sırayı oklarla ayarlayın",
        )
        ml_wrap, self.merge_listbox = make_listbox(sec_mrg, height=4)
        ml_wrap.pack(fill="x")

        m_ctrl = tk.Frame(sec_mrg, bg=theme.BG_SURFACE)
        m_ctrl.pack(fill="x", pady=(6, 8))
        make_btn(m_ctrl, "+ PDF Ekle", self._merge_add, kind="primary", pady=4, padx=10).pack(side="left", padx=(0, 4))
        make_btn(m_ctrl, "↑", lambda: self._merge_move(-1), pady=4, padx=9).pack(side="left", padx=(0, 4))
        make_btn(m_ctrl, "↓", lambda: self._merge_move(1), pady=4, padx=9).pack(side="left", padx=(0, 4))
        make_btn(m_ctrl, "Kaldır", self._merge_remove, kind="danger", pady=4, padx=10).pack(side="left", padx=(0, 4))
        make_btn(m_ctrl, "Temizle", self._merge_clear, kind="ghost", pady=4, padx=8).pack(side="right")

        make_btn(
            sec_mrg,
            "PDF'leri Birleştir & Kaydet",
            self._run_merge,
            kind="secondary",
            font=theme.FONT_BOLD,
            pady=7,
            radius=8,
        ).pack(fill="x")

        # Card 3: Page Operations & Grayscale Playtest
        sec_ops = make_card_section(
            parent,
            "Sayfa Düzenle & Gri Tonlama Playtest",
            hint="Aktif PDF üzerinde çalışır",
        )
        r_op_file = tk.Frame(sec_ops, bg=theme.BG_SURFACE)
        r_op_file.pack(fill="x", pady=(0, 8))
        e_op = tk.Entry(r_op_file, textvariable=self.active_pdf_var, font=theme.FONT_SMALL)
        style_entry(e_op)
        e_op.pack(side="left", fill="x", expand=True, ipady=3, padx=(0, 6))
        make_btn(r_op_file, "PDF Seç", self._browse_active_pdf, pady=4, padx=10).pack(side="left")

        make_field_label(sec_ops, "İşlem uygulanacak sayfalar", pady=(0, 4))
        Segmented(
            sec_ops,
            [("Tümü", "all"), ("Tek", "odd"), ("Çift", "even"), ("Özel", "custom")],
            self.ops_page_mode,
            command=self._toggle_ops_custom_pages,
        ).pack(fill="x")

        self.ops_custom_frame = tk.Frame(sec_ops, bg=theme.BG_SURFACE)
        make_field_label(self.ops_custom_frame, "Sayfa aralığı (örn: 1,3,5-8)", pady=(6, 3))
        e_oc = tk.Entry(self.ops_custom_frame, textvariable=self.ops_page_custom, font=theme.FONT_MONO_SM)
        style_entry(e_oc)
        e_oc.pack(fill="x", ipady=3)

        r_rot = make_row(sec_ops, "Döndürme açısı (saat yönü)", pady=(8, 4))
        Segmented(r_rot, [("90°", 90), ("180°", 180), ("270°", 270)], self.ops_rotate_deg).pack(side="right")

        ops_grid = tk.Frame(sec_ops, bg=theme.BG_SURFACE)
        ops_grid.pack(fill="x", pady=(4, 8))
        ops_grid.grid_columnconfigure(0, weight=1)
        ops_grid.grid_columnconfigure(1, weight=1)

        make_btn(ops_grid, "Seçili Sayfaları Döndür", lambda: self._run_page_op("rotate"), pady=6).grid(
            row=0, column=0, sticky="ew", padx=(0, 4), pady=(0, 6)
        )
        make_btn(ops_grid, "Sayfa Sırasını Ters Çevir", lambda: self._run_page_op("reverse"), pady=6).grid(
            row=0, column=1, sticky="ew", padx=(4, 0), pady=(0, 6)
        )
        make_btn(ops_grid, "Seçili Sayfaları Ayır", lambda: self._run_page_op("extract"), pady=6).grid(
            row=1, column=0, sticky="ew", padx=(0, 4)
        )
        make_btn(ops_grid, "Seçili Sayfaları Sil", lambda: self._run_page_op("delete"), kind="danger", pady=6).grid(
            row=1, column=1, sticky="ew", padx=(4, 0)
        )

        r_gdpi = make_row(sec_ops, "Gri tonlama baskı DPI", pady=(4, 6))
        Segmented(r_gdpi, [("150", 150), ("200", 200), ("300", 300)], self.ops_gray_dpi).pack(side="right")

        make_btn(
            sec_ops,
            "Gri Tonlama (Mürekkep Tasarruflu Playtest) PDF Kaydet",
            lambda: self._run_page_op("grayscale"),
            kind="warn",
            font=theme.FONT_BOLD,
            pady=7,
            radius=8,
        ).pack(fill="x")

    def _build_tab_images_to_pdf(self, parent: tk.Frame) -> None:
        # Card 1: Reorderable Image List
        sec_list = make_card_section(
            parent,
            "Görsel Listesi (Sıralı Sayfalar)",
            hint="Sürükle-bırak destekli",
        )
        lb_wrap, self.img_pdf_listbox = make_listbox(sec_list, height=6)
        lb_wrap.pack(fill="x")
        self.img_pdf_listbox.bind("<<ListboxSelect>>", self._on_img_list_select)

        r_add = tk.Frame(sec_list, bg=theme.BG_SURFACE)
        r_add.pack(fill="x", pady=(6, 4))
        make_btn(r_add, "+ Görsel Ekle", self._img_add_files, kind="primary", pady=4, padx=10).pack(
            side="left", fill="x", expand=True, padx=(0, 4)
        )
        make_btn(r_add, "+ Klasör Ekle", self._img_add_folder, pady=4, padx=10).pack(
            side="left", fill="x", expand=True, padx=(4, 0)
        )

        r_ord = tk.Frame(sec_list, bg=theme.BG_SURFACE)
        r_ord.pack(fill="x")
        make_btn(r_ord, "↑", lambda: self._img_move(-1), pady=3, padx=9).pack(side="left", padx=(0, 3))
        make_btn(r_ord, "↓", lambda: self._img_move(1), pady=3, padx=9).pack(side="left", padx=(0, 3))
        make_btn(r_ord, "Doğal Sırala", self._img_natural_sort, pady=3, padx=8).pack(side="left", padx=(0, 3))
        make_btn(r_ord, "Ters", self._img_reverse_list, pady=3, padx=8).pack(side="left", padx=(0, 3))
        make_btn(r_ord, "Kaldır", self._img_remove, kind="danger", pady=3, padx=8).pack(side="left", padx=(0, 3))
        make_btn(r_ord, "Temizle", self._img_clear, kind="ghost", pady=3, padx=7).pack(side="right")

        self.img_count_lbl = tk.Label(
            sec_list,
            text="0 görsel — PNG, JPG, WEBP veya klasör ekleyin / pencereye sürükleyin.",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            anchor="w",
        )
        self.img_count_lbl.pack(fill="x", pady=(6, 0))

        # Card 2: Page Size & Layout Mode
        sec_sz = make_card_section(
            parent,
            "Sayfa Boyutu & Yerleşim",
            hint="A4 • A5 • Kendi Boyutu (Maks A4)",
        )
        make_field_label(sec_sz, "Boyutlandırma modu", pady=(0, 4))
        self.img_family_row = tk.Frame(sec_sz, bg=theme.BG_SURFACE)
        self.img_family_row.pack(fill="x", pady=(0, 6))
        Segmented(
            self.img_family_row,
            [("Standart (A4 / A5)", "fixed"), ("Görsel Boyutu (Maks. A4)", "native")],
            self.img_size_family,
            command=self._toggle_img_size_ui,
        ).pack(fill="x")

        # Sub-panel A: Fixed A4 / A5
        self.img_fixed_frame = tk.Frame(sec_sz, bg=theme.BG_SURFACE)
        make_field_label(self.img_fixed_frame, "Kağıt boyutu ve yönü", pady=(2, 4))
        Segmented(
            self.img_fixed_frame,
            [
                ("A4 Dikey", "A4 Dikey"),
                ("A4 Yatay", "A4 Yatay"),
                ("A5 Dikey", "A5 Dikey"),
                ("A5 Yatay", "A5 Yatay"),
            ],
            self.img_fixed_paper,
        ).pack(fill="x", pady=(0, 8))

        make_field_label(self.img_fixed_frame, "Görseli sayfaya oturtma", pady=(0, 4))
        Segmented(
            self.img_fixed_frame,
            [("Sığdır (Oranlı)", "contain"), ("Doldur (Kırp)", "cover"), ("Gerçek Boyut", "actual")],
            self.img_fit_mode,
        ).pack(fill="x", pady=(0, 8))

        r_ao = make_row(self.img_fixed_frame, "Akıllı yön (yatay görsele yatay sayfa)", pady=2)
        Switch(r_ao, self.img_auto_orient).pack(side="right")

        # Sub-panel B: Native image size capped at A4
        self.img_native_frame = tk.Frame(sec_sz, bg=theme.BG_SURFACE)
        make_field_label(self.img_native_frame, "A4 üst sınır yönü", pady=(2, 4))
        Segmented(
            self.img_native_frame,
            [
                ("Oto (Görsele Göre)", "Kendi Boyutu (Maks. A4 Oto)"),
                ("Maks. A4 Dikey", "Kendi Boyutu (Maks. A4 Dikey)"),
                ("Maks. A4 Yatay", "Kendi Boyutu (Maks. A4 Yatay)"),
            ],
            self.img_native_cap,
        ).pack(fill="x", pady=(0, 6))
        tk.Label(
            self.img_native_frame,
            text=(
                "Her sayfa verilen görselin kendi fiziksel boyutunda oluşturulur; "
                "A4 sınırını aşan görseller en/boy oranı bozulmadan A4'e sığdırılır."
            ),
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            wraplength=415,
            justify="left",
        ).pack(anchor="w")

        self.img_fixed_frame.pack(fill="x")

        # Shared Margin, DPI & Compression
        sec_opt = make_card_section(parent, "Kenar Boşluğu, DPI & Kalite")
        r_m = make_row(sec_opt, "Kenar boşluğu (mm)", pady=3)
        number_stepper(r_m, self.img_margin_mm, 1.0, 0.0, 30.0, width=6).pack(side="right")

        r_dpi = make_row(sec_opt, "Varsayılan DPI (metaveri yoksa)", pady=4)
        Segmented(r_dpi, [("96", 96), ("150", 150), ("300", 300)], self.img_default_dpi).pack(side="right")

        r_mdpi = make_row(sec_opt, "Görselin gömülü DPI bilgisini kullan", pady=3)
        Switch(r_mdpi, self.img_use_meta_dpi).pack(side="right")

        make_field_label(sec_opt, "PDF sıkıştırma kalitesi", pady=(6, 4))
        Segmented(
            sec_opt,
            [("Yüksek JPG", "jpeg_high"), ("Küçük Boyut", "jpeg_compact"), ("Kayıpsız PNG", "lossless")],
            self.img_compression,
        ).pack(fill="x", pady=(0, 6))

        r_gr = make_row(sec_opt, "Gri tonlama (Mürekkep tasarruflu playtest)", pady=3)
        Switch(r_gr, self.img_grayscale).pack(side="right")

        make_btn(
            sec_opt,
            "Görsellerden PDF Oluştur",
            self._run_images_to_pdf,
            kind="primary",
            font=theme.FONT_CTA,
            pady=9,
            radius=9,
        ).pack(fill="x", pady=(10, 0))

    def _build_right_workbench(self) -> None:
        # Top toolbar
        tb = tk.Frame(self.right_frame, bg=theme.BG_PANEL, padx=14, pady=10)
        tb.pack(fill="x")

        self.preview_title_lbl = tk.Label(
            tb,
            text="Duplex Kalibrasyon Simülatörü",
            font=theme.FONT_H2,
            bg=theme.BG_PANEL,
            fg=theme.FG_PRIMARY,
        )
        self.preview_title_lbl.pack(side="left")

        self.preview_dim_lbl = tk.Label(
            tb,
            text="",
            font=theme.FONT_SMALL,
            bg=theme.BTN_SECONDARY,
            fg=theme.FG_MUTED,
            padx=8,
            pady=2,
        )
        self.preview_dim_lbl.pack(side="left", padx=10)

        nav = tk.Frame(tb, bg=theme.BG_PANEL)
        nav.pack(side="right")
        make_btn(nav, "◀", lambda: self._goto_page(self._preview_page_idx - 1), pady=3, padx=9).pack(side="left")
        self.page_nav_lbl = tk.Label(
            nav,
            text="0 / 0",
            font=theme.FONT_MONO_SM,
            bg=theme.BG_PANEL,
            fg=theme.FG_PRIMARY,
            width=9,
        )
        self.page_nav_lbl.pack(side="left", padx=4)
        make_btn(nav, "▶", lambda: self._goto_page(self._preview_page_idx + 1), pady=3, padx=9).pack(side="left")

        tk.Frame(self.right_frame, bg=theme.BORDER_COLOR, height=1).pack(fill="x")

        # Main Preview Canvas
        self.preview_canvas = tk.Canvas(
            self.right_frame, bg=theme.BG_CANVAS, highlightthickness=0, bd=0
        )
        self.preview_canvas.pack(fill="both", expand=True)
        self.preview_canvas.bind("<Configure>", lambda _e: self._redraw_preview())

        # Bottom Status & Progress Dock
        tk.Frame(self.right_frame, bg=theme.BORDER_COLOR, height=1).pack(fill="x")
        foot = tk.Frame(self.right_frame, bg=theme.BG_SURFACE, padx=14, pady=8)
        foot.pack(fill="x")
        self.status_lbl = tk.Label(
            foot,
            text="Hazır — Kalibrasyon test PDF'i oluşturun veya hizalamak için bir PDF seçin.",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            anchor="w",
        )
        self.status_lbl.pack(side="left", fill="x", expand=True)
        self.progress = ttk.Progressbar(
            foot, style="Studio.Horizontal.TProgressbar", length=180, mode="determinate"
        )
        self.progress.pack(side="right", padx=(10, 0))

    # ══════════════════════════════════════════════════════════════════════
    #  Traces, Settings Sync & Profile CRUD
    # ══════════════════════════════════════════════════════════════════════
    def _bind_live_traces(self) -> None:
        for v in (
            self.prof_x_var,
            self.prof_y_var,
            self.align_x_var,
            self.align_y_var,
            self.align_page_mode,
            self.align_page_custom,
            self.img_size_family,
            self.img_fixed_paper,
            self.img_native_cap,
            self.img_fit_mode,
            self.img_margin_mm,
            self.img_auto_orient,
            self.img_default_dpi,
            self.img_use_meta_dpi,
            self.img_grayscale,
        ):
            v.trace_add("write", lambda *a: self._redraw_preview())

    def _on_settings_changed(self) -> None:
        try:
            self.after(0, self._refresh_profiles_ui)
        except Exception:
            pass

    def _refresh_profiles_ui(self) -> None:
        profs = get_settings().list_profiles()
        names = [p.name for p in profs]

        # Tab 1 Listbox
        if hasattr(self, "profile_listbox"):
            self.profile_listbox.delete(0, tk.END)
            for p in profs:
                tag = f"{p.name}   (X: {p.offset_x_mm:+.2f} mm, Y: {p.offset_y_mm:+.2f} mm)"
                self.profile_listbox.insert(tk.END, tag)

        # Tab 2 Combobox
        if hasattr(self, "align_profile_combo"):
            self.align_profile_combo["values"] = names
            if self.align_profile_var.get() not in names and names:
                self.align_profile_var.set(names[0])

    def _on_profile_list_select(self, _e=None) -> None:
        sel = self.profile_listbox.curselection()
        if not sel:
            return
        profs = get_settings().list_profiles()
        if 0 <= sel[0] < len(profs):
            p = profs[sel[0]]
            self.prof_name_var.set(p.name)
            self.prof_x_var.set(round(p.offset_x_mm, 2))
            self.prof_y_var.set(round(p.offset_y_mm, 2))
            self.prof_notes_var.set(p.notes)

    def _reset_profile_form(self) -> None:
        self.prof_name_var.set("Yeni Yazıcı Profili")
        self.prof_x_var.set(0.0)
        self.prof_y_var.set(0.0)
        self.prof_notes_var.set("")

    def _save_printer_profile(self) -> None:
        name = self.prof_name_var.get().strip()
        if not name:
            messagebox.showwarning("Eksik Bilgi", "Lütfen yazıcı profili için bir ad girin.")
            return
        try:
            ox = round(float(self.prof_x_var.get()), 2)
            oy = round(float(self.prof_y_var.get()), 2)
        except Exception:
            messagebox.showerror("Geçersiz Değer", "X ve Y kayma değerleri sayısal olmalıdır.")
            return

        prof = PrinterProfile(
            name=name,
            offset_x_mm=ox,
            offset_y_mm=oy,
            default_paper=self.cal_paper_var.get(),
            notes=self.prof_notes_var.get().strip(),
        )
        get_settings().upsert_profile(prof)
        self.align_profile_var.set(name)
        self.align_x_var.set(ox)
        self.align_y_var.set(oy)
        self._set_status(f"✓ Profil kaydedildi: {name} (X={ox:+.2f} mm, Y={oy:+.2f} mm)")

    def _delete_selected_profile(self) -> None:
        sel = self.profile_listbox.curselection()
        if not sel:
            return
        profs = get_settings().list_profiles()
        if not (0 <= sel[0] < len(profs)):
            return
        target = profs[sel[0]].name
        if target == DEFAULT_PROFILE_NAME:
            messagebox.showinfo("Bilgi", "Varsayılan (0, 0 mm) profili silinemez.")
            return
        if get_settings().delete_profile(target):
            self._set_status(f"Profil silindi: {target}")

    def _apply_profile_to_proxy(self) -> None:
        self._save_printer_profile()
        name = self.prof_name_var.get().strip()
        if self.app_shell and hasattr(self.app_shell, "handoff_profile_to_proxy"):
            self.app_shell.handoff_profile_to_proxy(name)
        elif self.app_shell:
            proxy = self.app_shell.open_module("proxy")
            if hasattr(proxy, "printer_profile_var"):
                proxy.printer_profile_var.set(name)
                if hasattr(proxy, "_on_printer_profile_selected"):
                    proxy._on_printer_profile_selected()

    def _on_align_profile_selected(self, _e=None) -> None:
        prof = get_settings().get_profile(self.align_profile_var.get())
        if prof:
            self.align_x_var.set(round(prof.offset_x_mm, 2))
            self.align_y_var.set(round(prof.offset_y_mm, 2))
            self._set_status(
                f"Profil uygulandı: {prof.name} (X={prof.offset_x_mm:+.2f}, Y={prof.offset_y_mm:+.2f} mm)"
            )

    def _toggle_align_custom_pages(self) -> None:
        if self.align_page_mode.get() == "custom":
            self.align_custom_frame.pack(fill="x")
        else:
            self.align_custom_frame.pack_forget()
        self._redraw_preview()

    def _toggle_ops_custom_pages(self) -> None:
        if self.ops_page_mode.get() == "custom":
            self.ops_custom_frame.pack(fill="x")
        else:
            self.ops_custom_frame.pack_forget()

    # ══════════════════════════════════════════════════════════════════════
    #  Active PDF Loading & Preview Rendering
    # ══════════════════════════════════════════════════════════════════════
    def _browse_active_pdf(self) -> None:
        init_dir = get_settings().get_last_dir("pdf_tools")
        path = filedialog.askopenfilename(
            title="PDF Dosyası Seçin",
            initialdir=init_dir or None,
            filetypes=[("PDF Dosyası", "*.pdf")],
        )
        if path:
            self._load_active_pdf(path)

    def _load_active_pdf(self, path: str, page_idx: int = 0) -> None:
        if not path or not os.path.isfile(path):
            return
        try:
            n_pages, sizes = get_pdf_page_info(path)
        except Exception as e:
            messagebox.showerror("PDF Hatası", f"PDF okunamadı:\n{e}")
            return

        get_settings().set_last_dir("pdf_tools", path)
        self.active_pdf_var.set(path)
        self._preview_pdf_path = path
        self._page_count = n_pages
        self._page_sizes = sizes
        self._preview_page_idx = max(0, min(n_pages - 1, page_idx))

        dim_txt = f"{sizes[0][0]:.1f} × {sizes[0][1]:.1f} mm" if sizes else ""
        self.align_pdf_info_lbl.config(
            text=f"✓ {os.path.basename(path)} — {n_pages} sayfa ({dim_txt})",
            fg=theme.SUCCESS_GREEN,
        )
        self._render_current_pdf_page()
        self._set_status(f"Yüklendi: {os.path.basename(path)} ({n_pages} sayfa)")

    def _goto_page(self, idx: int) -> None:
        if self.notebook.index("current") == 3:
            if not self._img_files:
                return
            clamped = max(0, min(len(self._img_files) - 1, idx))
            self._img_preview_idx = clamped
            self.img_pdf_listbox.selection_clear(0, tk.END)
            self.img_pdf_listbox.selection_set(clamped)
            self.img_pdf_listbox.see(clamped)
            self._redraw_preview()
            return
        if self._page_count <= 0 or not self._preview_pdf_path:
            return
        clamped = max(0, min(self._page_count - 1, idx))
        if clamped == self._preview_page_idx and self._preview_pil is not None:
            return
        self._preview_page_idx = clamped
        self._render_current_pdf_page()

    def _render_current_pdf_page(self) -> None:
        if not self._preview_pdf_path or not os.path.isfile(self._preview_pdf_path):
            self._preview_pil = None
            self._redraw_preview()
            return
        try:
            self._preview_pil = render_pdf_page(self._preview_pdf_path, self._preview_page_idx, dpi=140)
        except Exception:
            self._preview_pil = None
        self._redraw_preview()

    def _redraw_preview(self) -> None:
        cv = self.preview_canvas
        cv.delete("all")
        cw = max(200, cv.winfo_width())
        ch = max(200, cv.winfo_height())

        cur_tab = self.notebook.index("current")

        # Tab 4 (Images -> PDF): dedicated live sheet & image fit preview
        if cur_tab == 3:
            self._draw_image_to_pdf_preview(cv, cw, ch)
            return

        # If on Tab 1 and no PDF loaded yet, draw interactive live Duplex Calibration simulator!
        if self._preview_pil is None:
            self.page_nav_lbl.config(text=tr("Simülasyon") if cur_tab == 0 else "0 / 0")
            self.preview_title_lbl.config(text=tr("Duplex Kalibrasyon Simülatörü"))
            self.preview_dim_lbl.config(text=tr("Canlı X/Y Görselleştirme"))
            self._draw_calibration_simulator(cv, cw, ch)
            return

        # Render loaded PDF page centered with crisp drop shadow
        fname = os.path.basename(self._preview_pdf_path)
        self.preview_title_lbl.config(text=tr(f"Önizleme — {fname}"))
        self.page_nav_lbl.config(text=f"{self._preview_page_idx + 1} / {self._page_count}")
        if self._preview_page_idx < len(self._page_sizes):
            pw_mm, ph_mm = self._page_sizes[self._preview_page_idx]
            self.preview_dim_lbl.config(text=f"{pw_mm:.1f} × {ph_mm:.1f} mm")
        else:
            pw_mm, ph_mm = 210.0, 297.0

        pad = 28
        img_w, img_h = self._preview_pil.size
        scale = min((cw - 2 * pad) / max(1, img_w), (ch - 2 * pad) / max(1, img_h))
        disp_w = max(1, int(round(img_w * scale)))
        disp_h = max(1, int(round(img_h * scale)))
        resized = self._preview_pil.resize((disp_w, disp_h), Image.LANCZOS)
        self._preview_photo = ImageTk.PhotoImage(resized)

        x0 = (cw - disp_w) / 2.0
        y0 = (ch - disp_h) / 2.0

        # Subtle drop shadow + page image + crisp border
        cv.create_rectangle(x0 + 5, y0 + 5, x0 + disp_w + 5, y0 + disp_h + 5, fill="#08090C", outline="")
        cv.create_image(x0, y0, image=self._preview_photo, anchor="nw")
        cv.create_rectangle(x0, y0, x0 + disp_w, y0 + disp_h, outline=theme.BORDER_LIGHT, width=1)

        # On Tab 2 (BackAlign), draw live shift vector & ghost outline if current page is targeted
        if cur_tab == 1:
            target_pages = set(
                parse_page_selection(self.align_page_mode.get(), self.align_page_custom.get(), self._page_count)
            )
            is_targeted = self._preview_page_idx in target_pages
            try:
                ox = float(self.align_x_var.get())
                oy = float(self.align_y_var.get())
            except Exception:
                ox, oy = 0.0, 0.0

            badge_col = theme.ACCENT_BLUE if is_targeted else theme.FG_DIM
            badge_txt = (
                f"HEDEF SAYFA  •  Kayma: X {ox:+.2f} mm, Y {oy:+.2f} mm"
                if is_targeted
                else f"Bu sayfa sabit kalacak ({self.align_page_mode.get()})"
            )
            cv.create_rectangle(x0 + 8, y0 + 8, x0 + min(disp_w - 8, 330), y0 + 32, fill="#14161D", outline=badge_col)
            cv.create_text(
                x0 + 16,
                y0 + 20,
                text=badge_txt,
                fill=badge_col,
                font=theme.FONT_SMALL,
                anchor="w",
            )

            if is_targeted and (abs(ox) > 1e-3 or abs(oy) > 1e-3):
                px_per_mm_x = disp_w / max(1.0, pw_mm)
                px_per_mm_y = disp_h / max(1.0, ph_mm)
                dx_px = ox * px_per_mm_x
                dy_px = oy * px_per_mm_y

                # Dashed shifted content box
                cv.create_rectangle(
                    x0 + dx_px,
                    y0 + dy_px,
                    x0 + disp_w + dx_px,
                    y0 + disp_h + dy_px,
                    outline=theme.ACCENT_BLUE,
                    dash=(6, 4),
                    width=2,
                )

                # Magnified direction arrow at page center so even 0.5 mm shifts are unmistakable
                mx, my = x0 + disp_w / 2.0, y0 + disp_h / 2.0
                cv.create_oval(mx - 4, my - 4, mx + 4, my + 4, fill=theme.WARNING_AMBER, outline="")
                vis_scale = max(1.0, 12.0 / max(1.0, (dx_px**2 + dy_px**2) ** 0.5))
                ax = mx + dx_px * min(vis_scale, 8.0)
                ay = my + dy_px * min(vis_scale, 8.0)
                cv.create_line(mx, my, ax, ay, fill=theme.ACCENT_BLUE, width=3, arrow=tk.LAST)

    def _draw_calibration_simulator(self, cv: tk.Canvas, cw: int, ch: int) -> None:
        """Interactive live target diagram on Canvas showing how Front/Back mm offset works."""
        cx, cy = cw / 2.0, ch / 2.0
        radius = min(cw, ch) * 0.34
        px_per_mm = max(6.0, radius / 12.0)

        # Paper card backdrop
        card_r = radius + 46
        cv.create_rectangle(
            cx - card_r, cy - card_r, cx + card_r, cy + card_r,
            fill="#191B22", outline=theme.BORDER_LIGHT, width=1,
        )

        # Concentric 5mm & 10mm reference rings
        for mm in (5, 10):
            r = mm * px_per_mm
            cv.create_oval(cx - r, cy - r, cx + r, cy + r, outline="#2D3140", width=1, dash=(3, 3))

        # Black/light Front ruler axes (-10..+10 mm)
        span = 10 * px_per_mm
        cv.create_line(cx - span - 14, cy, cx + span + 14, cy, fill=theme.FG_PRIMARY, width=1.5)
        cv.create_line(cx, cy - span - 14, cx, cy + span + 14, fill=theme.FG_PRIMARY, width=1.5)

        for mm in range(-10, 11):
            if mm == 0:
                continue
            major = (mm % 5 == 0)
            tk_h = 8 if major else 4
            tx = cx + mm * px_per_mm
            ty = cy - mm * px_per_mm
            cv.create_line(tx, cy - tk_h, tx, cy + tk_h, fill=theme.FG_MUTED if not major else theme.FG_PRIMARY)
            cv.create_line(cx - tk_h, ty, cx + tk_h, ty, fill=theme.FG_MUTED if not major else theme.FG_PRIMARY)
            if major:
                cv.create_text(tx, cy + 16, text=f"{mm:+d}", fill=theme.FG_MUTED, font=theme.FONT_SMALL)
                cv.create_text(cx + 18, ty, text=f"{mm:+d}", fill=theme.FG_MUTED, font=theme.FONT_SMALL)

        cv.create_text(cx + span + 28, cy, text="+X", fill=theme.ACCENT_BLUE, font=theme.FONT_BOLD)
        cv.create_text(cx - span - 24, cy, text="-X", fill=theme.FG_MUTED, font=theme.FONT_BOLD)
        cv.create_text(cx, cy - span - 24, text="+Y", fill=theme.ACCENT_BLUE, font=theme.FONT_BOLD)
        cv.create_text(cx, cy + span + 24, text="-Y", fill=theme.FG_MUTED, font=theme.FONT_BOLD)

        # Live Red Back target position matching current (prof_x_var, prof_y_var)
        try:
            ox = float(self.prof_x_var.get())
            oy = float(self.prof_y_var.get())
        except Exception:
            ox, oy = 0.0, 0.0

        rx = cx + max(-11.0, min(11.0, ox)) * px_per_mm
        ry = cy - max(-11.0, min(11.0, oy)) * px_per_mm

        cv.create_line(rx - 18, ry, rx + 18, ry, fill="#FF4D6D", width=2.5)
        cv.create_line(rx, ry - 18, rx, ry + 18, fill="#FF4D6D", width=2.5)
        cv.create_oval(rx - 8, ry - 8, rx + 8, ry + 8, outline="#FF4D6D", width=2)
        cv.create_oval(rx - 2.5, ry - 2.5, rx + 2.5, ry + 2.5, fill="#FF4D6D", outline="")

        cv.create_text(
            cx,
            cy + card_r + 22,
            text=f"Kırmızı Arka Hedef Örneği: X = {ox:+.2f} mm, Y = {oy:+.2f} mm  •  Sol panelden Test PDF'i oluşturun",
            fill=theme.FG_MUTED,
            font=theme.FONT_SMALL,
        )

    # ══════════════════════════════════════════════════════════════════════
    #  Actions (Background-Threaded with Progress)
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

    def _generate_calibration_pdf(self) -> None:
        paper = self.cal_paper_var.get()
        init_dir = get_settings().get_last_dir("pdf_tools")
        out_path = filedialog.asksaveasfilename(
            title="Kalibrasyon Test PDF'ini Kaydet",
            initialdir=init_dir or None,
            initialfile=f"Duplex_Kalibrasyon_{paper.replace(' ', '_')}.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF Dosyası", "*.pdf")],
        )
        if not out_path:
            return
        try:
            generate_duplex_calibration_pdf(out_path, page_size_name=paper)
            get_settings().set_last_dir("pdf_tools", out_path)
            self._load_active_pdf(out_path, page_idx=0)
            self._set_status(f"✓ Kalibrasyon Test PDF'i oluşturuldu: {os.path.basename(out_path)}")
            messagebox.showinfo(
                "Kalibrasyon PDF'i Hazır",
                f"2 sayfalık test dosyası kaydedildi ve sağda önizlemeye yüklendi:\n{out_path}\n\n"
                "Yazdırırken 'Gerçek Boyut (%100)' ve 'Çift Yüzlü (Uzun Kenar)' seçmeyi unutmayın.",
            )
        except Exception as e:
            messagebox.showerror("Hata", f"Kalibrasyon PDF'i oluşturulamadı:\n{e}")

    def _run_backalign(self) -> None:
        if self._busy:
            return
        in_path = self.active_pdf_var.get().strip()
        if not in_path or not os.path.isfile(in_path):
            messagebox.showwarning("PDF Seçilmedi", "Lütfen önce hizalanacak bir PDF dosyası seçin.")
            return
        try:
            ox = float(self.align_x_var.get())
            oy = float(self.align_y_var.get())
        except Exception:
            messagebox.showerror("Geçersiz Değer", "X ve Y kayma değerleri sayısal olmalıdır.")
            return

        stem = os.path.splitext(os.path.basename(in_path))[0]
        out_path = filedialog.asksaveasfilename(
            title="Hizalanmış PDF'i Kaydet",
            initialdir=os.path.dirname(in_path),
            initialfile=f"{stem}_aligned.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF Dosyası", "*.pdf")],
        )
        if not out_path:
            return

        page_mode = self.align_page_mode.get()
        custom_expr = self.align_page_custom.get()

        self._busy = True
        self._set_status("PDF sayfaları kayıpsız kaydırılıyor...")
        self._set_progress(0, 1)

        def _worker():
            try:
                shifted, total = shift_pdf_pages(
                    in_path,
                    out_path,
                    offset_x_mm=ox,
                    offset_y_mm=oy,
                    page_mode=page_mode,
                    custom_expr=custom_expr,
                    on_progress=self._set_progress,
                )
                self.after(0, lambda: self._on_backalign_done(out_path, shifted, total, ox, oy))
            except Exception as e:
                self.after(0, lambda err=e: self._on_worker_error("Hizalama Hatası", err))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_backalign_done(self, out_path: str, shifted: int, total: int, ox: float, oy: float) -> None:
        self._busy = False
        self._set_status(
            f"✓ Hizalama tamamlandı: {shifted}/{total} sayfa kaydırıldı (X={ox:+.2f}, Y={oy:+.2f} mm)"
        )
        if messagebox.askyesno(
            "Hizalama Tamamlandı",
            f"{shifted} / {total} sayfa kayıpsız olarak kaydırıldı:\n{out_path}\n\n"
            "Kaydedilen PDF'i sağdaki önizlemede açmak ister misiniz?",
        ):
            self._load_active_pdf(out_path, page_idx=0)

    def _on_worker_error(self, title: str, err: Exception) -> None:
        self._busy = False
        self._set_progress(0, 1)
        self._set_status(f"HATA: {err}")
        messagebox.showerror(title, str(err))

    # ── Tab 3: Interleave ────────────────────────────────────────────────────
    def _pick_inter_front(self) -> None:
        p = filedialog.askopenfilename(title="Ön Yüzler PDF Seç", filetypes=[("PDF Dosyası", "*.pdf")])
        if p:
            self.inter_front_var.set(p)

    def _pick_inter_back(self) -> None:
        p = filedialog.askopenfilename(title="Arka Yüzler PDF Seç", filetypes=[("PDF Dosyası", "*.pdf")])
        if p:
            self.inter_back_var.set(p)

    def _run_interleave(self) -> None:
        if self._busy:
            return
        fp = self.inter_front_var.get().strip()
        bp = self.inter_back_var.get().strip()
        if not fp or not os.path.isfile(fp) or not bp or not os.path.isfile(bp):
            messagebox.showwarning("Eksik Dosya", "Lütfen hem Ön Yüz PDF hem Arka Yüz PDF seçin.")
            return

        out_path = filedialog.asksaveasfilename(
            title="Karıştırılmış Duplex PDF'i Kaydet",
            initialdir=os.path.dirname(fp),
            initialfile=f"{os.path.splitext(os.path.basename(fp))[0]}_duplex.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF Dosyası", "*.pdf")],
        )
        if not out_path:
            return

        rev = bool(self.inter_reverse_backs.get())
        rep = bool(self.inter_repeat_single.get())
        self._busy = True
        self._set_status("Ön ve arka PDF sayfaları karıştırılıyor...")

        def _worker():
            try:
                cnt = interleave_front_back_pdfs(
                    fp, bp, out_path, reverse_backs=rev, repeat_single_back=rep, on_progress=self._set_progress
                )
                self.after(0, lambda: self._on_generic_pdf_done("Ön + Arka Karıştırma Tamamlandı", out_path, cnt))
            except Exception as e:
                self.after(0, lambda err=e: self._on_worker_error("Karıştırma Hatası", err))

        threading.Thread(target=_worker, daemon=True).start()

    # ── Tab 3: Merge ─────────────────────────────────────────────────────────
    def _refresh_merge_listbox(self) -> None:
        self.merge_listbox.delete(0, tk.END)
        for i, p in enumerate(self._merge_files, 1):
            self.merge_listbox.insert(tk.END, f"{i}. {os.path.basename(p)}")

    def _merge_add(self) -> None:
        paths = filedialog.askopenfilenames(title="Birleştirilecek PDF'leri Seç", filetypes=[("PDF Dosyası", "*.pdf")])
        if not paths:
            return
        for p in paths:
            self._merge_files.append(p)
        self._refresh_merge_listbox()

    def _merge_move(self, delta: int) -> None:
        sel = self.merge_listbox.curselection()
        if not sel:
            return
        i = sel[0]
        j = i + delta
        if 0 <= j < len(self._merge_files):
            self._merge_files[i], self._merge_files[j] = self._merge_files[j], self._merge_files[i]
            self._refresh_merge_listbox()
            self.merge_listbox.selection_set(j)

    def _merge_remove(self) -> None:
        sel = self.merge_listbox.curselection()
        if not sel:
            return
        del self._merge_files[sel[0]]
        self._refresh_merge_listbox()

    def _merge_clear(self) -> None:
        self._merge_files.clear()
        self._refresh_merge_listbox()

    def _run_merge(self) -> None:
        if self._busy:
            return
        if len(self._merge_files) < 2:
            messagebox.showwarning("Yetersiz Dosya", "Birleştirmek için en az 2 PDF ekleyin.")
            return
        out_path = filedialog.asksaveasfilename(
            title="Birleştirilmiş PDF'i Kaydet",
            initialdir=os.path.dirname(self._merge_files[0]),
            initialfile="Birlestirilmis_PnP.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF Dosyası", "*.pdf")],
        )
        if not out_path:
            return

        files_snap = list(self._merge_files)
        self._busy = True
        self._set_status(f"{len(files_snap)} PDF birleştiriliyor...")

        def _worker():
            try:
                cnt = merge_pdfs(files_snap, out_path, on_progress=self._set_progress)
                self.after(0, lambda: self._on_generic_pdf_done("PDF Birleştirme Tamamlandı", out_path, cnt))
            except Exception as e:
                self.after(0, lambda err=e: self._on_worker_error("Birleştirme Hatası", err))

        threading.Thread(target=_worker, daemon=True).start()

    # ── Tab 3: Page Operations & Grayscale ───────────────────────────────────
    def _run_page_op(self, action: str) -> None:
        if self._busy:
            return
        in_path = self.active_pdf_var.get().strip()
        if not in_path or not os.path.isfile(in_path):
            messagebox.showwarning("PDF Seçilmedi", "Lütfen önce işlem yapılacak PDF dosyasını seçin.")
            return

        suffix_map = {
            "rotate": "_rotated",
            "reverse": "_reversed",
            "delete": "_trimmed",
            "extract": "_extracted",
            "grayscale": "_grayscale_playtest",
        }
        stem = os.path.splitext(os.path.basename(in_path))[0]
        out_path = filedialog.asksaveasfilename(
            title="Çıktı PDF'ini Kaydet",
            initialdir=os.path.dirname(in_path),
            initialfile=f"{stem}{suffix_map.get(action, '_out')}.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF Dosyası", "*.pdf")],
        )
        if not out_path:
            return

        page_mode = self.ops_page_mode.get()
        custom_expr = self.ops_page_custom.get()
        rot_deg = int(self.ops_rotate_deg.get())
        gray_dpi = int(self.ops_gray_dpi.get())

        self._busy = True
        self._set_status(f"İşlem uygulanıyor ({action})...")
        self._set_progress(0, 1)

        def _worker():
            try:
                cnt = transform_pdf_pages(
                    in_path,
                    out_path,
                    action=action,
                    page_mode=page_mode,
                    custom_expr=custom_expr,
                    rotation_deg=rot_deg,
                    grayscale_dpi=gray_dpi,
                    on_progress=self._set_progress,
                )
                self.after(0, lambda: self._on_generic_pdf_done("PDF İşlemi Tamamlandı", out_path, cnt))
            except Exception as e:
                self.after(0, lambda err=e: self._on_worker_error("PDF İşlem Hatası", err))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_generic_pdf_done(self, title: str, out_path: str, page_count: int) -> None:
        self._busy = False
        self._set_status(f"✓ {title}: {os.path.basename(out_path)} ({page_count} sayfa)")
        if messagebox.askyesno(
            title,
            f"Çıktı kaydedildi ({page_count} sayfa):\n{out_path}\n\n"
            "Kaydedilen PDF'i sağdaki önizlemede görmek ister misiniz?",
        ):
            self._load_active_pdf(out_path, page_idx=0)
            if self.notebook.index("current") == 3:
                self.notebook.select(1)

    # ══════════════════════════════════════════════════════════════════════
    #  Tab 4: Images -> Multi-Page PDF Handlers & Live Sheet Preview
    # ══════════════════════════════════════════════════════════════════════
    def _toggle_img_size_ui(self) -> None:
        if self.img_size_family.get() == "native":
            self.img_fixed_frame.pack_forget()
            self.img_native_frame.pack(fill="x", after=self.img_family_row)
        else:
            self.img_native_frame.pack_forget()
            self.img_fixed_frame.pack(fill="x", after=self.img_family_row)
        self._redraw_preview()

    def _get_img_pdf_config(self) -> ImageToPdfConfig:
        page_mode = (
            self.img_native_cap.get()
            if self.img_size_family.get() == "native"
            else self.img_fixed_paper.get()
        )
        try:
            margin = max(0.0, float(self.img_margin_mm.get()))
        except Exception:
            margin = 0.0
        try:
            def_dpi = int(self.img_default_dpi.get())
        except Exception:
            def_dpi = 300
        return ImageToPdfConfig(
            page_mode=page_mode,
            fit_mode=self.img_fit_mode.get(),
            margin_mm=margin,
            auto_orient=bool(self.img_auto_orient.get()),
            default_dpi=def_dpi,
            use_image_dpi=bool(self.img_use_meta_dpi.get()),
            compression=self.img_compression.get(),
            grayscale=bool(self.img_grayscale.get()),
        )

    def _refresh_img_listbox(self) -> None:
        self.img_pdf_listbox.delete(0, tk.END)
        for i, p in enumerate(self._img_files, 1):
            self.img_pdf_listbox.insert(tk.END, f"{i:02d}. {os.path.basename(p)}")
        n = len(self._img_files)
        self.img_count_lbl.config(
            text=f"{n} görsel sıraya alındı — önizlemek için tıklayın." if n else "0 görsel — görsel veya klasör ekleyin.",
            fg=theme.SUCCESS_GREEN if n else theme.FG_MUTED,
        )
        if n > 0:
            self._img_preview_idx = max(0, min(n - 1, self._img_preview_idx))
            self.img_pdf_listbox.selection_set(self._img_preview_idx)
        else:
            self._img_preview_idx = 0
            self._img_preview_pil = None
            self._img_preview_cache_path = ""
        self._redraw_preview()

    def _add_images_to_list(self, paths: list[str]) -> None:
        added = 0
        for p in paths:
            if p and os.path.isfile(p) and p.lower().endswith(_IMG_EXTS):
                self._img_files.append(p)
                added += 1
        if added:
            get_settings().set_last_dir("pdf_tools_img", paths[0])
            self._refresh_img_listbox()
            self._set_status(f"{added} görsel eklendi (toplam {len(self._img_files)} sayfa).")

    def _img_add_files(self) -> None:
        init_dir = get_settings().get_last_dir("pdf_tools_img")
        paths = filedialog.askopenfilenames(
            title="PDF'e Eklenecek Görselleri Seçin",
            initialdir=init_dir or None,
            filetypes=[("Görsel Dosyaları", "*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff")],
        )
        if paths:
            self._add_images_to_list(list(paths))

    def _img_add_folder(self) -> None:
        init_dir = get_settings().get_last_dir("pdf_tools_img")
        folder = filedialog.askdirectory(title="Görsel Klasörü Seçin", initialdir=init_dir or None)
        if not folder:
            return
        files = [
            os.path.join(folder, fn)
            for fn in sorted(os.listdir(folder), key=_nat_sort_key)
            if fn.lower().endswith(_IMG_EXTS) and os.path.isfile(os.path.join(folder, fn))
        ]
        if not files:
            messagebox.showinfo("Klasör Boş", "Seçilen klasörde desteklenen görsel bulunamadı.")
            return
        self._add_images_to_list(files)

    def _img_move(self, delta: int) -> None:
        sel = self.img_pdf_listbox.curselection()
        if not sel:
            return
        i = sel[0]
        j = i + delta
        if 0 <= j < len(self._img_files):
            self._img_files[i], self._img_files[j] = self._img_files[j], self._img_files[i]
            self._img_preview_idx = j
            self._refresh_img_listbox()

    def _img_natural_sort(self) -> None:
        if len(self._img_files) < 2:
            return
        self._img_files.sort(key=_nat_sort_key)
        self._img_preview_idx = 0
        self._refresh_img_listbox()
        self._set_status("Görseller doğal sayı sırasına göre sıralandı (1, 2, 10…).")

    def _img_reverse_list(self) -> None:
        if len(self._img_files) < 2:
            return
        self._img_files.reverse()
        self._img_preview_idx = 0
        self._refresh_img_listbox()

    def _img_remove(self) -> None:
        sel = self.img_pdf_listbox.curselection()
        if not sel:
            return
        del self._img_files[sel[0]]
        self._refresh_img_listbox()

    def _img_clear(self) -> None:
        self._img_files.clear()
        self._refresh_img_listbox()

    def _on_img_list_select(self, _e=None) -> None:
        sel = self.img_pdf_listbox.curselection()
        if sel:
            self._img_preview_idx = sel[0]
            self._redraw_preview()

    def _ensure_img_preview_loaded(self, path: str, cfg: ImageToPdfConfig) -> None:
        """Load & cache downscaled RGB preview + original px dimensions + DPI."""
        if path != self._img_preview_cache_path or self._img_preview_pil is None:
            with Image.open(path) as raw:
                dpi_xy = read_image_dpi(raw, cfg.default_dpi, cfg.use_image_dpi)
                im = ImageOps.exif_transpose(raw)
                orig_sz = im.size
                if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                    rgba = im.convert("RGBA")
                    bg = Image.new("RGB", rgba.size, (255, 255, 255))
                    bg.paste(rgba, mask=rgba.split()[3])
                    im = bg
                elif im.mode != "RGB":
                    im = im.convert("RGB")
                else:
                    im = im.copy()
                if max(im.size) > 1200:
                    im.thumbnail((1200, 1200), Image.LANCZOS)
            self._img_preview_cache_path = path
            self._img_preview_pil = im
            self._img_preview_orig_size = orig_sz
            self._img_preview_dpi = dpi_xy
        else:
            # Refresh effective DPI whenever user toggles default_dpi / use_image_dpi
            try:
                with Image.open(path) as raw:
                    self._img_preview_dpi = read_image_dpi(raw, cfg.default_dpi, cfg.use_image_dpi)
            except Exception:
                pass

    def _draw_image_to_pdf_preview(self, cv: tk.Canvas, cw: int, ch: int) -> None:
        if not self._img_files:
            self.preview_title_lbl.config(text=tr("Görseller → PDF Önizleme"))
            self.preview_dim_lbl.config(text=tr("A4 • A5 • Kendi Boyutu (Maks A4)"))
            self.page_nav_lbl.config(text="0 / 0")
            cv.create_text(
                cw / 2.0,
                ch / 2.0 - 12,
                text=tr("Henüz görsel eklenmedi"),
                fill=theme.FG_PRIMARY,
                font=theme.FONT_H2,
            )
            cv.create_text(
                cw / 2.0,
                ch / 2.0 + 16,
                text=tr("Sol panelden görsel/klasör ekleyin veya dosyaları doğrudan pencereye sürükleyin."),
                fill=theme.FG_MUTED,
                font=theme.FONT_SMALL,
            )
            return

        idx = max(0, min(len(self._img_files) - 1, self._img_preview_idx))
        path = self._img_files[idx]
        cfg = self._get_img_pdf_config()

        try:
            self._ensure_img_preview_loaded(path, cfg)
        except Exception as e:
            cv.create_text(cw / 2.0, ch / 2.0, text=f"Görsel okunamadı: {e}", fill=theme.DANGER_TEXT, font=theme.FONT_UI)
            return

        assert self._img_preview_pil is not None
        orig_w, orig_h = self._img_preview_orig_size
        pw, ph, dx, dy, dw, dh, was_capped = compute_image_page_layout(orig_w, orig_h, self._img_preview_dpi, cfg)

        self.preview_title_lbl.config(text=tr(f"Sayfa {idx + 1}: {os.path.basename(path)}"))
        self.page_nav_lbl.config(text=f"{idx + 1} / {len(self._img_files)}")
        cap_tag = " • A4 sınırlı" if was_capped else ""
        self.preview_dim_lbl.config(text=tr(f"Sayfa: {pw:.1f} × {ph:.1f} mm{cap_tag}"))

        # Draw crisp white paper proportional to (pw, ph) mm
        pad = 36
        mm_scale = min((cw - 2 * pad) / max(1.0, pw), (ch - 2 * pad - 24) / max(1.0, ph))
        sheet_w = max(12.0, pw * mm_scale)
        sheet_h = max(12.0, ph * mm_scale)
        sx0 = (cw - sheet_w) / 2.0
        sy0 = (ch - sheet_h - 18) / 2.0

        # Shadow + white page
        cv.create_rectangle(sx0 + 6, sy0 + 6, sx0 + sheet_w + 6, sy0 + sheet_h + 6, fill="#08090C", outline="")
        cv.create_rectangle(sx0, sy0, sx0 + sheet_w, sy0 + sheet_h, fill="#FFFFFF", outline=theme.BORDER_LIGHT, width=1)

        # Render image inside exact (dx, dy, dw, dh) rect
        ix0 = sx0 + dx * mm_scale
        iy0 = sy0 + dy * mm_scale
        iw_px = max(1, int(round(dw * mm_scale)))
        ih_px = max(1, int(round(dh * mm_scale)))

        vis = self._img_preview_pil
        if not cfg.page_mode.startswith("Kendi Boyutu") and cfg.fit_mode == "cover":
            # Crop preview proportionally to cover rect
            vw, vh = vis.size
            t_ar = dw / max(1e-6, dh)
            c_ar = vw / max(1e-6, vh)
            if abs(c_ar - t_ar) > 1e-3:
                if c_ar > t_ar:
                    nw = max(1, int(round(vh * t_ar)))
                    lf = (vw - nw) // 2
                    vis = vis.crop((lf, 0, lf + nw, vh))
                else:
                    nh = max(1, int(round(vw / t_ar)))
                    tp = (vh - nh) // 2
                    vis = vis.crop((0, tp, vw, tp + nh))
        if cfg.grayscale:
            vis = ImageOps.grayscale(vis).convert("RGB")

        resized = vis.resize((iw_px, ih_px), Image.LANCZOS)
        self._preview_photo = ImageTk.PhotoImage(resized)
        cv.create_image(ix0, iy0, image=self._preview_photo, anchor="nw")

        # Subtle cyan margin guide if margin > 0
        if cfg.margin_mm > 0.05:
            m_px = cfg.margin_mm * mm_scale
            cv.create_rectangle(
                sx0 + m_px,
                sy0 + m_px,
                sx0 + sheet_w - m_px,
                sy0 + sheet_h - m_px,
                outline=theme.ACCENT_BLUE,
                dash=(4, 3),
                width=1,
            )

        # Bottom physical dimension caption
        dpi_avg = int(round((self._img_preview_dpi[0] + self._img_preview_dpi[1]) / 2.0))
        cv.create_text(
            cw / 2.0,
            sy0 + sheet_h + 18,
            text=f"Kaynak: {orig_w}×{orig_h} px ({dpi_avg} DPI)  •  Görsel baskı alanı: {dw:.1f} × {dh:.1f} mm  •  Kağıt: {pw:.1f} × {ph:.1f} mm",
            fill=theme.FG_MUTED,
            font=theme.FONT_SMALL,
        )

    def _run_images_to_pdf(self) -> None:
        if self._busy:
            return
        if not self._img_files:
            messagebox.showwarning("Görsel Yok", "Lütfen PDF'e dönüştürmek için en az 1 görsel ekleyin.")
            return

        init_dir = os.path.dirname(self._img_files[0])
        out_path = filedialog.asksaveasfilename(
            title="Görsellerden Oluşturulan PDF'i Kaydet",
            initialdir=init_dir or None,
            initialfile="Gorseller_Birlesik.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF Dosyası", "*.pdf")],
        )
        if not out_path:
            return

        files_snap = list(self._img_files)
        cfg_snap = self._get_img_pdf_config()

        self._busy = True
        self._set_status(f"{len(files_snap)} görsel PDF'e dönüştürülüyor...")
        self._set_progress(0, len(files_snap))

        def _worker():
            try:
                cnt, _dims = images_to_pdf(files_snap, out_path, cfg=cfg_snap, on_progress=self._set_progress)
                self.after(0, lambda: self._on_generic_pdf_done("Görseller → PDF Tamamlandı", out_path, cnt))
            except Exception as e:
                self.after(0, lambda err=e: self._on_worker_error("PDF Oluşturma Hatası", err))

        threading.Thread(target=_worker, daemon=True).start()
