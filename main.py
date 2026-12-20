"""Ultimate PnP Studio — Main application shell, navigation bar, DnD & cross-module router (v2.3)."""

from __future__ import annotations

import ctypes
import os
import sys
import tkinter as tk
from typing import Optional

from PIL import Image, ImageTk

# Ensure package root is importable when launched from any working directory
_ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

# Bind Windows taskbar icon cleanly to this application
try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ultimatepnp.studio.2.3")
except Exception:
    pass

from core import theme
from core.dnd import enable_window_file_drop
from core.i18n import get_lang, localize_widget_tree, set_lang, tr
from core.widgets import Segmented, make_btn, make_studio_logo


class UltimatePnPApp:
    """Top-level window shell hosting the Home Hub and all 9 lazy-loaded PnP modules."""

    MODULE_META = [
        ("proxy",       "Proxy",       theme.ACCENT_BLUE),
        ("box",         "Kutu 3D",     theme.WARNING_AMBER),
        ("splitter",    "TTS Böl",     theme.DANGER_RED),
        ("pdf_extract", "PDF Çıkar",   theme.ACCENT_PURPLE),
        ("booklet",     "Kitapçık",    "#38BDF8"),
        ("board",       "Tahta",       "#FB923C"),
        ("tokens",      "Token/Hex",   "#2DD4BF"),
        ("prototyper",  "CSV Kart",    "#E879F9"),
        ("pdf_tools",   "Kalibrasyon", theme.SUCCESS_GREEN),
    ]

    FULL_TITLES = {
        "proxy":       "Proxy Kart PDF Oluşturucu",
        "box":         "Kutu Tasarımcısı & 3D Önizleme",
        "splitter":    "TTS Görsel Bölücü",
        "pdf_extract": "PDF Kart & Görsel Çıkarıcı",
        "booklet":     "Kural Kitapçığı Düzenleyici (Booklet)",
        "board":       "Oyun Tahtası & Poster Bölücü",
        "tokens":      "Token, Hex Karo & Standee Hazırlayıcı",
        "prototyper":  "Hızlı CSV Kart Prototipleyici",
        "pdf_tools":   "Duplex Kalibrasyon, PDF & Görsel→PDF",
    }

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Ultimate PnP Studio")
        self.root.configure(bg=theme.BG_MAIN)

        screen_h = self.root.winfo_screenheight()
        screen_w = self.root.winfo_screenwidth()
        self.root.geometry(f"{min(1440, int(screen_w * 0.92))}x{int(screen_h * 0.90)}")
        self.root.minsize(1160, 680)
        self.root.resizable(True, True)
        try:
            self.root.state("zoomed")
        except Exception:
            try:
                self.root.attributes("-zoomed", True)
            except Exception:
                pass

        # Load app icon cleanly without leaving an unclosed file descriptor
        self._app_icon = None
        for rel in ("assets/app_icon.ico", "proxy_icon.ico"):
            icon_path = theme.resource_path(rel)
            if os.path.exists(icon_path):
                try:
                    with Image.open(icon_path) as ico:
                        self._app_icon = ImageTk.PhotoImage(ico.copy())
                    self.root.iconphoto(True, self._app_icon)
                except Exception:
                    try:
                        self.root.iconbitmap(icon_path)
                    except Exception:
                        pass
                break

        # Initialize fonts & ttk theme BEFORE building views
        theme.init_fonts(self.root)
        theme.configure_ttk_styles(self.root)

        self._views: dict[str, tk.Frame] = {}
        self._active_id: Optional[str] = None
        self._nav_buttons: dict[str, object] = {}

        # ── Top Navigation Bar (shown when inside any module) ──
        self.topbar = tk.Frame(self.root, bg=theme.BG_PANEL, height=46)
        self.topbar_border = tk.Frame(self.root, bg=theme.BORDER_COLOR, height=1)
        self._build_topbar()

        # ── Main Content Host ──
        self.content_host = tk.Frame(self.root, bg=theme.BG_MAIN)
        self.content_host.pack(fill="both", expand=True)

        # Centralized mousewheel router (prevents cross-module scroll conflicts)
        self.root.bind_all("<MouseWheel>", self._on_global_mousewheel)
        self.root.bind_all("<Alt-h>", lambda e: self.open_module("home"))
        self.root.bind_all("<Alt-H>", lambda e: self.open_module("home"))

        # Show Home Hub on startup
        self.open_module("home")
        theme.apply_dark_titlebar(self.root)

        # Native Windows Drag & Drop (zero external dependency, PyInstaller-safe)
        self._dnd_enabled = enable_window_file_drop(self.root, self._on_file_drop)

    def _build_topbar(self) -> None:
        for child in self.topbar.winfo_children():
            child.destroy()
        self._nav_buttons.clear()

        inner = tk.Frame(self.topbar, bg=theme.BG_PANEL, padx=10, pady=6)
        inner.pack(fill="x")

        make_btn(
            inner,
            "← Menü",
            lambda: self.open_module("home"),
            kind="ghost",
            font=theme.FONT_BOLD,
            pady=4,
            padx=9,
            radius=7,
        ).pack(side="left")

        tk.Frame(inner, bg=theme.BORDER_COLOR, width=1).pack(side="left", fill="y", padx=8, pady=3)
        make_studio_logo(inner, size=24).pack(side="left", padx=(0, 6))
        tk.Label(
            inner,
            text="PnP Studio",
            font=theme.FONT_TITLE,
            bg=theme.BG_PANEL,
            fg=theme.FG_PRIMARY,
        ).pack(side="left", padx=(0, 10))

        # Quick module switcher tabs (all 9 modules fit cleanly inside 1160px+)
        tabs = tk.Frame(inner, bg=theme.BG_PANEL)
        tabs.pack(side="left")
        for mod_id, label, _accent in self.MODULE_META:
            btn = make_btn(
                tabs,
                label,
                lambda m=mod_id: self.open_module(m),
                kind="secondary",
                font=theme.FONT_SMALL,
                pady=5,
                padx=8,
                radius=7,
            )
            btn.pack(side="left", padx=(0, 4))
            self._nav_buttons[mod_id] = btn

        # Live TR | EN language switcher pill on the right of TopBar
        self._topbar_lang_var = tk.StringVar(value=get_lang())
        Segmented(
            inner,
            [("TR", "tr"), ("EN", "en")],
            self._topbar_lang_var,
            command=lambda: self.switch_language(self._topbar_lang_var.get()),
            font=theme.FONT_SMALL,
            height=26,
        ).pack(side="right", padx=(8, 0))

        tk.Label(
            inner,
            text="Alt+H",
            font=theme.FONT_SMALL,
            bg=theme.BG_PANEL,
            fg=theme.FG_DIM,
        ).pack(side="right")

    def switch_language(self, new_lang: str) -> None:
        """Persist selected UI language ('tr' | 'en') and live-rebuild all screens."""
        clean = "en" if str(new_lang).lower().startswith("en") else "tr"
        if clean == get_lang():
            return
        set_lang(clean)
        cur = self._active_id or "home"
        for view in list(self._views.values()):
            try:
                if hasattr(view, "on_hide"):
                    view.on_hide()
                view.destroy()
            except Exception:
                pass
        self._views.clear()
        self._active_id = None
        self._build_topbar()
        self.open_module(cur)

    def _get_or_create_view(self, mod_id: str) -> tk.Frame:
        if mod_id in self._views:
            return self._views[mod_id]

        if mod_id == "home":
            from views.home_hub import HomeHubView
            view = HomeHubView(
                self.content_host,
                on_open_module=self.open_module,
                on_switch_lang=self.switch_language,
            )
        elif mod_id == "proxy":
            from views.proxy_maker import ProxyMakerView
            view = ProxyMakerView(self.content_host, app_shell=self)
        elif mod_id == "box":
            from views.box_designer import BoxDesignerView
            view = BoxDesignerView(self.content_host, app_shell=self)
        elif mod_id == "splitter":
            from views.image_splitter import ImageSplitterView
            view = ImageSplitterView(self.content_host, app_shell=self)
        elif mod_id == "pdf_extract":
            from views.pdf_extractor import PdfExtractorView
            view = PdfExtractorView(self.content_host, app_shell=self)
        elif mod_id == "booklet":
            from views.booklet_maker import BookletMakerView
            view = BookletMakerView(self.content_host, app_shell=self)
        elif mod_id == "board":
            from views.board_splitter import BoardSplitterView
            view = BoardSplitterView(self.content_host, app_shell=self)
        elif mod_id == "tokens":
            from views.token_maker import TokenMakerView
            view = TokenMakerView(self.content_host, app_shell=self)
        elif mod_id == "prototyper":
            from views.card_prototyper import CardPrototyperView
            view = CardPrototyperView(self.content_host, app_shell=self)
        elif mod_id == "pdf_tools":
            from views.pdf_tools import PdfToolsView
            view = PdfToolsView(self.content_host, app_shell=self)
        else:
            raise ValueError(f"Unknown module id: {mod_id}")

        localize_widget_tree(view)
        self._views[mod_id] = view
        return view

    def open_module(self, mod_id: str) -> tk.Frame:
        """Switch active screen without destroying other loaded modules."""
        if self._active_id == mod_id and mod_id in self._views:
            return self._views[mod_id]

        if self._active_id and self._active_id in self._views:
            prev = self._views[self._active_id]
            if hasattr(prev, "on_hide"):
                prev.on_hide()
            prev.pack_forget()

        if mod_id == "home":
            self.topbar.pack_forget()
            self.topbar_border.pack_forget()
            self.root.title("Ultimate PnP Studio")
        else:
            if not self.topbar.winfo_ismapped():
                self.topbar.pack(side="top", fill="x", before=self.content_host)
                self.topbar_border.pack(side="top", fill="x", before=self.content_host)
            self.root.title(f"Ultimate PnP Studio  —  {tr(self.FULL_TITLES.get(mod_id, ''))}")

        for m_id, _lbl, accent in self.MODULE_META:
            btn = self._nav_buttons[m_id]
            if m_id == mod_id:
                btn.config(bg_color=accent, fg_color=theme.ON_ACCENT, hover_bg=accent)
            else:
                btn.config(
                    bg_color=theme.BTN_SECONDARY,
                    fg_color=theme.FG_PRIMARY,
                    hover_bg=theme.BTN_SEC_HOVER,
                )

        view = self._get_or_create_view(mod_id)
        view.pack(fill="both", expand=True)
        self._active_id = mod_id
        if hasattr(view, "on_show"):
            view.on_show()
        return view

    # ── Cross-module handoff helpers ─────────────────────────────────────────
    def handoff_split_to_proxy(
        self, folder_path: str, card_back_path: Optional[str] = None
    ) -> None:
        """Send sliced TTS or extracted PDF cards straight into the Proxy Card Maker module."""
        proxy_view = self.open_module("proxy")
        if hasattr(proxy_view, "load_external_folder"):
            proxy_view.load_external_folder(folder_path, card_back_path=card_back_path)

    def handoff_prototype_to_proxy(
        self, folder_path: str, decklist_text: Optional[str] = None
    ) -> None:
        """Send generated CSV prototype PNGs + exact copy-count decklist into Proxy Maker."""
        proxy_view = self.open_module("proxy")
        if hasattr(proxy_view, "load_external_folder"):
            proxy_view.load_external_folder(folder_path)
        if decklist_text and hasattr(proxy_view, "text_input"):
            proxy_view._ignore_text_change = True
            proxy_view.text_input.delete("1.0", tk.END)
            proxy_view.text_input.insert("1.0", decklist_text.strip() + "\n")
            proxy_view._ignore_text_change = False
            if hasattr(proxy_view, "_update_all_count_labels"):
                proxy_view._update_all_count_labels()
            if hasattr(proxy_view, "_schedule_stats_refresh"):
                proxy_view._schedule_stats_refresh()
            if hasattr(proxy_view, "log_yaz"):
                proxy_view.log_yaz("CSV Prototip deste listesi adetlerle birlikte yüklendi.")

    def handoff_proxy_to_box(
        self, card_w_mm: float, card_h_mm: float, card_count: int
    ) -> None:
        """Jump from Proxy Card Maker to Box Designer pre-sized for the current deck."""
        box_view = self.open_module("box")
        if hasattr(box_view, "apply_deck_handoff"):
            box_view.apply_deck_handoff(card_w_mm, card_h_mm, max(1, card_count))

    def handoff_profile_to_proxy(self, profile_name: str) -> None:
        """Jump from Duplex Calibration to Proxy Maker with the chosen printer profile active."""
        proxy_view = self.open_module("proxy")
        if hasattr(proxy_view, "_refresh_printer_profiles"):
            proxy_view._refresh_printer_profiles()
        if hasattr(proxy_view, "printer_profile_var"):
            proxy_view.printer_profile_var.set(profile_name)
        if hasattr(proxy_view, "_on_printer_profile_selected"):
            proxy_view._on_printer_profile_selected()

    # ── Native Windows Drag & Drop router ────────────────────────────────────
    def _on_file_drop(self, paths: list[str]) -> None:
        if not paths:
            return
        if self._active_id and self._active_id != "home" and self._active_id in self._views:
            view = self._views[self._active_id]
            if hasattr(view, "handle_file_drop"):
                view.handle_file_drop(paths)
                return

        pdfs = [p for p in paths if os.path.isfile(p) and p.lower().endswith(".pdf")]
        dirs = [p for p in paths if os.path.isdir(p)]
        imgs = [p for p in paths if os.path.isfile(p) and p.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp"))]
        txts = [p for p in paths if os.path.isfile(p) and p.lower().endswith(".txt")]
        jsons = [p for p in paths if os.path.isfile(p) and p.lower().endswith(".json")]
        csvs = [p for p in paths if os.path.isfile(p) and p.lower().endswith(".csv")]

        if csvs:
            v = self.open_module("prototyper")
            if hasattr(v, "handle_file_drop"):
                v.handle_file_drop(paths)
        elif jsons:
            v = self.open_module("splitter")
            if hasattr(v, "handle_file_drop"):
                v.handle_file_drop(paths)
        elif dirs or txts or len(imgs) > 1:
            v = self.open_module("proxy")
            if hasattr(v, "handle_file_drop"):
                v.handle_file_drop(paths)
        elif len(pdfs) > 1:
            v = self.open_module("pdf_tools")
            if hasattr(v, "notebook"):
                v.notebook.select(2)
            if hasattr(v, "handle_file_drop"):
                v.handle_file_drop(paths)
        elif len(pdfs) == 1:
            v = self.open_module("pdf_extract")
            if hasattr(v, "handle_file_drop"):
                v.handle_file_drop(paths)
        elif len(imgs) == 1:
            v = self.open_module("splitter")
            if hasattr(v, "handle_file_drop"):
                v.handle_file_drop(paths)

    # ── Global mousewheel dispatch ───────────────────────────────────────────
    def _on_global_mousewheel(self, event) -> None:
        if not self._active_id or self._active_id not in self._views:
            return
        if event.widget.winfo_toplevel() != self.root:
            return
        view = self._views[self._active_id]
        if hasattr(view, "handle_mousewheel"):
            view.handle_mousewheel(event)


def main() -> None:
    root = tk.Tk()
    UltimatePnPApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
