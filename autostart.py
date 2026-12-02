"""开机自启（启动文件夹 .lnk）与桌面软连接。

* 用纯 ctypes 走 IShellLinkW + IPersistFile 创建快捷方式（vtable 下标按 PROMPT 给的）。
* 自启状态只读真实状态：.lnk 是否存在 + StartupApproved 里是否被任务管理器禁用。
  绝不在启动时替用户"纠正"。
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import winreg
from ctypes import POINTER, byref, sizeof, wintypes
from pathlib import Path

import appicon

BASE_DIR = Path(__file__).resolve().parent
SCRIPT = BASE_DIR / "my_devices.py"
SHORTCUT_NAME = "电量托盘.lnk"

ole32 = ctypes.WinDLL("ole32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CLSCTX_INPROC_SERVER = 1
COINIT_APARTMENTTHREADED = 2
STARTUP_APPROVED_KEY = (r"Software\Microsoft\Windows\CurrentVersion\Explorer"
                        r"\StartupApproved\StartupFolder")

CLSID_SHELLLINK = "{00021401-0000-0000-C000-000000000046}"
IID_ISHELLLINKW = "{000214F9-0000-0000-C000-000000000046}"
IID_IPERSISTFILE = "{0000010B-0000-0000-C000-000000000046}"
FOLDERID_DESKTOP = "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}"

HRESULT = ctypes.c_long


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid_from_text(text: str) -> GUID:
    # 最后一节里还有连字符，所以只 split 3 次，再把剩下的连字符去掉
    parts = text.strip("{}").split("-", 3)
    rest = parts[3].replace("-", "")
    data4 = (ctypes.c_ubyte * 8)(*[int(rest[i:i + 2], 16) for i in range(0, 16, 2)])
    return GUID(int(parts[0], 16), int(parts[1], 16), int(parts[2], 16), data4)


CLSID_SHELLLINK_GUID = _guid_from_text(CLSID_SHELLLINK)
IID_ISHELLLINKW_GUID = _guid_from_text(IID_ISHELLLINKW)
IID_IPERSISTFILE_GUID = _guid_from_text(IID_IPERSISTFILE)

ole32.CoCreateInstance.argtypes = [POINTER(GUID), ctypes.c_void_p, wintypes.DWORD,
                                   POINTER(GUID), POINTER(ctypes.c_void_p)]
ole32.CoCreateInstance.restype = HRESULT
ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
ole32.CoInitializeEx.restype = HRESULT
ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
ole32.CoTaskMemFree.restype = None

shell32.SHGetKnownFolderPath.argtypes = [POINTER(GUID), wintypes.DWORD,
                                         ctypes.c_void_p, POINTER(ctypes.c_wchar_p)]
shell32.SHGetKnownFolderPath.restype = HRESULT

SHCNE_UPDATEITEM = 0x00002000
SHCNF_PATHW = 0x0005
shell32.SHChangeNotify.argtypes = [wintypes.DWORD, wintypes.DWORD,
                                   ctypes.c_wchar_p, ctypes.c_void_p]
shell32.SHChangeNotify.restype = None


def notify_shell(path: Path) -> None:
    """让资源管理器尽快刷新这个 .lnk 的图标缓存。"""
    try:
        shell32.SHChangeNotify(SHCNE_UPDATEITEM, SHCNF_PATHW, str(path), None)
    except Exception:
        pass


def _call(ptr, index: int, restype, argtypes: list, *args):
    """按 vtable 下标调用 COM 方法。"""
    vtbl = ctypes.cast(ptr, POINTER(POINTER(ctypes.c_void_p))).contents
    address = vtbl[index]
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(address)(ptr, *args)


# ---------------------------------------------------------------- 快捷方式
def create_shortcut(lnk_path: Path, target: str, arguments: str = "",
                    workdir: str = "", description: str = "",
                    icon: str | None = None) -> None:
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    # RPC_E_CHANGED_MODE(0x80010106) 表示已有别的套间模型，照样能建
    ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)

    link = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(byref(CLSID_SHELLLINK_GUID), None, CLSCTX_INPROC_SERVER,
                                byref(IID_ISHELLLINKW_GUID), byref(link))
    if hr != 0 or not link:
        raise OSError(f"CoCreateInstance(ShellLink) 失败 hr=0x{hr & 0xFFFFFFFF:08X}")
    try:
        hr = _call(link, 20, HRESULT, [wintypes.LPCWSTR], target)          # SetPath
        if hr != 0:
            raise OSError(f"IShellLink::SetPath hr=0x{hr & 0xFFFFFFFF:08X}")
        _call(link, 11, HRESULT, [wintypes.LPCWSTR], arguments)            # SetArguments
        _call(link, 9, HRESULT, [wintypes.LPCWSTR], workdir)               # SetWorkingDirectory
        _call(link, 7, HRESULT, [wintypes.LPCWSTR], description)           # SetDescription
        _call(link, 17, HRESULT, [wintypes.LPCWSTR, ctypes.c_int],         # SetIconLocation
              icon or target, 0)

        persist = ctypes.c_void_p()
        hr = _call(link, 0, HRESULT, [POINTER(GUID), POINTER(ctypes.c_void_p)],  # QI
                   byref(IID_IPERSISTFILE_GUID), byref(persist))
        if hr != 0 or not persist:
            raise OSError(f"QueryInterface(IPersistFile) 失败 hr=0x{hr & 0xFFFFFFFF:08X}")
        try:
            # Save(6)。注意路径必须是绝对路径
            hr = _call(persist, 6, HRESULT, [wintypes.LPCWSTR, wintypes.BOOL],
                       str(lnk_path.resolve()), True)
            if hr != 0:
                raise OSError(f"IPersistFile::Save hr=0x{hr & 0xFFFFFFFF:08X}")
        finally:
            _call(persist, 2, wintypes.ULONG, [])
    finally:
        _call(link, 2, wintypes.ULONG, [])


def read_shortcut(lnk_path: Path) -> dict:
    """读回 .lnk 的 Target / Arguments / WorkingDirectory，用于自检。"""
    info = {"target": "", "arguments": "", "workdir": "", "icon": "", "icon_index": 0}
    if not lnk_path.exists():
        return info
    ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    link = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(byref(CLSID_SHELLLINK_GUID), None, CLSCTX_INPROC_SERVER,
                                byref(IID_ISHELLLINKW_GUID), byref(link))
    if hr != 0 or not link:
        return info
    try:
        persist = ctypes.c_void_p()
        hr = _call(link, 0, HRESULT, [POINTER(GUID), POINTER(ctypes.c_void_p)],
                   byref(IID_IPERSISTFILE_GUID), byref(persist))
        if hr != 0 or not persist:
            return info
        try:
            # Load(5)
            if _call(persist, 5, HRESULT, [wintypes.LPCWSTR, wintypes.DWORD],
                     str(lnk_path.resolve()), 0) != 0:
                return info
            buf = ctypes.create_unicode_buffer(1024)
            _call(link, 3, HRESULT, [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD],
                  buf, sizeof(buf) // 2, None, 0)
            info["target"] = buf.value
            buf = ctypes.create_unicode_buffer(1024)
            _call(link, 10, HRESULT, [ctypes.c_wchar_p, ctypes.c_int], buf, 1024)
            info["arguments"] = buf.value
            buf = ctypes.create_unicode_buffer(1024)
            _call(link, 8, HRESULT, [ctypes.c_wchar_p, ctypes.c_int], buf, 1024)
            info["workdir"] = buf.value
            buf = ctypes.create_unicode_buffer(1024)
            idx = ctypes.c_int()
            _call(link, 16, HRESULT,
                  [ctypes.c_wchar_p, ctypes.c_int, POINTER(ctypes.c_int)],
                  buf, 1024, byref(idx))
            info["icon"] = buf.value
            info["icon_index"] = idx.value
        finally:
            _call(persist, 2, wintypes.ULONG, [])
    finally:
        _call(link, 2, wintypes.ULONG, [])
    return info


# ---------------------------------------------------------------- 路径
def pythonw_path() -> str:
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return str(pythonw if pythonw.exists() else exe)


def startup_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        appdata = str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def startup_lnk() -> Path:
    return startup_dir() / SHORTCUT_NAME


def desktop_dir() -> Path:
    p = ctypes.c_wchar_p()
    guid = _guid_from_text(FOLDERID_DESKTOP)
    if shell32.SHGetKnownFolderPath(byref(guid), 0, None, byref(p)) == 0 and p.value:
        path = Path(p.value)
        ole32.CoTaskMemFree(p)
        return path
    return Path.home() / "Desktop"


# ---------------------------------------------------------------- 自启状态
def _approved_value() -> bool | None:
    """True=启用, False=被任务管理器禁用, None=没有记录（默认启用）。"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_APPROVED_KEY) as key:
            data, _ = winreg.QueryValueEx(key, SHORTCUT_NAME)
    except OSError:
        return None
    if isinstance(data, bytes) and data:
        return data[0] != 0x03
    return None


