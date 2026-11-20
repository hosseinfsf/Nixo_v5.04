"""Minimal Windows system tray integration using ctypes (no external deps).

Low-risk: provides tray icon/menu for Control Center UI actions only.
Does NOT start/stop the engine by default and never performs trading actions.
Falls back gracefully if unavailable.
"""
from __future__ import annotations

import ctypes
import os
import threading
from ctypes import wintypes
from typing import Callable, Optional


WM_TRAYICON = 0x8000 + 20
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
MIIM_STATE = 0x00000001
MIIM_ID = 0x00000002
MIIM_STRING = 0x00000040
MFT_STRING = 0x00000000
MFT_SEPARATOR = 0x00000800
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100
TPM_NONOTIFY = 0x0080
IDI_APPLICATION = 32512
IMAGE_ICON = 1
LR_SHARED = 0x00008000

# menu command IDs
ID_SHOW = 1001
ID_HIDE = 1002
ID_OPEN_DASH = 1003
ID_EXPORT_DIAG = 1004
ID_EXIT = 1099


class TrayIcon:
    def __init__(self, tooltip: str = "Nixo Control Center"):
        self.tooltip = tooltip
        self._hwnd = None
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._failed = False
        self._callbacks: dict[int, Callable[[], None]] = {}
        self._tip_text = tooltip
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return os.name == "nt"

    def set_callbacks(self, on_show=None, on_hide=None, on_open_dashboard=None, on_export=None, on_exit=None):
        self._callbacks = {
            ID_SHOW: on_show or (lambda: None),
            ID_HIDE: on_hide or (lambda: None),
            ID_OPEN_DASH: on_open_dashboard or (lambda: None),
            ID_EXPORT_DIAG: on_export or (lambda: None),
            ID_EXIT: on_exit or (lambda: None),
        }

    def start(self) -> bool:
        if not self.available or self._thread is not None:
            return self._thread is not None and not self._failed
        self._thread = threading.Thread(target=self._run, name="nixo-tray", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)
        return not self._failed and self._hwnd is not None

    def update_tooltip(self, text: str):
        if not self.available:
            return
        with self._lock:
            self._tip_text = (text or self.tooltip)[:127]
        if self._hwnd:
            try:
                self._modify_icon()
            except Exception:
                pass

    def stop(self):
        hwnd = self._hwnd
        if hwnd:
            try:
                ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._hwnd = None

    # --- Win32 internals ---
    def _run(self):
        try:
            user32 = ctypes.windll.user32
            shell32 = ctypes.windll.shell32
            kernel32 = ctypes.windll.kernel32

            WNDPROCTYPE = ctypes.WINFUNCTYPE(wintypes.LPARAM, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

            class WNDCLASSEX(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROCTYPE),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                    ("hIcon", wintypes.HANDLE), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HANDLE),
                    ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HANDLE),
                ]

            class NOTIFYICONDATAW(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                    ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HANDLE),
                    ("szTip", wintypes.WCHAR * 128),
                ]

            hinst = kernel32.GetModuleHandleW(None)
            icon = user32.LoadImageW(0, IDI_APPLICATION, IMAGE_ICON, 0, 0, LR_SHARED)
            self._nid = NOTIFYICONDATAW()
            self._nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            self._nid.uID = 1
            self._nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            self._nid.uCallbackMessage = WM_TRAYICON
            self._nid.hIcon = icon

            def wndproc(hwnd, msg, wparam, lparam):
                if msg == WM_TRAYICON:
                    if lparam in (0x0204, 0x0205, 0x0203):  # RBUTTONUP, RBUTTONDOWN, DBLCLICK
                        self._show_menu(hwnd)
                    elif lparam == 0x0202:  # LBUTTONUP
                        cb = self._callbacks.get(ID_SHOW)
                        if cb: 
                            try: cb()
                            except Exception: pass
                    return 0
                if msg == WM_COMMAND:
                    cmd = int(wparam) & 0xFFFF
                    cb = self._callbacks.get(cmd)
                    if cb:
                        try: cb()
                        except Exception: pass
                    return 0
                if msg in (WM_CLOSE, WM_DESTROY):
                    try:
                        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                    except Exception:
                        pass
                    user32.PostQuitMessage(0)
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            self._wndproc = WNDPROCTYPE(wndproc)
            wc = WNDCLASSEX()
            wc.cbSize = ctypes.sizeof(WNDCLASSEX)
            wc.lpfnWndProc = self._wndproc
            wc.hInstance = hinst
            wc.lpszClassName = "NixoTrayHiddenWindow"
            atom = user32.RegisterClassExW(ctypes.byref(wc))
            if not atom:
                # maybe already registered
                pass
            hwnd = user32.CreateWindowExW(0, wc.lpszClassName, "NixoTray", 0, 0, 0, 0, 0, 0, 0, hinst, 0)
            if not hwnd:
                self._failed = True
                self._ready.set()
                return
            self._hwnd = hwnd
            self._nid.hWnd = hwnd
            self._modify_icon()
            added = shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid))
            if not added:
                self._failed = True
                self._ready.set()
                return
            self._ready.set()

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            self._failed = True
            self._ready.set()
        finally:
            self._hwnd = None

    def _modify_icon(self):
        try:
            with self._lock:
                tip = self._tip_text
            self._nid.szTip = tip
            ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._nid))
        except Exception:
            pass

    def _show_menu(self, hwnd):
        try:
            user32 = ctypes.windll.user32
            menu = user32.CreatePopupMenu()
            def add_text(mid, text):
                user32.AppendMenuW(menu, MFT_STRING, mid, text)
            add_text(ID_SHOW, "Show Control Center")
            add_text(ID_HIDE, "Hide Control Center")
            user32.AppendMenuW(menu, MFT_SEPARATOR, 0, None)
            add_text(ID_OPEN_DASH, "Open Engine Dashboard")
            add_text(ID_EXPORT_DIAG, "Export Diagnostics")
            user32.AppendMenuW(menu, MFT_SEPARATOR, 0, None)
            add_text(ID_EXIT, "Exit Control Center (UI only)")
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            cmd = user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0, hwnd, None)
            user32.DestroyMenu(menu)
            if cmd:
                cb = self._callbacks.get(int(cmd))
                if cb:
                    try: cb()
                    except Exception: pass
        except Exception:
            pass
