"""Shared theme palette, typography, ttk styles, and OS helpers for Ultimate PnP Studio."""

from __future__ import annotations

import ctypes
import os
import sys
import tkinter as tk
from tkinter import font as tkfont, ttk

# ── Color System: Graphite canvas + CMY printing inks ────────────────────────
BG_MAIN           = "#17181C"   # App background
BG_PANEL          = "#1E1F25"   # Tab / gallery / side panels
BG_SURFACE        = "#25262D"   # Card / setting groups
BG_ELEVATED       = "#2C2E37"   # Elevated interactive cards (Hub)
BG_INPUT          = "#131419"   # Entry / text / listbox fill
BG_CANVAS         = "#101115"   # Preview workbench background
FG_PRIMARY        = "#ECEDF0"
FG_MUTED          = "#8F93A1"
FG_DIM            = "#5E6270"
BORDER_COLOR      = "#34363F"
BORDER_LIGHT      = "#454856"

ACCENT_BLUE       = "#34C3E8"   # Cyan -> primary action / selection
ACCENT_HOVER      = "#5AD2F0"
ACCENT_PRESS      = "#22A9CC"
ON_ACCENT         = "#04222B"

SUCCESS_GREEN     = "#4FD1A1"
SUCCESS_SOFT      = "#1B352D"

WARNING_AMBER     = "#F2C12E"   # Yellow -> preview / highlight
WARNING_HOVER     = "#FFD451"
ON_WARNING        = "#261E03"

DANGER_RED        = "#D6347F"   # Magenta -> remove / badge / cut accent
DANGER_SOFT       = "#3A2132"
DANGER_SOFT_HOVER = "#4D2A41"
DANGER_TEXT       = "#FF86BC"

ACCENT_PURPLE     = "#9F7AEA"   # Extra accent for hub / splitter
BTN_SECONDARY     = "#2F313A"
BTN_SEC_HOVER     = "#3B3E49"

# Die-line colors on dark preview canvas
DIE_CUT_COLOR     = "#FF6B8B"   # Solid cut lines
DIE_FOLD_COLOR    = "#34C3E8"   # Dashed fold/crease lines
DIE_DIM_COLOR     = "#F2C12E"   # Active dimension arrow highlight
DIE_GLUE_FILL     = "#2A2D38"   # Glue tab tint
DIE_PAGE_COLOR    = "#4FD1A1"   # Paper boundary outline
DIE_OVERFLOW_COL  = "#FF4D6D"   # Overflow warning outline

# ── Typography ───────────────────────────────────────────────────────────────
FONT_UI    = ("Segoe UI", 9)
FONT_BOLD  = ("Segoe UI", 9, "bold")
FONT_SMALL = ("Segoe UI", 8)
FONT_TITLE = ("Segoe UI", 10, "bold")
FONT_BRAND = ("Segoe UI", 14, "bold")
FONT_H1    = ("Segoe UI", 20, "bold")
FONT_H2    = ("Segoe UI", 13, "bold")
FONT_STAT  = ("Segoe UI", 16, "bold")
FONT_CTA   = ("Segoe UI", 11, "bold")
FONT_MONO  = ("Consolas", 10)
FONT_MONO_SM = ("Consolas", 9)

DISPLAY_FAMILY = "Segoe UI"


def init_fonts(root: tk.Tk) -> None:
    """Use Bahnschrift (technical DIN-style) for headings on Windows 10+ when available."""
    global FONT_TITLE, FONT_BRAND, FONT_H1, FONT_H2, FONT_STAT, FONT_CTA, DISPLAY_FAMILY
    try:
        fams = set(tkfont.families(root))
    except Exception:
        fams = set()
    if "Bahnschrift SemiBold" in fams:
        DISPLAY_FAMILY = "Bahnschrift SemiBold"
        FONT_TITLE = ("Bahnschrift SemiBold", 10)
        FONT_BRAND = ("Bahnschrift SemiBold", 15)
        FONT_H1    = ("Bahnschrift SemiBold", 22)
        FONT_H2    = ("Bahnschrift SemiBold", 13)
        FONT_STAT  = ("Bahnschrift SemiBold", 17)
        FONT_CTA   = ("Bahnschrift SemiBold", 12)
    elif "Bahnschrift" in fams:
        DISPLAY_FAMILY = "Bahnschrift"
        FONT_TITLE = ("Bahnschrift", 10, "bold")
        FONT_BRAND = ("Bahnschrift", 15, "bold")
        FONT_H1    = ("Bahnschrift", 22, "bold")
        FONT_H2    = ("Bahnschrift", 13, "bold")
        FONT_STAT  = ("Bahnschrift", 17, "bold")
        FONT_CTA   = ("Bahnschrift", 12, "bold")


def resource_path(relative_path: str) -> str:
    """Resolve resource paths cleanly in both source mode and PyInstaller onefile bundles."""
    try:
        base_path = sys._MEIPASS  # type: ignore[attr-defined]
    except Exception:
        base_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = (hex_color or "#000000").lstrip("#")
    try:
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except Exception:
        return 0, 0, 0


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    r, g, b = (max(0, min(255, int(c))) for c in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def apply_dark_titlebar(win: tk.Misc) -> None:
    """Apply dark title bar on Windows 10/11 (silently ignored on other platforms)."""
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        val = ctypes.c_int(1)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)
            ) == 0:
                break
    except Exception:
        pass


