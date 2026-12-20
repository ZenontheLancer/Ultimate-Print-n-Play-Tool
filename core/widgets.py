"""Reusable custom dark-studio UI widgets with LRU-cached anti-aliased graphics."""

from __future__ import annotations

from collections import OrderedDict
import tkinter as tk
from tkinter import font as tkfont, ttk
from typing import Callable, Optional
from PIL import Image, ImageDraw, ImageTk

from core import theme
from core.i18n import tr

# ── Bounded LRU cache for rounded-rectangle PhotoImages (ss=2 for 4x speed) ──
_RR_CACHE: OrderedDict[tuple, ImageTk.PhotoImage] = OrderedDict()
_RR_CACHE_MAX = 512


def widget_bg(w: tk.Misc, default: str = theme.BG_SURFACE) -> str:
    try:
        return str(w.cget("bg"))
    except Exception:
        return default


def rr_photo(
    w: int,
    h: int,
    radius: int,
    fill: str,
    outline: Optional[str] = None,
    ow: int = 1,
) -> ImageTk.PhotoImage:
    """Anti-aliased rounded rectangle PhotoImage backed by an LRU cache (ss=2)."""
    w, h = max(2, int(w)), max(2, int(h))
    key = (w, h, radius, fill, outline, ow)
    ph = _RR_CACHE.get(key)
    if ph is not None:
        _RR_CACHE.move_to_end(key)
        return ph

    ss = 2
    W, H = w * ss, h * ss
    r = int(min(radius, w / 2, h / 2) * ss)
    fr, fg_, fb = theme.hex_to_rgb(fill)
    if outline:
        orr, og, ob = theme.hex_to_rgb(outline)
        im = Image.new("RGBA", (W, H), (orr, og, ob, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([0, 0, W - 1, H - 1], radius=r, fill=(orr, og, ob, 255))
        o = ow * ss
        d.rounded_rectangle(
            [o, o, W - 1 - o, H - 1 - o],
            radius=max(0, r - o),
            fill=(fr, fg_, fb, 255),
        )
    else:
        im = Image.new("RGBA", (W, H), (fr, fg_, fb, 0))
        ImageDraw.Draw(im).rounded_rectangle(
            [0, 0, W - 1, H - 1], radius=r, fill=(fr, fg_, fb, 255)
        )
    im = im.resize((w, h), Image.LANCZOS)
    ph = ImageTk.PhotoImage(im)

    _RR_CACHE[key] = ph
    if len(_RR_CACHE) > _RR_CACHE_MAX:
        _RR_CACHE.popitem(last=False)
    return ph


class RoundButton(tk.Canvas):
    """Flat rounded-corner button compatible with tk.Button's text/state/command API."""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Optional[Callable],
        bg: str,
        fg: str,
        hover_bg: str,
        press_bg: Optional[str] = None,
        font=None,
        padx: int = 14,
        pady: int = 6,
        width: Optional[int] = None,
        radius: int = 7,
        outline: Optional[str] = None,
        disabled_bg: str = "#272830",
        disabled_fg: str = "#666A78",
    ):
        text = tr(text)
        self.font_spec = font or theme.FONT_BOLD
        self.f = tkfont.Font(parent, font=self.font_spec)
        self._fixed_width = width
        self._padx = padx
        self._pady = pady
        tw = self.f.measure("0") * width if width else self.f.measure(text)
        w = tw + 2 * padx
        h = self.f.metrics("linespace") + 2 * pady + 2
        super().__init__(
            parent,
            width=w,
            height=h,
            bg=widget_bg(parent),
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.label_text = text
        self.cmd = command
        self.btn_state = "normal"
        self.c_bg, self.c_fg, self.c_hover = bg, fg, hover_bg
        self.c_press = press_bg or hover_bg
        self.c_dis_bg, self.c_dis_fg = disabled_bg, disabled_fg
        self.c_outline = outline
        self.radius = radius
        self.is_hover = False
        self.is_down = False
        self.img: Optional[ImageTk.PhotoImage] = None

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Configure>", lambda e: self._redraw())
        self._redraw()

    def configure(self, cnf=None, **kw):
        if cnf:
            kw.update(cnf)
        redraw = False
        if "text" in kw:
            self.label_text = tr(kw.pop("text"))
            redraw = True
        if "state" in kw:
            self.btn_state = kw.pop("state")
            super().configure(cursor="arrow" if self.btn_state == "disabled" else "hand2")
            redraw = True
        if "command" in kw:
            self.cmd = kw.pop("command")
        if "bg_color" in kw:
            self.c_bg = kw.pop("bg_color")
            redraw = True
        if "fg_color" in kw:
            self.c_fg = kw.pop("fg_color")
            redraw = True
        if "hover_bg" in kw:
            self.c_hover = kw.pop("hover_bg")
            redraw = True
        if "outline_color" in kw:
            self.c_outline = kw.pop("outline_color")
            redraw = True
        if kw:
            super().configure(**kw)
        if redraw:
            self._redraw()

    config = configure

    def cget(self, key: str):
        if key == "state":
            return self.btn_state
        if key == "text":
            return self.label_text
        return super().cget(key)

    def invoke(self) -> None:
        if self.btn_state != "disabled" and self.cmd:
            self.cmd()

    def _redraw(self) -> None:
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10:
            w = self.winfo_reqwidth()
        if h < 10:
            h = self.winfo_reqheight()
        if self.btn_state == "disabled":
            fill, fg = self.c_dis_bg, self.c_dis_fg
        elif self.is_down:
            fill, fg = self.c_press, self.c_fg
        elif self.is_hover:
            fill, fg = self.c_hover, self.c_fg
        else:
            fill, fg = self.c_bg, self.c_fg
        self.delete("all")
        self.img = rr_photo(
            w,
            h,
            self.radius,
            fill,
            self.c_outline if self.btn_state != "disabled" else None,
        )
        self.create_image(0, 0, image=self.img, anchor="nw")
        self.create_text(w / 2, h / 2, text=self.label_text, fill=fg, font=self.font_spec)

    def _on_enter(self, _e):
        self.is_hover = True
        self._redraw()

    def _on_leave(self, _e):
        self.is_hover = False
        self.is_down = False
        self._redraw()

    def _on_press(self, _e):
        if self.btn_state == "disabled":
            return
        self.is_down = True
        self.focus_set()
        self._redraw()

    def _on_release(self, e):
        was = self.is_down
        self.is_down = False
        self._redraw()
        if (
            was
            and self.btn_state != "disabled"
            and self.cmd
            and 0 <= e.x <= self.winfo_width()
            and 0 <= e.y <= self.winfo_height()
        ):
            self.cmd()


class Switch(tk.Canvas):
    """Toggle switch bound to a tk.BooleanVar."""

    def __init__(self, parent: tk.Misc, variable: tk.BooleanVar, command: Optional[Callable] = None):
        super().__init__(
            parent,
            width=40,
            height=22,
            bg=widget_bg(parent),
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.var, self.cmd = variable, command
        self.imgs: list[ImageTk.PhotoImage] = []
        self.bind("<Button-1>", self.toggle)
        variable.trace_add("write", lambda *a: self._safe_redraw())
        self._redraw()

    def toggle(self, _e=None):
        self.var.set(not self.var.get())
        if self.cmd:
            self.cmd()

    def _safe_redraw(self):
        try:
            self._redraw()
        except tk.TclError:
            pass

    def _redraw(self):
        on = bool(self.var.get())
        self.delete("all")
        track = rr_photo(40, 22, 11, theme.ACCENT_BLUE if on else theme.BTN_SEC_HOVER)
        knob = rr_photo(16, 16, 8, "#F5F7FA" if on else theme.FG_MUTED)
        self.imgs = [track, knob]
        self.create_image(0, 0, image=track, anchor="nw")
        self.create_image(21 if on else 3, 3, image=knob, anchor="nw")


class Segmented(tk.Canvas):
    """Multi-choice segmented pill bar bound to a tk.Variable."""

    def __init__(
        self,
        parent: tk.Misc,
        options: list[tuple[str, object]],
        variable: tk.Variable,
        command: Optional[Callable] = None,
        font=None,
        height: int = 30,
        pad: int = 3,
    ):
        self.options = [(tr(lbl), val) for lbl, val in options]
        self.var, self.cmd = variable, command
        self.pad = pad
        self.font_spec = font or theme.FONT_UI
        base = self.font_spec
        self.bold_spec = (base[0], base[1], "bold")
        f = tkfont.Font(parent, font=self.bold_spec)
        want = sum(f.measure(lbl) + 18 for lbl, _ in self.options) + 2 * pad
        super().__init__(
            parent,
            width=want,
            height=height,
            bg=widget_bg(parent),
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.hover = -1
        self.imgs: list[ImageTk.PhotoImage] = []
        self.bind("<Button-1>", self._click)
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", self._leave)
        self.bind("<Configure>", lambda e: self._safe_redraw())
        variable.trace_add("write", lambda *a: self._safe_redraw())
        self._redraw()

    def _index_at(self, x: int) -> int:
        W = self.winfo_width() if self.winfo_width() > 10 else self.winfo_reqwidth()
        seg = (W - 2 * self.pad) / len(self.options)
        return max(0, min(len(self.options) - 1, int((x - self.pad) // seg)))

    def _click(self, e):
        self.var.set(self.options[self._index_at(e.x)][1])
        if self.cmd:
            self.cmd()

    def _motion(self, e):
        i = self._index_at(e.x)
        if i != self.hover:
            self.hover = i
            self._safe_redraw()

    def _leave(self, _e):
        self.hover = -1
        self._safe_redraw()

    def _safe_redraw(self):
        try:
            self._redraw()
        except tk.TclError:
            pass

    def _redraw(self):
        W = self.winfo_width() if self.winfo_width() > 10 else self.winfo_reqwidth()
        H = self.winfo_height() if self.winfo_height() > 10 else self.winfo_reqheight()
        try:
            cur = self.var.get()
        except tk.TclError:
            cur = None
        n = len(self.options)
        seg = (W - 2 * self.pad) / n
        self.delete("all")
        self.imgs = [rr_photo(W, H, 8, theme.BG_INPUT, theme.BORDER_COLOR)]
        self.create_image(0, 0, image=self.imgs[0], anchor="nw")
        for i, (label, value) in enumerate(self.options):
            x0 = self.pad + round(i * seg)
            x1 = self.pad + round((i + 1) * seg)
            selected = cur == value
            hovered = i == self.hover and not selected
            if selected or hovered:
                ph = rr_photo(
                    x1 - x0,
                    H - 2 * self.pad,
                    6,
                    theme.ACCENT_BLUE if selected else theme.BTN_SECONDARY,
                )
                self.imgs.append(ph)
                self.create_image(x0, self.pad, image=ph, anchor="nw")
            self.create_text(
                (x0 + x1) / 2,
                H / 2,
                text=label,
                fill=theme.ON_ACCENT if selected else (theme.FG_PRIMARY if hovered else theme.FG_MUTED),
                font=self.bold_spec if selected else self.font_spec,
            )


class StepperBox(tk.Frame):
    """Compact bordered [−] center [+] stepper control."""

    def __init__(self, parent: tk.Misc, on_minus: Callable, on_plus: Callable, repeat: bool = True):
        super().__init__(
            parent,
            bg=theme.BG_INPUT,
            highlightbackground=theme.BORDER_COLOR,
            highlightthickness=1,
        )
        self.center = tk.Frame(self, bg=theme.BG_INPUT)
        self.btn_minus = self._mk("−", on_minus, repeat)
        self.btn_minus.pack(side="left", fill="y")
        self.btn_plus = self._mk("+", on_plus, repeat)
        self.btn_plus.pack(side="right", fill="y")
        self.center.pack(side="left", fill="both", expand=True)

    def _mk(self, sym: str, cb: Callable, repeat: bool) -> tk.Label:
        lbl = tk.Label(
            self,
            text=sym,
            width=3,
            bg=theme.BTN_SECONDARY,
            fg=theme.FG_PRIMARY,
            font=("Segoe UI", 11, "bold"),
            cursor="hand2",
        )
        st: dict[str, Optional[str]] = {"id": None}

        def stop(_e=None):
            if st["id"]:
                try:
                    self.after_cancel(st["id"])
                except Exception:
                    pass
                st["id"] = None

        def tick():
            cb()
            st["id"] = self.after(70, tick)

        def press(_e):
            cb()
            if repeat:
                st["id"] = self.after(380, tick)

        lbl.bind("<ButtonPress-1>", press)
        lbl.bind("<ButtonRelease-1>", stop)
        lbl.bind("<Enter>", lambda e: lbl.config(bg=theme.BTN_SEC_HOVER))
        lbl.bind("<Leave>", lambda e: (stop(), lbl.config(bg=theme.BTN_SECONDARY)))
        return lbl


def number_stepper(
    parent: tk.Misc,
    var: tk.Variable,
    step: float,
    lo: float,
    hi: float,
    integer: bool = False,
    on_change: Optional[Callable] = None,
    width: int = 6,
    repeat: bool = True,
    on_highlight: Optional[Callable[[bool], None]] = None,
) -> StepperBox:
    """Numeric stepper bound to a tk.Variable. Supports hover/focus highlight callback."""

    def read() -> float:
        try:
            return float(str(ent.get()).replace(",", ".").strip())
        except ValueError:
            try:
                return float(var.get())
            except Exception:
                return float(lo)

    def write(v: float) -> None:
        v = max(lo, min(hi, v))
        val = int(round(v)) if integer else round(v, 2)
        var.set(val)
        if on_change:
            on_change()

    box = StepperBox(parent, lambda: write(read() - step), lambda: write(read() + step), repeat)
    ent = tk.Entry(
        box.center,
        textvariable=var,
        width=width,
        justify="center",
        bg=theme.BG_INPUT,
        fg=theme.FG_PRIMARY,
        insertbackground=theme.FG_PRIMARY,
        relief="flat",
        bd=0,
        highlightthickness=0,
        font=theme.FONT_UI,
    )
    ent.pack(fill="both", expand=True, ipady=4)
    ent.bind("<Return>", lambda e: write(read()))

    def _on_focus_in(_e):
        box.config(highlightbackground=theme.ACCENT_BLUE)
        if on_highlight:
            on_highlight(True)

    def _on_focus_out(_e):
        box.config(highlightbackground=theme.BORDER_COLOR)
        write(read())
        if on_highlight:
            on_highlight(False)

    ent.bind("<FocusIn>", _on_focus_in)
    ent.bind("<FocusOut>", _on_focus_out)

    if on_highlight:
        for w in (box, ent, box.btn_minus, box.btn_plus):
            w.bind("<Enter>", lambda e: on_highlight(True), add="+")
            w.bind("<Leave>", lambda e: on_highlight(False), add="+")

    box.entry = ent  # type: ignore[attr-defined]
    return box


# ── Layout & Helper Factories ────────────────────────────────────────────────
def make_btn(
    parent: tk.Misc,
    text: str,
    command: Optional[Callable],
    kind: str = "secondary",
    font=None,
    width: Optional[int] = None,
    pady: int = 6,
    padx: int = 14,
    radius: int = 7,
) -> RoundButton:
    """kind: primary | secondary | danger | warn | ghost | success"""
    pbg = widget_bg(parent)
    if kind == "primary":
        kw = dict(bg=theme.ACCENT_BLUE, fg=theme.ON_ACCENT, hover_bg=theme.ACCENT_HOVER, press_bg=theme.ACCENT_PRESS)
    elif kind == "warn":
        kw = dict(bg=theme.WARNING_AMBER, fg=theme.ON_WARNING, hover_bg=theme.WARNING_HOVER, press_bg="#D9A91E")
    elif kind == "danger":
        kw = dict(bg=theme.DANGER_SOFT, fg=theme.DANGER_TEXT, hover_bg=theme.DANGER_SOFT_HOVER)
    elif kind == "success":
        kw = dict(bg=theme.SUCCESS_SOFT, fg=theme.SUCCESS_GREEN, hover_bg="#24473D", outline=theme.SUCCESS_GREEN)
    elif kind == "ghost":
        kw = dict(bg=pbg, fg=theme.FG_PRIMARY, hover_bg=theme.BTN_SECONDARY, outline=theme.BORDER_COLOR)
    else:
        kw = dict(bg=theme.BTN_SECONDARY, fg=theme.FG_PRIMARY, hover_bg=theme.BTN_SEC_HOVER)
    return RoundButton(
        parent,
        text,
        command,
        font=font or theme.FONT_BOLD,
        width=width,
        pady=pady,
        padx=padx,
        radius=radius,
        **kw,
    )


def make_card_section(
    parent: tk.Misc,
    title: Optional[str] = None,
    hint: Optional[str] = None,
    expand: bool = False,
) -> tk.Frame:
    """Bordered surface container grouping related settings."""
    outer = tk.Frame(
        parent,
        bg=theme.BG_SURFACE,
        highlightbackground=theme.BORDER_COLOR,
        highlightthickness=1,
    )
    outer.pack(fill="both" if expand else "x", expand=expand, pady=(0, 10))
    if title:
        head = tk.Frame(outer, bg=theme.BG_SURFACE)
        head.pack(fill="x", padx=12, pady=(10, 0))
        tk.Label(head, text=tr(title), font=theme.FONT_TITLE, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY).pack(side="left")
        if hint:
            tk.Label(head, text=tr(hint), font=theme.FONT_SMALL, bg=theme.BG_SURFACE, fg=theme.FG_MUTED).pack(side="right")
    body = tk.Frame(outer, bg=theme.BG_SURFACE)
    body.pack(fill="both", expand=True, padx=12, pady=(8, 12))
    return body


def make_row(parent: tk.Misc, label: str, pady: int = 4, on_highlight: Optional[Callable[[bool], None]] = None) -> tk.Frame:
    row = tk.Frame(parent, bg=theme.BG_SURFACE)
    row.pack(fill="x", pady=pady)
    lbl = tk.Label(row, text=tr(label), font=theme.FONT_UI, bg=theme.BG_SURFACE, fg=theme.FG_PRIMARY)
    lbl.pack(side="left")
    if on_highlight:
        row.bind("<Enter>", lambda e: on_highlight(True), add="+")
        row.bind("<Leave>", lambda e: on_highlight(False), add="+")
        lbl.bind("<Enter>", lambda e: on_highlight(True), add="+")
        lbl.bind("<Leave>", lambda e: on_highlight(False), add="+")
    return row


def make_field_label(parent: tk.Misc, text: str, pady=(0, 0), bg: Optional[str] = None) -> tk.Label:
    lbl = tk.Label(parent, text=tr(text), font=theme.FONT_UI, bg=bg or widget_bg(parent), fg=theme.FG_MUTED)
    lbl.pack(anchor="w", pady=pady)
    return lbl


def style_entry(ent: tk.Entry) -> None:
    ent.configure(
        bg=theme.BG_INPUT,
        fg=theme.FG_PRIMARY,
        insertbackground=theme.FG_PRIMARY,
        relief=tk.FLAT,
        highlightthickness=1,
        highlightbackground=theme.BORDER_COLOR,
        highlightcolor=theme.ACCENT_BLUE,
        font=theme.FONT_UI,
    )


def make_text(parent: tk.Misc, **kw) -> tuple[tk.Frame, tk.Text]:
    wrap = tk.Frame(
        parent,
        bg=theme.BG_INPUT,
        highlightbackground=theme.BORDER_COLOR,
        highlightthickness=1,
    )
    text = tk.Text(
        wrap,
        bg=theme.BG_INPUT,
        fg=theme.FG_PRIMARY,
        insertbackground=theme.FG_PRIMARY,
        selectbackground=theme.ACCENT_BLUE,
        selectforeground=theme.ON_ACCENT,
        relief="flat",
        bd=0,
        padx=8,
        pady=6,
        wrap="word",
        highlightthickness=0,
        **kw,
    )
    sb = ttk.Scrollbar(wrap, orient="vertical", command=text.yview)
    text.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    text.pack(side="left", fill="both", expand=True)
    text.bind("<FocusIn>", lambda e: wrap.config(highlightbackground=theme.ACCENT_BLUE))
    text.bind("<FocusOut>", lambda e: wrap.config(highlightbackground=theme.BORDER_COLOR))
    return wrap, text


def make_listbox(parent: tk.Misc, height: int = 4) -> tuple[tk.Frame, tk.Listbox]:
    wrap = tk.Frame(
        parent,
        bg=theme.BG_INPUT,
        highlightbackground=theme.BORDER_COLOR,
        highlightthickness=1,
    )
    lb = tk.Listbox(
        wrap,
        height=height,
        exportselection=False,
        activestyle="none",
        bg=theme.BG_INPUT,
        fg=theme.FG_PRIMARY,
        selectbackground=theme.ACCENT_BLUE,
        selectforeground=theme.ON_ACCENT,
        relief="flat",
        bd=0,
        highlightthickness=0,
        font=theme.FONT_UI,
    )
    sb = ttk.Scrollbar(wrap, orient="vertical", command=lb.yview)
    lb.config(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    lb.pack(side="left", fill="both", expand=True, padx=2, pady=2)
    return wrap, lb


def make_scrollable_frame(
    parent: tk.Misc, bg: str = theme.BG_PANEL, padx: int = 12, pady: int = 12
) -> tuple[tk.Frame, tk.Canvas, tk.Frame]:
    """Returns (outer_frame, canvas, inner_frame) with automatic width sync and vertical scroll."""
    outer = tk.Frame(parent, bg=bg)
    canvas = tk.Canvas(outer, bg=bg, highlightthickness=0, bd=0)
    scrollbar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
    inner = tk.Frame(canvas, bg=bg, padx=padx, pady=pady)
    inner_id = canvas.create_window((0, 0), window=inner, anchor="nw")

    inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.bind("<Configure>", lambda e: canvas.itemconfig(inner_id, width=e.width))
    canvas.configure(yscrollcommand=scrollbar.set)

    canvas.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")
    return outer, canvas, inner


def make_studio_logo(parent: tk.Misc, size: int = 38) -> tk.Canvas:
    """Compact PnP Studio mark: card + four CMYK crop marks."""
    cv = tk.Canvas(parent, width=size, height=size, bg=widget_bg(parent), highlightthickness=0, bd=0)
    s = size / 42.0
    bg_img = rr_photo(size, size, max(6, int(10 * s)), theme.BG_SURFACE, theme.BORDER_COLOR)
    card_w, card_h = max(8, int(15 * s)), max(12, int(21 * s))
    card_img = rr_photo(card_w, card_h, max(2, int(3 * s)), "#F4F5F7")
    cv._logo_imgs = [bg_img, card_img]  # type: ignore[attr-defined]
    cv.create_image(0, 0, image=bg_img, anchor="nw")
    x0 = int((size - card_w) / 2)
    y0 = int((size - card_h) / 2)
    x1, y1 = x0 + card_w, y0 + card_h
    cv.create_image(x0, y0, image=card_img, anchor="nw")
    g, L = max(1, int(2 * s)), max(3, int(5 * s))
    for cx, cy, dx, dy, col in (
        (x0, y0, -1, -1, theme.ACCENT_BLUE),
        (x1, y0, 1, -1, theme.DANGER_RED),
        (x0, y1, -1, 1, theme.WARNING_AMBER),
        (x1, y1, 1, 1, theme.FG_MUTED),
    ):
        cv.create_line(cx + dx * g, cy, cx + dx * (g + L), cy, fill=col, width=2)
        cv.create_line(cx, cy + dy * g, cx, cy + dy * (g + L), fill=col, width=2)
    return cv
