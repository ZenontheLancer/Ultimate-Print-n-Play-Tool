"""Zero-dependency native Windows Drag & Drop hook for Tkinter windows (PyInstaller-safe)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
import tkinter as tk
from typing import Callable


WM_DROPFILES = 0x0233
GWLP_WNDPROC = -4


def enable_window_file_drop(root: tk.Tk, on_drop: Callable[[list[str]], None]) -> bool:
    """Enable native OS file/folder drag-and-drop onto a Tk root window on Windows.

    Calls on_drop(paths) cleanly on the Tk main thread. Returns True if hooked, False otherwise.
    """
    if sys.platform != "win32":
        return False
    try:
        root.update_idletasks()
        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32

        is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
        LONG_PTR = ctypes.c_longlong if is_64 else ctypes.c_long
        WNDPROC = ctypes.WINFUNCTYPE(LONG_PTR, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        get_parent = user32.GetParent
        get_parent.argtypes = [wintypes.HWND]
        get_parent.restype = wintypes.HWND

        hwnd = get_parent(root.winfo_id()) or root.winfo_id()
        if not hwnd:
            return False

        if is_64:
            set_wnd_proc = user32.SetWindowLongPtrW
        else:
            set_wnd_proc = user32.SetWindowLongW
        set_wnd_proc.argtypes = [wintypes.HWND, ctypes.c_int, LONG_PTR]
        set_wnd_proc.restype = LONG_PTR

        call_wnd_proc = user32.CallWindowProcW
        call_wnd_proc.argtypes = [LONG_PTR, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        call_wnd_proc.restype = LONG_PTR

        shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
        shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
        shell32.DragQueryFileW.restype = wintypes.UINT
        shell32.DragFinish.argtypes = [wintypes.HANDLE]

        shell32.DragAcceptFiles(hwnd, True)

        prev_proc_holder: list[int] = [0]

        def _wnd_proc(h, msg, wp, lp):
            if msg == WM_DROPFILES:
                hdrop = wintypes.HANDLE(wp)
                try:
                    count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
                    paths: list[str] = []
                    for i in range(count):
                        length = shell32.DragQueryFileW(hdrop, i, None, 0)
                        buf = ctypes.create_unicode_buffer(length + 2)
                        shell32.DragQueryFileW(hdrop, i, buf, length + 1)
                        if buf.value:
                            paths.append(buf.value)
                    if paths:
                        root.after(0, lambda p=paths: on_drop(p))
                finally:
                    shell32.DragFinish(hdrop)
                return 0
            return call_wnd_proc(prev_proc_holder[0], h, msg, wp, lp)

        proc_ref = WNDPROC(_wnd_proc)
        prev_proc = set_wnd_proc(hwnd, GWLP_WNDPROC, ctypes.cast(proc_ref, ctypes.c_void_p).value)
        prev_proc_holder[0] = prev_proc
        # Keep strong reference on root to prevent garbage collection of Win32 callback!
        root._dnd_proc_ref = proc_ref  # type: ignore[attr-defined]
        return True
    except Exception:
        return False