def _clear_approved() -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_APPROVED_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, SHORTCUT_NAME)
    except OSError:
        pass


def is_autostart_enabled() -> bool:
    lnk = startup_lnk()
    if not lnk.exists():
        return False
    return _approved_value() is not False


def autostart_detail() -> str:
    lnk = startup_lnk()
    if not lnk.exists():
        return f"未创建（{lnk}）"
    state = _approved_value()
    if state is False:
        return "已在任务管理器里被禁用"
    info = read_shortcut(lnk)
    return f"目标 {info['target']} {info['arguments']}".strip()


def enable_autostart() -> None:
    lnk = startup_lnk()
    create_shortcut(
        lnk,
        target=pythonw_path(),
        arguments=f'"{SCRIPT}" --tray',
        workdir=str(BASE_DIR),
        description="无线外设电量托盘（pythonw 无黑窗）",
        icon=str(appicon.ensure_icon()),
    )
    _clear_approved()


def disable_autostart() -> None:
    lnk = startup_lnk()
    try:
        lnk.unlink()
    except FileNotFoundError:
        pass
    _clear_approved()


def set_autostart(enabled: bool) -> bool:
    if enabled:
        enable_autostart()
    else:
        disable_autostart()
    return is_autostart_enabled()


# ---------------------------------------------------------------- 桌面链接
PROJECT_LINK_NAME = "2.4G 电量工具"
SCRIPT_LINK_NAME = "电量托盘.pyw"


