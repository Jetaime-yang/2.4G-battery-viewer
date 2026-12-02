"""Windows 通知区域托盘：纯 ctypes + Shell_NotifyIconW。

* 一个隐藏窗口 + SetTimer 驱动刷新（不轮询、不 sleep 循环）。
* 两个图标（uID 1/2），图标内容就是电量数字：GDI 画到 32bpp DIB，再 CreateIconIndirect。
* 右键菜单 / 左键刷新 / 悬停 tooltip。
* WM_DESTROY 里必须 PostQuitMessage(0)，否则就是"图标没了但进程还活着"的僵尸。
"""

from __future__ import annotations

import ctypes
import threading
import time
import traceback
from ctypes import POINTER, byref, sizeof, wintypes

import autostart
import battery
import palette
import settings

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

# ---------------------------------------------------------------- 常量
WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_TIMER = 0x0113
WM_CONTEXTMENU = 0x007B
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_APP = 0x8000
WM_APP_TRAY = WM_APP + 1
WM_APP_REFRESHED = WM_APP + 20
WM_APP_SET_INTERVAL = WM_APP + 21
WM_APP_CONFIG = WM_APP + 22
WM_APP_QUIT = WM_APP + 30

NIN_SELECT = 0x0400
NIN_KEYSELECT = 0x0401

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIM_SETVERSION = 4
NOTIFYICON_VERSION_4 = 4

NIF_MESSAGE = 0x01
NIF_ICON = 0x02
NIF_TIP = 0x04
NIF_SHOWTIP = 0x80

MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
MF_CHECKED = 0x0008
MF_RADIOCHECK = 0x0200
MF_POPUP = 0x0010

TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100

TIMER_ID = 1
TRAY_UIDS = (1, 2)

MENU_OPEN = 1001
MENU_REFRESH = 1002
MENU_AUTOSTART = 1003
MENU_QUIT = 1004
MENU_ADD_DEVICE = 1005
MENU_INTERVAL_BASE = 1100

INTERVALS = [(30, "30 秒"), (60, "1 分钟"), (120, "2 分钟"),
             (300, "5 分钟"), (600, "10 分钟"), (1800, "30 分钟")]

CLASS_NAME = "DoubaoBatteryTrayWnd"
WM_SHOWPANEL_NAME = "DoubaoBatteryTool.ShowPanel"
WM_QUIT_NAME = "DoubaoBatteryTool.Quit"
WM_CONFIG_NAME = "DoubaoBatteryTool.ConfigChanged"
MUTEX_NAME = "Local\\DoubaoBatteryTool.SingleInstance"
HWND_BROADCAST = 0xFFFF
SMTO_ABORTIFHUNG = 0x0002

# ---------------------------------------------------------------- 结构体
class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HANDLE),
        ("hIcon", wintypes.HANDLE),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT),
                ("wParam", wintypes.WPARAM), ("lParam", wintypes.LPARAM),
                ("time", wintypes.DWORD), ("pt", POINT)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HANDLE),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_ubyte * 16),
        ("hBalloonIcon", wintypes.HANDLE),
    ]


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD),
                ("yHotspot", wintypes.DWORD), ("hbmMask", wintypes.HANDLE),
                ("hbmColor", wintypes.HANDLE)]


LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)

# ---------------------------------------------------------------- 函数原型
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE

user32.RegisterClassW.argtypes = [POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wintypes.ATOM
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    wintypes.INT, wintypes.INT, wintypes.INT, wintypes.INT,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                                  wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT,
                                         ctypes.c_void_p, wintypes.UINT]
user32.SystemParametersInfoW.restype = wintypes.BOOL
user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                       wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
                                       POINTER(ctypes.c_size_t)]
