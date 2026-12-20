"""Home Launcher Hub screen with vector-illustrated interactive tool cards (v2.2 — 9 Modules 3x3)."""

from __future__ import annotations

import math
import tkinter as tk
from typing import Callable, Optional

from core import theme
from core.i18n import get_lang, tr
from core.settings import get_settings
from core.widgets import Segmented, make_btn, make_scrollable_frame, make_studio_logo


class _ModuleCard(tk.Frame):
    """Interactive launcher card with custom Canvas vector artwork and hover highlight."""

    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        subtitle: str,
        tags: list[str],
        accent: str,
        draw_art: Callable[[tk.Canvas, str], None],
        on_open: Callable[[], None],
        wrap_px: int = 270,
    ):
        super().__init__(
            parent,
            bg=theme.BG_SURFACE,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=2,
            cursor="hand2",
        )
        self.accent = accent
        self.on_open = on_open

        self.stripe = tk.Frame(self, bg=accent, height=4)
        self.stripe.pack(fill="x")

        body = tk.Frame(self, bg=theme.BG_SURFACE, padx=15, pady=13)
        body.pack(fill="both", expand=True)

        art_cv = tk.Canvas(
            body,
            width=225,
            height=96,
            bg=theme.BG_INPUT,
            highlightthickness=1,
            highlightbackground=theme.BORDER_COLOR,
            cursor="hand2",
        )
        art_cv.pack(fill="x", pady=(0, 9))
        self._art_cv = art_cv
        self._draw_art_fn = draw_art
        self._draw_art_centered()
        art_cv.bind("<Configure>", lambda _e: self._draw_art_centered())

        tk.Label(
            body,
            text=title,
            font=theme.FONT_H2,
            bg=theme.BG_SURFACE,
            fg=theme.FG_PRIMARY,
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            body,
            text=subtitle,
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
            justify="left",
            wraplength=wrap_px,
            anchor="w",
        ).pack(fill="x", pady=(4, 9))

        chips_wrap = tk.Frame(body, bg=theme.BG_SURFACE)
        chips_wrap.pack(fill="x", pady=(0, 11))
        for i, tag in enumerate(tags):
            r, c = divmod(i, 2)
            chips_wrap.grid_columnconfigure(c, weight=1)
            chip = tk.Label(
                chips_wrap,
                text=tag,
                font=theme.FONT_SMALL,
                bg=theme.BG_PANEL,
                fg=theme.FG_MUTED,
                padx=6,
                pady=2,
                highlightbackground=theme.BORDER_COLOR,
                highlightthickness=1,
            )
            chip.grid(row=r, column=c, sticky="ew", padx=(0 if c == 0 else 4, 0), pady=2)

        btn_row = tk.Frame(body, bg=theme.BG_SURFACE)
        btn_row.pack(side="bottom", fill="x")
        self.cta = make_btn(
            btn_row,
            "Aracı Aç  →",
            on_open,
            kind="secondary",
            font=theme.FONT_BOLD,
            pady=6,
            radius=8,
        )
        self.cta.pack(fill="x")

        self._bind_tree(self)

    def _draw_art_centered(self) -> None:
        cv = self._art_cv
        cv.delete("all")
        cw = cv.winfo_width() if cv.winfo_width() > 20 else 225
        ch = cv.winfo_height() if cv.winfo_height() > 20 else 96
        self._draw_art_fn(cv, self.accent)
        bbox = cv.bbox("all")
        if bbox:
            bx0, by0, bx1, by1 = bbox
            dx = (cw - (bx1 - bx0)) / 2.0 - bx0
            dy = (ch - (by1 - by0)) / 2.0 - by0
            cv.move("all", dx, dy)

    def _bind_tree(self, widget: tk.Misc) -> None:
        if widget is self.cta:
            return
        widget.bind("<Enter>", self._on_enter, add="+")
        widget.bind("<Leave>", self._on_leave, add="+")
        widget.bind("<Button-1>", lambda e: self.on_open(), add="+")
        for child in widget.winfo_children():
            self._bind_tree(child)

    def _on_enter(self, _e):
        self.config(highlightbackground=self.accent)
        self.cta.config(bg_color=self.accent, fg_color=theme.ON_ACCENT, hover_bg=self.accent)

    def _on_leave(self, _e):
        x, y = self.winfo_pointerxy()
        rx, ry = self.winfo_rootx(), self.winfo_rooty()
        if rx <= x <= rx + self.winfo_width() and ry <= y <= ry + self.winfo_height():
            return
        self.config(highlightbackground=theme.BORDER_COLOR)
        self.cta.config(bg_color=theme.BTN_SECONDARY, fg_color=theme.FG_PRIMARY, hover_bg=theme.BTN_SEC_HOVER)


