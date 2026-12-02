#!/usr/bin/env python3
"""无线外设电量小工具 —— 统一入口。

用法：
  python my_devices.py --once            打印两行电量（鼠标 xx%、耳机 xx%）
  python my_devices.py                   托盘常驻 + 打开简洁面板
  python my_devices.py --tray            只起托盘（面板隐藏）
  python my_devices.py --panel           打开简洁面板（已在跑则前置）
  python my_devices.py --quit            让正在运行的托盘干净退出
  python my_devices.py --setup           创建桌面链接 + 开机自启
  python my_devices.py --debug-tool      完整调试版（列接口/Feature/探测/标定）
  python my_devices.py --debug --once    带控制台输出（pythonw 下会新开控制台）
"""

from __future__ import annotations

import argparse
import ctypes
import os
import sys
import time

import autostart
import battery
import settings

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.AllocConsole.argtypes = []
kernel32.AllocConsole.restype = ctypes.c_int
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.restype = ctypes.c_int


def ensure_console() -> None:
    """pythonw 下没有 stdout；--debug 时分配一个控制台，方便看输出。

    只在 stdout 真的不存在时才 AllocConsole，避免把重定向到文件的输出抢走。
    """
    if sys.stdout is not None:
        return
    try:
        kernel32.AllocConsole()
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", buffering=1)
        sys.stderr = sys.stdout
        try:
            kernel32.SetConsoleTitleW("无线外设电量 - debug")
        except Exception:
            pass
    except OSError:
        pass


def _print_readings(cfg: dict, debug: bool) -> int:
    readings = battery.read_all(cfg, debug)
    for reading in readings:
        print(reading.line())
    return 0


def _quit_running() -> int:
    import app
    import tray
    handle, already = app.ensure_single_instance()
    if not already:
        kernel32.CloseHandle(handle)
        print("没有发现正在运行的电量托盘。")
        return 0
    kernel32.CloseHandle(handle)
    tray.broadcast(tray.WM_QUIT_NAME, 1200)
    for _ in range(20):
        time.sleep(0.1)
        probe, running = app.ensure_single_instance()
        kernel32.CloseHandle(probe)
        if not running:
            print("托盘已退出。")
            return 0
    print("已发送退出请求，但托盘仍在运行（可稍后重试或检查任务管理器）。")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=True, description="2.4G 无线外设电量工具")
    parser.add_argument("--once", action="store_true", help="打印两行电量后退出")
    parser.add_argument("--tray", action="store_true", help="只启动托盘，不弹出面板")
    parser.add_argument("--panel", action="store_true", help="启动并打开面板")
    parser.add_argument("--classic", action="store_true", help="使用旧版卡片面板（不是灵动岛）")
    parser.add_argument("--debug", action="store_true", help="控制台输出调试信息")
    parser.add_argument("--debug-tool", action="store_true", help="进入完整调试版")
    parser.add_argument("--quit", action="store_true", help="让正在运行的托盘退出")
    parser.add_argument("--setup", action="store_true", help="创建桌面链接与开机自启")
    parser.add_argument("--remove-links", action="store_true", help="移除桌面链接与开机自启")
    parser.add_argument("--interval", type=int, help="刷新间隔（秒，30~1800）")
    args, rest = parser.parse_known_args(argv)

    if args.debug:
        ensure_console()

    if args.interval:
        settings.set_interval(args.interval)

    cfg = settings.load()

    if args.once:
        return _print_readings(cfg, args.debug)

    if args.debug_tool:
        import debugtool
        return debugtool.main(rest, debug=args.debug)

    if args.setup:
        autostart.setup_links(verbose=True)
        for key, value in autostart.link_report().items():
            print(f"{key}: {value}")
        return 0

    if args.remove_links:
        autostart.remove_links(verbose=True)
        return 0

    if args.quit:
        return _quit_running()

    import app
    import tray

    tray.set_dpi_aware()
    mutex, already = app.ensure_single_instance()
    if already:
        tray.broadcast(tray.WM_SHOWPANEL_NAME, 800)
        print("托盘已在运行，已请求把面板提到前台。")
        return 0

    show_panel = not args.tray or args.panel
    try:
        app.run(show_panel=show_panel, debug=args.debug, classic=args.classic)
    finally:
        kernel32.CloseHandle(mutex)
    return 0


if __name__ == "__main__":
    sys.exit(main())
