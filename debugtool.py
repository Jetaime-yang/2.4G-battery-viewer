"""完整调试版：枚举 / 转储 Feature / 探测 Report ID / 试发命令 / 手动标定。

用法举例：
  python debugtool.py                       # 交互菜单
  python debugtool.py list                  # 列出所有 HID 接口
  python debugtool.py dump 3654:6901        # 转储 Feature Report
  python debugtool.py probe 373B:1216       # 探测 Report ID
  python debugtool.py send 373B:1216 "08 7D 72 02 00 01 07 01"
  python debugtool.py watch 3654:6901 --seconds 5
  python debugtool.py watchall A8A5:2255 --seconds 10   # 陌生接收器抓包
  python debugtool.py calibrate 3654:6901   # 手动标定并存 config.json
  python debugtool.py scan                  # 对所有可写接口跑一遍兜底链
"""

from __future__ import annotations

import threading
import time

import battery
import hidkit
import settings


# ---------------------------------------------------------------- 基础
def parse_vidpid(text: str) -> tuple[int, int]:
    text = text.replace("0x", "").replace(" ", "")
    if ":" not in text:
        raise ValueError("格式应为 373B:1216")
    left, right = text.split(":", 1)
    return int(left, 16), int(right, 16)


def match(vid: int, pid: int) -> list[dict]:
    return [d for d in hidkit.enumerate_hid() if d["vid"] == vid and d["pid"] == pid]


def list_devices() -> list[dict]:
    devices = hidkit.enumerate_hid()
    print(f"共 {len(devices)} 个 HID 接口")
    print(f"{'#':>3}  {'VID:PID':<10} {'usage':<12} {'in':>4} {'out':>4} {'feat':>4}  产品")
    for index, dev in enumerate(devices):
        print(f"{index:>3}  {dev['vid']:04X}:{dev['pid']:04X}  "
              f"{dev['usage_page']:#06x}/{dev['usage']:#06x}  "
              f"{dev['in_len']:>4} {dev['out_len']:>4} {dev['feat_len']:>4}  "
              f"{dev['product'] or dev.get('error', '')}")
    return devices


def _pick(devices: list[dict]) -> dict | None:
    if not devices:
        print("没有匹配的设备。")
        return None
    if len(devices) == 1:
        return devices[0]
    print("匹配到多个接口：")
    for index, dev in enumerate(devices):
        print(f"  {index}) usage {dev['usage_page']:#06x}/{dev['usage']:#06x} "
              f"in={dev['in_len']} out={dev['out_len']} feat={dev['feat_len']} "
              f"{dev['product']}")
    try:
        choice = int(input("选择编号: ").strip())
    except (ValueError, EOFError):
        return None
    if 0 <= choice < len(devices):
        return devices[choice]
    return None


def _open(path: str, access: int, overlapped: bool) -> hidkit.HidHandle | None:
    try:
        return hidkit.HidHandle(path, access, overlapped)
    except OSError as exc:
        print(f"打开失败 ({access:#x}): {exc}")
        return None


# ---------------------------------------------------------------- 功能
def dump_feature(dev: dict, max_report: int = 0x20) -> None:
    length = dev["feat_len"]
    if length <= 0:
        print("这个接口没有 Feature Report（feat_len=0）。")
        return
    handle = _open(dev["path"], 0, False) or _open(dev["path"], hidkit.GENERIC_READ, False)
    if not handle:
        return
    try:
        print(f"FeatureReportByteLength = {length}，探测 report id 0x00~0x{max_report:02X}")
        for report_id in range(max_report + 1):
            data = handle.get_feature(report_id, length)
            if data and any(data[1:]):
                print(f"  id 0x{report_id:02X}: {hidkit.hex_bytes(data)}")
        print("（只打印非全零的回复；全零并不代表不支持，也可能是真实值全 0）")
    finally:
        handle.close()


def send_report(dev: dict, hex_text: str, listen: float = 1.0) -> None:
    try:
        data = bytes.fromhex(hex_text.replace(" ", ""))
    except ValueError:
        print("十六进制格式不对，例如：08 7D 72 02 00 01 07 01")
        return
    out_len = dev["out_len"] or len(data)
    payload = bytearray(max(out_len, len(data)))
    payload[:len(data)] = data
    writer = _open(dev["path"], hidkit.GENERIC_WRITE, True)
    if not writer:
        print("写句柄打不开（可能是系统独占集合，只能用 dwDesiredAccess=0 读属性）。")
        return
    try:
        writer.write(bytes(payload), 0.8)
        print(f"-> {hidkit.hex_bytes(bytes(payload))}")
    finally:
        writer.close()
    watch_input(dev, listen)