# ── Custom Vector Illustrations for All 9 Module Cards ───────────────────────
def _draw_proxy_art(cv: tk.Canvas, accent: str) -> None:
    w, h = 200, 88
    cx, cy = w / 2, h / 2
    sheet_w, sheet_h = 100, 76
    sx0, sy0 = cx - sheet_w / 2, cy - sheet_h / 2
    cv.create_rectangle(sx0, sy0, sx0 + sheet_w, sy0 + sheet_h, fill="#1E2028", outline=theme.BORDER_LIGHT)
    cw, ch, gap = 22, 28, 4
    gx0 = cx - (3 * cw + 2 * gap) / 2
    gy0 = cy - (2 * ch + gap) / 2
    colors = ["#2A3648", "#35283C", "#293A35", "#3B3324", "#2B3244", "#3A2936"]
    idx = 0
    for r in range(2):
        for c in range(3):
            x0 = gx0 + c * (cw + gap)
            y0 = gy0 + r * (ch + gap)
            cv.create_rectangle(
                x0, y0, x0 + cw, y0 + ch,
                fill=colors[idx],
                outline=accent if idx == 1 else "#4B4F5E",
                width=2 if idx == 1 else 1,
            )
            cv.create_rectangle(x0 + 4, y0 + 4, x0 + cw - 4, y0 + 13, fill="#3D4354", outline="")
            cv.create_line(x0 + 4, y0 + 18, x0 + cw - 5, y0 + 18, fill="#5C6275", width=2)
            idx += 1
    L = 6
    for px, py, dx, dy in (
        (gx0, gy0, -1, -1),
        (gx0 + 3 * cw + 2 * gap, gy0, 1, -1),
        (gx0, gy0 + 2 * ch + gap, -1, 1),
        (gx0 + 3 * cw + 2 * gap, gy0 + 2 * ch + gap, 1, 1),
    ):
        cv.create_line(px + dx * 3, py, px + dx * (3 + L), py, fill=accent, width=2)
        cv.create_line(px, py + dy * 3, px, py + dy * (3 + L), fill=accent, width=2)


