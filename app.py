"""主线程（Tk）与托盘线程的编排。

线程模型：
* 托盘：隐藏 Win32 窗口 + SetTimer，在本线程消息循环里；刷新时另起短命线程读设备。
* 界面：Tk 在主线程。后台线程只用 queue.Queue 回传，主线程 after(100) 取，
  绝不跨线程调 root.after()。
"""

from __future__ import annotations

import ctypes
import os
import queue
import sys
import tkinter as tk
import traceback
from tkinter import messagebox

import adddevice
import autostart
import island as island_mod
import panel as panel_mod
import settings
import tclenv
import tray
import battery

tclenv.ensure_tk_library()

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
kernel32.CreateMutexW.restype = ctypes.c_void_p
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.restype = ctypes.c_int
ERROR_ALREADY_EXISTS = 183


class App:
    def __init__(self, show_panel: bool = True, debug: bool = False,
                 classic: bool = False):
        self.debug = debug
        self.queue: queue.Queue = queue.Queue()
        self.config = settings.load()
        self._running = True
        self._quit_timer = None

        self.tray = tray.TrayService(self.queue, self.config, debug)
        self.root = tk.Tk()
        if classic:
            self.panel = panel_mod.Panel(self.root, self.config, self)
        else:
            self.panel = island_mod.Island(self.root, self.config, self)
        self.root.withdraw()

        self.tray.start()
        self.root.after(80, self._pump)
        if show_panel:
            self.root.after(150, self.panel.show)

        try:
            self.root.mainloop()
        finally:
            try:
                self.root.destroy()
            except tk.TclError:
                pass

    # -- 面板回调 -------------------------------------------------------
    def refresh_now(self) -> None:
        self.panel.set_status("正在刷新…")
        self.tray.request_refresh()

    def set_interval(self, seconds: int) -> None:
        if self.tray.hwnd:
            tray.user32.PostMessageW(self.tray.hwnd, tray.WM_APP_SET_INTERVAL,
                                     int(seconds), 0)
        else:
            self.config = settings.set_interval(seconds)
            self.panel.sync_settings(self.config)

    def set_autostart(self, enabled: bool) -> None:
        try:
            actual = autostart.set_autostart(bool(enabled))
        except OSError as exc:
            messagebox.showerror("开机自启", f"操作失败：{exc}", parent=self.root)
            actual = autostart.is_autostart_enabled()
        self.panel.set_autostart(actual)

    def rename_device(self, key: str, name: str) -> None:
        if key not in (self.config.get("devices") or {}):
            return
        name = str(name or "").strip()[:24]
        if not name:
            return
        try:
            # 重新读一份再写，避免把 _autostart 这类运行时字段落进 config.json
            cfg = settings.load()
            cfg.setdefault("devices", {}).setdefault(key, {})["name"] = name
            settings.save(cfg)
            self.config = settings.load()
        except OSError as exc:
            messagebox.showerror("重命名设备", f"保存失败：{exc}", parent=self.root)
        # 让托盘提示、旧版面板都换成新名字
        self.refresh_now()

    # -- 设备增删 -------------------------------------------------------
    def add_device_dialog(self) -> None:
        parent = getattr(self.panel, "top", self.root)
        adddevice.open_dialog(parent, self.add_device)

    def add_device(self, spec: dict) -> None:
        cfg = settings.load()
        key = settings.new_device_key(cfg)
        cfg.setdefault("devices", {})[key] = spec
        try:
            settings.save(cfg)
        except OSError as exc:
            messagebox.showerror("添加设备", f"保存失败：{exc}", parent=self.root)
            return
        self.config = settings.load()
        self._sync_devices()

    def remove_device(self, key: str) -> None:
        cfg = settings.load()
        if key not in (cfg.get("devices") or {}):
            return
        if len(cfg["devices"]) <= 1:
            messagebox.showinfo("删除设备", "至少保留一台设备；都删了就没东西可读了。",
                                parent=self.root)
            return
        name = (cfg["devices"][key] or {}).get("name") or key
        if not messagebox.askyesno("删除设备", f"从面板和托盘移除「{name}」？\n"
                                              "只删配置，不动设备和驱动。",
                                   parent=self.root):
            return
        del cfg["devices"][key]
        try:
            settings.save(cfg)
        except OSError as exc:
            messagebox.showerror("删除设备", f"保存失败：{exc}", parent=self.root)
            return
        self.config = settings.load()
        self._sync_devices()

    def _sync_devices(self) -> None:
        try:
            tray.broadcast_config()
        except Exception:
            if self.debug:
                traceback.print_exc()
        self.panel.sync_settings(self.config)
        self.refresh_now()

    def quit_app(self) -> None:
        if not self._running:
            return
        self._running = False
        self.panel.set_status("正在退出…")
        self.tray.quit()
        # 兜底：托盘线程若没能退出，也不要留僵尸进程
        self._quit_timer = self.root.after(2500, self._force_exit)

    # -- 主线程泵 -------------------------------------------------------
    def _pump(self) -> None:
        try:
            while True:
                try:
                    kind, payload = self.queue.get_nowait()
                except queue.Empty:
                    break
                self._dispatch(kind, payload)
        except Exception:
            if self.debug:
                traceback.print_exc()
        if self.tray.is_alive() or self._running:
            self.root.after(100, self._pump)
        else:
            self._finish()

    def _dispatch(self, kind: str, payload) -> None:
        if kind == "readings":
            self.panel.update(payload, stamp=max((r.ts for r in payload), default=None))
        elif kind == "show_panel":
            self.panel.show()
        elif kind == "interval":
            self.config = settings.load()
            self.panel.sync_settings(self.config)
        elif kind == "config":
            # 托盘重读了配置（可能来自别的进程或手改文件）
            self.config = settings.load()
            self.panel.sync_settings(self.config)
        elif kind == "autostart":
            self.panel.set_autostart(bool(payload))
        elif kind == "fatal":
            if self.debug:
                print(f"[fatal] {payload}")
            self.panel.show()
            try:
                messagebox.showerror("托盘启动失败", str(payload), parent=self.root)
            except tk.TclError:
                pass
            self._finish()
        elif kind == "quit":
            self._finish()

    def _force_exit(self) -> None:
        try:
            self.tray.quit()
        except Exception:
            pass
        os._exit(0)

    def _finish(self) -> None:
        if not self._running and self._quit_timer:
            try:
                self.root.after_cancel(self._quit_timer)
            except tk.TclError:
                pass
            self._quit_timer = None
        self._running = False
        try:
            self.root.quit()
        except tk.TclError:
            pass


def ensure_single_instance() -> tuple[int, bool]:
    """返回 (互斥体句柄, 是否已有实例)。句柄要一直持有到进程退出。"""
    handle = kernel32.CreateMutexW(None, False, tray.MUTEX_NAME)
    already = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
    return handle, already


def run(show_panel: bool = True, debug: bool = False, classic: bool = False) -> int:
    app = App(show_panel=show_panel, debug=debug, classic=classic)
    return 0 if app else 0
