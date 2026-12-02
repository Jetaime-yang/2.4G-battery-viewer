"""简洁面板：两张卡片（大号百分比 + 进度条 + 数据来源）."""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk

import palette
import settings

FONT = "Microsoft YaHei UI"
BAR_W = 330
BAR_H = 12


class Panel:
    def __init__(self, root: tk.Tk, config: dict, callbacks):
        self.root = root
        self.cb = callbacks
        self.config = config
        self._cards: dict[str, dict] = {}
        self._interval_seconds = [sec for sec, _ in _interval_labels()]
        self._build()
        self.sync_settings(config)

    # -- 构建 -----------------------------------------------------------
    def _build(self) -> None:
        self.root.title("无线外设电量")
        self.root.configure(bg=palette.PANEL_BG)
        self.root.geometry("440x560")
        self.root.minsize(420, 520)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)

        header = tk.Frame(self.root, bg=palette.PANEL_BG)
        header.pack(fill="x", padx=16, pady=(14, 6))
        tk.Label(header, text="无线外设电量", font=(FONT, 15, "bold"),
                 bg=palette.PANEL_BG, fg=palette.TEXT_HEX).pack(side="left")
        self.refresh_btn = tk.Button(header, text="刷新", width=6, relief="flat",
                                     bg="#FFFFFF", activebackground="#E8F0FE",
                                     command=self.cb.refresh_now)
        self.refresh_btn.pack(side="right")
        self.add_btn = tk.Button(header, text="＋设备", width=7, relief="flat",
                                 bg="#FFFFFF", activebackground="#E8F0FE",
                                 command=self.cb.add_device_dialog)
        self.add_btn.pack(side="right", padx=(0, 8))
        self.updated_label = tk.Label(header, text="尚未刷新", font=(FONT, 9),
                                      bg=palette.PANEL_BG, fg=palette.SUB_HEX)
        self.updated_label.pack(side="right", padx=(0, 10))

        body = tk.Frame(self.root, bg=palette.PANEL_BG)
        body.pack(fill="both", expand=True, padx=16)
        self.body = body

        self._cards["mouse"] = self._make_card(body, "mouse", "ATK / VXE 无线鼠标")
        self._cards["headset"] = self._make_card(body, "headset", "DARKRIM SHADOW 耳机")

        footer = tk.Frame(self.root, bg=palette.PANEL_BG)
        footer.pack(fill="x", padx=16, pady=(4, 12))

        row = tk.Frame(footer, bg=palette.PANEL_BG)
        row.pack(fill="x", pady=(0, 6))
        tk.Label(row, text="刷新间隔", font=(FONT, 9), bg=palette.PANEL_BG,
                 fg=palette.SUB_HEX).pack(side="left")
        self.interval_box = ttk.Combobox(row, state="readonly", width=8,
                                         values=[label for _, label in _interval_labels()])
        self.interval_box.pack(side="left", padx=(6, 14))
        self.interval_box.bind("<<ComboboxSelected>>", self._on_interval)

        self.autostart_var = tk.BooleanVar(value=False)
        self.autostart_check = tk.Checkbutton(
            row, text="开机自启", variable=self.autostart_var, font=(FONT, 9),
            bg=palette.PANEL_BG, activebackground=palette.PANEL_BG, anchor="w",
            command=self._on_autostart)
        self.autostart_check.pack(side="left")

        quit_btn = tk.Button(row, text="退出程序", width=9, relief="flat",
                             bg="#FFFFFF", activebackground="#FDE7E7",
                             command=self.cb.quit_app)
        quit_btn.pack(side="right")

        self.hint = tk.Label(footer, text="左键托盘刷新，右键打开面板；双击设备名可重命名",
                             font=(FONT, 8), bg=palette.PANEL_BG, fg=palette.SUB_HEX,
                             anchor="w")
        self.hint.pack(fill="x")

    def _make_card(self, parent: tk.Frame, key: str, title: str) -> dict:
        card = tk.Frame(parent, bg=palette.CARD_BG, highlightbackground="#E3E6EA",
                        highlightthickness=1)
        card.pack(fill="x", pady=6)

        top = tk.Frame(card, bg=palette.CARD_BG)
        top.pack(fill="x", padx=14, pady=(10, 0))
        title_label = tk.Label(top, text=title, font=(FONT, 11, "bold"),
                               bg=palette.CARD_BG, fg=palette.TEXT_HEX)
        title_label.pack(side="left")
        title_label.bind("<Double-Button-1>", lambda _e, k=key: self._rename(k))

        percent = tk.Label(card, text="--", font=(FONT, 30, "bold"),
                           bg=palette.CARD_BG, fg=palette.GRAY_HEX, anchor="w")
        percent.pack(fill="x", padx=14)

        canvas = tk.Canvas(card, width=BAR_W, height=BAR_H, bg=palette.CARD_BG,
                           highlightthickness=0, bd=0)
        canvas.pack(fill="x", padx=14, pady=(2, 8))
        track = canvas.create_rectangle(0, 0, BAR_W, BAR_H, fill=palette.TRACK_HEX, width=0)
        fill = canvas.create_rectangle(0, 0, 0, BAR_H, fill=palette.GRAY_HEX, width=0)

        tk.Label(card, text="数据来源", font=(FONT, 8), bg=palette.CARD_BG,
                 fg="#9AA0A6").pack(anchor="w", padx=14)
        source = tk.Label(card, text="—", font=(FONT, 9), bg=palette.CARD_BG,
                          fg=palette.SUB_HEX, anchor="w", justify="left",
                          wraplength=BAR_W)
        source.pack(fill="x", padx=14)
        status = tk.Label(card, text="等待首次刷新", font=(FONT, 9), bg=palette.CARD_BG,
                          fg=palette.SUB_HEX, anchor="w", justify="left",
                          wraplength=BAR_W)
        status.pack(fill="x", padx=14, pady=(1, 10))
        for widget in (card, title_label):
            widget.bind("<Button-3>", lambda e, k=key: self._device_menu(k, e))
        return {"percent": percent, "canvas": canvas, "fill": fill,
                "source": source, "status": status, "title": title_label,
                "frame": card}

    def _device_menu(self, key: str, event) -> None:
        spec = (self.config.get("devices") or {}).get(key) or {}
        label = spec.get("name") or key
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label=f"重命名「{label}」", command=lambda: self._rename(key))
        menu.add_command(label=f"删除「{label}」", command=lambda: self.cb.remove_device(key))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _rebuild_cards(self) -> None:
        keys = settings.device_keys(self.config)
        if keys == list(self._cards):
            return
        for card in self._cards.values():
            try:
                card["frame"].destroy()
            except tk.TclError:
                pass
        self._cards = {}
        for key in keys:
            spec = (self.config.get("devices") or {}).get(key) or {}
            name = spec.get("name") or settings.DEFAULT_NAMES.get(
                str(spec.get("protocol", "")), "无线设备")
            self._cards[key] = self._make_card(self.body, key, name)

    # -- 数据更新 -------------------------------------------------------
    def update(self, readings, stamp: float | None = None) -> None:
        for reading in readings:
            card = self._cards.get(reading.key)
            if not card:
                continue
            card["title"].config(text=reading.name)
            if reading.ok:
                percent_text = f"{reading.percent}%"
                color = palette.hex_color(reading.percent)
                fill_w = int(BAR_W * max(0, min(100, reading.percent)) / 100)
                card["source"].config(text=reading.source or "—")
                extra = reading.detail if reading.detail else ""
                card["status"].config(text=extra, fg=palette.SUB_HEX)
            else:
                percent_text = "--"
                color = palette.GRAY_HEX
                fill_w = 0
                card["source"].config(text=reading.source or "—")
                card["status"].config(text=reading.detail or reading.status,
                                      fg="#B00020" if reading.status == "error" else palette.SUB_HEX)
            card["percent"].config(text=percent_text, fg=color)
            card["canvas"].itemconfig(card["fill"], fill=color)
            card["canvas"].coords(card["fill"], 0, 0, fill_w, BAR_H)
        stamp = stamp or time.time()
        self.updated_label.config(text="更新于 " + time.strftime("%H:%M:%S", time.localtime(stamp)))
        self.sync_autostart()

    def sync_settings(self, config: dict) -> None:
        self.config = config
        self._rebuild_cards()
        seconds = settings.clamp_interval(config.get("interval_sec", settings.DEFAULT_INTERVAL))
        labels = _interval_labels()
        match = next((label for sec, label in labels if sec == seconds), None)
        if match:
            self.interval_box.set(match)
        else:
            self.interval_box.set(f"{seconds} 秒")
        self.sync_autostart()

    def sync_autostart(self) -> None:
        import autostart
        self.autostart_var.set(autostart.is_autostart_enabled())

    def set_autostart(self, enabled: bool) -> None:
        self.autostart_var.set(bool(enabled))

    def reset(self) -> None:
        for card in self._cards.values():
            card["percent"].config(text="--", fg=palette.GRAY_HEX)
            card["canvas"].itemconfig(card["fill"], fill=palette.GRAY_HEX)
            card["canvas"].coords(card["fill"], 0, 0, 0, BAR_H)
            card["source"].config(text="—")
            card["status"].config(text="正在读取…", fg=palette.SUB_HEX)
        self.updated_label.config(text="正在刷新…")

    def set_status(self, text: str, error: bool = False) -> None:
        self.updated_label.config(text=text, fg="#B00020" if error else palette.SUB_HEX)

    # -- 显示 / 隐藏 ----------------------------------------------------
    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except tk.TclError:
            pass
        self.root.attributes("-topmost", True)
        self.root.after(200, lambda: self.root.attributes("-topmost", False))
        self.sync_autostart()

    def hide(self) -> None:
        self.root.withdraw()

    # -- 事件 -----------------------------------------------------------
    def _rename(self, key: str) -> None:
        from tkinter import simpledialog
        card = self._cards.get(key)
        if not card:
            return
        current = card["title"].cget("text")
        name = simpledialog.askstring("重命名设备", "设备名称：", initialvalue=current,
                                      parent=self.root)
        if name and name.strip() and hasattr(self.cb, "rename_device"):
            self.cb.rename_device(key, name.strip())
            card["title"].config(text=name.strip()[:24])

    def _on_interval(self, _event=None) -> None:
        label = self.interval_box.get()
        for sec, text in _interval_labels():
            if text == label:
                self.cb.set_interval(sec)
                break

    def _on_autostart(self) -> None:
        self.cb.set_autostart(bool(self.autostart_var.get()))


def _interval_labels() -> list[tuple[int, str]]:
    return [(30, "30 秒"), (60, "1 分钟"), (120, "2 分钟"),
            (300, "5 分钟"), (600, "10 分钟"), (1800, "30 分钟")]