def _draw_box_art(cv: tk.Canvas, accent: str) -> None:
    ox, oy = 14, 10
    g, d, w, h = 8, 18, 38, 42
    x0, x1, x2, x3, x4, x5 = ox, ox + g, ox + g + d, ox + g + d + w, ox + g + 2 * d + w, ox + g + 2 * d + 2 * w
    y0, y1 = oy + 12, oy + 12 + h
    cv.create_rectangle(x1, y0, x5, y1, fill="#242733", outline="")
    cv.create_rectangle(x2, y0, x3, y1, fill="#302D22", outline="")
    cv.create_rectangle(x4, oy, x5, y0, fill="#242733", outline="")
    cv.create_rectangle(x2, y1, x3, y1 + 10, fill="#242733", outline="")
    cv.create_polygon(x1, y0, x0, y0 + 4, x0, y1 - 4, x1, y1, fill="#1E2029", outline=theme.DIE_CUT_COLOR, width=1.5)
    cut_col = theme.DIE_CUT_COLOR
    cv.create_line(x1, y0, x2, y0 - 7, x2, y0, x2 + 12, y0, fill=cut_col, width=1.5)
    cv.create_arc(x2 + 12, y0 - 5, x2 + 26, y0 + 5, start=180, extent=180, style="arc", outline=cut_col, width=1.5)
    cv.create_line(x2 + 26, y0, x3, y0, x3 + 4, y0 - 7, x4 - 4, y0 - 7, x4, y0, fill=cut_col, width=1.5)
    cv.create_line(x4, y0, x4, oy, x5, oy, x5, y1, x3, y1, x3, y1 + 10, x2, y1 + 10, x2, y1, x1, y1, fill=cut_col, width=1.5)
    for fx in (x1, x2, x3, x4):
        cv.create_line(fx, y0, fx, y1, fill=theme.ACCENT_BLUE, dash=(3, 3), width=1.5)
    ay = y0 + h / 2
    cv.create_line(x2 + 2, ay, x3 - 2, ay, fill=accent, arrow="both", width=2)
    cv.create_text((x2 + x3) / 2, ay - 8, text="3D", fill=accent, font=("Segoe UI", 8, "bold"))


def _draw_splitter_art(cv: tk.Canvas, accent: str) -> None:
    x0, y0 = 16, 10
    cols, rows = 4, 3
    cw, ch = 30, 22
    w, h = cols * cw, rows * ch
    cv.create_rectangle(x0, y0, x0 + w, y0 + h, fill="#222531", outline=theme.BORDER_LIGHT)
    num = 1
    for r in range(rows):
        for c in range(cols):
            cx0, cy0 = x0 + c * cw, y0 + r * ch
            skipped = (r == rows - 1 and c >= cols - 2)
            cv.create_rectangle(cx0 + 2, cy0 + 2, cx0 + cw - 2, cy0 + ch - 2, fill="#181920" if skipped else "#2A2D3D", outline="")
            if not skipped:
                cv.create_text(cx0 + cw / 2, cy0 + ch / 2, text=str(num), fill=accent if num == 1 else theme.FG_PRIMARY, font=("Segoe UI", 8, "bold"))
            num += 1
    for c in range(cols + 1):
        gx = x0 + c * cw
        cv.create_line(gx, y0 - 3, gx, y0 + h + 3, fill=accent, width=1.5, dash=(4, 2) if 0 < c < cols else ())
    for r in range(rows + 1):
        gy = y0 + r * ch
        cv.create_line(x0 - 3, gy, x0 + w + 3, gy, fill=accent, width=1.5, dash=(4, 2) if 0 < r < rows else ())


def _draw_pdf_extract_art(cv: tk.Canvas, accent: str) -> None:
    px0, py0, pw, ph = 14, 8, 54, 72
    cv.create_rectangle(px0, py0, px0 + pw, py0 + ph, fill="#1E2028", outline=theme.BORDER_LIGHT, width=1.5)
    cv.create_rectangle(px0 + 4, py0 + 4, px0 + 26, py0 + 14, fill=accent, outline="")
    cv.create_text(px0 + 15, py0 + 9, text="PDF", fill=theme.ON_ACCENT, font=("Segoe UI", 7, "bold"))
    for r in range(2):
        for c in range(2):
            cv.create_rectangle(px0 + 6 + c * 21, py0 + 19 + r * 24, px0 + 24 + c * 21, py0 + 40 + r * 24, fill="#2A2D3D", outline="#4E5368")
    cv.create_line(px0 + pw + 8, py0 + ph / 2, px0 + pw + 32, py0 + ph / 2, fill=accent, width=2.5, arrow=tk.LAST)
    ex0 = px0 + pw + 40
    for i, (dx, dy, col) in enumerate(((0, 4, "#2C3549"), (14, 11, "#362B45"), (28, 18, "#2A3D39"))):
        cv.create_rectangle(ex0 + dx, py0 + dy, ex0 + dx + 30, py0 + dy + 42, fill=col, outline=accent if i == 2 else theme.BORDER_LIGHT, width=2 if i == 2 else 1)
    cv.create_rectangle(ex0 + 38, py0 + 48, ex0 + 60, py0 + 61, fill=accent, outline="")
    cv.create_text(ex0 + 49, py0 + 54, text="×4", fill=theme.ON_ACCENT, font=("Segoe UI", 7, "bold"))