user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.PostQuitMessage.restype = None
user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
user32.RegisterWindowMessageW.restype = wintypes.UINT
user32.GetMessageW.argtypes = [POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [POINTER(MSG)]
user32.TranslateMessage.restype = wintypes.BOOL
user32.DispatchMessageW.argtypes = [POINTER(MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
user32.KillTimer.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.CreatePopupMenu.argtypes = []
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t,
                               wintypes.LPCWSTR]
user32.AppendMenuW.restype = wintypes.BOOL
user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.INT,
                                  wintypes.INT, wintypes.INT, wintypes.HWND,
                                  ctypes.c_void_p]
user32.TrackPopupMenu.restype = ctypes.c_int
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.DestroyMenu.restype = wintypes.BOOL
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = wintypes.HANDLE
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.FillRect.argtypes = [wintypes.HDC, POINTER(RECT), wintypes.HBRUSH]
user32.FillRect.restype = ctypes.c_int
user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int,
                             POINTER(RECT), wintypes.UINT]
user32.DrawTextW.restype = ctypes.c_int
user32.CreateIconIndirect.argtypes = [POINTER(ICONINFO)]
user32.CreateIconIndirect.restype = wintypes.HICON
user32.DestroyIcon.argtypes = [wintypes.HICON]
user32.DestroyIcon.restype = wintypes.BOOL
user32.SetProcessDPIAware.argtypes = []
user32.SetProcessDPIAware.restype = wintypes.BOOL
user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL

gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, POINTER(BITMAPINFO), wintypes.UINT,
                                   POINTER(ctypes.c_void_p), wintypes.HANDLE,
                                   wintypes.DWORD]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.CreateSolidBrush.argtypes = [wintypes.DWORD]
gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
gdi32.CreateFontW.argtypes = [wintypes.INT, wintypes.INT, wintypes.INT, wintypes.INT,
                              wintypes.INT, wintypes.DWORD, wintypes.DWORD,
                              wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                              wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                              wintypes.LPCWSTR]
gdi32.CreateFontW.restype = wintypes.HFONT
gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.SetBkMode.restype = ctypes.c_int
gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.DWORD]
gdi32.SetTextColor.restype = wintypes.DWORD
gdi32.CreateBitmap.argtypes = [wintypes.INT, wintypes.INT, wintypes.UINT,
                               wintypes.UINT, ctypes.c_void_p]
gdi32.CreateBitmap.restype = wintypes.HBITMAP

shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wintypes.BOOL


def set_dpi_aware() -> None:
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError):
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


# ---------------------------------------------------------------- 图标绘制
def _draw_text_bitmap(text: str, size: int, font_scale: float):
    """在 size×size 的 32bpp DIB 上画白色文字（黑底）。

    返回 (dib, mem, bits, old_bmp)；调用方恢复 old_bmp 后再 DeleteObject(dib)。
    """
    screen = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(screen)
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = size
    bmi.bmiHeader.biHeight = -size
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0
    bits = ctypes.c_void_p()
    dib = gdi32.CreateDIBSection(mem, byref(bmi), 0, byref(bits), None, 0)
    old_bmp = gdi32.SelectObject(mem, dib)
    user32.ReleaseDC(None, screen)
    rect = RECT(0, 0, size, size)
    black = gdi32.CreateSolidBrush(0)
    user32.FillRect(mem, byref(rect), black)
    gdi32.DeleteObject(black)
    height = max(7, int(size * font_scale))
    font = gdi32.CreateFontW(-height, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 4, 0, "Segoe UI")
    old_font = gdi32.SelectObject(mem, font)
    gdi32.SetBkMode(mem, 1)
    gdi32.SetTextColor(mem, 0xFFFFFF)
    user32.DrawTextW(mem, text, len(text), byref(rect),
                     0x0001 | 0x0004 | 0x0020)  # CENTER | VCENTER | SINGLELINE
    gdi32.SelectObject(mem, old_font)
    gdi32.DeleteObject(font)
    return dib, mem, bits, old_bmp


