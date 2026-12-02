"""hidkit - 纯 ctypes 的 HID 枚举与读写（Windows）。

设计要点（对应 PROMPT 中的"已知的坑"）：
* 读写永远用两个独立句柄：读句柄带 FILE_FLAG_OVERLAPPED + 事件超时 + CancelIoEx，
  写句柄单独打开，绝不在同一句柄上并发"阻塞 ReadFile + WriteFile"。
* 系统独占的顶层集合（鼠标/键盘/笔/触摸）只以 dwDesiredAccess=0 打开。
* 所有 buffer 长度都按 HidP_GetCaps 报告的字节数来，不猜。
"""

from __future__ import annotations

import ctypes
import time
from ctypes import POINTER, byref, sizeof, wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
hid_dll = ctypes.WinDLL("hid", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)

# ---------------------------------------------------------------- 常量定义
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0x40000000
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

DIGCF_PRESENT = 0x02
DIGCF_DEVICEINTERFACE = 0x10
ERROR_NO_MORE_ITEMS = 259
ERROR_INSUFFICIENT_BUFFER = 122
ERROR_IO_PENDING = 997
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258

GUID_DEVINTERFACE_HID = "{4D1E55B2-F16F-11CF-88CB-001111000030}"

SPDRP_DEVICEDESC = 0x00000000
SPDRP_FRIENDLYNAME = 0x0000000C
SPDRP_MFG = 0x0000000B

HidP_Input = 0
HidP_Output = 1
HidP_Feature = 2
HIDP_STATUS_SUCCESS = 0x00110000

USAGE_PAGE_GENERIC_DESKTOP = 0x0001
USAGE_PAGE_GENERIC_DEVICE_CONTROLS = 0x0006
USAGE_BATTERY_STRENGTH = 0x0020


# ---------------------------------------------------------------- 结构体定义
class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("InterfaceClassGuid", GUID),
        ("Flags", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


class HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("Size", wintypes.DWORD),
        ("VendorID", wintypes.WORD),
        ("ProductID", wintypes.WORD),
        ("VersionNumber", wintypes.WORD),
    ]


class HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", wintypes.USHORT),
        ("UsagePage", wintypes.USHORT),
        ("InputReportByteLength", wintypes.USHORT),
        ("OutputReportByteLength", wintypes.USHORT),
        ("FeatureReportByteLength", wintypes.USHORT),
        ("Reserved", wintypes.USHORT * 17),
        ("NumberLinkCollectionNodes", wintypes.USHORT),
        ("NumberInputButtonCaps", wintypes.USHORT),
        ("NumberInputValueCaps", wintypes.USHORT),
        ("NumberOutputButtonCaps", wintypes.USHORT),
        ("NumberOutputValueCaps", wintypes.USHORT),
        ("NumberFeatureButtonCaps", wintypes.USHORT),
        ("NumberFeatureValueCaps", wintypes.USHORT),
        ("NumberInputDataIndices", wintypes.USHORT),
        ("NumberOutputDataIndices", wintypes.USHORT),
        ("NumberFeatureDataIndices", wintypes.USHORT),
    ]


class _HIDP_VALUE_CAPS_RANGE(ctypes.Structure):
    _fields_ = [
        ("UsageMin", wintypes.USHORT),
        ("UsageMax", wintypes.USHORT),
        ("StringMin", wintypes.USHORT),
        ("StringMax", wintypes.USHORT),
        ("DesignatorMin", wintypes.USHORT),
        ("DesignatorMax", wintypes.USHORT),
        ("DataIndexMin", wintypes.USHORT),
        ("DataIndexMax", wintypes.USHORT),
    ]


class _HIDP_VALUE_CAPS_NOT_RANGE(ctypes.Structure):
    _fields_ = [
        ("Usage", wintypes.USHORT),
        ("Reserved1", wintypes.USHORT),
        ("StringIndex", wintypes.USHORT),
        ("Reserved2", wintypes.USHORT),
        ("DesignatorIndex", wintypes.USHORT),
        ("Reserved3", wintypes.USHORT),
        ("DataIndex", wintypes.USHORT),
        ("Reserved4", wintypes.USHORT),
    ]


