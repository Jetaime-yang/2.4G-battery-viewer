"""三套已验证协议的组帧 / 解析 / 读取。

1) ATK/VXE 鼠标（Nordic 方案）：usage page 0xFF05，Report ID 0x08，
   请求 08 7D 72 02 00 01 07 01，回复 resp[1]==0x72 && resp[5]==0x07，
   电量在 resp[7]。
2) DARKRIM SHADOW 耳机（杰理 JL_RCSP）：65 字节报文，首字节 0x00（无 Report ID），
   帧 00 FE seq type 00 sub frag more len_LE16 payload CRC_BE16，
   CRC16-CCITT-FALSE 覆盖帧[1 : 10+len]，大端写入帧[10+len]/帧[11+len]。
3) YJX 组合接收器（蝰蛇 K-Snake X11 等，2.4G 有线同 ID 区别 VID）：
   usage page 0xFF01/usage 0x10，65 字节，Report ID 0x00，
   请求 55 30 A5 0B 2E 01 01，回复 00 AA 30 A5 0B ..，电量在 resp[9]、
   充电标志在 resp[10]。
"""

from __future__ import annotations

import time

import hidkit

MOUSE_VID = 0x373B
MOUSE_PID = 0x1216
MOUSE_USAGE_PAGE = 0xFF05
MOUSE_REQUEST = bytes([0x08, 0x7D, 0x72, 0x02, 0x00, 0x01, 0x07, 0x01])

HEADSET_VID = 0x3654
HEADSET_PID = 0x6901

# YJX（蝰蛇 / K-Snake 等）组合接收器；有线模式下 VID 会变成 A8A4
YJX_VIDS = (0xA8A5, 0xA8A4)
YJX_PID = 0x2255
YJX_USAGE_PAGE = 0xFF01
YJX_REQUEST = bytes([0x55, 0x30, 0xA5, 0x0B, 0x2E, 0x01, 0x01])

JL_REPORT_ID = 0x00
JL_START = 0xFE
JL_TYPE_REQ = 0x10
JL_TYPE_RSP = 0x11

TLV_BATTERY = 0x01
TLV_NAME = 0x02
TLV_EQ = 0x03
TLV_FW_DONGLE = 0x04
TLV_FW_HEADPHONE = 0x05
TLV_STATUS = 0x06
TLV_ADDRESS = 0x0B


# ------------------------------------------------------------------ CRC
def _make_crc_table() -> list[int]:
    table = []
    for i in range(256):
        crc = i << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
        table.append(crc)
    return table


_CRC_TABLE = _make_crc_table()