def _draw_booklet_art(cv: tk.Canvas, accent: str) -> None:
    x0, y0, sw, sh = 20, 12, 144, 68
    mid = x0 + sw / 2
    cv.create_rectangle(x0, y0, x0 + sw, y0 + sh, fill="#1E212B", outline=theme.BORDER_LIGHT, width=1.5)
    cv.create_rectangle(x0 + 6, y0 + 6, mid - 4, y0 + sh - 6, fill="#272A38", outline="#494E63")
    cv.create_rectangle(mid + 4, y0 + 6, x0 + sw - 6, y0 + sh - 6, fill="#233344", outline=accent, width=1.5)
    for i in range(4):
        ly = y0 + 16 + i * 9
        cv.create_line(x0 + 14, ly, mid - 12, ly, fill="#585E74", width=2)
    cv.create_rectangle(mid + 12, y0 + 14, x0 + sw - 14, y0 + 32, fill="#334B62", outline="")
    cv.create_text(x0 + sw * 0.25, y0 + sh - 15, text="S.8", fill=theme.FG_MUTED, font=("Consolas", 8, "bold"))
    cv.create_text(x0 + sw * 0.75, y0 + sh - 15, text="S.1", fill=accent, font=("Consolas", 8, "bold"))
    cv.create_line(mid, y0 - 4, mid, y0 + sh + 4, fill=accent, dash=(4, 2), width=2)
    for sy in (y0 + 20, y0 + sh - 20):
        cv.create_line(mid, sy - 4, mid, sy + 4, fill="#FFFFFF", width=3)


def _draw_board_art(cv: tk.Canvas, accent: str) -> None:
    x0, y0, bw, bh = 22, 10, 138, 72
    cv.create_rectangle(x0, y0, x0 + bw, y0 + bh, fill="#1F242D", outline=theme.BORDER_LIGHT)
    cv.create_oval(x0 + 16, y0 + 14, x0 + 64, y0 + 54, fill="#2A3E36", outline="")
    cv.create_polygon(x0 + 74, y0 + 16, x0 + 124, y0 + 22, x0 + 116, y0 + 60, x0 + 68, y0 + 56, fill="#3A3127", outline="")
    mx, my = x0 + bw / 2, y0 + bh / 2
    cv.create_rectangle(mx - 5, y0, mx + 5, y0 + bh, fill=accent, stipple="gray25", outline="")
    cv.create_rectangle(x0, my - 4, x0 + bw, my + 4, fill=accent, stipple="gray25", outline="")
    cv.create_line(mx, y0 - 3, mx, y0 + bh + 3, fill=accent, dash=(5, 2), width=1.5)
    cv.create_line(x0 - 3, my, x0 + bw + 3, my, fill=accent, dash=(5, 2), width=1.5)
    for cx, cy in ((mx, y0 + 14), (mx, y0 + bh - 14), (x0 + 34, my), (x0 + bw - 34, my)):
        cv.create_line(cx - 4, cy, cx + 4, cy, fill="#FF4D6D", width=1.5)
        cv.create_line(cx, cy - 4, cx, cy + 4, fill="#FF4D6D", width=1.5)