class _HIDP_VALUE_CAPS_UNION(ctypes.Union):
    _fields_ = [("Range", _HIDP_VALUE_CAPS_RANGE), ("NotRange", _HIDP_VALUE_CAPS_NOT_RANGE)]


class HIDP_VALUE_CAPS(ctypes.Structure):
    _fields_ = [
        ("UsagePage", wintypes.USHORT),
        ("ReportID", ctypes.c_ubyte),
        ("IsAlias", wintypes.BOOLEAN),
        ("BitField", wintypes.USHORT),
        ("LinkCollection", wintypes.USHORT),
        ("LinkUsage", wintypes.USHORT),
        ("LinkUsagePage", wintypes.USHORT),
        ("IsRange", wintypes.BOOLEAN),
        ("IsStringRange", wintypes.BOOLEAN),
        ("IsDesignatorRange", wintypes.BOOLEAN),
        ("IsAbsolute", wintypes.BOOLEAN),
        ("HasNull", wintypes.BOOLEAN),
        ("Reserved", ctypes.c_ubyte),
        ("BitSize", wintypes.USHORT),
        ("ReportCount", wintypes.USHORT),
        ("Reserved2", wintypes.USHORT * 5),
        ("UnitsExp", wintypes.ULONG),
        ("Units", wintypes.ULONG),
        ("LogicalMin", wintypes.LONG),
        ("LogicalMax", wintypes.LONG),
        ("PhysicalMin", wintypes.LONG),
        ("PhysicalMax", wintypes.LONG),
        ("u", _HIDP_VALUE_CAPS_UNION),
    ]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


# ---------------------------------------------------------------- 函数原型
def _proto(dll, name, restype, argtypes):
    fn = getattr(dll, name)
    fn.restype = restype
    fn.argtypes = argtypes
    return fn


CreateFileW = _proto(
    kernel32, "CreateFileW", wintypes.HANDLE,
    [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE])
ReadFile = _proto(kernel32, "ReadFile", wintypes.BOOL,
                  [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                   POINTER(wintypes.DWORD), POINTER(OVERLAPPED)])
WriteFile = _proto(kernel32, "WriteFile", wintypes.BOOL,
                   [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                    POINTER(wintypes.DWORD), POINTER(OVERLAPPED)])
GetOverlappedResult = _proto(kernel32, "GetOverlappedResult", wintypes.BOOL,
                             [wintypes.HANDLE, POINTER(OVERLAPPED),
                              POINTER(wintypes.DWORD), wintypes.BOOL])
CancelIoEx = _proto(kernel32, "CancelIoEx", wintypes.BOOL,
                    [wintypes.HANDLE, POINTER(OVERLAPPED)])
CreateEventW = _proto(kernel32, "CreateEventW", wintypes.HANDLE,
                      [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR])
ResetEvent = _proto(kernel32, "ResetEvent", wintypes.BOOL, [wintypes.HANDLE])
CloseHandle = _proto(kernel32, "CloseHandle", wintypes.BOOL, [wintypes.HANDLE])
WaitForSingleObject = _proto(kernel32, "WaitForSingleObject", wintypes.DWORD,
                             [wintypes.HANDLE, wintypes.DWORD])

