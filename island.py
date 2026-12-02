"""灵动岛风格的悬浮面板（仿 iPhone Dynamic Island）。

收起时是一颗顶部居中的胶囊，只显示两个电量数字；
点一下展开成两张设备行（大号百分比 + 进度条 + 来源/状态）和底部设置区。
全部用一块 Canvas 手绘，不依赖任何图片资源，窗口用透明色键抠出圆角外形。
"""

from __future__ import annotations

import ctypes
import os
import time
import tkinter as tk

import autostart
import palette
import settings

KEY_COLOR = "#010203"          # 透明色键，UI 里绝对不会用到
BG = "#0B0B0F"
CARD = "#16161C"
CARD_HOVER = "#1D1D24"
STROKE = "#26262E"
TRACK = "#2A2A32"
TEXT = "#F5F5F7"
SUB = "#9A9AA5"
DIM = "#6E6E78"

GREEN = "#32D74B"
ORANGE = "#FF9F0A"
RED = "#FF453A"
GREY = "#8E8E93"

INTERVALS = [(30, "30 秒"), (60, "1 分钟"), (120, "2 分钟"),
             (300, "5 分钟"), (600, "10 分钟"), (1800, "30 分钟")]

# 设计稿尺寸（96 DPI），运行时按实际 DPI 缩放
COMPACT_W, COMPACT_H = 212, 52
EXPANDED_W, EXPANDED_H = 400, 312
RADIUS = 26
PEEK = 10          # 收进顶部时露出的高度（设计稿像素）
PEEK_W = 96        # 收进顶部时收窄到的宽度（设计稿像素）


def _color(percent: int | None) -> str:
    if percent is None:
        return GREY
    if percent >= 60:
        return GREEN
    if percent >= 30:
        return ORANGE
    return RED


