"""把"读一台设备电量"这件事封装成 Reading，并实现换设备时的兜底链。

兜底顺序（严格按 PROMPT）：
  标准 HID 电量字段(0x0006/0x0020) → 厂商协议表 → 罗技 HID++ 2.0
  → 监听 Input Report → 手动标定(config.json)
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import hidkit
import protocols
import settings


@dataclass
class Reading:
    key: str
    name: str
    percent: int | None = None
    status: str = "unknown"       # ok / asleep / offline / absent / error / unsupported
    source: str = ""
    detail: str = ""
    ts: float = 0.0
    extra: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == "ok" and self.percent is not None

    def line(self) -> str:
        head = f"{self.name}："
        if self.ok:
            return f"{head}{self.percent}%（来源：{self.source}）"
        return f"{head}{self.detail or self.status}"


# ---------------------------------------------------------------- 设备挑选
def _pick_device(candidates: list[dict], protocol: str) -> dict | None:
    usable = [d for d in candidates if not d.get("error") and d["out_len"] > 0]
    if protocol == "jlrcsp":
        # 杰理 dongle 常同时暴露鼠标/键盘/消费类集合，先排除这些标准页面
        vendor_pages = [d for d in usable if d["usage_page"] not in (0x0001, 0x000C)]
        if vendor_pages:
            usable = vendor_pages
    if protocol == "yjx":
        # 只认 0xFF01/0x10 那条 65 字节通道，别的成员集合没有这套命令
        vendor_pages = [d for d in usable
                        if d["usage_page"] == protocols.YJX_USAGE_PAGE
                        and d["out_len"] >= 65]
        if vendor_pages:
            usable = vendor_pages
    if not usable:
        return None
    if protocol == "nordic":
        usable.sort(key=lambda d: (d["usage_page"] == protocols.MOUSE_USAGE_PAGE,
                                   d["out_len"] >= 60, d["out_len"], d["in_len"]),
                    reverse=True)
    else:
        usable.sort(key=lambda d: (d["out_len"] >= 65, d["out_len"], d["in_len"]),
                    reverse=True)
    return usable[0]


def _candidates(vid: int, pid: int) -> list[dict]:
    return [d for d in hidkit.enumerate_hid() if d["vid"] == vid and d["pid"] == pid]


# 配置里那台设备不在时，按同样的协议去找本工具已支持的其他设备（不写 config.json）
FALLBACK_DEVICES = {
    "nordic": [(0x373B, 0x1216, "ATK / VXE 无线鼠标")],
    "yjx": [(0xA8A5, 0x2255, "蝰蛇 K-Snake X11（2.4G）"),
            (0xA8A4, 0x2255, "蝰蛇 K-Snake X11（有线）")],
    "jlrcsp": [(0x3654, 0x6901, "DARKRIM SHADOW 耳机")],
}


def _fallback(vid: int, pid: int, protocol: str) -> tuple[int, int, dict, str] | None:
    for cand_vid, cand_pid, label in FALLBACK_DEVICES.get(protocol, []):
        if cand_vid == vid and cand_pid == pid:
            continue
        candidates = _candidates(cand_vid, cand_pid)
        if not candidates:
            continue
        dev = _pick_device(candidates, protocol)
        if dev is not None:
            return cand_vid, cand_pid, dev, label
    return None


# ---------------------------------------------------------------- 读数稳定
# 鼠标上报的是电压估算法，充电/移动/刚唤醒时会来回跳 3~5 个百分点。
# 显示层加一级迟滞：±1 以内不动，更大的变化要连续两次一致才采纳；充电时直接跟随。
_SMOOTH: dict[str, dict] = {}


def stabilize(token: str, percent: int | None, charging: bool = False) -> int | None:
    if percent is None:
        return None
    state = _SMOOTH.get(token)
    if charging or state is None:
        _SMOOTH[token] = {"shown": percent, "cand": None, "count": 0}
        return percent
    shown = state["shown"]
    if abs(percent - shown) <= 1:
        state["cand"] = None
        state["count"] = 0
        return shown
    if state["cand"] is not None and abs(percent - state["cand"]) <= 1:
        state["count"] += 1
    else:
        state["cand"] = percent
        state["count"] = 1
    if state["count"] >= 2:
        state["shown"] = percent
        state["cand"] = None
        state["count"] = 0
        return percent
    return shown


# ---------------------------------------------------------------- 兜底链
def _standard_battery(dev: dict, debug: bool) -> dict | None:
    for report_type, length in ((hidkit.HidP_Feature, dev.get("feat_len") or 0),
                                (hidkit.HidP_Input, dev.get("in_len") or 0)):
        if length <= 0:
            continue
        caps = hidkit.value_caps(dev["path"], report_type)
        target = None
        for cap in caps:
            if cap["usage_page"] != hidkit.USAGE_PAGE_GENERIC_DEVICE_CONTROLS:
                continue
            if cap["is_range"]:
                if cap["usage_min"] <= hidkit.USAGE_BATTERY_STRENGTH <= cap["usage_max"]:
                    target = cap
                    break
            elif cap["usage"] == hidkit.USAGE_BATTERY_STRENGTH:
                target = cap
                break
        if not target:
            continue
        if report_type == hidkit.HidP_Feature:
            value = hidkit.get_usage_value(
                dev["path"], report_type, target["report_id"],
                hidkit.USAGE_PAGE_GENERIC_DEVICE_CONTROLS,
                hidkit.USAGE_BATTERY_STRENGTH, length)
        else:
            raw = _read_one_input(dev["path"], length, 0.8)
            if not raw:
                continue
            value = hidkit.usage_value_from_report(
                dev["path"], report_type, target["report_id"],
                hidkit.USAGE_PAGE_GENERIC_DEVICE_CONTROLS,
                hidkit.USAGE_BATTERY_STRENGTH, raw)
        if value is not None and 0 <= value <= 100:
            if debug:
                print(f"[standard] {dev['product']} usage 0x0006/0x0020 = {value}")
            return {"percent": int(value), "status": "ok",
                    "detail": "标准 HID 电量字段 0x0006/0x0020"}
    return None


def _read_one_input(path: str, length: int, timeout: float) -> bytes | None:
    try:
        with hidkit.HidHandle(path, hidkit.GENERIC_READ, True) as reader:
            return reader.read(length, timeout)
    except OSError:
        return None


VENDOR_TABLE = {
    0x3367: {"brand": "Endgame", "request": None, "value_index": None},
    0x3057: {"brand": "VAXEE", "request": None, "value_index": None},
    0x1915: {"brand": "Nordic", "request": protocols.MOUSE_REQUEST, "value_index": 7},
}


def _vendor_probe(dev: dict, debug: bool) -> dict | None:
    entry = VENDOR_TABLE.get(dev["vid"])
    if not entry or not entry.get("request"):
        if entry and debug:
            print(f"[vendor] {entry['brand']} 已识别，但协议未收录，需手动标定")
        return None
    out_len = max(dev["out_len"], len(entry["request"]))
    req = bytearray(out_len)
    req[:len(entry["request"])] = entry["request"]
    try:
        reader = hidkit.HidHandle(dev["path"], hidkit.GENERIC_READ, True)
    except OSError:
        return None
    try:
        try:
            writer = hidkit.HidHandle(dev["path"], hidkit.GENERIC_WRITE, True)
        except OSError:
            return None
        try:
            writer.write(bytes(req), 0.6)
        finally:
            writer.close()
        deadline = time.monotonic() + 1.2
        while time.monotonic() < deadline:
            buf = reader.read(dev["in_len"], 0.3)
            if buf and len(buf) > entry["value_index"] and buf[1] == 0x72 and buf[5] == 0x07:
                value = buf[entry["value_index"]]
                if 0 <= value <= 100:
                    return {"percent": int(value), "status": "ok",
                            "detail": f"{entry['brand']} 厂商协议"}
    finally:
        reader.close()
    return None


def _hidpp_io(path: str, request: list[int], in_len: int, timeout: float = 0.9) -> bytes | None:
    payload = bytearray(max(20, len(request)))
    payload[:len(request)] = request
    try:
        reader = hidkit.HidHandle(path, hidkit.GENERIC_READ, True)
    except OSError:
        return None
    try:
        try:
            writer = hidkit.HidHandle(path, hidkit.GENERIC_WRITE, True)
        except OSError:
            return None
        try:
            writer.write(bytes(payload), 0.6)
        finally:
            writer.close()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            buf = reader.read(in_len, 0.3)
            if buf and buf[0] in (0x10, 0x11):
                return buf
    finally:
        reader.close()
    return None


def _hidpp_feature(path: str, feature: int, in_len: int) -> int | None:
    reply = _hidpp_io(path, [0x11, 0xFF, 0x00, 0x00,
                             (feature >> 8) & 0xFF, feature & 0xFF], in_len)
    if not reply or len(reply) < 5 or reply[3] & 0x80:
        return None
    return reply[4]


def _hidpp_probe(dev: dict, debug: bool) -> dict | None:
    if dev["vid"] != 0x046D:
        return None
    best = dev
    if dev["usage_page"] not in (0xFF00, 0xFF01) or dev["out_len"] < 20:
        for cand in _candidates(dev["vid"], dev["pid"]):
            if cand["usage_page"] in (0xFF00, 0xFF01) and cand["out_len"] >= 7:
                if cand["out_len"] >= 7 and cand["in_len"] >= 7:
                    best = cand
                    break
    in_len = best["in_len"] or 20
    for feature, label in ((0x1000, "0x1000 统一电量"), (0x1004, "0x1004 统一电池"),
                           (0x1001, "0x1001 电压")):
        index = _hidpp_feature(best["path"], feature, in_len)
        if index is None:
            continue
        reply = _hidpp_io(best["path"], [0x11, 0xFF, index, 0x00], in_len)
        if not reply or len(reply) < 7 or reply[3] & 0x80:
            continue
        # 各机型返回布局不同，这里取 4..7 里第一个合法的 0~100 值
        for pos in (4, 5, 6, 7):
            if pos >= len(reply):
                break
            value = reply[pos]
            if 0 < value <= 100:
                if debug:
                    print(f"[hidpp] {label} index={index} byte[{pos}]={value} raw={reply.hex(' ')}")
                return {"percent": int(value), "status": "ok",
                        "detail": f"罗技 HID++ 2.0（{label}，启发式取值）"}
    return None


def _listen_input(dev: dict, timeout: float, debug: bool) -> bytes | None:
    length = dev["in_len"] or 0
    if length <= 0 or dev["usage_page"] == 1:
        return None
    raw = _read_one_input(dev["path"], length, timeout)
    if raw and debug:
        print(f"[input] {dev['product']} <- {hidkit.hex_bytes(raw[:16])}")
    return raw


def _apply_calibration(dev: dict, cal: dict, debug: bool) -> dict | None:
    kind = str(cal.get("report", "feature")).lower()
    report_id = int(cal.get("report_id", 0)) & 0xFF
    index = int(cal.get("byte_index", 0))
    scale = float(cal.get("scale", 1.0) or 1.0)
    offset = float(cal.get("offset", 0) or 0)
    raw_bytes = None
    try:
        if kind == "feature":
            length = dev["feat_len"] or 0
            if length <= 0:
                return None
            with hidkit.HidHandle(dev["path"], 0, False) as handle:
                raw_bytes = handle.get_feature(report_id, length)
        elif kind == "output":
            request = bytes.fromhex(str(cal.get("request", "")))
            if not request:
                return None
            out_len = max(dev["out_len"], len(request))
            payload = bytearray(out_len)
            payload[:len(request)] = request
            reader = hidkit.HidHandle(dev["path"], hidkit.GENERIC_READ, True)
            try:
                with hidkit.HidHandle(dev["path"], hidkit.GENERIC_WRITE, True) as writer:
                    writer.write(bytes(payload), 0.6)
                raw_bytes = reader.read(dev["in_len"], 1.0)
            finally:
                reader.close()
        else:  # input
            raw_bytes = _read_one_input(dev["path"], dev["in_len"], 1.0)
    except OSError:
        return None
    if not raw_bytes or len(raw_bytes) <= index:
        return None
    value = raw_bytes[index] * scale + offset
    percent = int(round(value))
    if 0 <= percent <= 100:
        if debug:
            print(f"[calib] raw[{index}]=0x{raw_bytes[index]:02X} -> {percent}%")
        return {"percent": percent, "status": "ok", "detail": "手动标定（config.json）"}
    return None


def generic_battery(dev: dict, calibration: dict, debug: bool = False) -> dict:
    for probe in (_standard_battery, _vendor_probe, _hidpp_probe):
        result = probe(dev, debug)
        if result:
            return result
    _listen_input(dev, 1.0, debug)
    cal = calibration.get(settings.vidpid_key(dev["vid"], dev["pid"]))
    if cal:
        result = _apply_calibration(dev, cal, debug)
        if result:
            return result
        return {"percent": None, "status": "unsupported",
                "detail": "手动标定存在但未取到有效字节，检查 config.json"}
    return {"percent": None, "status": "unsupported",
            "detail": "已找到设备，但没有可用的电量协议（可在调试版里手动标定）"}


# ---------------------------------------------------------------- 单槽读取
def _read_slot(key: str, cfg: dict, debug: bool) -> Reading:
    spec = cfg["devices"][key]
    name = spec.get("name") or key
    try:
        vid = settings.parse_hex(spec.get("vid"))
        pid = settings.parse_hex(spec.get("pid"))
    except (TypeError, ValueError):
        return Reading(key=key, name=name, status="error", detail="config.json 里的 VID/PID 不合法",
                       ts=time.time())
    protocol = str(spec.get("protocol", "auto")).lower()
    candidates = _candidates(vid, pid)
    auto_note = ""
    if not candidates:
        picked = _fallback(vid, pid, protocol)
        if picked:
            vid, pid, dev, label = picked
            auto_note = f"自动识别为 {label}（{vid:04X}:{pid:04X}）"
            if name == settings.DEFAULT_CONFIG["devices"].get(key, {}).get("name"):
                name = label
        else:
            return Reading(key=key, name=name, status="absent",
                           detail=f"未检测到 {vid:04X}:{pid:04X} 接收器（插好或换设备后改 config.json）",
                           ts=time.time())
    else:
        dev = _pick_device(candidates, protocol)
    if dev is None:
        read_only = next((d for d in candidates if not d.get("error")), None)
        note = "接收器只暴露只读接口（没有输出端点），无法发送查询指令"
        if read_only:
            note += f"：usage {read_only['usage_page']:#06x}/{read_only['usage']:#06x}"
        return Reading(key=key, name=name, status="error", detail=note, ts=time.time())

    if debug:
        print(f"[{key}] 选中 {vid:04X}:{pid:04X} usage {dev['usage_page']:#06x}/"
              f"{dev['usage']:#06x} in={dev['in_len']} out={dev['out_len']} "
              f"feat={dev['feat_len']} {dev['product']!r}")

    if protocol == "nordic":
        result = protocols.probe_mouse(dev, debug=debug)
        source = "Nordic 0xFF05 / report 0x08"
    elif protocol == "jlrcsp":
        result = protocols.probe_headset(dev, debug=debug)
        source = "JL_RCSP TLV 0x01"
    elif protocol == "yjx":
        result = protocols.probe_yjx(dev, debug=debug)
        source = "YJX 0xFF01 / report 0x00"
    else:
        result = generic_battery(dev, cfg.get("calibration", {}), debug)
        source = result.get("detail", "兜底协议")

    percent = result.get("percent")
    if percent is not None and not 0 <= percent <= 100:
        percent = None
    if percent is not None and result.get("status") == "ok":
        charging = bool((result.get("extra") or {}).get("charging"))
        token = f"{key}:{vid:04X}:{pid:04X}"
        stable = stabilize(token, percent, charging)
        if debug and stable != percent:
            print(f"[smooth] {token} raw={percent} -> {stable}")
        percent = stable
    source = source if result.get("status") == "ok" else ""
    detail = result.get("detail", "")
    if auto_note:
        source = f"{auto_note} · {source}" if source else auto_note
        detail = f"{auto_note}；{detail}" if detail else auto_note
    return Reading(
        key=key, name=name, percent=percent,
        status=result.get("status", "unknown"),
        source=source,
        detail=detail,
        ts=time.time(), extra=result.get("extra", {}) or {},
    )


def read_all(cfg: dict, debug: bool = False) -> list[Reading]:
    return [_read_slot(key, cfg, debug) for key in settings.device_keys(cfg)]


def scan_all(config: dict, debug: bool = False) -> list[tuple[dict, dict]]:
    """调试用：对每个接口跑一次兜底链，返回 (dev, result)。"""
    out = []
    for dev in hidkit.enumerate_hid():
        if dev.get("error") or dev["out_len"] <= 0:
            continue
        result = generic_battery(dev, config.get("calibration", {}), debug)
        out.append((dev, result))
    return out
