"""生成桌面/启动快捷方式用的电池图标（零依赖，纯标准库）。

输出：assets/battery.ico，内含 16/20/24/32/40/48/64/128/256 多档，
每档都是 32bpp BMP（兼容性最好，不依赖 PNG 压缩的 ICO 支持）。
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ICON_PATH = BASE_DIR / "assets" / "battery.ico"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

TILE_TOP = (23, 23, 28)
TILE_BOTTOM = (8, 8, 10)
BODY = (242, 242, 245)
FILL = (52, 208, 88)
SUPERSAMPLE = 4


def _spans(x0, y0, x1, y1, r, scale, rows):
    """把圆角矩形的每一行 x 区间写进 rows（高分辨率坐标，已乘 scale）。"""
    xa, xb = x0 * scale, x1 * scale
    ya, yb = y0 * scale, y1 * scale
    rr = r * scale
    for y in range(int(ya), int(yb)):
        cy = y + 0.5
        if cy < ya + rr:
            dy = ya + rr - cy
            dx = rr - (max(0.0, rr * rr - dy * dy)) ** 0.5
        elif cy > yb - rr:
            dy = cy - (yb - rr)
            dx = rr - (max(0.0, rr * rr - dy * dy)) ** 0.5
        else:
            dx = 0.0
        rows[y] = (int(xa + dx), int(xb - dx))


def _paint(buf, width, rows, color_fn):
    for y, (xa, xb) in rows.items():
        if xb <= xa:
            continue
        color = color_fn(y) if callable(color_fn) else color_fn
        base = y * width * 4
        for x in range(xa, xb):
            i = base + x * 4
            buf[i] = color[0]
            buf[i + 1] = color[1]
            buf[i + 2] = color[2]
            buf[i + 3] = 255


def _render(size: int) -> bytearray:
    ss = SUPERSAMPLE
    big = size * ss
    buf = bytearray(big * big * 4)

    # 底板：圆角方块 + 轻微纵向渐变
    rows = {}
    _spans(0, 0, size, size, size * 0.22, ss, rows)
    top, bottom = TILE_TOP, TILE_BOTTOM
    _paint(buf, big, rows,
           lambda y: tuple(int(top[c] + (bottom[c] - top[c]) * (y / big)) for c in range(3)))

    # 电池外框
    bx0, bx1 = size * 0.18, size * 0.82
    by0, by1 = size * 0.34, size * 0.66
    stroke = max(1.0, size * 0.052)
    rows = {}
    _spans(bx0, by0, bx1, by1, size * 0.07, ss, rows)
    _paint(buf, big, rows, BODY)

    # 帽（正极）
    rows = {}
    _spans(bx1 + size * 0.006, size * 0.44, min(size * 0.90, bx1 + size * 0.052),
           size * 0.56, size * 0.02, ss, rows)
    _paint(buf, big, rows, BODY)

    # 内腔：擦回底板颜色
    rows = {}
    ix0, ix1 = bx0 + stroke, bx1 - stroke
    iy0, iy1 = by0 + stroke, by1 - stroke
    _spans(ix0, iy0, ix1, iy1, size * 0.035, ss, rows)
    _paint(buf, big, rows,
           lambda y: tuple(int(top[c] + (bottom[c] - top[c]) * (y / big)) for c in range(3)))

    # 电量条：从内腔左侧灌到 75%
    level = 0.75
    rows = {}
    fx0 = ix0 + size * 0.012
    fx1 = fx0 + (ix1 - ix0 - size * 0.024) * level
    _spans(fx0, iy0 + size * 0.012, fx1, iy1 - size * 0.012,
           max(1.0, (iy1 - iy0) * 0.18), ss, rows)
    _paint(buf, big, rows, FILL)

    # 4 倍面积平均降采样
    out = bytearray(size * size * 4)
    for y in range(size):
        for x in range(size):
            r = g = b = a = 0
            for sy in range(ss):
                row = ((y * ss + sy) * big + x * ss) * 4
                for sx in range(ss):
                    i = row + sx * 4
                    r += buf[i]
                    g += buf[i + 1]
                    b += buf[i + 2]
                    a += buf[i + 3]
            n = ss * ss
            o = (y * size + x) * 4
            out[o] = r // n
            out[o + 1] = g // n
            out[o + 2] = b // n
            out[o + 3] = a // n
    return out


def _bmp_entry(size: int, rgba: bytearray) -> bytes:
    xor = bytearray()
    for y in range(size - 1, -1, -1):
        for x in range(size):
            i = (y * size + x) * 4
            xor += bytes((rgba[i + 2], rgba[i + 1], rgba[i], rgba[i + 3]))
    stride = ((size + 31) // 32) * 4
    mask = bytearray(stride * size)
    for y in range(size - 1, -1, -1):
        base = (size - 1 - y) * stride
        for x in range(size):
            if rgba[(y * size + x) * 4 + 3] < 8:
                mask[base + (x // 8)] |= 0x80 >> (x % 8)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0,
                         len(xor) + len(mask), 0, 0, 0, 0)
    return header + bytes(xor) + bytes(mask)


def write_ico(path: Path = ICON_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    images = [(size, _bmp_entry(size, _render(size))) for size in SIZES]
    offset = 6 + 16 * len(images)
    entries = bytearray()
    payload = bytearray()
    for size, data in images:
        w = 0 if size >= 256 else size
        h = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(data), offset)
        payload += data
        offset += len(data)
    ico = struct.pack("<HHH", 0, 1, len(images)) + bytes(entries) + bytes(payload)
    path.write_bytes(ico)
    return path


def ensure_icon() -> Path:
    if ICON_PATH.exists() and ICON_PATH.stat().st_size > 1024:
        return ICON_PATH
    return write_ico()


def _save_png(size: int, rgba: bytearray, path: Path, bg=(245, 246, 249), zoom=1):
    w = h = size * zoom
    rows = []
    for y in range(h):
        row = bytearray()
        sy = y // zoom
        for x in range(w):
            sx = x // zoom
            i = (sy * size + sx) * 4
            a = rgba[i + 3] / 255
            row += bytes(int(bg[c] * (1 - a) + rgba[i + c] * a) for c in range(3))
        rows.append(row)

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(b"".join(b"\x00" + bytes(r) for r in rows), 6))
    png += chunk(b"IEND", b"")
    path.write_bytes(png)


if __name__ == "__main__":
    p = write_ico()
    print(p, p.stat().st_size)
    _save_png(256, _render(256), BASE_DIR / "preview-icon-256.png")
    _save_png(48, _render(48), BASE_DIR / "preview-icon-48.png", zoom=6)
    _save_png(32, _render(32), BASE_DIR / "preview-icon-32.png", zoom=8)
    _save_png(16, _render(16), BASE_DIR / "preview-icon-16.png", zoom=12)