def _draw_token_art(cv: tk.Canvas, accent: str) -> None:
    """Round coin token + honeycomb hex tile + foldable standee trio."""
    # Left: Round 25mm token
    cv.create_oval(16, 22, 62, 68, fill="#26383F", outline=accent, width=2)
    cv.create_oval(23, 29, 55, 61, fill="#1C2A31", outline="#5E7B88", width=1)
    cv.create_text(39, 45, text="25", fill=accent, font=("Consolas", 9, "bold"))
    # Center: Flat-top Hex tile
    hcx, hcy, hr = 98, 45, 25
    pts = []
    for k in range(6):
        a = math.radians(60 * k)
        pts.extend([hcx + hr * math.cos(a), hcy + hr * math.sin(a)])
    cv.create_polygon(pts, fill="#2D3529", outline=accent, width=2)
    cv.create_text(hcx, hcy, text="HEX", fill=theme.FG_PRIMARY, font=("Segoe UI", 7, "bold"))
    # Right: Folded Standee strip
    sx0, sy0 = 138, 12
    cv.create_rectangle(sx0, sy0, sx0 + 30, sy0 + 66, fill="#282B38", outline=theme.BORDER_LIGHT, width=1.5)
    cv.create_oval(sx0 + 9, sy0 + 12, sx0 + 21, sy0 + 24, fill="#4E5874", outline="")
    cv.create_oval(sx0 + 9, sy0 + 42, sx0 + 21, sy0 + 54, fill=accent, outline="")
    cv.create_line(sx0 - 4, sy0 + 33, sx0 + 34, sy0 + 33, fill=theme.ACCENT_BLUE, dash=(3, 2), width=1.5)


def _draw_proto_art(cv: tk.Canvas, accent: str) -> None:
    """CSV table grid transforming into a styled TCG prototype card."""
    # Left: Mini CSV table
    tx0, ty0 = 16, 16
    cv.create_rectangle(tx0, ty0, tx0 + 64, ty0 + 56, fill="#1B1D26", outline=theme.BORDER_LIGHT)
    cv.create_rectangle(tx0, ty0, tx0 + 64, ty0 + 13, fill="#2B3042", outline="")
    cv.create_text(tx0 + 32, ty0 + 6, text="CSV", fill=accent, font=("Consolas", 7, "bold"))
    for r in range(1, 4):
        cv.create_line(tx0, ty0 + r * 14, tx0 + 64, ty0 + r * 14, fill="#303445")
    for c in (24, 46):
        cv.create_line(tx0 + c, ty0 + 13, tx0 + c, ty0 + 56, fill="#303445")
    # Arrow
    cv.create_line(tx0 + 70, ty0 + 28, tx0 + 96, ty0 + 28, fill=accent, width=2.5, arrow=tk.LAST)
    # Right: Rendered Card
    cx0, cy0 = tx0 + 104, 10
    cv.create_rectangle(cx0, cy0, cx0 + 48, cy0 + 68, fill="#242938", outline=accent, width=2)
    cv.create_rectangle(cx0 + 4, cy0 + 4, cx0 + 44, cy0 + 14, fill=accent, outline="")
    cv.create_oval(cx0 + 35, cy0 + 5, cx0 + 43, cy0 + 13, fill="#FFFFFF", outline="")
    cv.create_rectangle(cx0 + 4, cy0 + 17, cx0 + 44, cy0 + 38, fill="#353E54", outline="")
    cv.create_rectangle(cx0 + 4, cy0 + 41, cx0 + 44, cy0 + 63, fill="#1A1D26", outline="")
    cv.create_line(cx0 + 8, cy0 + 48, cx0 + 38, cy0 + 48, fill="#707890", width=2)
    cv.create_line(cx0 + 8, cy0 + 55, cx0 + 32, cy0 + 55, fill="#586075", width=2)


