"""颜色与百分比分档（面板和托盘图标共用）。"""

GREEN = (0x2F, 0xA3, 0x6B)
YELLOW = (0xD9, 0xA2, 0x1B)
RED = (0xD9, 0x53, 0x4F)
GRAY = (0x9A, 0xA0, 0xA6)

GREEN_HEX = "#2FA36B"
YELLOW_HEX = "#D9A21B"
RED_HEX = "#D9534F"
GRAY_HEX = "#9AA0A6"
TRACK_HEX = "#E7EAEE"
CARD_BG = "#FFFFFF"
PANEL_BG = "#F5F6F8"
TEXT_HEX = "#202124"
SUB_HEX = "#5F6368"


def level(percent: int | None) -> str:
    if percent is None:
        return "unknown"
    if percent >= 60:
        return "high"
    if percent >= 30:
        return "mid"
    return "low"


def rgb(percent: int | None) -> tuple[int, int, int]:
    return {"high": GREEN, "mid": YELLOW, "low": RED}.get(level(percent), GRAY)


def hex_color(percent: int | None) -> str:
    return {"high": GREEN_HEX, "mid": YELLOW_HEX, "low": RED_HEX}.get(level(percent), GRAY_HEX)
