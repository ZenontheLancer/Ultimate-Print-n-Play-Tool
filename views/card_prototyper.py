"""Module 9: CSV Card Prototyper view.

Features:
- Load/save UTF-8 / Excel CSVs (auto-detects ';' or ',') + built-in 6-card Turkish sample deck
- Interactive Treeview table + instant live inline card editor (name, type, cost, text, footer, qty, color, art)
- 3 crisp card themes: Classic TCG, Minimal Ink-Saving Playtest, and Dark Modern
- Instant live high-DPI preview canvas + parallel batch PNG export + decklist.txt generation
- 1-click handoff straight into Proxy Card Maker with exact copy counts pre-filled!
"""

from __future__ import annotations

import os
import threading
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk
from typing import Optional

from PIL import ImageTk

from core import theme
from core.i18n import tr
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
from engine.card_prototyper import (
    PROTO_CARD_SIZES_MM,
    CardSpec,
    PrototypeConfig,
    export_prototype_cards,
    load_cards_csv,
    render_prototype_card,
    resolve_card_color,
    sample_cards,
    save_cards_csv,
)


class CardPrototyperView(tk.Frame):
    """Rapid CSV-driven Print & Play Card Prototyper with 1-click Proxy Maker handoff."""

    def __init__(self, parent: tk.Misc, app_shell=None):
        super().__init__(parent, bg=theme.BG_MAIN)
        self.app_shell = app_shell

        self._cards: list[CardSpec] = sample_cards()
        self._selected_idx: int = 0
        self._syncing_form: bool = False
        self._preview_photo: Optional[ImageTk.PhotoImage] = None
        self._last_out_dir: Optional[str] = None
        self._last_decklist: Optional[str] = None
        self._busy: bool = False
        self._redraw_after: Optional[str] = None

        # Form vars
        self.f_name = tk.StringVar()
        self.f_type = tk.StringVar()
        self.f_cost = tk.StringVar()
        self.f_footer = tk.StringVar()
        self.f_qty = tk.IntVar(value=1)
        self.f_color = tk.StringVar(value="#2A6FBB")
        self.f_image = tk.StringVar()

        # Render config vars
        self.size_var = tk.StringVar(value="Standart Poker / TCG (63.5 × 88.9 mm)")
        self.theme_var = tk.StringVar(value="classic")
        self.dpi_var = tk.IntVar(value=300)
        self.show_art_box_var = tk.BooleanVar(value=True)

        self._setup_ui()
        self._bind_traces()
        self._refresh_tree(select_idx=0)

    # ══════════════════════════════════════════════════════════════════════
    #  Lifecycle & External Hooks
    # ══════════════════════════════════════════════════════════════════════
    def on_show(self) -> None:
        self.after(30, self._render_preview)

    def handle_file_drop(self, paths: list[str]) -> None:
        for p in paths:
            if os.path.isfile(p) and p.lower().endswith(".csv"):
                self._load_csv(p)
                return
            if os.path.isfile(p) and p.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                self.f_image.set(p)
                self._push_form_to_card()
                return

    def handle_mousewheel(self, event) -> bool:
        widget = event.widget
        if isinstance(widget, (tk.Text, ttk.Treeview, ttk.Combobox, tk.Spinbox)):
            return False
        w = widget
        while w is not None:
            if w == self.editor_scroll_outer:
                self.editor_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
                return True
            if w == self.preview_canvas:
                if len(self._cards) > 1:
                    delta = -1 if event.delta > 0 else 1
                    self._select_index(self._selected_idx + delta)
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

        # ── Left Panel: CSV Toolbar + Table + Inline Card Editor ─────────────
        self.left_frame = tk.Frame(self.paned, bg=theme.BG_MAIN)
        self.paned.add(self.left_frame, minsize=480, width=540)

        # CSV Action Toolbar
        bar = tk.Frame(
            self.left_frame,
            bg=theme.BG_SURFACE,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
            padx=10,
            pady=8,
        )
        bar.pack(fill="x", pady=(0, 8))
        make_btn(bar, "CSV Yükle…", self._browse_csv, kind="primary", pady=4, padx=10).pack(side="left", padx=(0, 4))
        make_btn(bar, "CSV Kaydet…", self._save_csv_dialog, pady=4, padx=10).pack(side="left", padx=(0, 4))
        make_btn(bar, "Örnek Deste", self._load_sample_deck, kind="ghost", pady=4, padx=8).pack(side="left", padx=(0, 8))
        make_btn(bar, "+ Kart", self._add_card, kind="success", pady=4, padx=9).pack(side="left", padx=(0, 4))
        make_btn(bar, "Çoğalt", self._duplicate_card, pady=4, padx=8).pack(side="left", padx=(0, 4))
        make_btn(bar, "Sil", self._delete_card, kind="danger", pady=4, padx=8).pack(side="right")

        # Card Table (Treeview)
        tbl_wrap = tk.Frame(
            self.left_frame,
            bg=theme.BG_INPUT,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
            height=190,
        )
        tbl_wrap.pack(fill="x", pady=(0, 8))
        tbl_wrap.pack_propagate(False)

        cols = ("name", "type", "cost", "qty")
        self.tree = ttk.Treeview(tbl_wrap, columns=cols, show="headings", style="Studio.Treeview", selectmode="browse")
        self.tree.heading("name", text="Kart Adı")
        self.tree.heading("type", text="Tür")
        self.tree.heading("cost", text="Bedel")
        self.tree.heading("qty", text="Adet")
        self.tree.column("name", width=190, anchor="w")
        self.tree.column("type", width=155, anchor="w")
        self.tree.column("cost", width=55, anchor="center")
        self.tree.column("qty", width=55, anchor="center")
        sb = ttk.Scrollbar(tbl_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        # Scrollable Inline Editor
        self.editor_scroll_outer, self.editor_canvas, ed = make_scrollable_frame(
            self.left_frame, bg=theme.BG_PANEL, padx=10, pady=10
        )
        self.editor_scroll_outer.pack(fill="both", expand=True)

        sec_ed = make_card_section(ed, "Seçili Kartı Düzenle", hint="Anlık önizlenir")

        g1 = tk.Frame(sec_ed, bg=theme.BG_SURFACE)
        g1.pack(fill="x", pady=(0, 6))
        g1.grid_columnconfigure(0, weight=3)
        g1.grid_columnconfigure(1, weight=1)
        fn = tk.Frame(g1, bg=theme.BG_SURFACE)
        fn.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        make_field_label(fn, "Kart Adı", pady=(0, 2))
        en = tk.Entry(fn, textvariable=self.f_name, font=theme.FONT_UI)
        style_entry(en)
        en.pack(fill="x", ipady=3)

        fc = tk.Frame(g1, bg=theme.BG_SURFACE)
        fc.grid(row=0, column=1, sticky="ew")
        make_field_label(fc, "Maliyet", pady=(0, 2))
        ec = tk.Entry(fc, textvariable=self.f_cost, font=theme.FONT_UI)
        style_entry(ec)
        ec.pack(fill="x", ipady=3)

        g2 = tk.Frame(sec_ed, bg=theme.BG_SURFACE)
        g2.pack(fill="x", pady=(0, 6))
        g2.grid_columnconfigure(0, weight=3)
        g2.grid_columnconfigure(1, weight=1)
        ft = tk.Frame(g2, bg=theme.BG_SURFACE)
        ft.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        make_field_label(ft, "Kart Türü / Alt Başlık", pady=(0, 2))
        et = tk.Entry(ft, textvariable=self.f_type, font=theme.FONT_UI)
        style_entry(et)
        et.pack(fill="x", ipady=3)

        fq = tk.Frame(g2, bg=theme.BG_SURFACE)
        fq.grid(row=0, column=1, sticky="ew")
        make_field_label(fq, "Adet (Kopya)", pady=(0, 2))
        number_stepper(fq, self.f_qty, 1, 1, 99, integer=True, width=4, on_change=self._push_form_to_card).pack(fill="x")

        make_field_label(sec_ed, "Açıklama / Kural Metni", pady=(2, 2))
        self.f_text = tk.Text(
            sec_ed,
            height=4,
            bg=theme.BG_INPUT,
            fg=theme.FG_PRIMARY,
            insertbackground=theme.ACCENT_BLUE,
            font=theme.FONT_UI,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=theme.BORDER_COLOR,
            padx=6,
            pady=5,
            wrap="word",
        )
        self.f_text.pack(fill="x", pady=(0, 6))
        self.f_text.bind("<KeyRelease>", lambda _e: self._push_form_to_card())

        make_field_label(sec_ed, "Alt Bilgi / İstatistik Çubuğu (örn: SALDIRI: 3 | CAN: 2)", pady=(0, 2))
        ef = tk.Entry(sec_ed, textvariable=self.f_footer, font=theme.FONT_UI)
        style_entry(ef)
        ef.pack(fill="x", ipady=3, pady=(0, 6))

        # Accent Color Row
        rc = tk.Frame(sec_ed, bg=theme.BG_SURFACE)
        rc.pack(fill="x", pady=(2, 6))
        tk.Label(rc, text="Kart Rengi:", font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED).pack(
            side="left", padx=(0, 6)
        )
        self.color_swatch = tk.Label(
            rc, width=3, bg="#2A6FBB", highlightthickness=1, highlightbackground=theme.FG_MUTED, cursor="hand2"
        )
        self.color_swatch.pack(side="left", padx=(0, 6), ipady=2)
        self.color_swatch.bind("<Button-1>", lambda _e: self._pick_color())
        for hx in ("#C93B3B", "#2A6FBB", "#2B8A5B", "#C8951E", "#7B4BB7", "#D46B27", "#2B2E38"):
            sw = tk.Label(rc, width=2, bg=hx, cursor="hand2", highlightthickness=1, highlightbackground=theme.BORDER_COLOR)
            sw.pack(side="left", padx=2, ipady=1)
            sw.bind("<Button-1>", lambda _e, c=hx: self._set_card_color(c))
        make_btn(rc, "Özel…", self._pick_color, kind="ghost", font=theme.FONT_SMALL, pady=2, padx=7).pack(side="right")

        # Optional Artwork Row
        make_field_label(sec_ed, "Kart Görseli (isteğe bağlı — sürükleyip bırakabilirsiniz)", pady=(0, 2))
        ri = tk.Frame(sec_ed, bg=theme.BG_SURFACE)
        ri.pack(fill="x")
        ei = tk.Entry(ri, textvariable=self.f_image, font=theme.FONT_SMALL)
        style_entry(ei)
        ei.pack(side="left", fill="x", expand=True, ipady=3, padx=(0, 5))
        make_btn(ri, "Seç…", self._pick_card_art, pady=4, padx=9).pack(side="left", padx=(0, 3))
        make_btn(ri, "×", lambda: (self.f_image.set(""), self._push_form_to_card()), kind="ghost", pady=4, padx=7).pack(
            side="left"
        )

        # ── Right Panel: Live Card Preview & Export Dock ─────────────────────
        self.right_frame = tk.Frame(
            self.paned, bg=theme.BG_PANEL, highlightbackground=theme.BORDER_COLOR, highlightthickness=1
        )
        self.paned.add(self.right_frame, minsize=430)

        # Top Style & Size Controls
        top_cfg = tk.Frame(self.right_frame, bg=theme.BG_PANEL, padx=14, pady=10)
        top_cfg.pack(fill="x")

        r_hdr = tk.Frame(top_cfg, bg=theme.BG_PANEL)
        r_hdr.pack(fill="x", pady=(0, 8))
        self.prev_lbl = tk.Label(r_hdr, text="Kart Önizleme", font=theme.FONT_H2, bg=theme.BG_PANEL, fg=theme.FG_PRIMARY)
        self.prev_lbl.pack(side="left")

        nav = tk.Frame(r_hdr, bg=theme.BG_PANEL)
        nav.pack(side="right")
        make_btn(nav, "◀", lambda: self._select_index(self._selected_idx - 1), pady=3, padx=9).pack(side="left")
        self.nav_lbl = tk.Label(nav, text="1 / 6", font=theme.FONT_MONO_SM, bg=theme.BG_PANEL, fg=theme.FG_PRIMARY, width=8)
        self.nav_lbl.pack(side="left", padx=4)
        make_btn(nav, "▶", lambda: self._select_index(self._selected_idx + 1), pady=3, padx=9).pack(side="left")

        Segmented(
            top_cfg,
            [("Klasik TCG", "classic"), ("Minimal Playtest", "minimal"), ("Koyu Çerçeve", "dark")],
            self.theme_var,
        ).pack(fill="x", pady=(0, 6))

        r_sz = tk.Frame(top_cfg, bg=theme.BG_PANEL)
        r_sz.pack(fill="x")
        ttk.Combobox(
            r_sz, textvariable=self.size_var, values=list(PROTO_CARD_SIZES_MM.keys()), state="readonly"
        ).pack(side="left", fill="x", expand=True, padx=(0, 8))
        Segmented(r_sz, [("150 DPI", 150), ("300 DPI", 300)], self.dpi_var, height=28).pack(side="left")

        r_ap = tk.Frame(top_cfg, bg=theme.BG_PANEL)
        r_ap.pack(fill="x", pady=(6, 0))
        sw_ap = Switch(r_ap, self.show_art_box_var)
        sw_ap.pack(side="left")
        tk.Label(
            r_ap, text="Görsel yoksa amblem kutusu göster", font=theme.FONT_SMALL, bg=theme.BG_PANEL, fg=theme.FG_MUTED
        ).pack(side="left", padx=8)
        self.deck_sum_lbl = tk.Label(r_ap, text="", font=theme.FONT_SMALL, bg=theme.BG_PANEL, fg=theme.ACCENT_BLUE)
        self.deck_sum_lbl.pack(side="right")

        tk.Frame(self.right_frame, bg=theme.BORDER_COLOR, height=1).pack(fill="x")

        # Live Card Preview Canvas
        self.preview_canvas = tk.Canvas(self.right_frame, bg=theme.BG_CANVAS, highlightthickness=0, bd=0)
        self.preview_canvas.pack(fill="both", expand=True)
        self.preview_canvas.bind("<Configure>", lambda _e: self._schedule_preview())

        # Bottom Export & Handoff Dock
        tk.Frame(self.right_frame, bg=theme.BORDER_COLOR, height=1).pack(fill="x")
        dock = tk.Frame(self.right_frame, bg=theme.BG_SURFACE, padx=14, pady=10)
        dock.pack(fill="x")

        b_row = tk.Frame(dock, bg=theme.BG_SURFACE)
        b_row.pack(fill="x")
        self.btn_export = make_btn(
            b_row,
            "PNG Kartları & decklist.txt Üret",
            self._run_export,
            kind="primary",
            font=theme.FONT_CTA,
            pady=8,
            radius=8,
        )
        self.btn_export.pack(side="left", fill="x", expand=True, padx=(0, 6))
        if self.app_shell:
            self.btn_handoff = make_btn(
                b_row,
                "Proxy Maker'a Aktar →",
                self._handoff_to_proxy,
                kind="success",
                font=theme.FONT_BOLD,
                pady=8,
                padx=14,
                radius=8,
            )
            self.btn_handoff.config(state="disabled")
            self.btn_handoff.pack(side="left")

        self.progress = ttk.Progressbar(dock, mode="determinate", style="Studio.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(8, 4))
        self.status_lbl = tk.Label(
            dock,
            text="Hazır — Örnek 6 kartlık deste yüklendi; düzenleyin veya kendi .csv dosyanızı açın.",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            anchor="w",
        )
        self.status_lbl.pack(fill="x")

    # ══════════════════════════════════════════════════════════════════════
    #  Table, Form Sync & Live Preview
    # ══════════════════════════════════════════════════════════════════════
    def _bind_traces(self) -> None:
        for v in (self.f_name, self.f_type, self.f_cost, self.f_footer, self.f_image):
            v.trace_add("write", lambda *a: self._push_form_to_card())
        for v in (self.size_var, self.theme_var, self.dpi_var, self.show_art_box_var):
            v.trace_add("write", lambda *a: self._schedule_preview())

    def _refresh_tree(self, select_idx: int = 0) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        total_copies = 0
        for i, c in enumerate(self._cards):
            total_copies += max(1, int(c.qty))
            self.tree.insert("", "end", iid=str(i), values=(c.name, c.card_type, c.cost, f"×{c.qty}"))
        self.deck_sum_lbl.config(text=tr(f"{len(self._cards)} benzersiz • {total_copies} toplam kart"))
        if self._cards:
            idx = max(0, min(len(self._cards) - 1, select_idx))
            self._select_index(idx)
        else:
            self._selected_idx = -1
            self._render_preview()

    def _select_index(self, idx: int) -> None:
        if not self._cards:
            return
        idx = max(0, min(len(self._cards) - 1, idx))
        self._selected_idx = idx
        iid = str(idx)
        if self.tree.exists(iid):
            self.tree.selection_set(iid)
            self.tree.see(iid)
        self._load_card_to_form(self._cards[idx])
        self._render_preview()

    def _on_tree_select(self, _e=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self._cards):
            self._selected_idx = idx
            self._load_card_to_form(self._cards[idx])
            self._render_preview()

    def _load_card_to_form(self, card: CardSpec) -> None:
        self._syncing_form = True
        try:
            self.f_name.set(card.name)
            self.f_type.set(card.card_type)
            self.f_cost.set(card.cost)
            self.f_footer.set(card.footer)
            self.f_qty.set(max(1, int(card.qty)))
            col = resolve_card_color(card.color)
            self.f_color.set(col)
            self.color_swatch.config(bg=col)
            self.f_image.set(card.image_path)
            self.f_text.delete("1.0", tk.END)
            self.f_text.insert("1.0", card.text)
        finally:
            self._syncing_form = False

    def _push_form_to_card(self) -> None:
        if self._syncing_form or not (0 <= self._selected_idx < len(self._cards)):
            return
        c = self._cards[self._selected_idx]
        c.name = self.f_name.get().strip() or "İsimsiz Kart"
        c.card_type = self.f_type.get().strip()
        c.cost = self.f_cost.get().strip()
        c.footer = self.f_footer.get().strip()
        try:
            c.qty = max(1, int(self.f_qty.get()))
        except Exception:
            c.qty = 1
        c.color = resolve_card_color(self.f_color.get())
        c.image_path = self.f_image.get().strip()
        c.text = self.f_text.get("1.0", tk.END).strip()

        iid = str(self._selected_idx)
        if self.tree.exists(iid):
            self.tree.item(iid, values=(c.name, c.card_type, c.cost, f"×{c.qty}"))
        total_copies = sum(max(1, int(x.qty)) for x in self._cards)
        self.deck_sum_lbl.config(text=tr(f"{len(self._cards)} benzersiz • {total_copies} toplam kart"))
        self._schedule_preview()

    def _set_card_color(self, hex_col: str) -> None:
        self.f_color.set(hex_col)
        self.color_swatch.config(bg=hex_col)
        self._push_form_to_card()

    def _pick_color(self) -> None:
        res = colorchooser.askcolor(initialcolor=self.f_color.get())
        if res[1]:
            self._set_card_color(res[1])

    def _pick_card_art(self) -> None:
        p = filedialog.askopenfilename(title="Kart Görseli Seç", filetypes=[("Görsel", "*.png *.jpg *.jpeg *.webp")])
        if p:
            self.f_image.set(p)
            self._push_form_to_card()

    def _add_card(self) -> None:
        self._cards.append(CardSpec(name=f"Yeni Kart {len(self._cards) + 1}", card_type="Eylem", cost="1", qty=1))
        self._refresh_tree(select_idx=len(self._cards) - 1)

    def _duplicate_card(self) -> None:
        if not (0 <= self._selected_idx < len(self._cards)):
            return
        src = self._cards[self._selected_idx]
        clone = CardSpec(
            name=f"{src.name} (Kopya)",
            card_type=src.card_type,
            cost=src.cost,
            text=src.text,
            footer=src.footer,
            qty=src.qty,
            color=src.color,
            image_path=src.image_path,
        )
        self._cards.insert(self._selected_idx + 1, clone)
        self._refresh_tree(select_idx=self._selected_idx + 1)

    def _delete_card(self) -> None:
        if not (0 <= self._selected_idx < len(self._cards)):
            return
        del self._cards[self._selected_idx]
        self._refresh_tree(select_idx=max(0, self._selected_idx - 1))

    def _load_sample_deck(self) -> None:
        self._cards = sample_cards()
        self._refresh_tree(select_idx=0)
        self._set_status("Örnek 6 kartlık deste yüklendi.")

    def _browse_csv(self) -> None:
        init_dir = get_settings().get_last_dir("prototyper")
        p = filedialog.askopenfilename(
            title="Kart CSV Dosyası Seçin",
            initialdir=init_dir or None,
            filetypes=[("CSV Dosyası", "*.csv"), ("Tüm Dosyalar", "*.*")],
        )
        if p:
            self._load_csv(p)

    def _load_csv(self, path: str) -> None:
        try:
            loaded = load_cards_csv(path)
        except Exception as e:
            messagebox.showerror("CSV Hatası", f"CSV okunamadı:\n{e}")
            return
        if not loaded:
            messagebox.showwarning("Boş CSV", "CSV dosyasında 'Ad' veya 'Name' sütununa sahip satır bulunamadı.")
            return
        get_settings().set_last_dir("prototyper", path)
        self._cards = loaded
        self._refresh_tree(select_idx=0)
        self._set_status(f"✓ CSV yüklendi: {os.path.basename(path)} ({len(loaded)} kart)")

    def _save_csv_dialog(self) -> None:
        if not self._cards:
            return
        p = filedialog.asksaveasfilename(
            title="Kart Listesini CSV Kaydet",
            initialfile="pnp_prototip_deste.csv",
            defaultextension=".csv",
            filetypes=[("CSV Dosyası", "*.csv")],
        )
        if not p:
            return
        try:
            save_cards_csv(self._cards, p)
            self._set_status(f"✓ CSV kaydedildi: {os.path.basename(p)}")
        except Exception as e:
            messagebox.showerror("Kayıt Hatası", str(e))

    def _build_config(self) -> PrototypeConfig:
        return PrototypeConfig(
            size_name=self.size_var.get(),
            theme_mode=self.theme_var.get(),
            dpi=int(self.dpi_var.get()),
            show_art_placeholder=bool(self.show_art_box_var.get()),
        )

    def _schedule_preview(self) -> None:
        if self._redraw_after:
            try:
                self.after_cancel(self._redraw_after)
            except Exception:
                pass
        self._redraw_after = self.after(35, self._render_preview)

    def _render_preview(self) -> None:
        self._redraw_after = None
        cv = self.preview_canvas
        cv.delete("all")
        cw = max(220, cv.winfo_width())
        ch = max(220, cv.winfo_height())

        if not self._cards or not (0 <= self._selected_idx < len(self._cards)):
            self.nav_lbl.config(text="0 / 0")
            cv.create_text(cw / 2, ch / 2, text="Önizlemek için bir kart ekleyin", fill=theme.FG_MUTED, font=theme.FONT_UI)
            return

        card = self._cards[self._selected_idx]
        cfg = self._build_config()
        w_mm, h_mm = PROTO_CARD_SIZES_MM.get(cfg.size_name, (63.5, 88.9))
        self.prev_lbl.config(text=tr(f"Önizleme — {card.name}"))
        self.nav_lbl.config(text=f"{self._selected_idx + 1} / {len(self._cards)}")

        pad = 24
        px_per_mm = min((cw - 2 * pad) / w_mm, (ch - 2 * pad) / h_mm)
        pil_card = render_prototype_card(card, cfg, scale_override=max(2.0, min(8.0, px_per_mm)))
        dw, dh = pil_card.size
        x0, y0 = (cw - dw) / 2.0, (ch - dh) / 2.0

        self._preview_photo = ImageTk.PhotoImage(pil_card)
        cv.create_rectangle(x0 + 6, y0 + 6, x0 + dw + 6, y0 + dh + 6, fill="#08090C", outline="")
        cv.create_image(x0, y0, image=self._preview_photo, anchor="nw")

    # ══════════════════════════════════════════════════════════════════════
    #  Batch Export & 1-Click Proxy Maker Handoff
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
        if not self._cards:
            messagebox.showwarning("Boş Liste", "Üretilecek en az 1 kart ekleyin.")
            return

        init_dir = get_settings().get_last_dir("prototyper")
        out_dir = filedialog.askdirectory(title="Üretilen Kart PNG'lerinin Kaydedileceği Klasör", initialdir=init_dir or None)
        if not out_dir:
            return

        cards_snap = [CardSpec(**c.__dict__) for c in self._cards]
        cfg_snap = self._build_config()
        self._busy = True
        self._set_status(f"{len(cards_snap)} kart yüksek çözünürlükte üretiliyor…")
        self._set_progress(0, len(cards_snap))

        def _worker():
            try:
                files, deck_path, deck_txt = export_prototype_cards(
                    cards_snap, out_dir, cfg_snap, on_progress=self._set_progress
                )
                self.after(0, lambda: self._on_export_done(out_dir, len(files), deck_path, deck_txt))
            except Exception as e:
                self.after(0, lambda err=e: self._on_export_error(err))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_export_done(self, out_dir: str, count: int, deck_path: str, deck_txt: str) -> None:
        self._busy = False
        self._last_out_dir = out_dir
        self._last_decklist = deck_txt
        get_settings().set_last_dir("prototyper", out_dir)
        if hasattr(self, "btn_handoff"):
            self.btn_handoff.config(state="normal")
        self._set_status(f"✓ {count} kart PNG + decklist.txt kaydedildi → {out_dir}")
        messagebox.showinfo(
            "Prototip Kartlar Hazır",
            f"{count} kart PNG ve 'decklist.txt' oluşturuldu:\n{out_dir}\n\n"
            "İsterseniz hemen 'Proxy Maker'a Aktar →' butonuna basıp baskı PDF'ine geçebilirsiniz!",
        )

    def _on_export_error(self, err: Exception) -> None:
        self._busy = False
        self._set_progress(0, 1)
        self._set_status(f"HATA: {err}")
        messagebox.showerror("Üretim Hatası", str(err))

    def _handoff_to_proxy(self) -> None:
        if not self.app_shell or not self._last_out_dir or not os.path.isdir(self._last_out_dir):
            messagebox.showinfo("Bilgi", "Önce kart PNG'lerini üretin.")
            return
        if hasattr(self.app_shell, "handoff_prototype_to_proxy"):
            self.app_shell.handoff_prototype_to_proxy(self._last_out_dir, decklist_text=self._last_decklist)
        else:
            self.app_shell.handoff_split_to_proxy(self._last_out_dir)