def crc16_ccitt_false(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc = ((crc << 8) & 0xFFFF) ^ _CRC_TABLE[((crc >> 8) ^ byte) & 0xFF]
    return crc


# ------------------------------------------------------------------ JL_RCSP
def jl_build_frame(seq: int, payload: bytes = b"", out_len: int = 65,
                   req_type: int = JL_TYPE_REQ, sub: int = 0x02,
                   frag: int = 0, more: int = 0) -> bytes:
    payload = bytes(payload)
    ln = len(payload)
    frame = bytearray(max(out_len, 12 + ln))
    frame[0] = JL_REPORT_ID
    frame[1] = JL_START
    frame[2] = seq & 0xFF
    frame[3] = req_type
    frame[4] = 0x00
    frame[5] = sub
    frame[6] = frag
    frame[7] = more
    frame[8] = ln & 0xFF
    frame[9] = (ln >> 8) & 0xFF
    frame[10:10 + ln] = payload
    crc = crc16_ccitt_false(bytes(frame[1:10 + ln]))
    frame[10 + ln] = (crc >> 8) & 0xFF
    frame[11 + ln] = crc & 0xFF
    return bytes(frame)


def jl_parse_frame(buf: bytes) -> dict | None:
    if len(buf) < 12 or buf[0] != JL_REPORT_ID or buf[1] != JL_START:
        return None
    ln = buf[8] | (buf[9] << 8)
    if ln > len(buf) - 12:
        return None
    crc_at = 10 + ln
    crc_calc = crc16_ccitt_false(bytes(buf[1:crc_at]))
    crc_frame = (buf[crc_at] << 8) | buf[crc_at + 1]
    return {
        "seq": buf[2],
        "type": buf[3],
        "sub": buf[5],
        "frag": buf[6],
        "more": buf[7],
        "len": ln,
        "payload": bytes(buf[10:crc_at]),
        "tlvs": parse_tlv(bytes(buf[10:crc_at])),
        "crc_ok": crc_calc == crc_frame,
    }


def parse_tlv(payload: bytes) -> dict[int, bytes]:
    """TLV = 类型(1B) + 长度(1B) + 值(nB)。长度超出范围就停。"""
    out: dict[int, bytes] = {}
    i = 0
    while i + 1 < len(payload):
        tag = payload[i]
        length = payload[i + 1]
        value = payload[i + 2:i + 2 + length]
        if len(value) < length:
            break
        out.setdefault(tag, value)
        i += 2 + length
    return out


def jl_tlv(tag: int, value: bytes = b"") -> bytes:
    return bytes([tag & 0xFF, len(value) & 0xFF]) + bytes(value)


# ------------------------------------------------------------------ 鼠标
def probe_mouse(dev: dict, timeout: float = 1.5, debug: bool = False) -> dict:
    out_len = max(dev.get("out_len") or 0, len(MOUSE_REQUEST))
    in_len = dev.get("in_len") or 64
    path = dev["path"]

    req = bytearray(out_len)
    req[:len(MOUSE_REQUEST)] = MOUSE_REQUEST

    # 先开读句柄再发请求：反过来的话设备回答得比 CreateFile 还快，回复就丢了
    try:
        reader = hidkit.HidHandle(path, hidkit.GENERIC_READ, True)
    except OSError as exc:
        return {"percent": None, "status": "error", "raw": None,
                "detail": f"读句柄打开失败：{exc}"}
    try:
        try:
            writer = hidkit.HidHandle(path, hidkit.GENERIC_WRITE, True)
        except OSError as exc:
            return {"percent": None, "status": "error", "raw": None,
                    "detail": f"写请求失败：{exc}"}
        try:
            writer.write(bytes(req), timeout=0.8)
        finally:
            writer.close()

        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            buf = reader.read(in_len, timeout=min(0.35, left))
            if not buf:
                continue
            if debug:
                print(f"[mouse] <- {hidkit.hex_bytes(buf[:16])}")
            if len(buf) >= 8 and buf[1] == 0x72 and buf[5] == 0x07:
                percent = buf[7]
                if percent > 100:
                    return {"percent": None, "status": "error", "raw": buf,
                            "detail": f"电量字节异常：{percent}"}
                return {"percent": percent, "status": "ok", "raw": buf,
                        "detail": "Nordic 0xFF05 / report 0x08"}
    finally:
        reader.close()

    return {"percent": None, "status": "asleep", "raw": None,
            "detail": "接收器无回复，鼠标可能已休眠（动一下鼠标）"}


# ------------------------------------------------------------------ 耳机
def probe_headset(dev: dict, timeout: float = 1.0, debug: bool = False) -> dict:
    """先按 TLV(类型+长度+值) 发 01 00；无回复再试 01；最后试空载荷。

    '把 TLV 长度置 0' 有两种可能写法，这里都覆盖，谁先得到合法帧就用谁。
    """
    out_len = max(dev.get("out_len") or 0, 65)
    in_len = dev.get("in_len") or 65
    path = dev["path"]
    seq = 0x00
    variants = [
        (jl_tlv(TLV_BATTERY, b""), "TLV 01 len=0"),
        (bytes([TLV_BATTERY]), "裸 0x01 / 帧长 1"),
        (b"", "空载荷"),
    ]
    last_error = ""
    try:
        reader = hidkit.HidHandle(path, hidkit.GENERIC_READ, True)
    except OSError as exc:
        return {"percent": None, "status": "error", "raw": None,
                "detail": f"读句柄打开失败：{exc}"}
    try:
        for payload, label in variants:
            frame = jl_build_frame(seq, payload, out_len)
            try:
                writer = hidkit.HidHandle(path, hidkit.GENERIC_WRITE, True)
            except OSError as exc:
                return {"percent": None, "status": "error", "raw": None,
                        "detail": f"发帧失败：{exc}"}
            try:
                writer.write(frame, timeout=0.6)
            finally:
                writer.close()
            if debug:
                print(f"[headset] -> {hidkit.hex_bytes(frame[:16])}  ({label})")
            deadline = time.monotonic() + timeout
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                buf = reader.read(in_len, timeout=min(0.3, left))
                if not buf:
                    continue
                parsed = jl_parse_frame(buf)
                if debug:
                    print(f"[headset] <- {hidkit.hex_bytes(buf[:20])}")
                if not parsed or not parsed["crc_ok"]:
                    continue
                if parsed["type"] not in (JL_TYPE_RSP, JL_TYPE_REQ):
                    continue
                battery = parsed["tlvs"].get(TLV_BATTERY)
                if battery:
                    value = battery[0]
                    if value <= 100:
                        extra = {
                            "name": parsed["tlvs"].get(TLV_NAME, b"").decode(
                                "utf-8", "ignore"),
                            "fw_dongle": parsed["tlvs"].get(TLV_FW_DONGLE, b"").decode(
                                "utf-8", "ignore"),
                        }
                        return {"percent": value, "status": "ok", "raw": buf,
                                "detail": f"JL_RCSP {label}", "extra": extra}
            last_error = label
            seq = (seq + 1) & 0xFF
    finally:
        reader.close()

    return {"percent": None, "status": "offline", "raw": None,
            "detail": "dongle 无任何回复：耳机可能未开机 / 未连上"
                      + (f"（最后尝试：{last_error}）" if last_error else "")}


# ------------------------------------------------------------------ YJX 组合接收器
def parse_yjx_response(buf: bytes) -> dict | None:
    """回复形如 00 AA 30 A5 0B ..，电量在下标 9、充电标志在下标 10。

    必须校验回显的命令字 0x30：鼠标活动时 dongle 会顺带推 AA FA .. 这类
    DPI/回报率/在线状态帧，它们的第 8 字节不是电量，混进来就会读成乱七八糟的百分比。
    """
    payload = bytes(buf[1:]) if buf and buf[0] == 0x00 else bytes(buf or b"")
    if len(payload) < 10 or payload[0] != 0xAA:
        return None
    if payload[1] != 0x30 or payload[2] != 0xA5:
        return None
    if payload[8] > 100:
        return None
    return {"percent": payload[8], "charging": payload[9] != 0}


def probe_yjx(dev: dict, timeout: float = 1.2, debug: bool = False) -> dict:
    """蝰蛇 K-Snake X11 这类三模鼠标的 2.4G 接收器。

    网页驱动 https://x1a11.yjx2012.com 用的是同一套：65 字节、Report ID 0、
    命令 55 30 A5 0B 2E 01 01，回复里 resp[9] 电量、resp[10] 充电标志。
    """
    out_len = max(dev.get("out_len") or 0, 65)
    in_len = dev.get("in_len") or 65
    path = dev["path"]

    req = bytearray(out_len)
    req[0] = 0x00
    req[1:1 + len(YJX_REQUEST)] = YJX_REQUEST

    try:
        reader = hidkit.HidHandle(path, hidkit.GENERIC_READ, True)
    except OSError as exc:
        return {"percent": None, "status": "error", "raw": None,
                "detail": f"读句柄打开失败：{exc}"}
    try:
        try:
            writer = hidkit.HidHandle(path, hidkit.GENERIC_WRITE, True)
        except OSError:
            return {"percent": None, "status": "error", "raw": None,
                    "detail": "接收器没有可写的输出端点"}
        try:
            writer.write(bytes(req), timeout=0.8)
        finally:
            writer.close()
        if debug:
            print(f"[yjx] -> {hidkit.hex_bytes(bytes(req[:10]))}")

        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            buf = reader.read(in_len, timeout=min(0.3, left))
            if not buf:
                continue
            if debug:
                print(f"[yjx] <- {hidkit.hex_bytes(buf[:16])}")
            parsed = parse_yjx_response(buf)
            if not parsed:
                continue
            return {"percent": parsed["percent"], "status": "ok", "raw": buf,
                    "detail": "YJX 0xFF01 / report 0x00",
                    "extra": {"charging": parsed["charging"]}}
    finally:
        reader.close()

    return {"percent": None, "status": "asleep", "raw": None,
            "detail": "接收器无回复，鼠标可能已休眠或已关机（动一下鼠标）"}


def probe_headset_name(dev: dict, timeout: float = 0.8) -> str:
    out_len = max(dev.get("out_len") or 0, 65)
    in_len = dev.get("in_len") or 65
    path = dev["path"]
    frame = jl_build_frame(0x00, jl_tlv(TLV_NAME, b""), out_len)
    try:
        reader = hidkit.HidHandle(path, hidkit.GENERIC_READ, True)
    except OSError:
        return ""
    try:
        try:
            writer = hidkit.HidHandle(path, hidkit.GENERIC_WRITE, True)
        except OSError:
            return ""
        try:
            writer.write(frame, timeout=0.6)
        finally:
            writer.close()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            buf = reader.read(in_len, timeout=min(0.3, max(0.01, deadline - time.monotonic())))
            if not buf:
                continue
            parsed = jl_parse_frame(buf)
            if parsed and parsed["crc_ok"]:
                name = parsed["tlvs"].get(TLV_NAME)
                if name:
                    return name.decode("utf-8", "ignore")
    finally:
        reader.close()
    return ""