def watch_input(dev: dict, seconds: float = 2.0) -> None:
    if dev["in_len"] <= 0:
        print("这个接口没有输入报告。")
        return
    reader = _open(dev["path"], hidkit.GENERIC_READ, True)
    if not reader:
        return
    deadline = time.monotonic() + seconds
    print(f"监听输入报告 {seconds:.1f}s ...")
    try:
        while time.monotonic() < deadline:
            data = reader.read(dev["in_len"], min(0.3, max(0.01, deadline - time.monotonic())))
            if data:
                print(f"<- {hidkit.hex_bytes(data)}")
    finally:
        reader.close()


def watch_all(vid: int, pid: int, seconds: float = 10.0, examples: int = 6) -> None:
    """同时监听该 VID:PID 的所有输入接口，按接口汇总去重后的帧。

    用于陌生接收器抓包：让用户在这几秒里晃鼠标 / 滚轮 / 按键，
    再看厂商接口有没有跟着动的帧，方便定位电量字节。
    """
    devs = [d for d in match(vid, pid) if d["in_len"] > 0]
    if not devs:
        print("这个 VID:PID 没有可读的输入接口。")
        return
    print(f"{len(devs)} 个输入接口，监听 {seconds:.0f} 秒。")
    print("这段时间请晃鼠标、滚轮、左右键都按几下，完了把下面结果整段发我。")
    deadline = time.monotonic() + seconds
    results: dict[str, dict] = {}
    lock = threading.Lock()

    def worker(dev: dict) -> None:
        tag = f"{dev['usage_page']:#06x}/{dev['usage']:#06x}"
        try:
            reader = hidkit.HidHandle(dev["path"], hidkit.GENERIC_READ, True)
        except OSError as exc:
            with lock:
                results[tag] = {"error": str(exc), "frames": {}}
            return
        frames: dict[bytes, int] = {}
        total = 0
        try:
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                data = reader.read(dev["in_len"], min(0.2, left))
                if not data:
                    continue
                total += 1
                frames[data] = frames.get(data, 0) + 1
        finally:
            reader.close()
            with lock:
                results[tag] = {"error": "", "frames": frames, "total": total}

    threads = [threading.Thread(target=worker, args=(dev,), daemon=True) for dev in devs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=max(0.0, deadline - time.monotonic()) + 1.5)

    print()
    for tag in sorted(results):
        info = results[tag]
        if info.get("error"):
            print(f"[{tag}] 打不开: {info['error']}")
            continue
        frames = info["frames"]
        print(f"[{tag}] 共 {info.get('total', 0)} 帧，{len(frames)} 种不同帧")
        for data, count in sorted(frames.items(), key=lambda kv: -kv[1])[:examples]:
            print(f"    {hidkit.hex_bytes(data)}   x{count}")
        if len(frames) > examples:
            print(f"    …另有 {len(frames) - examples} 种")


def probe_report_ids(dev: dict, max_report: int = 0x10, wait: float = 0.3) -> None:
    """把 Report ID 逐个试一遍：发一帧空载荷，看谁有回复。"""
    if dev["out_len"] <= 0:
        print("这个接口没有输出端点，无法探测。")
        return
    print(f"逐个试 Report ID 0x00~0x{max_report:02X}（每次 {wait:.1f}s）")
    for report_id in range(max_report + 1):
        payload = bytearray(dev["out_len"])
        payload[0] = report_id
        writer = _open(dev["path"], hidkit.GENERIC_WRITE, True)
        if not writer:
            return
        try:
            writer.write(bytes(payload), 0.5)
        except OSError:
            continue
        finally:
            writer.close()
        reader = _open(dev["path"], hidkit.GENERIC_READ, True)
        if not reader:
            return
        try:
            data = reader.read(dev["in_len"], wait)
        finally:
            reader.close()
        if data:
            print(f"  id 0x{report_id:02X} <- {hidkit.hex_bytes(data)}")