def make_number_icon(text: str, color: tuple[int, int, int], size: int) -> int:
    """把数字画成透明背景的 HICON：4 倍超采样后再缩到 16/32px，边缘更干净。

    浅色任务栏上加一层极淡的描边，避免亮色数字“糊”进背景；深色任务栏上看不出来。
    """
    ss = 4
    big = size * ss
    scale = 0.52 if len(text) >= 3 else 0.64
    dib, mem, bits, old_bmp = _draw_text_bitmap(text, big, scale)

    bigbuf = (ctypes.c_ubyte * (big * big * 4)).from_address(bits.value)
    screen = user32.GetDC(None)
    mem2 = gdi32.CreateCompatibleDC(screen)
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = size
    bmi.bmiHeader.biHeight = -size
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0
    small_bits = ctypes.c_void_p()
    dib_small = gdi32.CreateDIBSection(mem2, byref(bmi), 0, byref(small_bits), None, 0)
    old_small = gdi32.SelectObject(mem2, dib_small)
    r, g, b = color
    small = (ctypes.c_ubyte * (size * size * 4)).from_address(small_bits.value)
    for y in range(size):
        for x in range(size):
            total = 0
            for sy in range(ss):
                row = ((y * ss + sy) * big + x * ss) * 4
                for sx in range(ss):
                    i = row + sx * 4
                    total += max(bigbuf[i], bigbuf[i + 1], bigbuf[i + 2])
            coverage = total // (ss * ss)
            i = (y * size + x) * 4
            if coverage:
                small[i] = b
                small[i + 1] = g
                small[i + 2] = r
                small[i + 3] = coverage
            else:
                small[i + 3] = 0

    # mask 全 0（不透明），真正的透明交给 alpha 通道
    mask_dc = gdi32.CreateCompatibleDC(screen)
    mask = gdi32.CreateBitmap(size, size, 1, 1, None)
    old_mask = gdi32.SelectObject(mask_dc, mask)
    black = gdi32.CreateSolidBrush(0)
    user32.FillRect(mask_dc, byref(RECT(0, 0, size, size)), black)
    gdi32.DeleteObject(black)
    gdi32.SelectObject(mask_dc, old_mask)
    gdi32.DeleteDC(mask_dc)

    info = ICONINFO()
    info.fIcon = True
    info.hbmMask = mask
    info.hbmColor = dib_small
    hicon = user32.CreateIconIndirect(byref(info))
    gdi32.DeleteObject(mask)

    gdi32.SelectObject(mem2, old_small)
    gdi32.DeleteObject(dib_small)
    gdi32.DeleteDC(mem2)
    user32.ReleaseDC(None, screen)
    gdi32.SelectObject(mem, old_bmp)
    gdi32.DeleteObject(dib)
    gdi32.DeleteDC(mem)
    return hicon


