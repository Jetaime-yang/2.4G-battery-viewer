"""添加设备对话框：列出当前插着的 HID 接口，选一个、起名字、选协议。

纯 tkinter，不引入任何第三方库。检测到的接口只用于“挑一台”，
选完把 VID/PID/usage page/protocol 写进 config.json，之后照常走 battery 的兜底链。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import hidkit
import settings

BG = "#0F0F13"
CARD = "#1A1A20"
TEXT = "#F5F5F7"
SUB = "#9A9AA5"
ACCENT = "#0A84FF"

PROTOCOLS = [
    ("自动识别（兜底链）", "auto"),
    ("Nordic 鼠标（373B 等）", "nordic"),
    ("杰理耳机（JL_RCSP）", "jlrcsp"),
    ("YJX 蝰蛇（A8A5:2255）", "yjx"),
]


def collect() -> list[dict]:
    """可写、非标准键鼠页面的接口，每个接收器只留最优的一条通道。

    同一个 dongle 会暴露 0xFF01/0xFF05/0xFF06 好几条，普通用户分不清；
    按协议命中度挑一条（YJX 选 0xFF01、Nordic 选 0xFF05、杰理选 65 字节那条）。
    """
    best: dict[tuple, dict] = {}
    for dev in hidkit.enumerate_hid():
        if dev.get("error") or dev["out_len"] <= 0:
            continue
        if dev["usage_page"] in (0x0001, 0x000C):
            continue
        if not 0xFF00 <= dev["usage_page"] <= 0xFFFF:
            continue
        key = (dev["vid"], dev["pid"])
        current = best.get(key)
        if current is None or _score(dev) < _score(current):
            best[key] = dev
    return sorted(best.values(), key=_score)


def _score(dev: dict) -> tuple:
    protocol = settings.guess_protocol(dev["vid"], dev["pid"])
    if protocol == "yjx":
        return (0 if dev["usage_page"] == 0xFF01 else 3, -dev["out_len"])
    if protocol == "nordic":
        return (0 if dev["usage_page"] == 0xFF05 else 3, -dev["out_len"])
    if protocol == "jlrcsp":
        return (0 if dev["out_len"] >= 65 else 3, -dev["out_len"])
    return (1, -dev["out_len"])


def _label(dev: dict) -> str:
    product = dev.get("product") or "未知设备"
    return (f"{product}    {dev['vid']:04X}:{dev['pid']:04X}    "
            f"{dev['usage_page']:#06x}/{dev['usage']:#06x}    "
            f"in {dev['in_len']} / out {dev['out_len']}")


class AddDeviceDialog:
    def __init__(self, root: tk.Tk, on_add):
        self.on_add = on_add
        self.devices = collect()

        self.top = tk.Toplevel(root)
        self.top.title("添加设备")
        self.top.configure(bg=BG)
        self.top.resizable(False, False)
        self.top.transient(root)
        self.top.grab_set()
        self.top.geometry("+%d+%d" % (root.winfo_rootx() + 40, root.winfo_rooty() + 40))

        tk.Label(self.top, text="选择要监听的接收器", font=("Microsoft YaHei UI", 11, "bold"),
                 bg=BG, fg=TEXT).pack(anchor="w", padx=16, pady=(14, 2))
        tk.Label(self.top, text="只列出可写的厂商接口；一个 dongle 会有多条，挑 out 最大的那条。",
                 font=("Microsoft YaHei UI", 8), bg=BG, fg=SUB).pack(anchor="w", padx=16, pady=(0, 8))

        frame = tk.Frame(self.top, bg=CARD)
        frame.pack(fill="both", expand=True, padx=16)
        self.listbox = tk.Listbox(
            frame, height=9, width=62, bg=CARD, fg=TEXT, selectbackground=ACCENT,
            selectforeground="#FFFFFF", relief="flat", bd=0, highlightthickness=0,
            font=("Consolas", 9), activestyle="none")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=6)
        scroll.pack(side="right", fill="y", pady=6, padx=(0, 4))
        for dev in self.devices:
            self.listbox.insert("end", _label(dev))
        self.listbox.bind("<<ListboxSelect>>", self._on_pick)

        if not self.devices:
            tk.Label(self.top, text="没有发现可添加的接口，插上接收器再打开。",
                     font=("Microsoft YaHei UI", 9), bg=BG, fg="#FF9F0A").pack(pady=(6, 0))

        form = tk.Frame(self.top, bg=BG)
        form.pack(fill="x", padx=16, pady=10)
        tk.Label(form, text="名字", font=("Microsoft YaHei UI", 9), bg=BG,
                 fg=SUB).grid(row=0, column=0, sticky="w")
        self.name_var = tk.StringVar()
        tk.Entry(form, textvariable=self.name_var, width=32, bg=CARD, fg=TEXT,
                 insertbackground=TEXT, relief="flat",
                 font=("Microsoft YaHei UI", 9)).grid(row=0, column=1, sticky="w", padx=8)

        tk.Label(form, text="协议", font=("Microsoft YaHei UI", 9), bg=BG,
                 fg=SUB).grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.proto_var = tk.StringVar(value=PROTOCOLS[0][0])
        box = ttk.Combobox(form, textvariable=self.proto_var, state="readonly", width=30,
                           values=[label for label, _ in PROTOCOLS])
        box.grid(row=1, column=1, sticky="w", padx=8, pady=(8, 0))
        self.protocol_box = box

        self.error = tk.Label(self.top, text="", font=("Microsoft YaHei UI", 8),
                              bg=BG, fg="#FF453A")
        self.error.pack(anchor="w", padx=16)

        buttons = tk.Frame(self.top, bg=BG)
        buttons.pack(fill="x", padx=16, pady=(4, 14))
        tk.Button(buttons, text="取消", width=8, relief="flat", bg="#2A2A32", fg=TEXT,
                  activebackground="#3A3A44", command=self.top.destroy).pack(side="right")
        tk.Button(buttons, text="添加", width=8, relief="flat", bg=ACCENT, fg="#FFFFFF",
                  activebackground="#0060DF", command=self._submit).pack(side="right", padx=8)

        if self.devices:
            self.listbox.selection_set(0)
            self._on_pick()

        self.top.bind("<Escape>", lambda _e: self.top.destroy())
        self.top.bind("<Return>", lambda _e: self._submit())

    # ------------------------------------------------------------ 事件
    def _selected(self) -> dict | None:
        selection = self.listbox.curselection()
        if not selection:
            return None
        return self.devices[int(selection[0])]

    def _on_pick(self, _event=None) -> None:
        dev = self._selected()
        if not dev:
            return
        protocol = settings.guess_protocol(dev["vid"], dev["pid"])
        product = (dev.get("product") or "").strip()
        if protocol == "yjx":
            name = "蝰蛇 X11 鼠标"
        elif protocol == "jlrcsp":
            name = "无线耳机"
        elif protocol == "nordic":
            name = "无线鼠标"
        elif product and product.lower() not in ("usb receiver", "hid device"):
            name = product
        else:
            name = "无线设备"
        self.name_var.set(name[:24])
        for label, value in PROTOCOLS:
            if value == protocol:
                self.proto_var.set(label)
                break

    def _submit(self) -> None:
        dev = self._selected()
        if not dev:
            self.error.config(text="先在上面选一台设备")
            return
        name = self.name_var.get().strip()[:24]
        if not name:
            self.error.config(text="名字不能为空")
            return
        protocol = dict(PROTOCOLS).get(self.proto_var.get(), "auto")
        spec = {
            "name": name,
            "vid": f"{dev['vid']:04X}",
            "pid": f"{dev['pid']:04X}",
            "usage_page": f"{dev['usage_page']:04X}",
            "protocol": protocol,
        }
        self.on_add(spec)
        self.top.destroy()


def open_dialog(root: tk.Tk, on_add) -> None:
    try:
        AddDeviceDialog(root, on_add)
    except tk.TclError:
        pass