class Island:
    def __init__(self, root: tk.Tk, config: dict, callbacks):
        self.root = root
        self.cb = callbacks
        self.config = config
        self.readings = []
        self.expanded = False
        self.hover = False
        self._anim = None
        self._hide_job = None
        self._press = None
        self._dragged = False
        self._note = ""
        self._note_error = False
        self._stamp = 0.0
        self._editor = None
        self._editing_key = None

        self.scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
        self.compact_w = self.compact_h = 0
        self.expanded_w = self.expanded_h = 0
        self._recalc_size()

        self.top = tk.Toplevel(root)
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        self.top.configure(bg=KEY_COLOR)
        if not os.environ.get("ISLAND_NO_TRANSPARENT"):
            try:
                self.top.attributes("-transparentcolor", KEY_COLOR)
            except tk.TclError:
                pass
        self.canvas = tk.Canvas(self.top, bg=KEY_COLOR, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)

        saved = config.get("island_pos")
        if isinstance(saved, (list, tuple)) and len(saved) == 2:
            self.x, self.y = int(saved[0]), max(0, int(saved[1]))
        else:
            self.x = (self.top.winfo_screenwidth() - self.compact_w) // 2
            self.y = int(8 * self.scale)
        self.visible_y = self.y
        self.peek = int(PEEK * self.scale)
        self.peek_w = min(self.compact_w, int(PEEK_W * self.scale))
        self.autohide = bool(config.get("island_autohide", True))
        self.docked = bool(self.autohide and self.visible_y <= self._dock_zone())
        self._slide_anim = None
        self._dock_job = None
        self.w, self.h = self.compact_w, self.compact_h
        center_x = self.x + self.compact_w // 2
        if self.docked:
            self.w = self.peek_w
            self.x = int(center_x - self.w / 2)
            self.y = self._hidden_y()
        self._place()

        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", self._on_right_click)
        self.canvas.bind("<Enter>", self._on_enter)
        self.canvas.bind("<Leave>", self._on_leave)

        self.render()

    # ------------------------------------------------------------ 尺寸
    def _device_keys(self) -> list[str]:
        keys = settings.device_keys(self.config)
        return keys or ["mouse"]

    def _recalc_size(self) -> None:
        """按设备数量算胶囊/展开窗尺寸；n=2 时仍是 212×52 / 400×312。"""
        s = self.scale
        count = max(1, len(self._device_keys()))
        self.compact_w = int(106 * count * s)
        self.compact_h = int(COMPACT_H * s)
        self.expanded_w = int(EXPANDED_W * s)
        self.expanded_h = int((44 + count * 104 + 60) * s)

    # ------------------------------------------------------------ 几何
    def _place(self) -> None:
        screen_w = self.top.winfo_screenwidth()
        screen_h = self.top.winfo_screenheight()
        self.x = max(0, min(screen_w - self.w, self.x))
        self.y = max(self._hidden_y(), min(screen_h - self.h, self.y))
        self.top.geometry(f"{self.w}x{self.h}+{self.x}+{self.y}")
        self.canvas.config(width=self.w, height=self.h)

    def _animate_to(self, target_w: int, target_h: int, on_done=None) -> None:
        if self._anim:
            try:
                self.top.after_cancel(self._anim)
            except tk.TclError:
                pass
            self._anim = None
        start_w, start_h = self.w, self.h
        center_x = self.x + start_w // 2
        steps = 12

        def step(i: int = 1):
            t = i / steps
            ease = 1 - (1 - t) ** 3
            w = int(start_w + (target_w - start_w) * ease)
            h = int(start_h + (target_h - start_h) * ease)
            self.w, self.h = w, h
            self.x = int(center_x - w / 2)
            self._place()
            self.render()
            if i < steps:
                self._anim = self.top.after(16, step, i + 1)
            else:
                self._anim = None
                self.render()
                if on_done:
                    on_done()

        step()

    def expand(self) -> None:
        self.top.deiconify()
        self.top.lift()
        self._cancel_dock_timer()
        if self.docked:
            self._reveal(animate=False)
        if self.expanded and self.w == self.expanded_w:
            return
        self.expanded = True
        self._animate_to(self.expanded_w, self.expanded_h)
        self._schedule_autohide()

    def collapse(self) -> None:
        if not self.expanded:
            return
        self._finish_rename(True)
        self.expanded = False
        self._cancel_autohide()
        self._animate_to(self.compact_w, self.compact_h, on_done=self._schedule_dock_soon)

    # ------------------------------------------------------------ 贴边静默
    def _dock_zone(self) -> int:
        return int(64 * self.scale)

    def _hidden_y(self) -> int:
        return -(self.h - self.peek)

    def _reveal(self, animate: bool = True) -> None:
        self._cancel_dock_timer()
        if not self.docked:
            return
        self.docked = False
        if animate:
            self._slide_dock(self.compact_w, self.visible_y, on_done=self.render)
        else:
            center_x = self.x + self.w // 2
            self.w = self.compact_w
            self.x = int(center_x - self.w / 2)
            self.y = self.visible_y
            self.canvas.config(width=self.w, height=self.h)
            self._place()
            self.render()

    def _slide_dock(self, target_w: int, target_y: int, on_done=None) -> None:
        if self._slide_anim:
            try:
                self.top.after_cancel(self._slide_anim)
            except tk.TclError:
                pass
            self._slide_anim = None
        start_w, start_y = self.w, self.y
        center_x = self.x + start_w // 2
        steps = 10

        def step(i: int = 1):
            t = i / steps
            ease = 1 - (1 - t) ** 3
            self.w = int(start_w + (target_w - start_w) * ease)
            self.x = int(center_x - self.w / 2)
            self.y = int(start_y + (target_y - start_y) * ease)
            self.canvas.config(width=self.w, height=self.h)
            self.top.geometry(f"{self.w}x{self.h}+{self.x}+{self.y}")
            if i < steps:
                self._slide_anim = self.top.after(16, step, i + 1)
            else:
                self._slide_anim = None
                self.w = target_w
                self.x = int(center_x - target_w / 2)
                self.y = target_y
                self.canvas.config(width=self.w, height=self.h)
                self.top.geometry(f"{self.w}x{self.h}+{self.x}+{self.y}")
                if on_done:
                    on_done()

        step()

    def _schedule_dock_soon(self) -> None:
        self._cancel_dock_timer()
        if self.docked or not self.autohide or self.expanded:
            return
        if self.visible_y > self._dock_zone():
            return
        self._dock_job = self.top.after(2500, self._dock_now)

    def _cancel_dock_timer(self) -> None:
        if self._dock_job:
            try:
                self.top.after_cancel(self._dock_job)
            except tk.TclError:
                pass
            self._dock_job = None

    def _dock_now(self) -> None:
        self._dock_job = None
        if self.docked or self.hover or self.expanded or not self.autohide:
            return
        self.docked = True
        self._slide_dock(self.peek_w, self._hidden_y(), on_done=self.render)

    # ------------------------------------------------------------ 对外接口（和旧面板保持一致）
    def show(self) -> None:
        self.top.deiconify()
        self.expand()

    def hide(self) -> None:
        self.collapse()

    def reset(self) -> None:
        self._note = "正在刷新…"
        self._note_error = False
        self.render()

    def set_status(self, text: str, error: bool = False) -> None:
        self._note = text
        self._note_error = error
        self.render()

    def update(self, readings, stamp: float | None = None) -> None:
        self.readings = list(readings)
        self._note = ""
        self._stamp = stamp or time.time()
        self.render()
        self.sync_autostart()

    def sync_settings(self, config: dict) -> None:
        self.config = config
        self._recalc_size()
        if self.expanded:
            if (self.w, self.h) != (self.expanded_w, self.expanded_h):
                self._animate_to(self.expanded_w, self.expanded_h)
            else:
                self.render()
        elif not self.docked:
            center_x = self.x + self.w // 2
            self.w, self.h = self.compact_w, self.compact_h
            self.x = int(center_x - self.w / 2)
            self._place()
            self.render()
        else:
            self._place()
            self.render()

    def sync_autostart(self) -> None:
        self.config["_autostart"] = autostart.is_autostart_enabled()
        self.render()

    def set_autostart(self, enabled: bool) -> None:
        self.config["_autostart"] = bool(enabled)
        self.render()

    # ------------------------------------------------------------ 定时收起
    def _schedule_autohide(self) -> None:
        self._cancel_autohide()
        self._hide_job = self.top.after(15000, self._auto_collapse)

    def _cancel_autohide(self) -> None:
        if self._hide_job:
            try:
                self.top.after_cancel(self._hide_job)
            except tk.TclError:
                pass
            self._hide_job = None

    def _auto_collapse(self) -> None:
        self._hide_job = None
        if not self.expanded:
            return
        if self._editor is not None:
            self._hide_job = self.top.after(5000, self._auto_collapse)
            return
        if self.hover:
            self._hide_job = self.top.after(5000, self._auto_collapse)
            return
        self.collapse()

    # ------------------------------------------------------------ 鼠标
    def _on_enter(self, _event) -> None:
        self.hover = True
        self._cancel_dock_timer()
        if self.expanded:
            self._schedule_autohide()
        elif self.docked:
            self._reveal(animate=True)
        elif not self._dragged:
            self.render(hovered=True)

    def _on_leave(self, _event) -> None:
        self.hover = False
        try:
            self.canvas.config(cursor="")
        except tk.TclError:
            pass
        if not self.expanded:
            self.render()
            self._schedule_dock_soon()

    def _on_press(self, event) -> None:
        self._cancel_dock_timer()
        if self.docked:
            self._reveal(animate=False)
        self._press = (event.x_root, event.y_root, self.x, self.y)
        self._dragged = False

    def _on_motion(self, event) -> None:
        if not self._press:
            return
        px, py, ox, oy = self._press
        dx, dy = event.x_root - px, event.y_root - py
        if not self._dragged and abs(dx) + abs(dy) < 4:
            return
        self._cancel_dock_timer()
        self._dragged = True
        self.x, self.y = ox + dx, oy + dy
        self._place()

    def _on_release(self, event) -> None:
        was_drag = self._dragged
        self._press = None
        self._dragged = False
        if was_drag:
            self.visible_y = max(0, self.y)
            self._save_pos()
            self._schedule_dock_soon()
            return
        tags = set()
        for item in self.canvas.find_withtag("current"):
            tags.update(self.canvas.gettags(item))
        name_tag = next((t for t in tags if t.startswith("name-")), None)
        if name_tag:
            self._begin_rename(name_tag[len("name-"):])
            return
        if "btn-add" in tags:
            self.cb.add_device_dialog()
            return
        if "btn-collapse" in tags:
            self.collapse()
        elif "btn-refresh" in tags:
            self.cb.refresh_now()
        elif "btn-interval" in tags:
            self._cycle_interval()
        elif "btn-autostart" in tags:
            self.cb.set_autostart(not autostart.is_autostart_enabled())
        elif "btn-quit" in tags:
            self.cb.quit_app()
        elif not self.expanded:
            self.expand()
        else:
            self._schedule_autohide()

    def _on_right_click(self, event) -> None:
        menu = tk.Menu(self.top, tearoff=0)
        menu.add_command(label="收起" if self.expanded else "展开",
                         command=self.collapse if self.expanded else self.expand)
        menu.add_command(label="立即刷新", command=self.cb.refresh_now)
        menu.add_command(label="添加设备…", command=self.cb.add_device_dialog)

        keys = self._device_keys()
        rename_menu = tk.Menu(menu, tearoff=0)
        delete_menu = tk.Menu(menu, tearoff=0)
        for key in keys:
            label = self._ellipsis(self._display_name(key, self._reading(key)), 14)
            rename_menu.add_command(label=label,
                                    command=lambda k=key: self._begin_rename(k))
            delete_menu.add_command(label=label,
                                    command=lambda k=key: self.cb.remove_device(k))
        menu.add_cascade(label="重命名设备", menu=rename_menu)
        menu.add_cascade(label="删除设备", menu=delete_menu)

        self._autohide_var = tk.BooleanVar(value=self.autohide)
        menu.add_checkbutton(label="空闲时收进顶部", variable=self._autohide_var,
                             command=self._toggle_autohide)
        menu.add_command(label="隐藏到托盘", command=self.top.withdraw)
        menu.add_separator()
        menu.add_command(label="退出程序", command=self.cb.quit_app)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _toggle_autohide(self) -> None:
        self.autohide = bool(self._autohide_var.get())
        try:
            cfg = settings.load()
            cfg["island_autohide"] = self.autohide
            settings.save(cfg)
            self.config["island_autohide"] = self.autohide
        except OSError:
            pass
        if not self.autohide:
            self._cancel_dock_timer()
            self._reveal(animate=True)
        elif not self.expanded and not self.hover:
            self._schedule_dock_soon()

    def _save_pos(self) -> None:
        try:
            y = max(0, self.y)
            cfg = settings.load()
            cfg["island_pos"] = [self.x, y]
            settings.save(cfg)
            self.config["island_pos"] = [self.x, y]
            self.visible_y = y
        except OSError:
            pass

    def _cycle_interval(self) -> None:
        current = settings.clamp_interval(self.config.get("interval_sec", 60))
        values = [sec for sec, _ in INTERVALS]
        try:
            index = values.index(current)
        except ValueError:
            index = 0
        self.cb.set_interval(values[(index + 1) % len(values)])

    # ------------------------------------------------------------ 重命名
    def _display_name(self, key, reading=None) -> str:
        spec = (self.config.get("devices") or {}).get(key) or {}
        name = str(spec.get("name") or "").strip()
        if name:
            return name
        if reading is not None and getattr(reading, "name", ""):
            return reading.name
        return key

    def _begin_rename(self, key: str) -> None:
        if key not in (self.config.get("devices") or {}):
            return
        if self._editor is not None:
            self._finish_rename(True)
        if not self.expanded or self.w < self.expanded_w - 2:
            self.expand()
            self.top.after(280, lambda: self._start_edit(key))
        else:
            self._start_edit(key)

    def _start_edit(self, key: str) -> None:
        if self._editor is not None:
            return
        bbox = self.canvas.bbox(f"name-{key}")
        if not bbox:
            return
        x1, y1, x2, y2 = bbox
        s = self.scale
        entry = tk.Entry(
            self.top, bg="#1F1F26", fg=TEXT, insertbackground=TEXT,
            relief="flat", bd=0, highlightthickness=1,
            highlightbackground="#3E3E4A", highlightcolor="#6A6A78",
            font=("Microsoft YaHei UI", -int(9.5 * s), "bold"))
        entry.place(x=x1 - 6, y=y1 - 3,
                    width=max(150, int(self.w - x1 - 92 * s)),
                    height=(y2 - y1) + 8)
        entry.insert(0, self._display_name(key, self._reading(key)))
        entry.select_range(0, "end")
        entry.icursor("end")
        entry.bind("<Return>", lambda _e: self._finish_rename(True))
        entry.bind("<Escape>", lambda _e: self._finish_rename(False))
        entry.bind("<FocusOut>", lambda _e: self._finish_rename(True))
        self._editor = entry
        self._editing_key = key
        self._cancel_autohide()
        entry.focus_force()

    def _finish_rename(self, save: bool = True) -> None:
        entry = self._editor
        key = self._editing_key
        if entry is None:
            return
        self._editor = None
        self._editing_key = None
        text = entry.get().strip()
        try:
            entry.destroy()
        except tk.TclError:
            pass
        if save and key and text:
            self._apply_name(key, text[:24])
        self.render()
        if self.expanded:
            self._schedule_autohide()

    def _apply_name(self, key: str, text: str) -> None:
        self.config.setdefault("devices", {}).setdefault(key, {})["name"] = text
        if hasattr(self.cb, "rename_device"):
            self.cb.rename_device(key, text)
            return
        try:
            cfg = settings.load()
            cfg.setdefault("devices", {}).setdefault(key, {})["name"] = text
            settings.save(cfg)
        except OSError:
            pass

    # ------------------------------------------------------------ 绘制工具
    def _rrect(self, x1, y1, x2, y2, r, fill, tags=()):
        r = max(1, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
        d = 2 * r
        c = self.canvas
        c.create_rectangle(x1 + r, y1, x2 - r, y2, fill=fill, outline=fill, width=0, tags=tags)
        c.create_rectangle(x1, y1 + r, x2, y2 - r, fill=fill, outline=fill, width=0, tags=tags)
        for cx, cy, start in ((x2 - d, y1, 0), (x2 - d, y2 - d, 270),
                              (x1, y2 - d, 180), (x1, y1, 90)):
            c.create_arc(cx, cy, cx + d, cy + d, start=start, extent=90,
                         style=tk.PIESLICE, fill=fill, outline=fill, width=0, tags=tags)

    def _text(self, x, y, text, size, color, bold=False, anchor="w", tags=()):
        font = ("Microsoft YaHei UI", -int(size), "bold" if bold else "normal")
        return self.canvas.create_text(x, y, text=text, font=font, fill=color,
                                       anchor=anchor, tags=tags)

    def _line(self, x1, y1, x2, y2, color, width=1, tags=()):
        return self.canvas.create_line(x1, y1, x2, y2, fill=color,
                                       width=max(1, int(width)), tags=tags)

    def _chevron(self, cx, cy, size, color, up=True, tags=()):
        c = self.canvas
        d = size / 2
        if up:
            c.create_line(cx - d, cy + d / 2, cx, cy - d / 2, cx + d, cy + d / 2,
                          fill=color, width=max(1, int(size / 5)), tags=tags)
        else:
            c.create_line(cx - d, cy - d / 2, cx, cy + d / 2, cx + d, cy - d / 2,
                          fill=color, width=max(1, int(size / 5)), tags=tags)

    def _icon_mouse(self, cx, cy, size, color, bg=BG, tags=()):
        s = size / 2
        bw = s * 0.60
        self._rrect(cx - bw, cy - s, cx + bw, cy + s, bw * 0.52, color, tags)
        # 滚轮（用底色挖出一条胶囊）与上方的左右键分缝
        wheel_w = max(1.0, s * 0.13)
        self._rrect(cx - wheel_w, cy - s * 0.78, cx + wheel_w, cy - s * 0.40,
                    wheel_w, bg, tags)
        self._line(cx, cy - s, cx, cy - s * 0.78, bg, max(1, s * 0.13), tags)

    def _icon_headset(self, cx, cy, size, color, bg=BG, tags=()):
        s = size / 2
        c = self.canvas
        c.create_arc(cx - s * 0.92, cy - s * 1.02, cx + s * 0.92, cy + s * 0.62,
                     start=0, extent=180, style=tk.ARC, outline=color,
                     width=max(2, int(size / 6)), tags=tags)
        w = s * 0.36
        h = s * 0.68
        top = cy + s * 0.10
        self._rrect(cx - s * 0.98, top, cx - s * 0.98 + w, top + h, w * 0.45, color, tags)
        self._rrect(cx + s * 0.98 - w, top, cx + s * 0.98, top + h, w * 0.45, color, tags)

    def _icon_generic(self, cx, cy, size, color, bg=BG, tags=()):
        s = size / 2
        w, h = s * 0.92, s * 0.92
        self._rrect(cx - w, cy - h, cx + w, cy + h, w * 0.30, color, tags)
        self._rrect(cx - w * 0.30, cy - h * 0.30, cx + w * 0.30, cy + h * 0.30,
                    w * 0.30, bg, tags)

    def _icon_for(self, key, cx, cy, size, color, bg=BG, tags=()):
        spec = (self.config.get("devices") or {}).get(key) or {}
        protocol = str(spec.get("protocol", "auto")).lower()
        if protocol == "jlrcsp":
            self._icon_headset(cx, cy, size, color, bg, tags)
        elif protocol in ("nordic", "yjx"):
            self._icon_mouse(cx, cy, size, color, bg, tags)
        else:
            self._icon_generic(cx, cy, size, color, bg, tags)

    def _progress(self, x, y, width, height, percent, color, tags=()):
        r = height / 2
        self._rrect(x, y, x + width, y + height, r, TRACK, tags)
        if percent and percent > 0:
            fill_w = max(height, width * min(100, percent) / 100)
            self._rrect(x, y, x + fill_w, y + height, r, color, tags)

    def _toggle(self, x, y, w, h, on, tags=()):
        self._rrect(x, y, x + w, y + h, h / 2, GREEN if on else "#3A3A44", tags)
        knob = h - 4
        kx = x + w - 2 - knob if on else x + 2
        self._rrect(kx, y + 2, kx + knob, y + h - 2, knob / 2, "#FFFFFF" if on else "#8E8E93",
                    tags)

    # ------------------------------------------------------------ 绘制
    def render(self, hovered: bool = False) -> None:
        self.canvas.delete("all")
        s = self.scale
        if self.expanded and self.w >= self.expanded_w - 2:
            self._render_expanded()
        else:
            self._render_compact(hovered)

    def _render_compact(self, hovered: bool) -> None:
        s = self.scale
        w, h = self.w, self.h
        self._rrect(0, 0, w, h, min(RADIUS * s, h / 2), CARD_HOVER if hovered else BG)
        self._line(24 * s, 1 * s, w - 24 * s, 1 * s, "#1E1E26", 1)
        if self.docked:
            self._chevron(w / 2, h - 6 * s, 9 * s, "#5C5C68", up=False)
        base_x = (w - self.compact_w) // 2
        cy = h / 2

        keys = self._device_keys()
        for index, key in enumerate(keys):
            reading = self._reading(key)
            percent = reading.percent if (reading and reading.ok) else None
            color = _color(percent)
            icon_color = "#E6E6EB" if percent is not None else "#6E6E78"
            icon_x = base_x + (33 + index * 106) * s
            self._icon_for(key, icon_x, cy, 17 * s, icon_color,
                           CARD_HOVER if hovered else BG)
            text = f"{percent}%" if percent is not None else "—"
            self._text(icon_x + 14 * s, cy, text, 14 * s, color, bold=True)
            if index < len(keys) - 1:
                sep_x = base_x + (index + 1) * 106 * s
                self._line(sep_x, cy - 11 * s, sep_x, cy + 11 * s, STROKE, 1)

    def _render_expanded(self) -> None:
        s = self.scale
        w, h = self.w, self.h
        self._rrect(0, 0, w, h, RADIUS * s, BG)
        self._line(30 * s, 1 * s, w - 30 * s, 1 * s, "#1E1E26", 1)

        # 顶栏
        self._text(20 * s, 22 * s, "无线外设电量", 10 * s, TEXT, bold=True)
        stamp = time.strftime("%H:%M", time.localtime(self._stamp)) if self._stamp else "--:--"
        note = self._ellipsis(self._note, 22) if self._note else f"更新于 {stamp}"
        self._text(w - 84 * s, 22 * s, note, 8 * s,
                   RED if self._note_error else SUB, anchor="e")
        self._chevron(w - 26 * s, 21 * s, 12 * s, SUB, up=True, tags=("btn-collapse",))
        self._rrect(w - 70 * s, 10 * s, w - 46 * s, 32 * s, 11 * s, "#1C1C22", tags=("btn-add",))
        self._text(w - 58 * s, 21 * s, "+", 13 * s, TEXT, bold=True, anchor="center",
                   tags=("btn-add",))

        # 设备行
        keys = self._device_keys()
        for index, key in enumerate(keys):
            reading = self._reading(key)
            y0 = (44 + index * 104) * s
            self._rrect(14 * s, y0, w - 14 * s, y0 + 96 * s, 16 * s, CARD)
            name = self._display_name(key, reading)
            percent = reading.percent if (reading and reading.ok) else None
            color = _color(percent)
            icon_color = "#E6E6EB" if percent is not None else "#6E6E78"
            self._icon_for(key, 40 * s, y0 + 32 * s, 17 * s, icon_color, CARD)
            self._text(62 * s, y0 + 22 * s, self._ellipsis(name, 18), 9.5 * s, TEXT,
                       bold=True, tags=(f"name-{key}",))
            self.canvas.tag_bind(f"name-{key}", "<Enter>",
                                 lambda _e: self.canvas.config(cursor="hand2"))
            self.canvas.tag_bind(f"name-{key}", "<Leave>",
                                 lambda _e: self.canvas.config(cursor=""))
            detail = reading.detail if reading else "等待数据"
            if reading and reading.ok:
                detail = reading.source or "已读取"
            self._text(62 * s, y0 + 42 * s, self._ellipsis(detail, 26), 8 * s,
                       SUB if reading else DIM)
            self._text(w - 32 * s, y0 + 34 * s,
                       f"{percent}%" if percent is not None else "—",
                       22 * s, color, bold=True, anchor="e")
            self._progress(32 * s, y0 + 70 * s, (w - 64 * s), 5 * s, percent, color)

        # 底栏
        bar_y = 44 + len(keys) * 104
        fy = (bar_y + 20) * s
        self._rrect(16 * s, bar_y * s, 84 * s, (bar_y + 40) * s, 14 * s, "#1C1C22", tags=("btn-refresh",))
        self._text(50 * s, fy, "刷新", 8.5 * s, TEXT, anchor="center", tags=("btn-refresh",))

        self._rrect(92 * s, bar_y * s, 200 * s, (bar_y + 40) * s, 14 * s, "#1C1C22", tags=("btn-interval",))
        label = self._interval_label()
        self._text(110 * s, fy, f"每 {label}", 8.5 * s, TEXT, tags=("btn-interval",))
        self._chevron(184 * s, fy, 9 * s, SUB, up=False, tags=("btn-interval",))

        on = bool(self.config.get("_autostart"))
        self._text(212 * s, fy, "开机自启", 8.5 * s, SUB, tags=("btn-autostart",))
        self._toggle(280 * s, (bar_y + 6) * s, 38 * s, 24 * s, on, tags=("btn-autostart",))

        self._text(w - 24 * s, fy, "退出", 8.5 * s, SUB, anchor="e", tags=("btn-quit",))

    # ------------------------------------------------------------ 小工具
    def _interval_label(self) -> str:
        current = settings.clamp_interval(self.config.get("interval_sec", 60))
        for sec, label in INTERVALS:
            if sec == current:
                return label
        return f"{current} 秒"

    @staticmethod
    def _ellipsis(text: str, limit: int) -> str:
        text = str(text or "").replace("\n", " ")
        return text if len(text) <= limit else text[: limit - 1] + "…"

    def _reading(self, key: str):
        for reading in self.readings:
            if reading.key == key:
                return reading
        return None

    def _pair(self):
        return self._reading("mouse"), self._reading("headset")
