"""Module 5: Rulebook Booklet Maker view (Saddle-Stitch A5 / A6 / A7).

Features:
- Lossless vector PDF saddle-stitch imposition via engine/booklet_engine.py
- Live sheet-by-sheet Front & Back preview rendering actual PDF page thumbnails
- Interactive demo layout when no PDF is loaded yet (updates live on A5/A6/A7 switch)
- Creep compensation, outer margin, spine gutter, back-cover padding preservation
- Duplex flip orientation (Short-Edge / Long-Edge) & live Printer Profile calibration sync
- Native drag-and-drop PDF loading
"""

from __future__ import annotations

import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from PIL import Image, ImageTk

from core import theme
from core.i18n import tr
from core.settings import DEFAULT_PROFILE_NAME, get_settings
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
from engine.booklet_engine import (
    BOOKLET_FORMATS,
    BookletConfig,
    BookletPlan,
    BookletSheetSide,
    build_booklet_plan,
    export_booklet_pdf,
)
from engine.pdf_extractor import get_pdf_page_info, render_pdf_page


class BookletMakerView(tk.Frame):
    """Interactive Saddle-Stitch Rulebook Booklet Maker (A5 2-up, A6 4-up, A7 8-up)."""

    def __init__(self, parent: tk.Misc, app_shell=None):
        super().__init__(parent, bg=theme.BG_MAIN)
        self.app_shell = app_shell

        # ── Source PDF State ─────────────────────────────────────────────────
        self.pdf_path_var = tk.StringVar(value="")
        self._src_page_count: int = 0
        self._src_thumbs: dict[int, Image.Image] = {}   # 0-based page_idx -> downscaled PIL RGB
        self._canvas_photos: list[ImageTk.PhotoImage] = []
        self._active_sheet_idx: int = 0                 # 0-based physical sheet index
        self._busy: bool = False

        # ── Booklet Settings ─────────────────────────────────────────────────
        self.fmt_var = tk.StringVar(value="A5")
        self.paper_var = tk.StringVar(value="A4")
        self.flip_var = tk.StringVar(value="short_edge")
        self.keep_back_var = tk.BooleanVar(value=True)
        self.dup_nup_var = tk.BooleanVar(value=False)
        self.guides_var = tk.BooleanVar(value=True)
        self.creep_var = tk.DoubleVar(value=0.0)
        self.margin_var = tk.DoubleVar(value=4.0)
        self.gutter_var = tk.DoubleVar(value=0.0)

        self.printer_profile_var = tk.StringVar(value=DEFAULT_PROFILE_NAME)
        self.back_off_x_var = tk.DoubleVar(value=0.0)
        self.back_off_y_var = tk.DoubleVar(value=0.0)

        self._plan: Optional[BookletPlan] = None
        self._redraw_after: Optional[str] = None

        self._setup_ui()
        self._bind_traces()
        self._refresh_printer_profiles()
        get_settings().subscribe(self._on_settings_changed)
        self._rebuild_plan_and_preview()

    # ══════════════════════════════════════════════════════════════════════
    #  Lifecycle & External Hooks
    # ══════════════════════════════════════════════════════════════════════
    def on_show(self) -> None:
        self._refresh_printer_profiles()
        self.after(30, self._redraw_canvas)

    def handle_file_drop(self, paths: list[str]) -> None:
        for p in paths:
            if p.lower().endswith(".pdf") and os.path.isfile(p):
                self._load_pdf(p)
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
            if w == self.preview_canvas:
                if self._plan and self._plan.physical_sheets > 1:
                    delta = -1 if event.delta > 0 else 1
                    self._goto_sheet(self._active_sheet_idx + delta)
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
                ("pages", "kaynak → kitapçık", "8 → 8 s."),
                ("sheets", "yaprak (çift yüz)", "2 yaprak"),
                ("size", "sayfa ölçüsü", "148×210 mm"),
            ]
        ):
            col = i * 2
            stats.grid_columnconfigure(col, weight=1, uniform="bkstat")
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
            "Kitapçık PDF Oluştur (Kayıpsız Vektör)",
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
            text="Hazır — Kural kitapçığı PDF'ini seçin veya pencereye sürükleyin.",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            anchor="w",
        )
        self.status_lbl.pack(fill="x")

        # Scrollable Middle Controls
        scroll_outer, self.ctrl_canvas, ctrl = make_scrollable_frame(self.left_frame, bg=theme.BG_PANEL, padx=10, pady=10)
        scroll_outer.pack(side="top", fill="both", expand=True)

        # Card 1: Source PDF
        sec_src = make_card_section(ctrl, "Kaynak Kural Kitapçığı PDF'i", hint="Sürükle-bırak destekli")
        r_pdf = tk.Frame(sec_src, bg=theme.BG_SURFACE)
        r_pdf.pack(fill="x")
        ent = tk.Entry(r_pdf, textvariable=self.pdf_path_var, font=theme.FONT_UI)
        style_entry(ent)
        ent.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 6))
        make_btn(r_pdf, "PDF Seç…", self._browse_pdf, kind="primary", pady=5, padx=12).pack(side="left")

        self.src_info_lbl = tk.Label(
            sec_src,
            text="Önizleme şu an 8 sayfalık örnek şablonu gösteriyor.",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            anchor="w",
        )
        self.src_info_lbl.pack(fill="x", pady=(6, 0))

        # Card 2: Booklet Format & Duplex Setup
        sec_fmt = make_card_section(ctrl, "Kitapçık Boyutu & Zımba Düzeni", hint="Saddle-Stitch")
        make_field_label(sec_fmt, "Kitapçık formatı", pady=(0, 4))
        Segmented(
            sec_fmt,
            [("A5 (2-up)", "A5"), ("A6 Cep (4-up)", "A6"), ("A7 Mini (8-up)", "A7")],
            self.fmt_var,
        ).pack(fill="x", pady=(0, 8))

        make_field_label(sec_fmt, "Yazıcı kağıdı", pady=(0, 4))
        Segmented(
            sec_fmt,
            [("A4", "A4"), ("Letter", "Letter"), ("A3", "A3")],
            self.paper_var,
        ).pack(fill="x", pady=(0, 8))

        make_field_label(sec_fmt, "Yazıcı çift yüz çevirme yönü", pady=(0, 4))
        Segmented(
            sec_fmt,
            [("Kısa Kenar (Standart)", "short_edge"), ("Uzun Kenar (Oto 180°)", "long_edge")],
            self.flip_var,
        ).pack(fill="x", pady=(0, 6))

        self.flip_hint_lbl = tk.Label(
            sec_fmt,
            text="",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            wraplength=400,
            justify="left",
            anchor="w",
        )
        self.flip_hint_lbl.pack(fill="x", pady=(0, 6))

        for lbl, var in (
            ("Arka kapağı son sayfada tut (boşları içine koy)", self.keep_back_var),
            ("Orta katlama ve kesim kılavuz çizgilerini çiz", self.guides_var),
            ("A6 / A7'de her dilimde aynı kopyayı çoğalt (2× / 4×)", self.dup_nup_var),
        ):
            r = make_row(sec_fmt, lbl, pady=3)
            Switch(r, var).pack(side="right")

        # Card 3: Margins, Creep & Printer Profile
        sec_tune = make_card_section(ctrl, "İnce Ayar, Creep & Yazıcı Profili")
        r_cr = make_row(sec_tune, "Creep telafisi — iç yaprak kayması (mm)", pady=3)
        number_stepper(r_cr, self.creep_var, 0.25, 0.0, 6.0, width=6).pack(side="right")

        r_mg = make_row(sec_tune, "Dış kenar boşluğu (mm)", pady=3)
        number_stepper(r_mg, self.margin_var, 0.5, 0.0, 20.0, width=6).pack(side="right")

        r_gt = make_row(sec_tune, "Orta sırt boşluğu / Gutter (mm)", pady=3)
        number_stepper(r_gt, self.gutter_var, 0.5, 0.0, 12.0, width=6).pack(side="right")

        make_field_label(sec_tune, "Duplex yazıcı kalibrasyon profili", pady=(8, 4))
        pr_row = tk.Frame(sec_tune, bg=theme.BG_SURFACE)
        pr_row.pack(fill="x", pady=(0, 6))
        self.profile_combo = ttk.Combobox(pr_row, textvariable=self.printer_profile_var, state="readonly")
        self.profile_combo.pack(side="left", fill="x", expand=True)
        self.profile_combo.bind("<<ComboboxSelected>>", self._on_profile_selected)
        if self.app_shell:
            make_btn(
                pr_row,
                "Kalibre Et →",
                lambda: self.app_shell.open_module("pdf_tools"),
                kind="ghost",
                font=theme.FONT_SMALL,
                pady=4,
                padx=8,
            ).pack(side="left", padx=(6, 0))

        g_off = tk.Frame(sec_tune, bg=theme.BG_SURFACE)
        g_off.pack(fill="x")
        g_off.grid_columnconfigure(0, weight=1)
        g_off.grid_columnconfigure(1, weight=1)
        fx = tk.Frame(g_off, bg=theme.BG_SURFACE)
        fx.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        make_field_label(fx, "Arka X ofset (mm)", pady=(0, 2))
        number_stepper(fx, self.back_off_x_var, 0.1, -15.0, 15.0, width=6).pack(fill="x")
        fy = tk.Frame(g_off, bg=theme.BG_SURFACE)
        fy.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        make_field_label(fy, "Arka Y ofset (mm)", pady=(0, 2))
        number_stepper(fy, self.back_off_y_var, 0.1, -15.0, 15.0, width=6).pack(fill="x")

        # ── Right Sheet-by-Sheet Workbench ───────────────────────────────────
        self.right_frame = tk.Frame(
            self.paned,
            bg=theme.BG_PANEL,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
        )
        self.paned.add(self.right_frame, minsize=500)

        tb = tk.Frame(self.right_frame, bg=theme.BG_PANEL, padx=14, pady=10)
        tb.pack(fill="x")

        self.sheet_title_lbl = tk.Label(
            tb,
            text="Yaprak 1 / 2 — Ön & Arka Dizilim",
            font=theme.FONT_H2,
            bg=theme.BG_PANEL,
            fg=theme.FG_PRIMARY,
        )
        self.sheet_title_lbl.pack(side="left")

        self.sheet_badge_lbl = tk.Label(
            tb,
            text="A5 (2-up)",
            font=theme.FONT_SMALL,
            bg=theme.BTN_SECONDARY,
            fg=theme.ACCENT_BLUE,
            padx=8,
            pady=2,
        )
        self.sheet_badge_lbl.pack(side="left", padx=10)

        nav = tk.Frame(tb, bg=theme.BG_PANEL)
        nav.pack(side="right")
        make_btn(nav, "◀ Önceki Yaprak", lambda: self._goto_sheet(self._active_sheet_idx - 1), pady=4, padx=10).pack(
            side="left"
        )
        self.sheet_nav_lbl = tk.Label(
            nav, text="1 / 2", font=theme.FONT_MONO_SM, bg=theme.BG_PANEL, fg=theme.FG_PRIMARY, width=8
        )
        self.sheet_nav_lbl.pack(side="left", padx=4)
        make_btn(nav, "Sonraki Yaprak ▶", lambda: self._goto_sheet(self._active_sheet_idx + 1), pady=4, padx=10).pack(
            side="left"
        )

        tk.Frame(self.right_frame, bg=theme.BORDER_COLOR, height=1).pack(fill="x")

        self.preview_canvas = tk.Canvas(self.right_frame, bg=theme.BG_CANVAS, highlightthickness=0, bd=0)
        self.preview_canvas.pack(fill="both", expand=True)
        self.preview_canvas.bind("<Configure>", lambda _e: self._schedule_redraw())

        # Legend footer
        tk.Frame(self.right_frame, bg=theme.BORDER_COLOR, height=1).pack(fill="x")
        leg = tk.Frame(self.right_frame, bg=theme.BG_SURFACE, padx=14, pady=7)
        leg.pack(fill="x")
        for txt, col in (
            ("┅┅ Katlama (Zımba Sırtı)", theme.ACCENT_BLUE),
            ("─── Kesim Çizgisi (A6/A7)", theme.DANGER_TEXT),
            ("Üstte: Ön Yüz   •   Altta: Arka Yüz", theme.FG_MUTED),
        ):
            tk.Label(leg, text=txt, font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=col).pack(side="left", padx=(0, 16))

    # ══════════════════════════════════════════════════════════════════════
    #  Config, Traces & Profile Sync
    # ══════════════════════════════════════════════════════════════════════
    def _bind_traces(self) -> None:
        for v in (
            self.fmt_var,
            self.paper_var,
            self.flip_var,
            self.keep_back_var,
            self.dup_nup_var,
            self.guides_var,
            self.creep_var,
            self.margin_var,
            self.gutter_var,
        ):
            v.trace_add("write", lambda *a: self._rebuild_plan_and_preview())

    def _on_settings_changed(self) -> None:
        try:
            self.after(0, self._refresh_printer_profiles)
        except Exception:
            pass

    def _refresh_printer_profiles(self) -> None:
        if not hasattr(self, "profile_combo"):
            return
        names = [p.name for p in get_settings().list_profiles()]
        self.profile_combo["values"] = names
        if self.printer_profile_var.get() not in names and names:
            self.printer_profile_var.set(names[0])

    def _on_profile_selected(self, _e=None) -> None:
        prof = get_settings().get_profile(self.printer_profile_var.get())
        if prof:
            self.back_off_x_var.set(round(prof.offset_x_mm, 2))
            self.back_off_y_var.set(round(prof.offset_y_mm, 2))
            self._set_status(f"Yazıcı profili uygulandı: {prof.name}")

    def _build_config(self) -> BookletConfig:
        def _flt(var: tk.DoubleVar, default: float = 0.0) -> float:
            try:
                return float(var.get())
            except Exception:
                return default

        return BookletConfig(
            booklet_format=self.fmt_var.get(),
            paper_name=self.paper_var.get(),
            duplex_flip=self.flip_var.get(),
            keep_back_cover_last=bool(self.keep_back_var.get()),
            creep_mm=max(0.0, _flt(self.creep_var, 0.0)),
            outer_margin_mm=max(0.0, _flt(self.margin_var, 4.0)),
            inner_gutter_mm=max(0.0, _flt(self.gutter_var, 0.0)),
            draw_guides=bool(self.guides_var.get()),
            back_offset_x_mm=_flt(self.back_off_x_var, 0.0),
            back_offset_y_mm=_flt(self.back_off_y_var, 0.0),
            duplicate_on_n_up=bool(self.dup_nup_var.get()),
        )

    # ══════════════════════════════════════════════════════════════════════
    #  PDF Loading & Background Thumbnail Pre-Cache
    # ══════════════════════════════════════════════════════════════════════
    def _browse_pdf(self) -> None:
        init_dir = get_settings().get_last_dir("booklet")
        path = filedialog.askopenfilename(
            title="Kural Kitapçığı PDF Dosyasını Seçin",
            initialdir=init_dir or None,
            filetypes=[("PDF Dosyası", "*.pdf")],
        )
        if path:
            self._load_pdf(path)

    def _load_pdf(self, path: str) -> None:
        if not path or not os.path.isfile(path):
            return
        try:
            n_pages, sizes = get_pdf_page_info(path)
        except Exception as e:
            messagebox.showerror("PDF Hatası", f"PDF açılamadı:\n{e}")
            return
        if n_pages == 0:
            messagebox.showwarning("Boş PDF", "Seçilen PDF dosyasında sayfa yok.")
            return

        get_settings().set_last_dir("booklet", path)
        self.pdf_path_var.set(path)
        self._src_page_count = n_pages
        self._src_thumbs.clear()
        self._active_sheet_idx = 0

        dim_s = f"{sizes[0][0]:.0f}×{sizes[0][1]:.0f} mm" if sizes else ""
        self.src_info_lbl.config(
            text=f"✓ {os.path.basename(path)} — {n_pages} sayfa ({dim_s})",
            fg=theme.SUCCESS_GREEN,
        )
        self._rebuild_plan_and_preview()
        self._set_status(f"Yüklendi: {os.path.basename(path)} ({n_pages} sayfa). Önizleme hazırlanıyor…")
        self._render_active_sheet_thumbs_async(path)

    def _render_active_sheet_thumbs_async(self, pdf_path: str) -> None:
        """Render only the source pages visible on the currently selected physical sheet in a worker thread."""
        if not self._plan or not pdf_path or not os.path.isfile(pdf_path):
            return
        s_idx = max(0, min(self._plan.physical_sheets - 1, self._active_sheet_idx))
        front_side = self._plan.sides[s_idx * 2]
        back_side = self._plan.sides[s_idx * 2 + 1]
        needed = sorted(
            {
                sl.src_page_idx
                for sl in (front_side.slots + back_side.slots)
                if sl.src_page_idx is not None and sl.src_page_idx not in self._src_thumbs
            }
        )
        if not needed:
            return

        def _worker():
            loaded: dict[int, Image.Image] = {}
            for p_idx in needed:
                try:
                    im = render_pdf_page(pdf_path, p_idx, dpi=84)
                    if max(im.size) > 480:
                        im.thumbnail((480, 480), Image.LANCZOS)
                    loaded[p_idx] = im
                except Exception:
                    continue
            try:
                self.after(0, lambda: self._on_thumbs_ready(pdf_path, loaded))
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_thumbs_ready(self, pdf_path: str, loaded: dict[int, Image.Image]) -> None:
        if pdf_path != self.pdf_path_var.get():
            return
        self._src_thumbs.update(loaded)
        self._redraw_canvas()
        self._set_status(f"Hazır — {os.path.basename(pdf_path)} ({self._src_page_count} sayfa)")

    # ══════════════════════════════════════════════════════════════════════
    #  Plan & Live Sheet Canvas Renderer
    # ══════════════════════════════════════════════════════════════════════
    def _rebuild_plan_and_preview(self) -> None:
        cfg = self._build_config()
        n = self._src_page_count if self._src_page_count > 0 else 8
        self._plan = build_booklet_plan(n, cfg)
        self._active_sheet_idx = max(0, min(self._plan.physical_sheets - 1, self._active_sheet_idx))

        # Update KPI strip
        pad_note = f"{n} → {self._plan.padded_pages} s." if self._plan.blank_pages else f"{n} sayfa"
        self.stat_vals["pages"].config(text=tr(pad_note))
        self.stat_vals["sheets"].config(text=tr(f"{self._plan.physical_sheets} yaprak"))
        self.stat_vals["size"].config(text=f"{self._plan.page_w_mm:.0f}×{self._plan.page_h_mm:.0f} mm")

        # Update duplex hint
        fmt_lbl = BOOKLET_FORMATS[cfg.booklet_format][0]
        self.sheet_badge_lbl.config(text=tr(fmt_lbl))
        back_rot = self._plan.sides[1].rotate_180 if len(self._plan.sides) > 1 else False
        if back_rot:
            self.flip_hint_lbl.config(
                text=tr("↻ Arka yüzler otomatik 180° döndürülecek — yazıcıyı seçtiğiniz çevirme yönünde bırakın."),
                fg=theme.WARNING_AMBER,
            )
        else:
            self.flip_hint_lbl.config(
                text=tr("✓ Ön ve arka yüzler dik basılır — yazıcıda seçtiğiniz çevirme yönüyle tam hizalanır."),
                fg=theme.SUCCESS_GREEN,
            )

        self._redraw_canvas()
        if self._src_page_count > 0:
            self._render_active_sheet_thumbs_async(self.pdf_path_var.get())

    def _goto_sheet(self, idx: int) -> None:
        if not self._plan:
            return
        clamped = max(0, min(self._plan.physical_sheets - 1, idx))
        if clamped == self._active_sheet_idx:
            return
        self._active_sheet_idx = clamped
        self._redraw_canvas()
        if self._src_page_count > 0:
            self._render_active_sheet_thumbs_async(self.pdf_path_var.get())

    def _schedule_redraw(self) -> None:
        if self._redraw_after:
            try:
                self.after_cancel(self._redraw_after)
            except Exception:
                pass
        self._redraw_after = self.after(30, self._redraw_canvas)

    def _redraw_canvas(self) -> None:
        self._redraw_after = None
        cv = self.preview_canvas
        cv.delete("all")
        self._canvas_photos.clear()
        if not self._plan:
            return

        cw = max(300, cv.winfo_width())
        ch = max(300, cv.winfo_height())

        s_idx = max(0, min(self._plan.physical_sheets - 1, self._active_sheet_idx))
        front = self._plan.sides[s_idx * 2]
        back = self._plan.sides[s_idx * 2 + 1]

        demo_tag = " (Örnek 8 Sayfa)" if self._src_page_count == 0 else ""
        self.sheet_title_lbl.config(text=tr(f"Yaprak {s_idx + 1} / {self._plan.physical_sheets}{demo_tag}"))
        self.sheet_nav_lbl.config(text=f"{s_idx + 1} / {self._plan.physical_sheets}")

        # Draw Front on top half and Back on bottom half (or side-by-side if portrait sheet fits wider)
        gap_y = 32
        pad_x, pad_y = 26, 28
        sw_mm, sh_mm = front.sheet_w_mm, front.sheet_h_mm

        if sw_mm < sh_mm and cw > ch * 1.15:
            # Portrait sheet (A6 4-up) fits MUCH larger side-by-side!
            avail_w = (cw - 2 * pad_x - 32) / 2.0
            avail_h = ch - 2 * pad_y - 24
            scale = min(avail_w / sw_mm, avail_h / sh_mm)
            dw, dh = sw_mm * scale, sh_mm * scale
            total_w = dw * 2 + 32
            x_left = (cw - total_w) / 2.0
            y_top = (ch - dh) / 2.0 + 8
            self._draw_sheet_side(cv, front, x_left, y_top, scale, "ÖN YÜZ (FRONT)")
            self._draw_sheet_side(cv, back, x_left + dw + 32, y_top, scale, "ARKA YÜZ (BACK)")
        else:
            # Landscape sheet (A5 2-up, A7 8-up) stacks cleanly Front above Back!
            avail_w = cw - 2 * pad_x
            avail_h = (ch - 2 * pad_y - gap_y - 28) / 2.0
            scale = min(avail_w / sw_mm, avail_h / sh_mm)
            dw, dh = sw_mm * scale, sh_mm * scale
            x0 = (cw - dw) / 2.0
            total_h = dh * 2 + gap_y + 18
            y0 = max(24.0, (ch - total_h) / 2.0 + 14)
            self._draw_sheet_side(cv, front, x0, y0, scale, "ÖN YÜZ (FRONT)")
            self._draw_sheet_side(cv, back, x0, y0 + dh + gap_y + 14, scale, "ARKA YÜZ (BACK)")

    def _draw_sheet_side(
        self, cv: tk.Canvas, side: BookletSheetSide, x0: float, y0: float, scale: float, header: str
    ) -> None:
        dw = side.sheet_w_mm * scale
        dh = side.sheet_h_mm * scale

        # Header label above sheet
        rot_tag = "  •  ↻ 180° çevrilmiş" if side.rotate_180 else ""
        cv.create_text(
            x0,
            y0 - 11,
            text=f"{header}  ({side.sheet_w_mm:.0f}×{side.sheet_h_mm:.0f} mm){rot_tag}",
            fill=theme.WARNING_AMBER if side.rotate_180 else theme.FG_PRIMARY,
            font=theme.FONT_BOLD,
            anchor="w",
        )

        # Paper shadow + crisp white sheet
        cv.create_rectangle(x0 + 4, y0 + 4, x0 + dw + 4, y0 + dh + 4, fill="#08090C", outline="")
        cv.create_rectangle(x0, y0, x0 + dw, y0 + dh, fill="#F7F8FA", outline=theme.BORDER_LIGHT, width=1)

        src_total = self._src_page_count if self._src_page_count > 0 else 8
        show_guides = bool(self.guides_var.get())

        for slot in side.slots:
            # If sheet is rotated 180°, transform visual slot coordinates around sheet center
            if side.rotate_180:
                sx_mm = side.sheet_w_mm - (slot.x_mm + slot.w_mm)
                sy_mm = side.sheet_h_mm - (slot.y_mm + slot.h_mm)
            else:
                sx_mm = slot.x_mm
                sy_mm = slot.y_mm

            px0 = x0 + sx_mm * scale
            py0 = y0 + sy_mm * scale
            pw = max(2.0, slot.w_mm * scale)
            ph = max(2.0, slot.h_mm * scale)

            if slot.src_page_idx is None:
                # Blank padding page
                cv.create_rectangle(px0, py0, px0 + pw, py0 + ph, fill="#E8EAEF", outline="#C5C9D4", dash=(3, 3))
                cv.create_text(
                    px0 + pw / 2.0,
                    py0 + ph / 2.0,
                    text="BOŞ SAYFA",
                    fill="#7A8094",
                    font=theme.FONT_SMALL,
                )
                continue

            thumb = self._src_thumbs.get(slot.src_page_idx)
            if thumb is not None:
                im = thumb.rotate(180) if side.rotate_180 else thumb
                tw, th = im.size
                fit_s = min(pw / max(1, tw), ph / max(1, th))
                rw = max(1, int(round(tw * fit_s)))
                rh = max(1, int(round(th * fit_s)))
                ph_img = ImageTk.PhotoImage(im.resize((rw, rh), Image.LANCZOS))
                self._canvas_photos.append(ph_img)
                cv.create_image(px0 + (pw - rw) / 2.0, py0 + (ph - rh) / 2.0, image=ph_img, anchor="nw")
                cv.create_rectangle(px0, py0, px0 + pw, py0 + ph, outline="#B5BAC8", width=1)
            else:
                # Crisp demo page placeholder
                is_cover = slot.src_page_idx == 0
                is_back_cov = slot.src_page_idx == (src_total - 1)
                fill = "#DCEFF7" if is_cover else ("#F6E4EE" if is_back_cov else "#FFFFFF")
                cv.create_rectangle(px0, py0, px0 + pw, py0 + ph, fill=fill, outline="#B5BAC8", width=1)
                # Decorative mock lines
                if ph > 48:
                    for ln in range(3):
                        ly = py0 + ph * (0.28 + ln * 0.14)
                        cv.create_line(px0 + pw * 0.18, ly, px0 + pw * 0.82, ly, fill="#D0D5E2", width=2)

            # Page number pill badge
            p_num = slot.src_page_idx + 1
            badge_txt = f"S.{p_num}"
            if p_num == 1:
                badge_txt += " (Kapak)"
            elif p_num == src_total:
                badge_txt += " (Son)"
            bw = max(36, len(badge_txt) * 6 + 10)
            bx = px0 + pw / 2.0
            by = py0 + ph - 12 if ph > 36 else py0 + ph / 2.0
            cv.create_rectangle(bx - bw / 2, by - 9, bx + bw / 2, by + 9, fill="#17181C", outline=theme.ACCENT_BLUE)
            cv.create_text(bx, by, text=badge_txt, fill="#FFFFFF", font=theme.FONT_SMALL)

        # Draw dashed cyan fold lines & solid cut lines
        if show_guides:
            for fx1, fy1, fx2, fy2 in side.fold_lines_mm:
                cv.create_line(
                    x0 + fx1 * scale,
                    y0 + fy1 * scale,
                    x0 + fx2 * scale,
                    y0 + fy2 * scale,
                    fill=theme.ACCENT_BLUE,
                    dash=(5, 3),
                    width=2,
                )
            for cx1, cy1, cx2, cy2 in side.cut_lines_mm:
                cv.create_line(
                    x0 + cx1 * scale,
                    y0 + cy1 * scale,
                    x0 + cx2 * scale,
                    y0 + cy2 * scale,
                    fill=theme.DANGER_RED,
                    width=2,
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
        in_path = self.pdf_path_var.get().strip()
        if not in_path or not os.path.isfile(in_path):
            messagebox.showwarning("PDF Seçilmedi", "Lütfen önce kitapçık yapılacak kaynak PDF dosyasını seçin.")
            return

        cfg = self._build_config()
        stem = os.path.splitext(os.path.basename(in_path))[0]
        out_path = filedialog.asksaveasfilename(
            title="Kitapçık PDF'ini Kaydet",
            initialdir=os.path.dirname(in_path),
            initialfile=f"{stem}_{cfg.booklet_format}_booklet.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF Dosyası", "*.pdf")],
        )
        if not out_path:
            return

        self._busy = True
        self._set_status("Kayıpsız vektör kitapçık PDF oluşturuluyor…")
        self._set_progress(0, 1)

        def _worker():
            try:
                plan = export_booklet_pdf(in_path, out_path, cfg=cfg, on_progress=self._set_progress)
                self.after(0, lambda: self._on_export_done(out_path, plan))
            except Exception as e:
                self.after(0, lambda err=e: self._on_export_error(err))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_export_done(self, out_path: str, plan: BookletPlan) -> None:
        self._busy = False
        self._set_status(
            f"✓ Kitapçık hazır: {os.path.basename(out_path)} ({plan.physical_sheets} çift yüz yaprak / {plan.output_pdf_pages} PDF sayfası)"
        )
        messagebox.showinfo(
            "Kitapçık PDF Hazır",
            f"Kayıpsız vektör kitapçık PDF kaydedildi:\n{out_path}\n\n"
            f"• Kaynak: {plan.source_pages} sayfa (+{plan.blank_pages} boş tamamlama)\n"
            f"• Baskı: {plan.physical_sheets} yaprak (toplam {plan.output_pdf_pages} PDF sayfası)\n"
            f"• Kağıt: {plan.sheet_w_mm:.0f} × {plan.sheet_h_mm:.0f} mm",
        )

    def _on_export_error(self, err: Exception) -> None:
        self._busy = False
        self._set_progress(0, 1)
        self._set_status(f"HATA: {err}")
        messagebox.showerror("Kitapçık Hatası", str(err))
