"""不依赖真实硬件的自检：CRC、帧解析、两条协议路径、图标绘制、快捷方式。

用假的 HidHandle 回放已抓到的报文，验证组帧/校验/取字节的逻辑；
真实设备不在时，这是唯一能证明协议代码没写错的办法。
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

import autostart
import hidkit
import palette
import protocols
import settings
import tray


class FakeHandle:
    """按 path 回放预先排好的报文，记录写出的内容。"""

    replies: dict[str, list[bytes]] = {}
    writes: dict[str, list[bytes]] = {}

    def __init__(self, path: str, access: int, overlapped: bool = True):
        self.path = path
        self.access = access
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self.closed = True

    def write(self, data: bytes, timeout: float = 1.0) -> bool:
        FakeHandle.writes.setdefault(self.path, []).append(bytes(data))
        return True

    def read(self, length: int, timeout: float = 1.0) -> bytes | None:
        queue = FakeHandle.replies.get(self.path)
        if queue:
            return queue.pop(0)
        time.sleep(min(0.02, timeout))
        return None

    def get_feature(self, report_id: int, length: int) -> bytes | None:
        return None


def check(name: str, ok: bool, extra: str = "") -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  {extra}" if extra else ""))
    return ok


def test_crc() -> bool:
    ok = protocols.crc16_ccitt_false(b"123456789") == 0x29B1
    return check("CRC16-CCITT-FALSE 标准向量", ok,
                 f"got 0x{protocols.crc16_ccitt_false(b'123456789'):04X}")


def test_roundtrip() -> bool:
    payload = protocols.jl_tlv(protocols.TLV_BATTERY, b"\x40")
    frame = protocols.jl_build_frame(0x03, payload, 65)
    parsed = protocols.jl_parse_frame(frame)
    ok = (parsed is not None and parsed["crc_ok"] and parsed["len"] == len(payload)
          and parsed["tlvs"].get(protocols.TLV_BATTERY) == b"\x40")
    bad = bytearray(frame)
    bad[2] ^= 0xFF  # 改 seq（在 CRC 覆盖范围内）
    corrupted = protocols.jl_parse_frame(bytes(bad))
    ok = ok and corrupted is not None and not corrupted["crc_ok"]
    return check("JL 帧组帧/解析/CRC 反例", ok)


def test_mouse_protocol() -> bool:
    dev = {"path": "fake://mouse", "vid": protocols.MOUSE_VID, "pid": protocols.MOUSE_PID,
           "in_len": 64, "out_len": 64, "feat_len": 0, "usage_page": 0xFF05}
    reply = bytes([0x08, 0x72, 0x00, 0x00, 0x00, 0x07, 0x00, 78]) + bytes(56)
    FakeHandle.replies = {"fake://mouse": [reply]}
    FakeHandle.writes = {}
    old = hidkit.HidHandle
    hidkit.HidHandle = FakeHandle
    try:
        result = protocols.probe_mouse(dev, timeout=1.0)
    finally:
        hidkit.HidHandle = old
    wrote = FakeHandle.writes.get("fake://mouse", [b""])[0]
    ok = (result["percent"] == 78 and result["status"] == "ok"
          and wrote[:8] == protocols.MOUSE_REQUEST and len(wrote) == 64)
    return check("鼠标协议：请求字节 + resp[7] 取电量", ok, str(result))


def test_headset_protocol() -> bool:
    dev = {"path": "fake://headset", "vid": protocols.HEADSET_VID,
           "pid": protocols.HEADSET_PID, "in_len": 65, "out_len": 65,
           "feat_len": 0, "usage_page": 0xFF01}
    reply = protocols.jl_build_frame(0x00, protocols.jl_tlv(protocols.TLV_BATTERY, b"\x40"),
                                     out_len=65, req_type=protocols.JL_TYPE_RSP)
    FakeHandle.replies = {"fake://headset": [reply]}
    FakeHandle.writes = {}
    old = hidkit.HidHandle
    hidkit.HidHandle = FakeHandle
    try:
        result = protocols.probe_headset(dev, timeout=0.8)
    finally:
        hidkit.HidHandle = old
    wrote = FakeHandle.writes.get("fake://headset", [b""])[0]
    parsed_req = protocols.jl_parse_frame(wrote)
    ok = (result["percent"] == 64 and parsed_req is not None
          and parsed_req["tlvs"].get(protocols.TLV_BATTERY) == b"")
    return check("耳机协议：TLV 0x01 查询 + 回复取电量", ok, str(result))


def test_yjx_protocol() -> bool:
    dev = {"path": "fake://yjx", "vid": 0xA8A5, "pid": 0x2255,
           "in_len": 65, "out_len": 65, "feat_len": 0, "usage_page": 0xFF01}
    reply = bytearray(65)
    reply[:11] = bytes([0x00, 0xAA, 0x30, 0xA5, 0x0B, 0x0A, 0x01, 0x01, 0x00, 0x5F, 0x00])
    FakeHandle.replies = {"fake://yjx": [bytes(reply)]}
    FakeHandle.writes = {}
    old = hidkit.HidHandle
    hidkit.HidHandle = FakeHandle
    try:
        result = protocols.probe_yjx(dev, timeout=0.8)
    finally:
        hidkit.HidHandle = old
    wrote = FakeHandle.writes.get("fake://yjx", [b""])[0]
    ok = (result["percent"] == 95 and result["status"] == "ok"
          and len(wrote) == 65 and wrote[0] == 0x00
          and wrote[1:1 + len(protocols.YJX_REQUEST)] == protocols.YJX_REQUEST
          and protocols.parse_yjx_response(bytes(reply))["percent"] == 95
          and protocols.parse_yjx_response(bytes([0xAA, 0x30, 0xA5, 0x0B, 0x00, 0x00,
                                                  0x00, 0x00, 0x40, 0x00]))["percent"] == 64)
    return check("蝰蛇 YJX 协议：Report ID 0x00 + resp[9] 取电量", ok, str(result))


def test_smoothing() -> bool:
    import battery
    battery._SMOOTH.clear()
    token = "test:1234"
    seq = [93, 95, 91, 90, 90]
    shown = [battery.stabilize(token, value) for value in seq]
    ok = shown == [93, 93, 93, 90, 90]
    charging_jump = battery.stabilize(token, 60, charging=True) == 60
    push_frame = protocols.parse_yjx_response(
        bytes([0xAA, 0xFA, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xD0, 0x5A]))
    ok = ok and charging_jump and push_frame is None
    battery._SMOOTH.clear()
    return check("读数迟滞 + 拒绝推送帧（AA FA 不当作电量）", ok, str(shown))


def test_device_list() -> bool:
    cfg = {"devices": {"mouse": {}, "headset": {}}}
    keys = settings.device_keys(cfg) == ["mouse", "headset"]
    new_key = settings.new_device_key(cfg) == "dev3"
    cfg["devices"]["dev3"] = {}
    next_key = settings.new_device_key(cfg) == "dev4"
    guess = (settings.guess_protocol(0xA8A5, 0x2255) == "yjx"
             and settings.guess_protocol(0x373B, 0x1216) == "nordic"
             and settings.guess_protocol(0x3654, 0x6901) == "jlrcsp"
             and settings.guess_protocol(0x1234, 0x0001) == "auto")
    return check("设备列表：顺序 / 新 key / 协议猜测", keys and new_key and next_key and guess)


def test_delete_stays_deleted() -> bool:
    """删掉 headset 后 load()/save() 不能再把默认设备并回来。"""
    only_mouse = {"devices": {"mouse": {"name": "蝰蛇 X11 鼠标"}}, "interval_sec": 60}
    merged = settings._merge(settings.DEFAULT_CONFIG, only_mouse)
    gone = "headset" not in merged["devices"] and "mouse" in merged["devices"]
    custom = {"devices": {"mouse": {}, "dev3": {"name": "备用鼠标", "protocol": "nordic"}}}
    merged2 = settings._merge(settings.DEFAULT_CONFIG, custom)
    kept = list(merged2["devices"]) == ["mouse", "dev3"]
    kept_name = merged2["devices"]["dev3"]["name"] == "备用鼠标"
    fresh = settings._merge(settings.DEFAULT_CONFIG, {})
    default_two = list(fresh["devices"]) == ["mouse", "headset"]
    return check("删除设备后不会被默认配置复活", gone and kept and kept_name and default_two)


def test_icon() -> bool:
    tray.set_dpi_aware()
    size = user32_size()
    icon = tray.make_number_icon("87", palette.GREEN, size)
    ok = bool(icon)
    if icon:
        tray.user32.DestroyIcon(icon)
    return check(f"托盘图标绘制（{size}px）", ok)


def user32_size() -> int:
    size = tray.user32.GetSystemMetrics(49)
    return size if 16 <= size <= 64 else 32


def test_shortcut() -> bool:
    with tempfile.TemporaryDirectory() as tmp:
        lnk = Path(tmp) / "test.lnk"
        autostart.create_shortcut(lnk, target=autostart.pythonw_path(),
                                  arguments='"%s" --tray' % autostart.SCRIPT,
                                  workdir=str(autostart.BASE_DIR),
                                  description="selftest", icon=autostart.pythonw_path())
        info = autostart.read_shortcut(lnk)
        ok = (lnk.exists() and info["target"].lower() == autostart.pythonw_path().lower()
              and "--tray" in info["arguments"])
        return check("IShellLinkW 创建/读取 .lnk", ok, str(info))


def main() -> int:
    results = [test_crc(), test_roundtrip(), test_mouse_protocol(),
               test_headset_protocol(), test_yjx_protocol(), test_smoothing(),
               test_device_list(), test_delete_stays_deleted(), test_icon(), test_shortcut()]
    print(f"\n{sum(results)}/{len(results)} 通过")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

