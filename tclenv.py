"""让 tkinter 在这个精简 Python 运行时里也能用。

本机 Python 是随应用附带的精简运行时：tcl86t.dll / tk86t.dll 有，但 Tcl/Tk 的
脚本库（init.tcl、tk.tcl）没带。项目 runtime/ 下放了一份 8.6.15 的 library，
启动时按需设 TCL_LIBRARY / TK_LIBRARY（已有环境变量则不动）。
"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
RUNTIME = BASE_DIR / "runtime"


def ensure_tk_library() -> bool:
    tcl = RUNTIME / "tcl8.6"
    tk = RUNTIME / "tk8.6"
    if not (tcl.is_dir() and tk.is_dir()):
        return False
    os.environ.setdefault("TCL_LIBRARY", str(tcl))
    os.environ.setdefault("TK_LIBRARY", str(tk))
    return True


def tk_available() -> bool:
    ensure_tk_library()
    try:
        import tkinter  # noqa: F401
        return True
    except Exception:
        return False