def _draw_pdf_tools_art(cv: tk.Canvas, accent: str) -> None:
    cx, cy = 96, 44
    cv.create_rectangle(cx - 76, cy - 35, cx + 76, cy + 35, fill="#1B1D25", outline=theme.BORDER_LIGHT)
    cv.create_oval(cx - 24, cy - 24, cx + 24, cy + 24, outline="#313646", dash=(3, 2))
    cv.create_line(cx - 42, cy, cx + 42, cy, fill=theme.FG_PRIMARY, width=1.5)
    cv.create_line(cx, cy - 28, cx, cy + 28, fill=theme.FG_PRIMARY, width=1.5)
    rx, ry = cx + 8, cy - 6
    cv.create_line(rx - 12, ry, rx + 12, ry, fill="#FF4D6D", width=2)
    cv.create_line(rx, ry - 12, rx, ry + 12, fill="#FF4D6D", width=2)
    cv.create_oval(rx - 5, ry - 5, rx + 5, ry + 5, outline="#FF4D6D", width=1.5)
    cv.create_line(cx, cy, rx, ry, fill=accent, width=2, arrow=tk.LAST)
    cv.create_rectangle(cx + 34, cy - 29, cx + 70, cy - 15, fill="#162B24", outline=accent)
    cv.create_text(cx + 52, cy - 22, text="0.0 mm", fill=accent, font=("Consolas", 7, "bold"))