def configure_ttk_styles(root: tk.Tk) -> None:
    """Apply unified dark studio styling to all ttk widgets."""
    style = ttk.Style()
    try:
        style.theme_use("clam")
    except Exception:
        pass

    # Notebook tabs
    style.configure(
        "TNotebook",
        background=BG_MAIN,
        borderwidth=0,
        bordercolor=BORDER_COLOR,
        lightcolor=BG_PANEL,
        darkcolor=BG_PANEL,
        tabmargins=[0, 0, 0, 0],
    )
    style.configure(
        "TNotebook.Tab",
        background=BG_MAIN,
        foreground=FG_MUTED,
        padding=[14, 8],
        font=FONT_BOLD,
        borderwidth=0,
        bordercolor=BG_MAIN,
        lightcolor=BG_MAIN,
        darkcolor=BG_MAIN,
    )
    style.layout(
        "TNotebook.Tab",
        [
            (
                "Notebook.tab",
                {
                    "sticky": "nswe",
                    "children": [
                        (
                            "Notebook.padding",
                            {
                                "side": "top",
                                "sticky": "nswe",
                                "children": [("Notebook.label", {"side": "top", "sticky": ""})],
                            },
                        )
                    ],
                },
            )
        ],
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", BG_PANEL), ("active", BG_SURFACE)],
        foreground=[("selected", ACCENT_BLUE), ("active", FG_PRIMARY)],
        bordercolor=[("selected", BG_PANEL)],
        lightcolor=[("selected", BG_PANEL)],
        darkcolor=[("selected", BG_PANEL)],
        expand=[("selected", [0, 0, 0, 0])],
    )

    # Combobox
    style.configure(
        "TCombobox",
        fieldbackground=BG_INPUT,
        background=BTN_SECONDARY,
        foreground=FG_PRIMARY,
        arrowcolor=FG_PRIMARY,
        bordercolor=BORDER_COLOR,
        lightcolor=BG_INPUT,
        darkcolor=BG_INPUT,
        padding=5,
        arrowsize=14,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", BG_INPUT)],
        selectbackground=[("readonly", BG_INPUT)],
        selectforeground=[("readonly", FG_PRIMARY)],
        foreground=[("readonly", FG_PRIMARY)],
        bordercolor=[("focus", ACCENT_BLUE)],
    )
    root.option_add("*TCombobox*Listbox.background", BG_INPUT)
    root.option_add("*TCombobox*Listbox.foreground", FG_PRIMARY)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT_BLUE)
    root.option_add("*TCombobox*Listbox.selectForeground", ON_ACCENT)
    root.option_add("*TCombobox*Listbox.font", FONT_UI)

    style.configure("TSeparator", background=BORDER_COLOR)

    # Slim arrowless scrollbars (vertical & horizontal)
    style.layout(
        "Vertical.TScrollbar",
        [
            (
                "Vertical.Scrollbar.trough",
                {"sticky": "ns", "children": [("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]},
            )
        ],
    )
    style.configure(
        "Vertical.TScrollbar",
        background=BTN_SEC_HOVER,
        troughcolor=BG_INPUT,
        bordercolor=BG_INPUT,
        lightcolor=BTN_SEC_HOVER,
        darkcolor=BTN_SEC_HOVER,
        gripcount=0,
        width=10,
        relief="flat",
    )
    style.map(
        "Vertical.TScrollbar",
        background=[("pressed", ACCENT_BLUE), ("active", "#555A6A")],
        lightcolor=[("pressed", ACCENT_BLUE), ("active", "#555A6A")],
        darkcolor=[("pressed", ACCENT_BLUE), ("active", "#555A6A")],
    )

    style.layout(
        "Horizontal.TScrollbar",
        [
            (
                "Horizontal.Scrollbar.trough",
                {"sticky": "ew", "children": [("Horizontal.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]},
            )
        ],
    )
    style.configure(
        "Horizontal.TScrollbar",
        background=BTN_SEC_HOVER,
        troughcolor=BG_INPUT,
        bordercolor=BG_INPUT,
        lightcolor=BTN_SEC_HOVER,
        darkcolor=BTN_SEC_HOVER,
        gripcount=0,
        width=10,
        relief="flat",
    )
    style.map(
        "Horizontal.TScrollbar",
        background=[("pressed", ACCENT_BLUE), ("active", "#555A6A")],
        lightcolor=[("pressed", ACCENT_BLUE), ("active", "#555A6A")],
        darkcolor=[("pressed", ACCENT_BLUE), ("active", "#555A6A")],
    )

    # Progressbar
    style.configure(
        "Studio.Horizontal.TProgressbar",
        troughcolor=BG_INPUT,
        background=ACCENT_BLUE,
        bordercolor=BG_INPUT,
        lightcolor=ACCENT_BLUE,
        darkcolor=ACCENT_BLUE,
        thickness=5,
    )

    # Treeview (for TTS cell table / box face list if needed)
    style.configure(
        "Studio.Treeview",
        background=BG_INPUT,
        fieldbackground=BG_INPUT,
        foreground=FG_PRIMARY,
        bordercolor=BORDER_COLOR,
        borderwidth=0,
        rowheight=24,
        font=FONT_UI,
    )
    style.configure(
        "Studio.Treeview.Heading",
        background=BG_SURFACE,
        foreground=FG_MUTED,
        bordercolor=BORDER_COLOR,
        relief="flat",
        font=FONT_SMALL,
    )
    style.map(
        "Studio.Treeview",
        background=[("selected", ACCENT_BLUE)],
        foreground=[("selected", ON_ACCENT)],
    )
