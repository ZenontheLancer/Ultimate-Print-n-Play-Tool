"""Zero-dependency native Windows Drag & Drop hook for Tkinter windows (PyInstaller-safe).

Important CPython/Tkinter threading detail:
When ``root.mainloop()`` runs, ``_tkinter`` releases the GIL (``Py_BEGIN_ALLOW_THREADS``)
and enters Win32 ``GetMessage``/``DispatchMessage``. If a ``ctypes.WINFUNCTYPE`` ``WndProc``
callback invokes ANY Tcl/Tk method (even ``root.after``) directly during ``DispatchMessage``,
``_tkinter`` sees a corrupted thread-state and aborts immediately with
``Fatal Python error: PyEval_RestoreThread``.

To stay 100% crash-free, ``_wnd_proc`` performs ONLY pure Win32 + pure-Python queue work
(zero Tcl/Tk calls), and a lightweight main-thread poller drains the queue safely inside
normal Tkinter event-loop context.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import queue
import sys
import tkinter as tk
from typing import Callable


WM_NCDESTROY = 0x0082
WM_DROPFILES = 0x0233
WM_COPYDATA = 0x004A
WM_COPYGLOBALDATA = 0x0049
MSGFLT_ALLOW = 1
GWLP_WNDPROC = -4


def enable_window_file_drop(root: tk.Tk, on_drop: Callable[[list[str]], None]) -> bool:
    """Enable native OS file/folder drag-and-drop onto a Tk root window on Windows.

    Calls ``on_drop(paths)`` safely on the Tk main thread. Returns True if hooked.
    """
    if sys.platform != "win32":
        return False
    try:
        root.update_idletasks()
        # Use dedicated WinDLL handles so argtypes never collide with other libraries.
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)

        is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
        LONG_PTR = ctypes.c_longlong if is_64 else ctypes.c_long
        WNDPROC = ctypes.WINFUNCTYPE(LONG_PTR, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        get_parent = user32.GetParent
        get_parent.argtypes = [wintypes.HWND]
        get_parent.restype = wintypes.HWND

        hwnd = get_parent(root.winfo_id()) or root.winfo_id()
        if not hwnd:
            return False

        set_wnd_proc = user32.SetWindowLongPtrW if is_64 else user32.SetWindowLongW
        set_wnd_proc.argtypes = [wintypes.HWND, ctypes.c_int, LONG_PTR]
        set_wnd_proc.restype = LONG_PTR

        call_wnd_proc = user32.CallWindowProcW
        call_wnd_proc.argtypes = [LONG_PTR, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        call_wnd_proc.restype = LONG_PTR

        shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
        shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
        shell32.DragQueryFileW.restype = wintypes.UINT
        shell32.DragFinish.argtypes = [wintypes.HANDLE]

        # Allow Explorer drops even if the app is launched elevated (best-effort, Vista+).
        try:
            change_filter = user32.ChangeWindowMessageFilterEx
            change_filter.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.DWORD, ctypes.c_void_p]
            change_filter.restype = wintypes.BOOL
            for msg_id in (WM_DROPFILES, WM_COPYDATA, WM_COPYGLOBALDATA):
                change_filter(hwnd, msg_id, MSGFLT_ALLOW, None)
        except Exception:
            pass

        shell32.DragAcceptFiles(hwnd, True)

        drop_queue: queue.SimpleQueue[list[str]] = queue.SimpleQueue()
        prev_proc_holder: list[int] = [0]

        def _wnd_proc(h, msg, wp, lp):
            if msg == WM_DROPFILES:
                hdrop = wintypes.HANDLE(wp)
                try:
                    count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
                    paths: list[str] = []
                    for i in range(count):
                        length = shell32.DragQueryFileW(hdrop, i, None, 0)
                        if length > 0:
                            buf = ctypes.create_unicode_buffer(length + 2)
                            shell32.DragQueryFileW(hdrop, i, buf, length + 1)
                            if buf.value:
                                paths.append(buf.value)
                    if paths:
                        drop_queue.put(paths)
                finally:
                    shell32.DragFinish(hdrop)
                return 0

            if msg == WM_NCDESTROY:
                prev = prev_proc_holder[0]
                if prev:
                    set_wnd_proc(hwnd, GWLP_WNDPROC, prev)
                    prev_proc_holder[0] = 0
                    return call_wnd_proc(prev, h, msg, wp, lp)

            prev = prev_proc_holder[0]
            if prev:
                return call_wnd_proc(prev, h, msg, wp, lp)
            return 0

        proc_ref = WNDPROC(_wnd_proc)
        prev_proc = set_wnd_proc(hwnd, GWLP_WNDPROC, ctypes.cast(proc_ref, ctypes.c_void_p).value)
        prev_proc_holder[0] = prev_proc

        def _poll_drops() -> None:
            try:
                if not root.winfo_exists():
                    return
            except Exception:
                return

            while True:
                try:
                    paths = drop_queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    on_drop(paths)
                except Exception:
                    root.report_callback_exception(*sys.exc_info())

            try:
                if root.winfo_exists():
                    root._dnd_poll_id = root.after(40, _poll_drops)  # type: ignore[attr-defined]
            except Exception:
                pass

        # Keep strong references on root to prevent GC of the Win32 callback & queue.
        root._dnd_proc_ref = proc_ref  # type: ignore[attr-defined]
        root._dnd_queue = drop_queue  # type: ignore[attr-defined]
        root._dnd_poll_id = root.after(40, _poll_drops)  # type: ignore[attr-defined]
        return True
    except Exception:
        return False