class HomeHubView(tk.Frame):
    """Scrollable responsive 3x3 Startup Launcher Hub hosting all 9 PnP Studio modules."""

    def __init__(
        self,
        parent: tk.Misc,
        on_open_module: Callable[[str], None],
        on_switch_lang: Optional[Callable[[str], None]] = None,
    ):
        super().__init__(parent, bg=theme.BG_MAIN)
        self.on_open_module = on_open_module
        self.on_switch_lang = on_switch_lang

        scroll_outer, self._scroll_cv, scroll_inner = make_scrollable_frame(self, bg=theme.BG_MAIN, padx=0, pady=0)
        scroll_outer.pack(fill="both", expand=True)

        outer = tk.Frame(scroll_inner, bg=theme.BG_MAIN, padx=24, pady=18)
        outer.pack(fill="both", expand=True)

        center = tk.Frame(outer, bg=theme.BG_MAIN)
        center.pack(anchor="center")

        # ── Brand Hero Header + Language Switcher ────────────────────────────
        hero = tk.Frame(center, bg=theme.BG_MAIN)
        hero.pack(fill="x", padx=7, pady=(0, 16))
        logo_row = tk.Frame(hero, bg=theme.BG_MAIN)
        logo_row.pack(side="left")
        make_studio_logo(logo_row, size=44).pack(side="left", padx=(0, 14))
        title_box = tk.Frame(logo_row, bg=theme.BG_MAIN)
        title_box.pack(side="left")

        t_line = tk.Frame(title_box, bg=theme.BG_MAIN)
        t_line.pack(anchor="w")
        tk.Label(t_line, text="Ultimate PnP Studio", font=theme.FONT_H1, bg=theme.BG_MAIN, fg=theme.FG_PRIMARY).pack(
            side="left"
        )
        tk.Label(
            t_line,
            text=tr("v2.3 • 9 Modül"),
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.ACCENT_BLUE,
            padx=8,
            pady=2,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
        ).pack(side="left", padx=(10, 0), pady=(4, 0))

        tk.Label(
            title_box,
            text=tr("Eksiksiz masaüstü Print & Play stüdyosu: kart, kutu 3D, TTS, kitapçık, tahta, token, prototip ve PDF kalibrasyon"),
            font=theme.FONT_UI,
            bg=theme.BG_MAIN,
            fg=theme.FG_MUTED,
        ).pack(anchor="w")

        if self.on_switch_lang is not None:
            lang_box = tk.Frame(hero, bg=theme.BG_MAIN)
            lang_box.pack(side="right", anchor="center", padx=(16, 0))
            tk.Label(
                lang_box,
                text="🌐",
                font=theme.FONT_UI,
                bg=theme.BG_MAIN,
                fg=theme.FG_MUTED,
            ).pack(side="left", padx=(0, 6))
            self._lang_var = tk.StringVar(value=get_lang())
            Segmented(
                lang_box,
                [("TR", "tr"), ("EN", "en")],
                self._lang_var,
                command=lambda: self.on_switch_lang(self._lang_var.get()),
                font=theme.FONT_SMALL,
                height=28,
            ).pack(side="left")

        # ── Symmetric 3x3 Launcher Grid (9 Modules) ──────────────────────────
        grid = tk.Frame(center, bg=theme.BG_MAIN)
        grid.pack(fill="x", pady=(0, 14))

        specs = [
            (
                "proxy",
                "Proxy Kart PDF",
                "Kartları baskı şablonuna oturt, Gutterfold veya çift yüzlü kesim işaretli PDF hazırla.",
                ["Gutterfold & Duplex", "Mirror Bleed & Kenar", "Yazıcı Profili", "DPI Preflight"],
                theme.ACCENT_BLUE,
                _draw_proxy_art,
            ),
            (
                "box",
                "Kutu Tasarımcısı & 3D",
                "5 kutu/aksesuar şablonu, canlı 3D katlanmış önizleme ve Foamcore bölme kesim listesi.",
                ["5 Şablon (Slipcase/Tepsi)", "İnteraktif 3D Önizleme", "Foamcore Kesim", "PDF • SVG • PNG"],
                theme.WARNING_AMBER,
                _draw_box_art,
            ),
            (
                "splitter",
                "TTS Görsel Bölücü",
                "TTS raw sheet, .json mod kaydı veya PDF sayfasını böl, toplu kuyrukla kaydet.",
                ["TTS .json Okuyucu", "Batch Sheet Kuyruğu", "PDF Sayfa Bölme", "Piksel Çizgi Ayarı"],
                theme.DANGER_RED,
                _draw_splitter_art,
            ),
            (
                "pdf_extract",
                "PDF Kart Çıkarıcı",
                "PnP PDF'lerinden gömülü kartları kayıpsız ayıkla veya sayfaları yüksek DPI ızgarayla böl.",
                ["Kayıpsız Gömülü Ripper", "Adet Sayacı (_x4)", "PDF Izgara Kesici", "Proxy'e Tek Tık"],
                theme.ACCENT_PURPLE,
                _draw_pdf_extract_art,
            ),
            (
                "booklet",
                "Kural Kitapçığı (Booklet)",
                "Normal PDF'leri A5, A6 Cep veya A7 Mini zımbalı Saddle-Stitch kitapçığa vektör çevir.",
                ["A5 • A6 • A7 Booklet", "Creep & Arka Kapak", "Kısa / Uzun Kenar", "Canlı Yaprak Önizleme"],
                "#38BDF8",
                _draw_booklet_art,
            ),
            (
                "board",
                "Oyun Tahtası Bölücü",
                "Büyük oyun tahtalarını veya PDF haritalarını fiziksel mm ölçekle A4/A3 parçalarına böl.",
                ["Fiziksel mm Ölçek", "Mukavva Sarma Bleed", "Hizalama Artısı (+)", "Canlı Parça Haritası"],
                "#FB923C",
                _draw_board_art,
            ),
            (
                "tokens",
                "Token, Hex & Standee",
                "Yuvarlak delgeç tokenları, sıkı petek Hex karoları ve katlanabilir ayaklı Standee'ler bas.",
                ["19/25/32/50 mm Token", "Petek Hex Dizilim", "Katlanır Standee", "Çift Yüzlü Profil"],
                "#2DD4BF",
                _draw_token_art,
            ),
            (
                "prototyper",
                "CSV Kart Prototipleyici",
                "CSV tablodan veya yerleşik editörden 300 DPI prototip/çeviri kartları üret, Proxy'e aktar.",
                ["Excel / UTF-8 CSV", "3 Kart Teması", "Canlı Kart Editörü", "Adetli Proxy Aktarımı"],
                "#E879F9",
                _draw_proto_art,
            ),
            (
                "pdf_tools",
                "Kalibrasyon & PDF Araçları",
                "Duplex kalibrasyon, dış PDF hizalama, ön+arka karıştırma, gri tonlama ve Görseller→PDF.",
                ["Kalibrasyon & BackAlign", "Görsel→PDF (A4/A5)", "Kendi Boyutu (Maks A4)", "Interleave & Gri"],
                theme.SUCCESS_GREEN,
                _draw_pdf_tools_art,
            ),
        ]

        for idx, (mod_id, title, sub, tags, accent, art_fn) in enumerate(specs):
            r, c = divmod(idx, 3)
            grid.grid_columnconfigure(c, weight=1, uniform="hubcol")
            card = _ModuleCard(
                grid,
                title=title,
                subtitle=sub,
                tags=tags,
                accent=accent,
                draw_art=art_fn,
                on_open=lambda m=mod_id: self.on_open_module(m),
                wrap_px=275,
            )
            card.grid(row=r, column=c, sticky="nsew", padx=7, pady=7)

        # ── Connected Workflow & Profiles Status Strip ───────────────────────
        flow = tk.Frame(
            center,
            bg=theme.BG_SURFACE,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
            padx=16,
            pady=9,
        )
        flow.pack(fill="x", padx=7)

        tk.Label(flow, text="PnP İş Akışı:", font=theme.FONT_BOLD, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY).pack(
            side="left", padx=(0, 8)
        )
        for txt, col in (
            ("1. TTS / PDF / CSV", theme.ACCENT_PURPLE),
            ("→", theme.FG_DIM),
            ("2. Proxy / Kitapçık / Tahta / Token", theme.ACCENT_BLUE),
            ("→", theme.FG_DIM),
            ("3. Duplex Kalibrasyon", theme.SUCCESS_GREEN),
            ("→", theme.FG_DIM),
            ("4. 3D Kutu & Foamcore", theme.WARNING_AMBER),
        ):
            tk.Label(flow, text=txt, font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=col).pack(side="left", padx=3)

        self._profile_badge = tk.Label(
            flow,
            text="",
            font=theme.FONT_SMALL,
            bg=theme.BG_PANEL,
            fg=theme.SUCCESS_GREEN,
            padx=8,
            pady=2,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
        )
        self._profile_badge.pack(side="right", padx=(8, 0))
        tk.Label(
            flow,
            text="Sürükle-bırak tüm modüllerde aktif",
            font=theme.FONT_SMALL,
            bg=theme.BG_SURFACE,
            fg=theme.FG_MUTED,
        ).pack(side="right")

        # ── 100% Offline & Privacy Guarantee Banner ──────────────────────────
        privacy = tk.Frame(
            center,
            bg="#15241F",
            highlightbackground="#255444",
            highlightthickness=1,
            padx=16,
            pady=8,
        )
        privacy.pack(fill="x", padx=7, pady=(8, 0))
        tk.Label(
            privacy,
            text=tr("🔒 %100 Çevrimdışı • İnternet erişimi yoktur, verilerinizi toplamaz"),
            font=theme.FONT_BOLD,
            bg="#15241F",
            fg=theme.SUCCESS_GREEN,
        ).pack(side="left")
        tk.Label(
            privacy,
            text=tr("Tüm dosyalarınız yalnızca kendi bilgisayarınızda işlenir"),
            font=theme.FONT_SMALL,
            bg="#15241F",
            fg=theme.FG_MUTED,
        ).pack(side="right")

        self._refresh_status_strip()
        get_settings().subscribe(self._on_settings_changed)

    def _on_settings_changed(self) -> None:
        try:
            self.after(0, self._refresh_status_strip)
        except Exception:
            pass

    def _refresh_status_strip(self) -> None:
        try:
            cnt = len(get_settings().list_profiles())
            self._profile_badge.config(text=tr(f"Yazıcı Profili: {cnt}"))
        except Exception:
            pass

    def on_show(self) -> None:
        self._refresh_status_strip()

    def handle_mousewheel(self, event) -> bool:
        try:
            bbox = self._scroll_cv.bbox("all")
            if bbox and (bbox[3] - bbox[1]) > self._scroll_cv.winfo_height() + 4:
                self._scroll_cv.yview_scroll(int(-1 * (event.delta / 120)), "units")
                return True
        except Exception:
            pass
        return False