# ---------------------------------------------------------------- 托盘服务
class TrayService:
    _instances: dict[int, "TrayService"] = {}
    _proc = WNDPROC(lambda hwnd, msg, wparam, lparam: 0)  # 占位，之后替换

    def __init__(self, ui_queue, config: dict, debug: bool = False):
        self.ui_queue = ui_queue
        self.config = config
        self.debug = debug
        self.hwnd: int | None = None
        self.readings: list[battery.Reading] = []
        self.interval = config.get("interval_sec", settings.DEFAULT_INTERVAL)
        self._busy = False
        self._pending: list[battery.Reading] | None = None
        self._lock = threading.Lock()
        self._icons: dict[int, int] = {}
        self._icon_text: dict[int, str] = {}
        self._thread: threading.Thread | None = None
        self._wm_show = 0
        self._wm_quit = 0
        self._wm_config = 0
        self._failed = ""

    # -- 生命周期 -------------------------------------------------------
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="battery-tray", daemon=True)
        self._thread.start()

    def is_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def quit(self) -> None:
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def request_refresh(self) -> None:
        if not self.hwnd or self._busy:
            return
        self._busy = True
        threading.Thread(target=self._worker, name="battery-reader", daemon=True).start()

    # -- 线程主体 -------------------------------------------------------
    def _run(self) -> None:
        try:
            set_dpi_aware()
            self._register_class()
        except Exception as exc:
            self._failed = str(exc)
            self.ui_queue.put(("fatal", self._failed))
            return

        hinst = kernel32.GetModuleHandleW(None)
        hwnd = user32.CreateWindowExW(0, CLASS_NAME, "电量托盘", 0, 0, 0, 0, 0,
                                      None, None, hinst, None)
        if not hwnd:
            self._failed = "创建托盘隐藏窗口失败"
            self.ui_queue.put(("fatal", self._failed))
            return
        self.hwnd = hwnd
        TrayService._instances[int(hwnd)] = self
        self._wm_show = user32.RegisterWindowMessageW(WM_SHOWPANEL_NAME)
        self._wm_quit = user32.RegisterWindowMessageW(WM_QUIT_NAME)
        self._wm_config = user32.RegisterWindowMessageW(WM_CONFIG_NAME)

        self._sync_icons(len(settings.device_keys(self.config)))
        self._apply_interval(self.interval, notify=False)
        self.request_refresh()

        msg = MSG()
        while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))

        TrayService._instances.pop(int(hwnd), None)
        self.hwnd = None
        self.ui_queue.put(("quit", None))

    def _register_class(self) -> None:
        TrayService._proc = WNDPROC(_tray_wndproc)
        wc = WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = ctypes.cast(TrayService._proc, ctypes.c_void_p)
        wc.hInstance = kernel32.GetModuleHandleW(None)
        wc.hCursor = user32.LoadCursorW(None, 32512)  # IDC_ARROW
        wc.lpszClassName = CLASS_NAME
        atom = user32.RegisterClassW(byref(wc))
        if not atom and ctypes.get_last_error() != 1410:  # 1410 = class already exists
            raise OSError(f"RegisterClassW 失败 (WinError {ctypes.get_last_error()})")

    def _worker(self) -> None:
        readings = None
        try:
            readings = battery.read_all(self.config, self.debug)
        except Exception:
            if self.debug:
                traceback.print_exc()
        with self._lock:
            self._pending = readings
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_APP_REFRESHED, 0, 0)

    # -- 图标 -----------------------------------------------------------
    def _base_nid(self, uid: int) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = uid
        nid.uCallbackMessage = WM_APP_TRAY
        return nid

    def _icon_size(self) -> int:
        size = user32.GetSystemMetrics(49)  # SM_CXSMICON
        return size if 16 <= size <= 64 else 16

    def _add_icon(self, uid: int) -> None:
        size = self._icon_size()
        hicon = make_number_icon("-", palette.GRAY, size)
        nid = self._base_nid(uid)
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP
        nid.hIcon = hicon
        nid.szTip = "电量：等待首次刷新"
        if not shell32.Shell_NotifyIconW(NIM_ADD, byref(nid)):
            if self.debug:
                print(f"[tray] NIM_ADD uid={uid} 失败")
            user32.DestroyIcon(hicon)
            return
        nid.uVersion = NOTIFYICON_VERSION_4
        shell32.Shell_NotifyIconW(NIM_SETVERSION, byref(nid))
        self._icons[uid] = hicon
        self._icon_text[uid] = "-"
        if self.debug:
            print(f"[tray] 图标已注册 uid={uid} size={size}px")

    def _sync_icons(self, count: int) -> None:
        """按设备数量补齐/移除图标；uID 从 1 开始顺序分配。"""
        for uid in range(1, count + 1):
            if uid not in self._icons:
                self._add_icon(uid)
        for uid in [u for u in self._icons if u > count]:
            self._remove_icon(uid)

    def _remove_icon(self, uid: int) -> None:
        nid = self._base_nid(uid)
        ok = shell32.Shell_NotifyIconW(NIM_DELETE, byref(nid))
        if self.debug:
            print(f"[tray] 图标移除 uid={uid} ok={bool(ok)}")
        hicon = self._icons.pop(uid, None)
        if hicon:
            user32.DestroyIcon(hicon)
        self._icon_text.pop(uid, None)

    def _remove_icons(self) -> None:
        for uid in list(self._icons):
            self._remove_icon(uid)

    def _set_tip(self, uid: int, tip: str) -> None:
        nid = self._base_nid(uid)
        nid.uFlags = NIF_TIP | NIF_SHOWTIP
        nid.szTip = tip[:127]
        if not shell32.Shell_NotifyIconW(NIM_MODIFY, byref(nid)):
            if self.debug:
                print(f"[tray] NIM_MODIFY(tip) uid={uid} 失败")

    def _set_icon(self, uid: int, text: str, tip: str) -> None:
        self._set_tip(uid, tip)
        if self._icon_text.get(uid) == text and uid in self._icons:
            return
        color = palette.GRAY
        if text.isdigit():
            color = palette.rgb(int(text))
        hicon = make_number_icon(text, color, self._icon_size())
        nid = self._base_nid(uid)
        nid.uFlags = NIF_ICON
        nid.hIcon = hicon
        if not shell32.Shell_NotifyIconW(NIM_MODIFY, byref(nid)):
            # NIM_DELETE 之后 NIM_MODIFY 改不回来，只能重新 NIM_ADD
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP
            nid.szTip = tip[:127]
            if not shell32.Shell_NotifyIconW(NIM_ADD, byref(nid)):
                user32.DestroyIcon(hicon)
                return
            nid.uVersion = NOTIFYICON_VERSION_4
            shell32.Shell_NotifyIconW(NIM_SETVERSION, byref(nid))
        old = self._icons.pop(uid, None)
        if old:
            user32.DestroyIcon(old)
        self._icons[uid] = hicon
        self._icon_text[uid] = text

    def _refresh_icons(self) -> None:
        for index, reading in enumerate(self.readings):
            uid = index + 1
            if uid not in self._icons:
                continue
            stamp = time.strftime("%H:%M", time.localtime(reading.ts))
            if reading.ok:
                text = str(reading.percent)
                tip = f"{reading.name}：{reading.percent}%（{stamp} 更新）"
            else:
                text = "-"
                tip = f"{reading.name}：{reading.detail or '暂无数据'}"
            self._set_icon(uid, text, tip)

    # -- 定时器 ---------------------------------------------------------
    def _apply_interval(self, seconds: int, notify: bool = True) -> None:
        self.interval = settings.clamp_interval(seconds)
        if self.hwnd:
            user32.SetTimer(self.hwnd, TIMER_ID, int(self.interval * 1000), None)
        if notify:
            self.ui_queue.put(("interval", self.interval))

    # -- 菜单 -----------------------------------------------------------
    def _show_menu(self) -> None:
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        sub = user32.CreatePopupMenu()
        cmd = 0
        try:
            user32.AppendMenuW(menu, MF_STRING, MENU_OPEN, "打开面板")
            user32.AppendMenuW(menu, MF_STRING, MENU_REFRESH, "立即刷新")
            user32.AppendMenuW(menu, MF_STRING, MENU_ADD_DEVICE, "添加设备…")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            checked = MF_CHECKED if autostart.is_autostart_enabled() else 0
            user32.AppendMenuW(menu, MF_STRING | checked, MENU_AUTOSTART, "开机自启")
            current = self.interval
            for idx, (sec, label) in enumerate(INTERVALS):
                flags = MF_STRING
                if sec == current:
                    flags |= MF_CHECKED | MF_RADIOCHECK
                user32.AppendMenuW(sub, flags, MENU_INTERVAL_BASE + idx, label)
            user32.AppendMenuW(menu, MF_POPUP, int(sub), "刷新间隔")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING, MENU_QUIT, "退出")

            pt = POINT()
            user32.GetCursorPos(byref(pt))
            user32.SetForegroundWindow(self.hwnd)
            cmd = user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD,
                                        pt.x, pt.y, 0, self.hwnd, None)
            user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        finally:
            user32.DestroyMenu(menu)
        if cmd:
            self._on_menu(int(cmd))

    def _on_menu(self, cmd: int) -> None:
        if cmd == MENU_OPEN:
            self.ui_queue.put(("show_panel", None))
        elif cmd == MENU_REFRESH:
            self.request_refresh()
        elif cmd == MENU_ADD_DEVICE:
            self.ui_queue.put(("add_device", None))
        elif cmd == MENU_AUTOSTART:
            enabled = autostart.set_autostart(not autostart.is_autostart_enabled())
            self.ui_queue.put(("autostart", enabled))
        elif cmd == MENU_QUIT:
            user32.DestroyWindow(self.hwnd)
        elif MENU_INTERVAL_BASE <= cmd < MENU_INTERVAL_BASE + len(INTERVALS):
            seconds = INTERVALS[cmd - MENU_INTERVAL_BASE][0]
            self.config = settings.set_interval(seconds)
            self._apply_interval(self.config["interval_sec"])

    # -- 配置 -----------------------------------------------------------
    def _reload_config(self) -> None:
        """外部改了 config.json：图标数量、面板卡片都要跟着变。"""
        self.config = settings.load()
        self._sync_icons(len(settings.device_keys(self.config)))
        self.ui_queue.put(("config", None))
        self.request_refresh()

    # -- 消息处理 -------------------------------------------------------
    def _on_message(self, msg: int, wparam: int, lparam: int):
        if msg == WM_TIMER:
            self.request_refresh()
            return True, 0
        if msg == WM_APP_TRAY:
            uid = wparam & 0xFFFF
            event = (wparam >> 16) & 0xFFFF or (lparam & 0xFFFF)
            if event in (WM_CONTEXTMENU, WM_RBUTTONUP):
                self._show_menu()
            elif event in (NIN_SELECT, NIN_KEYSELECT, WM_LBUTTONUP):
                self.request_refresh()
            return True, 0
        if msg == WM_APP_REFRESHED:
            with self._lock:
                readings = self._pending
                self._pending = None
            self._busy = False
            if readings is not None:
                self.readings = readings
                self._refresh_icons()
                self.ui_queue.put(("readings", readings))
            return True, 0
        if msg == WM_APP_SET_INTERVAL:
            self.config = settings.set_interval(int(wparam))
            self._apply_interval(self.config["interval_sec"])
            return True, 0
        if msg == WM_APP_CONFIG:
            self._reload_config()
            return True, 0
        if msg == WM_APP_QUIT or (self._wm_quit and msg == self._wm_quit):
            user32.DestroyWindow(self.hwnd)
            return True, 0
        if self._wm_show and msg == self._wm_show:
            self.ui_queue.put(("show_panel", None))
            return True, 0
        if self._wm_config and msg == self._wm_config:
            self._reload_config()
            return True, 0
        if msg == WM_CLOSE:
            user32.DestroyWindow(self.hwnd)
            return True, 0
        if msg == WM_DESTROY:
            user32.KillTimer(self.hwnd, TIMER_ID)
            self._remove_icons()
            user32.PostQuitMessage(0)
            return True, 0
        return False, 0


_TRAY_WNDPROC_REF = None


def _tray_wndproc(hwnd, msg, wparam, lparam):
    global _TRAY_WNDPROC_REF
    service = TrayService._instances.get(int(hwnd)) if hwnd else None
    if service is None:
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)
    try:
        handled, result = service._on_message(int(msg), int(wparam or 0), int(lparam or 0))
        if handled:
            return result
    except Exception:
        if service.debug:
            traceback.print_exc()
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


_TRAY_WNDPROC_REF = WNDPROC(_tray_wndproc)


# ---------------------------------------------------------------- 广播
def broadcast(message_name: str, timeout_ms: int = 800) -> bool:
    msg_id = user32.RegisterWindowMessageW(message_name)
    if not msg_id:
        return False
    result = ctypes.c_size_t(0)
    ret = user32.SendMessageTimeoutW(HWND_BROADCAST, msg_id, 0, 0,
                                     SMTO_ABORTIFHUNG, timeout_ms, byref(result))
    return bool(ret)


def broadcast_config() -> bool:
    """让正在运行的托盘重读 config.json（外部改完设备列表后调用）。"""
    return broadcast(WM_CONFIG_NAME)