SetupDiGetClassDevsW = _proto(
    setupapi, "SetupDiGetClassDevsW", ctypes.c_void_p,
    [POINTER(GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD])
SetupDiEnumDeviceInterfaces = _proto(
    setupapi, "SetupDiEnumDeviceInterfaces", wintypes.BOOL,
    [ctypes.c_void_p, ctypes.c_void_p, POINTER(GUID), wintypes.DWORD,
     POINTER(SP_DEVICE_INTERFACE_DATA)])
SetupDiGetDeviceInterfaceDetailW = _proto(
    setupapi, "SetupDiGetDeviceInterfaceDetailW", wintypes.BOOL,
    [ctypes.c_void_p, POINTER(SP_DEVICE_INTERFACE_DATA), ctypes.c_void_p,
     wintypes.DWORD, POINTER(wintypes.DWORD), ctypes.c_void_p])
SetupDiGetDeviceRegistryPropertyW = _proto(
    setupapi, "SetupDiGetDeviceRegistryPropertyW", wintypes.BOOL,
    [ctypes.c_void_p, POINTER(SP_DEVICE_INTERFACE_DATA), wintypes.DWORD,
     POINTER(wintypes.DWORD), ctypes.c_void_p, wintypes.DWORD,
     POINTER(wintypes.DWORD)])
SetupDiDestroyDeviceInfoList = _proto(setupapi, "SetupDiDestroyDeviceInfoList",
                                      wintypes.BOOL, [ctypes.c_void_p])

HidD_GetAttributes = _proto(hid_dll, "HidD_GetAttributes", wintypes.BOOL,
                            [wintypes.HANDLE, POINTER(HIDD_ATTRIBUTES)])
HidD_GetPreparsedData = _proto(hid_dll, "HidD_GetPreparsedData", wintypes.BOOL,
                               [wintypes.HANDLE, POINTER(ctypes.c_void_p)])
HidD_FreePreparsedData = _proto(hid_dll, "HidD_FreePreparsedData", wintypes.BOOL,
                                [ctypes.c_void_p])
HidP_GetCaps = _proto(hid_dll, "HidP_GetCaps", wintypes.LONG,
                      [ctypes.c_void_p, POINTER(HIDP_CAPS)])
HidP_GetValueCaps = _proto(hid_dll, "HidP_GetValueCaps", wintypes.LONG,
                           [ctypes.c_int, POINTER(HIDP_VALUE_CAPS),
                            POINTER(wintypes.USHORT), ctypes.c_void_p])
HidP_GetUsageValue = _proto(hid_dll, "HidP_GetUsageValue", wintypes.LONG,
                            [ctypes.c_int, ctypes.c_ubyte, wintypes.USHORT,
                             wintypes.USHORT, POINTER(wintypes.ULONG),
                             ctypes.c_void_p, wintypes.ULONG])
HidD_GetFeature = _proto(hid_dll, "HidD_GetFeature", wintypes.BOOL,
                         [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD])
HidD_SetFeature = _proto(hid_dll, "HidD_SetFeature", wintypes.BOOL,
                         [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD])
HidD_GetProductString = _proto(hid_dll, "HidD_GetProductString", wintypes.BOOL,
                               [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD])
HidD_GetManufacturerString = _proto(
    hid_dll, "HidD_GetManufacturerString", wintypes.BOOL,
    [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD])
HidD_GetSerialNumberString = _proto(
    hid_dll, "HidD_GetSerialNumberString", wintypes.BOOL,
    [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD])


def _guid(text: str) -> GUID:
    g = GUID()
    hr = ole32.CLSIDFromString(ctypes.c_wchar_p(text), byref(g))
    if hr != 0:
        raise OSError(f"CLSIDFromString 失败: {text} (hr=0x{hr & 0xFFFFFFFF:08X})")
    return g


_GUID_HID_DEVICE = None


def _hid_guid() -> GUID:
    global _GUID_HID_DEVICE
    if _GUID_HID_DEVICE is None:
        _GUID_HID_DEVICE = _guid(GUID_DEVINTERFACE_HID)
    return _GUID_HID_DEVICE


def _winerr(what: str) -> OSError:
    err = ctypes.get_last_error()
    return OSError(0, f"{what} 失败 (WinError {err})")


# ---------------------------------------------------------------- 句柄封装
class HidHandle:
    """独立 HID 句柄。overlapped=True 用于读写，避免卡死进程。"""

    def __init__(self, path: str, access: int, overlapped: bool = True):
        self.path = path
        self.access = access
        self.overlapped = overlapped
        self._event = None
        h = CreateFileW(path, access, FILE_SHARE_READ | FILE_SHARE_WRITE, None,
                        OPEN_EXISTING,
                        FILE_FLAG_OVERLAPPED if overlapped else 0, None)
        if not h or h == INVALID_HANDLE_VALUE:
            raise _winerr("CreateFileW")
        self.h = h
        if overlapped:
            ev = CreateEventW(None, True, False, None)
            if not ev:
                CloseHandle(self.h)
                raise _winerr("CreateEventW")
            self._event = ev

    # -- 生命周期 -------------------------------------------------------
    def close(self):
        if getattr(self, "h", None):
            try:
                CancelIoEx(self.h, None)
                CloseHandle(self.h)
            finally:
                self.h = None
        if getattr(self, "_event", None):
            CloseHandle(self._event)
            self._event = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- 同步 Feature Report -------------------------------------------
    def get_feature(self, report_id: int, length: int) -> bytes | None:
        buf = ctypes.create_string_buffer(length)
        buf.raw = bytes([report_id]) + bytes(length - 1)
        if not HidD_GetFeature(self.h, buf, length):
            return None
        return bytes(buf.raw[:length])

    def set_feature(self, data: bytes) -> bool:
        return bool(HidD_SetFeature(self.h, data, len(data)))

    # -- 异步读写 -------------------------------------------------------
    def _wait(self, ov: OVERLAPPED, nbytes, timeout: float, op: str):
        if not self.overlapped:
            raise RuntimeError("阻塞句柄不支持超时读写")
        rc = WaitForSingleObject(self._event, int(max(0.001, timeout) * 1000))
        if rc == WAIT_TIMEOUT:
            CancelIoEx(self.h, byref(ov))
            # 等取消真正完成，buffer / OVERLAPPED 才能安全释放
            GetOverlappedResult(self.h, byref(ov), byref(nbytes), True)
            return None
        got = wintypes.DWORD(0)
        if not GetOverlappedResult(self.h, byref(ov), byref(got), False):
            err = ctypes.get_last_error()
            if err in (0, ERROR_IO_PENDING, 995):  # 995 = ERROR_OPERATION_ABORTED
                return None
            raise OSError(0, f"{op} 失败 (WinError {err})")
        return got.value

    def write(self, data: bytes, timeout: float = 1.0) -> bool:
        buf = ctypes.create_string_buffer(data, len(data))
        ov = OVERLAPPED()
        ov.hEvent = self._event
        ResetEvent(self._event)
        nbytes = wintypes.DWORD(0)
        ok = WriteFile(self.h, buf, len(data), byref(nbytes), byref(ov))
        if not ok:
            err = ctypes.get_last_error()
            if err != ERROR_IO_PENDING:
                raise OSError(0, f"WriteFile 失败 (WinError {err})")
        got = self._wait(ov, nbytes, timeout, "WriteFile")
        return got is not None

    def read(self, length: int, timeout: float = 1.0) -> bytes | None:
        buf = ctypes.create_string_buffer(length)
        ov = OVERLAPPED()
        ov.hEvent = self._event
        ResetEvent(self._event)
        nbytes = wintypes.DWORD(0)
        ok = ReadFile(self.h, buf, length, byref(nbytes), byref(ov))
        if not ok:
            err = ctypes.get_last_error()
            if err != ERROR_IO_PENDING:
                raise OSError(0, f"ReadFile 失败 (WinError {err})")
        got = self._wait(ov, nbytes, timeout, "ReadFile")
        if got is None:
            return None
        return bytes(buf.raw[:got])


# ---------------------------------------------------------------- 枚举
def _open_probe(path: str):
    """以 0 权限打开，用于拿属性/CAPS/字符串（对独占集合也安全）。"""
    return HidHandle(path, 0, overlapped=False)


def _read_string(fn, handle) -> str:
    buf = ctypes.create_unicode_buffer(256)
    if fn(handle, buf, ctypes.sizeof(buf)):
        return buf.value
    return ""


def _probe_interface(path: str, sp_data=None, hdev=None) -> dict:
    info = {
        "path": path,
        "vid": 0, "pid": 0, "version": 0,
        "product": "", "manufacturer": "", "serial": "",
        "usage_page": 0, "usage": 0,
        "in_len": 0, "out_len": 0, "feat_len": 0,
        "caps": None, "error": "",
        "exclusive": False,
    }
    try:
        handle = _open_probe(path)
    except OSError as exc:
        info["error"] = str(exc)
        return info
    try:
        attrs = HIDD_ATTRIBUTES()
        attrs.Size = sizeof(attrs)
        if HidD_GetAttributes(handle.h, byref(attrs)):
            info["vid"] = attrs.VendorID
            info["pid"] = attrs.ProductID
            info["version"] = attrs.VersionNumber
        preparsed = ctypes.c_void_p()
        if HidD_GetPreparsedData(handle.h, byref(preparsed)) and preparsed:
            try:
                caps = HIDP_CAPS()
                if HidP_GetCaps(preparsed, byref(caps)) >= 0:
                    info["usage_page"] = caps.UsagePage
                    info["usage"] = caps.Usage
                    info["in_len"] = caps.InputReportByteLength
                    info["out_len"] = caps.OutputReportByteLength
                    info["feat_len"] = caps.FeatureReportByteLength
                    info["caps"] = caps
            finally:
                HidD_FreePreparsedData(preparsed)
        info["product"] = _read_string(HidD_GetProductString, handle.h)
        info["manufacturer"] = _read_string(HidD_GetManufacturerString, handle.h)
        info["serial"] = _read_string(HidD_GetSerialNumberString, handle.h)
    finally:
        handle.close()

    if sp_data is not None and hdev:
        for prop, key in ((SPDRP_FRIENDLYNAME, "friendly"), (SPDRP_DEVICEDESC, "desc"),
                         (SPDRP_MFG, "mfg")):
            buf = ctypes.create_unicode_buffer(512)
            needed = wintypes.DWORD(0)
            if SetupDiGetDeviceRegistryPropertyW(hdev, byref(sp_data), prop, None,
                                                 buf, ctypes.sizeof(buf), byref(needed)):
                info[key] = buf.value
        if not info["product"]:
            info["product"] = info.get("friendly") or info.get("desc") or ""

    info["exclusive"] = (info["usage_page"] == USAGE_PAGE_GENERIC_DESKTOP
                         and info["usage"] in (1, 2, 3, 4, 5, 6))
    return info


def enumerate_hid() -> list[dict]:
    """列出所有 HID 设备接口。失败返回空列表而不抛出。"""
    guid = _hid_guid()
    hdev = SetupDiGetClassDevsW(byref(guid), None, None,
                                DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    if not hdev or hdev == INVALID_HANDLE_VALUE:
        return []
    devices: list[dict] = []
    try:
        index = 0
        while True:
            did = SP_DEVICE_INTERFACE_DATA()
            did.cbSize = sizeof(did)
            if not SetupDiEnumDeviceInterfaces(hdev, None, byref(guid), index, byref(did)):
                break
            need = wintypes.DWORD(0)
            SetupDiGetDeviceInterfaceDetailW(hdev, byref(did), None, 0, byref(need), None)
            if need.value <= 0:
                need.value = 1024
            buf = ctypes.create_string_buffer(max(need.value, 1024))
            cb = 8 if sizeof(ctypes.c_void_p) == 8 else 6
            ctypes.cast(buf, POINTER(wintypes.DWORD))[0] = cb
            ok = SetupDiGetDeviceInterfaceDetailW(
                hdev, byref(did), ctypes.cast(buf, ctypes.c_void_p),
                need.value, byref(need), None)
            if ok:
                # DevicePath 的偏移是 4（结构体 sizeof 才是 6/8，别拿 sizeof 当偏移用）
                path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
                devices.append(_probe_interface(path, did, hdev))
            index += 1
    finally:
        SetupDiDestroyDeviceInfoList(hdev)
    return devices


def find_device(vid: int, pid: int, usage_page: int | None = None,
                min_out: int = 0, min_in: int = 0,
                prefer_largest: bool = False) -> dict | None:
    matches = [d for d in enumerate_hid()
               if d["vid"] == vid and d["pid"] == pid
               and (usage_page is None or d["usage_page"] == usage_page)
               and d["out_len"] >= min_out and d["in_len"] >= min_in]
    if not matches:
        return None
    if prefer_largest:
        matches.sort(key=lambda d: (d["out_len"] + d["in_len"]), reverse=True)
    return matches[0]


def value_caps(path: str, report_type: int = HidP_Feature) -> list[dict]:
    """返回某类报告里的 Value Caps（含 usage page/usage/report id/bit 信息）。"""
    out: list[dict] = []
    try:
        handle = _open_probe(path)
    except OSError:
        return out
    try:
        preparsed = ctypes.c_void_p()
        if not HidD_GetPreparsedData(handle.h, byref(preparsed)):
            return out
        try:
            caps = HIDP_CAPS()
            if HidP_GetCaps(preparsed, byref(caps)) < 0:
                return out
            count = {
                HidP_Input: caps.NumberInputValueCaps,
                HidP_Output: caps.NumberOutputValueCaps,
                HidP_Feature: caps.NumberFeatureValueCaps,
            }[report_type]
            if count <= 0:
                return out
            arr = (HIDP_VALUE_CAPS * count)()
            length = wintypes.USHORT(count)
            status = HidP_GetValueCaps(report_type, arr, byref(length), preparsed)
            if status != HIDP_STATUS_SUCCESS:
                return out
            for i in range(length.value):
                vc = arr[i]
                out.append({
                    "usage_page": vc.UsagePage,
                    "report_id": vc.ReportID,
                    "bit_size": vc.BitSize,
                    "report_count": vc.ReportCount,
                    "logical_min": vc.LogicalMin,
                    "logical_max": vc.LogicalMax,
                    "is_range": bool(vc.IsRange),
                    "usage": vc.u.NotRange.Usage if not vc.IsRange else 0,
                    "usage_min": vc.u.Range.UsageMin if vc.IsRange else 0,
                    "usage_max": vc.u.Range.UsageMax if vc.IsRange else 0,
                    "link_usage_page": vc.LinkUsagePage,
                    "link_usage": vc.LinkUsage,
                })
        finally:
            HidD_FreePreparsedData(preparsed)
    finally:
        handle.close()
    return out


def get_usage_value(path: str, report_type: int, report_id: int,
                    usage_page: int, usage: int, report_len: int) -> int | None:
    """读一次报告并抽取某个 usage 的数值（标准 HID 电量字段用得到）。"""
    try:
        handle = _open_probe(path)
    except OSError:
        return None
    try:
        preparsed = ctypes.c_void_p()
        if not HidD_GetPreparsedData(handle.h, byref(preparsed)):
            return None
        try:
            if report_type == HidP_Feature:
                buf = ctypes.create_string_buffer(report_len)
                if not HidD_GetFeature(handle.h, buf, report_len):
                    return None
                raw = buf
            else:
                # 输入报告必须先"读一条"，这里用阻塞句柄禁不起卡，直接放弃
                return None
            value = wintypes.ULONG(0)
            status = HidP_GetUsageValue(report_type, report_id, usage_page, usage,
                                        byref(value), raw, report_len)
            if status != HIDP_STATUS_SUCCESS:
                return None
            return value.value
        finally:
            HidD_FreePreparsedData(preparsed)
    finally:
        handle.close()


def usage_value_from_report(path: str, report_type: int, report_id: int,
                            usage_page: int, usage: int, report: bytes) -> int | None:
    """从已经读到的原始报告里抽取 usage 数值（用于 Input Report 路径）。"""
    try:
        handle = _open_probe(path)
    except OSError:
        return None
    try:
        preparsed = ctypes.c_void_p()
        if not HidD_GetPreparsedData(handle.h, byref(preparsed)):
            return None
        try:
            buf = ctypes.create_string_buffer(bytes(report), len(report))
            value = wintypes.ULONG(0)
            status = HidP_GetUsageValue(report_type, report_id, usage_page, usage,
                                        byref(value), buf, len(report))
            return value.value if status == HIDP_STATUS_SUCCESS else None
        finally:
            HidD_FreePreparsedData(preparsed)
    finally:
        handle.close()


def hex_bytes(data: bytes, per_line: int = 16) -> str:
    text = data.hex(" ")
    return " ".join(text.split())