def _lexists(path: Path) -> bool:
    return os.path.lexists(str(path))


def make_dir_link(link: Path, target: Path) -> str:
    if _lexists(link):
        return "已存在"
    try:
        os.symlink(str(target), str(link), target_is_directory=True)
        return "符号链接"
    except OSError:
        pass
    proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                          capture_output=True, text=True, encoding="utf-8", errors="ignore")
    if proc.returncode == 0 and _lexists(link):
        return "junction"
    raise OSError(f"目录链接失败：{(proc.stderr or proc.stdout).strip()}")


def _pyw_associated() -> bool:
    """机器上有没有 .pyw 的打开方式（没有的话桌面硬链接双击是打不开的）。"""
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r".pyw") as key:
            value, _ = winreg.QueryValueEx(key, "")
        return bool(value)
    except OSError:
        return False


def make_file_link(link: Path, target: Path) -> str:
    if _lexists(link):
        return "已存在"
    # 有 .pyw 关联时，符号链接 / 硬链接都能双击直接跑起来
    if _pyw_associated():
        try:
            os.symlink(str(target), str(link))
            return "符号链接"
        except OSError:
            pass
        try:
            os.link(str(target), str(link))
            return "硬链接"
        except OSError:
            pass
    # 没有关联（或跨卷）：用 .lnk 快捷方式，指向 pythonw + 脚本，仍然不是副本
    create_shortcut(link.with_suffix(".lnk"), target=pythonw_path(),
                    arguments=f'"{SCRIPT}"', workdir=str(BASE_DIR),
                    description="无线外设电量面板", icon=str(appicon.ensure_icon()))
    return "快捷方式（本机没有 .pyw 关联）"


def link_report() -> dict:
    desktop = desktop_dir()
    script_link = desktop / SCRIPT_LINK_NAME
    script_lnk = desktop / "电量托盘.lnk"
    return {
        "desktop": str(desktop),
        "project_link": str(desktop / PROJECT_LINK_NAME),
        "project_link_exists": _lexists(desktop / PROJECT_LINK_NAME),
        "script_link": str(script_link if _lexists(script_link) else script_lnk),
        "script_link_exists": _lexists(script_link) or _lexists(script_lnk),
        "startup_lnk": str(startup_lnk()),
        "startup_exists": startup_lnk().exists(),
        "autostart": is_autostart_enabled(),
    }


def desktop_script_lnk() -> Path:
    return desktop_dir() / (SCRIPT_LINK_NAME.rsplit(".", 1)[0] + ".lnk")


def _reicon(lnk: Path, description: str) -> str | None:
    """保留目标/参数/工作目录，只把图标换成电池。"""
    info = read_shortcut(lnk)
    if not info["target"]:
        return None
    create_shortcut(lnk, info["target"], info["arguments"], info["workdir"],
                    description, icon=str(appicon.ensure_icon()))
    notify_shell(lnk)
    return str(lnk)


def refresh_shortcut_icons() -> dict:
    """把已存在的桌面 / 启动 .lnk 换成电池图标（不动其它字段）。"""
    icon = str(appicon.ensure_icon())
    result: dict[str, str] = {"icon": icon}
    for label, lnk, desc in (
        ("桌面", desktop_script_lnk(), "无线外设电量面板"),
        ("启动", startup_lnk(), "无线外设电量托盘（pythonw 无黑窗）"),
    ):
        if not lnk.exists():
            result[label] = "不存在"
            continue
        result[label] = _reicon(lnk, desc) or "读取失败"
    return result


def setup_links(verbose: bool = True) -> dict:
    desktop = desktop_dir()
    result: dict[str, str] = {}
    result["目录链接"] = make_dir_link(desktop / PROJECT_LINK_NAME, BASE_DIR)
    result["文件链接"] = make_file_link(desktop / SCRIPT_LINK_NAME, SCRIPT)
    if startup_lnk().exists():
        result["开机自启"] = "已存在（未改动）"
    else:
        enable_autostart()
        result["开机自启"] = "已创建"
    if verbose:
        print(f"桌面：{desktop}")
        for key, value in result.items():
            print(f"  {key}: {value}")
        print(f"启动项：{startup_lnk()}")
    return result


def remove_links(verbose: bool = True) -> None:
    desktop = desktop_dir()
    for path in (desktop / PROJECT_LINK_NAME, desktop / SCRIPT_LINK_NAME,
                 desktop / (SCRIPT_LINK_NAME.rsplit(".", 1)[0] + ".lnk")):
        try:
            if os.path.isdir(str(path)) and not os.path.islink(str(path)):
                os.rmdir(str(path))  # junction 用 rmdir 删，不会动目标
            elif _lexists(path):
                os.unlink(str(path))
        except OSError as exc:
            if verbose:
                print(f"  {path}: {exc}")
    disable_autostart()
    if verbose:
        print("已移除桌面链接与开机自启。")
