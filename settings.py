"""配置读写：interval_sec + 设备定义 + 手动标定。

只写一个 config.json（不是日志）；所有数值都以十六进制字符串保存，方便手改。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"

MIN_INTERVAL = 30
MAX_INTERVAL = 1800
DEFAULT_INTERVAL = 60

DEFAULT_CONFIG: dict = {
    "interval_sec": DEFAULT_INTERVAL,
    "devices": {
        "mouse": {
            "name": "ATK / VXE 无线鼠标",
            "vid": "373B",
            "pid": "1216",
            "usage_page": "FF05",
            "protocol": "nordic",
        },
        "headset": {
            "name": "DARKRIM SHADOW 耳机",
            "vid": "3654",
            "pid": "6901",
            "usage_page": None,
            "protocol": "jlrcsp",
        },
    },
    # vid:pid -> {report, report_id, byte_index, scale, offset, usage_page}
    "calibration": {},
}


def _merge(default: dict, loaded: dict) -> dict:
    out = json.loads(json.dumps(default))
    loaded = loaded or {}
    for key, value in loaded.items():
        if key == "devices":
            continue
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key].update(value)
        else:
            out[key] = value
    # devices 以磁盘上的为准，绝不把默认的两台并回去：否则删掉的设备会被 load() 复活
    devices = loaded.get("devices")
    if isinstance(devices, dict) and devices:
        out["devices"] = json.loads(json.dumps(devices))
    for slot, spec in out["devices"].items():
        if not isinstance(spec, dict):
            continue
        base = DEFAULT_CONFIG["devices"].get(slot) or {}
        for key, value in base.items():
            spec.setdefault(key, value)
    return out


def clamp_interval(seconds) -> int:
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return DEFAULT_INTERVAL
    return max(MIN_INTERVAL, min(MAX_INTERVAL, seconds))


def load() -> dict:
    data = {}
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    cfg = _merge(DEFAULT_CONFIG, data)
    cfg["interval_sec"] = clamp_interval(cfg.get("interval_sec"))
    if not isinstance(cfg.get("calibration"), dict):
        cfg["calibration"] = {}
    return cfg


def save(cfg: dict) -> None:
    cfg["interval_sec"] = clamp_interval(cfg.get("interval_sec"))
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, CONFIG_PATH)


def parse_hex(value) -> int:
    if isinstance(value, int):
        return value
    text = str(value).strip().lower()
    if text.startswith("0x"):
        text = text[2:]
    return int(text, 16)


def fmt_hex(value) -> str:
    return f"{parse_hex(value):04X}"


def vidpid_key(vid, pid) -> str:
    return f"{parse_hex(vid):04X}:{parse_hex(pid):04X}"


def set_interval(seconds: int) -> dict:
    cfg = load()
    cfg["interval_sec"] = clamp_interval(seconds)
    save(cfg)
    return cfg


# ---------------------------------------------------------------- 设备列表
DEFAULT_NAMES = {"nordic": "无线鼠标", "yjx": "无线鼠标", "jlrcsp": "无线耳机"}


def device_keys(cfg: dict) -> list[str]:
    """按 config.json 里的书写顺序返回设备 key。"""
    return [key for key in (cfg.get("devices") or {}) if isinstance(cfg["devices"][key], dict)]


def new_device_key(cfg: dict) -> str:
    """给新设备起一个稳定的 key：dev3、dev4……，不和已有重名。"""
    devices = cfg.setdefault("devices", {})
    index = len(devices) + 1
    while f"dev{index}" in devices:
        index += 1
    return f"dev{index}"


def guess_protocol(vid: int, pid: int) -> str:
    if vid in (0xA8A5, 0xA8A4) and pid == 0x2255:
        return "yjx"
    if vid == 0x373B and pid == 0x1216:
        return "nordic"
    if vid == 0x3654 and pid == 0x6901:
        return "jlrcsp"
    return "auto"