def calibrate(dev: dict) -> None:
    key = settings.vidpid_key(dev["vid"], dev["pid"])
    print(f"标定 {key} / usage {dev['usage_page']:#06x}/{dev['usage']:#06x}")
    print("  f=Feature Report, o=发命令后读输入, i=直接读输入")
    kind = input("报告类型 [f/o/i] (默认 i): ").strip().lower() or "i"
    kind = {"f": "feature", "o": "output", "i": "input"}.get(kind, "input")
    report_id = input("Report ID（十六进制，默认 00）: ").strip() or "00"
    try:
        report_id = int(report_id, 16)
    except ValueError:
        report_id = 0
    index = input("电量字节下标（从 0 开始，默认 7）: ").strip() or "7"
    scale = input("倍率（默认 1）: ").strip() or "1"
    offset = input("偏移（默认 0）: ").strip() or "0"
    request = ""
    if kind == "output":
        request = input("要发送的十六进制命令: ").strip()
    entry = {
        "report": kind,
        "report_id": report_id,
        "byte_index": int(index),
        "scale": float(scale),
        "offset": float(offset),
    }
    if request:
        entry["request"] = request.replace(" ", "")
    cfg = settings.load()
    cfg.setdefault("calibration", {})[key] = entry
    settings.save(cfg)
    print(f"已写入 config.json：calibration[{key}] = {entry}")

    result = battery._apply_calibration(dev, entry, debug=True)
    print(f"试读结果：{result}")


def scan() -> None:
    cfg = settings.load()
    for dev, result in battery.scan_all(cfg, debug=True):
        flag = "OK " if result.get("percent") is not None else "   "
        print(f"{flag}{dev['vid']:04X}:{dev['pid']:04X} "
              f"{dev['usage_page']:#06x}/{dev['usage']:#06x} "
              f"{dev['product']!r} -> {result}")


# ---------------------------------------------------------------- 菜单
def interactive(devices: list[dict]) -> None:
    print("\n完整调试版：1 列接口 / 2 转储 Feature / 3 探测 Report ID / "
          "4 试发命令 / 5 监听输入 / 6 手动标定 / 7 兜底扫描 / 0 退出")
    while True:
        try:
            choice = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if choice in ("0", "q", ""):
            return
        if choice == "1":
            devices = list_devices()
            continue
        if choice == "7":
            scan()
            continue
        text = input("VID:PID（如 373B:1216）: ").strip()
        try:
            vid, pid = parse_vidpid(text)
        except ValueError as exc:
            print(exc)
            continue
        picked = _pick(match(vid, pid))
        if not picked:
            continue
        if choice == "2":
            dump_feature(picked)
        elif choice == "3":
            probe_report_ids(picked)
        elif choice == "4":
            hex_text = input("十六进制: ").strip()
            send_report(picked, hex_text)
        elif choice == "5":
            watch_input(picked, 3.0)
        elif choice == "6":
            calibrate(picked)
        else:
            print("未知选项")


def main(argv: list[str] | None = None, debug: bool = False) -> int:
    argv = list(argv or [])
    if not argv:
        interactive(list_devices())
        return 0
    command = argv[0].lower()
    if command == "list":
        list_devices()
        return 0
    if command == "scan":
        scan()
        return 0
    if command in ("dump", "feat"):
        devices = match(*parse_vidpid(argv[1]))
        picked = _pick(devices)
        if picked:
            dump_feature(picked)
        return 0
    if command in ("probe", "ids"):
        picked = _pick(match(*parse_vidpid(argv[1])))
        if picked:
            probe_report_ids(picked)
        return 0
    if command == "send":
        picked = _pick(match(*parse_vidpid(argv[1])))
        if picked:
            send_report(picked, argv[2] if len(argv) > 2 else "")
        return 0
    if command in ("watch", "listen"):
        seconds = 3.0
        if "--seconds" in argv:
            seconds = float(argv[argv.index("--seconds") + 1])
        picked = _pick(match(*parse_vidpid(argv[1])))
        if picked:
            watch_input(picked, seconds)
        return 0
    if command in ("watchall", "capture"):
        seconds = 10.0
        if "--seconds" in argv:
            seconds = float(argv[argv.index("--seconds") + 1])
        watch_all(*parse_vidpid(argv[1]), seconds=seconds)
        return 0
    if command == "calibrate":
        picked = _pick(match(*parse_vidpid(argv[1])))
        if picked:
            calibrate(picked)
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv[1:]))
