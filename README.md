# 无线外设电量小工具（Windows 10/11）

零第三方依赖：Python 标准库 + ctypes（GUI 用 tkinter）。托盘、图标、快捷方式、HID 全部走 Win32 API。

## 运行环境

* Windows 10/11，Python 3.10+（需要标准库 `tkinter`）。
* 仓库不含 `runtime/`：那是我本机精简 Python 缺 Tcl/Tk 脚本库时临时补的，正常安装的 Python 自带，
  不需要它；`tclenv.py` 只在检测到缺库时才设 `TCL_LIBRARY`/`TK_LIBRARY`。
* 克隆后直接 `python my_devices.py`；第一次运行没有 `config.json` 也能起来，会先用内置默认设备。
  想固定自己的设备，把 `config.example.json` 复制成 `config.json` 再改 `vid/pid`。


当前本机识别到的两台设备（插上接收器才会读到数）：

| 设备 | VID:PID | 协议 |
|---|---|---|
| 蝰蛇 K-Snake X11（三模，2.4G） | `A8A5:2255`（有线 `A8A4:2255`） | YJX 私有（usage page 0xFF01/0x10，Report ID 0x00） |
| ATK / VXE 无线鼠标 | `373B:1216` | Nordic 私有（usage page 0xFF05，Report ID 0x08） |
| DARKRIM SHADOW 耳机 | `3654:6901` | 杰理 JL_RCSP（65 字节报文，TLV 0x01） |

`config.json` 里那台不在时（比如换了个接收器），工具会按槽位去找上面这几台已支持的设备，
命中就临时接管并在来源里标注「自动识别为 …」，不会改你的配置。

## 预览

展开态（鼠标 78% / 耳机 25%）：

![展开态](preview-island.png)

收起态与静默收进顶部：

![收起态](preview-island-compact.png)
![静默收进顶部](preview-island-docked.png)

## 三种形态

```powershell
python my_devices.py --once      # 打印两行电量（鼠标 xx%、耳机 xx%）
python my_devices.py             # 托盘常驻 + 打开简洁面板
python my_devices.py --tray      # 只起托盘（面板隐藏）
python my_devices.py --panel     # 只开面板（已在跑就把面板提到前台）
python my_devices.py --classic   # 用旧版卡片面板，不用灵动岛
python my_devices.py --quit      # 让正在运行的托盘干净退出
python my_devices.py --setup     # 创建桌面链接 + 开机自启
python my_devices.py --debug-tool  # 完整调试版（交互菜单）
python my_devices.py --debug --once  # 控制台输出调试信息
```

`--debug` 在 pythonw 下会自动 `AllocConsole`，不用另开黑窗。

## 界面：仿灵动岛的悬浮胶囊

主面板是一个无边框、置顶、圆角的黑色胶囊（用透明色键抠出外形，矩形窗口外可点穿）：

* **收起**：只显示每台设备的读数（鼠标/耳机/通用方块图标 + 大号百分比），按电量变色；设备多了胶囊自动加宽。
* **点一下**：以缓动动画展开成设备卡片列表，显示设备名、百分比、进度条、来源/状态和更新时间；
  再点右上角箭头收起，展开 15 秒内没碰它会自动收回。卡片多了窗口自动加高。
* 胶囊可以按住任意位置拖动，位置记在 `config.json` 的 `island_pos`，下次原地出现；
  点空白处不会误触，拖动超过 4px 才算拖。
* **静默收进顶部**：收起后若停在屏幕顶部，会自动收窄成 96px、只露出 10px 的小把手（像刘海）；
  鼠标碰到把手就滑出完整胶囊，移开 2.5 秒再收回。拖到桌面中间后不会再自动上收。
  右键菜单里的「空闲时收进顶部」可以关掉这个行为（写入 `island_autohide`）。
* 底部一排：刷新、刷新间隔（点一下循环 30 秒→1→2→5→10→30 分钟）、开机自启开关、退出。
* **添加设备**：展开后点右上角的「＋」，或右键菜单「添加设备…」，托盘右键也有同一项。
  对话框列出当前插着的可写厂商接口（已按协议命中度排序，默认选中能发命令的那条），
  选一条、起个名字、协议可以留「自动识别」，确定后写入 `config.json` 并立即开始读数。
* **删除设备**：右键菜单「删除设备 → 名字」，或在旧版面板卡片上右键。只删配置，不动驱动；
  至少保留一台。删掉后胶囊变窄、托盘图标同步减少。
* 重命名设备：展开后直接点设备名，原地出现输入框；回车保存、Esc 取消，点别处也会保存。
  右键菜单里也有「重命名设备」子菜单。名字写进 `config.json` 的 `devices.<key>.name`，托盘提示同步更新。
* 右键菜单：展开/收起、立即刷新、添加设备、重命名/删除设备、隐藏到托盘、退出。
* 托盘按设备数量生成「数字就是电量」的通知区图标；左键刷新，右键菜单里的「打开面板」会把胶囊展开。
* 收起态默认停在主屏顶部正中（像 iPhone 的岛），不抢任务栏、不在任务栏占位。
* 纯 Canvas 手绘，零图片资源；按 DPI 自动缩放（96 DPI 下 212×52，展开 400×312）。

旧版 440×560 卡片面板仍保留，`--classic` 可以切回去。

## 开机自启与桌面入口

* 自启做在「启动」文件夹：`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\电量托盘.lnk`，
  目标是 `pythonw.exe` + `my_devices.py --tray`，不弹黑窗。任务管理器 →「启动」里能直接看到、启用/禁用。
* 是否启用只**读**真实状态：`.lnk` 是否存在 + `StartupApproved\StartupFolder` 里是否被任务管理器禁用。
  常驻程序不会因为读到一次不一致就替你删/建启动项。
* 桌面两个入口都不复制脚本：
  * 目录链接：优先真符号链接，没权限时退 `mklink /J`（junction）。本机建出来是 junction。
  * 文件链接：有 `.pyw` 关联时用符号链接 → 硬链接；本机没有 `.pyw` 关联（精简 Python），
    退成 `.lnk` 快捷方式指向 `pythonw.exe + 脚本`，双击直接开面板，同样不是副本。
* 桌面 `.lnk` 与启动项 `.lnk` 的图标都指向 `assets/battery.ico`（黑底圆角 + 绿色电量条），
  由 `appicon.py` 用纯标准库生成（16/20/24/32/40/48/64/128/256 九档，无 PNG 压缩依赖）。
  已存在的快捷方式可用 `python -c "import autostart; autostart.refresh_shortcut_icons()"` 一键换图标。

`python my_devices.py --remove-links` 可移除以上三项。

## 协议与兜底

鼠标：64 字节输出报文 `08 7D 72 02 00 01 07 01 00…`，回复校验 `resp[1]==0x72 && resp[5]==0x07`，电量 `resp[7]`。
收不到回复通常是鼠标休眠，面板会提示「动一下鼠标」。

蝰蛇 K-Snake X11（YJX 组合接收器）：65 字节，Report ID `0x00`，命令 `55 30 A5 0B 2E 01 01 00…`
（写在 0xFF01/0x10 那条通道），回复 `00 AA 30 A5 0B ..`，电量 `resp[9]`、充电标志 `resp[10]`。
这套命令来自官方网页驱动 `https://x1a11.yjx2012.com` 的 JS，和驱动里显示的数字一致；
2.4G 时 VID `A8A5`、插线时变 `A8A4`，PID 都是 `2255`。

回复必须校验 `resp[1]==0x30 && resp[2]==0xA5`（命令回显）：鼠标活动时 dongle 会插播
`AA FA …` 的 DPI/回报率/在线状态帧，第 8 字节不是电量，混进来会让读数乱跳。
显示层另有一级迟滞：±1 不动，变化 ≥2 要连续两次一致才采纳，充电时直接跟随。

耳机：帧 `00 FE seq 10 00 02 frag more len_LE16 TLV CRC_BE16`，
CRC16-CCITT-FALSE（poly 0x1021 / init 0xFFFF）覆盖 `帧[1:10+len]`，大端写在 `帧[10+len]`、`帧[11+len]`。
查询发 TLV `0x01`（长度 0），回复 TLV `0x01` 的第一个字节就是电量。
「TLV 长度置 0」有两种写法（`01 00` 与裸 `01`），代码两种都试，谁先回合法帧用谁。

换设备时的兜底顺序：标准 HID 电量字段（Generic Device Controls `0x0006/0x0020`）→ 厂商协议表
（Endgame `0x3367` / VAXEE `0x3057` / Nordic `0x1915`）→ 罗技 HID++ 2.0（`0x1000/0x1004/0x1001`）
→ 监听 Input Report → 手动标定（`config.json`）。

## 配置

`config.json`（首次改设置时生成，不是日志）：

```json
{
  "interval_sec": 60,
  "devices": {
    "mouse":   {"name": "蝰蛇 X11 鼠标", "vid": "A8A5", "pid": "2255", "usage_page": "FF01", "protocol": "yjx"},
    "headset": {"name": "DARKRIM SHADOW 耳机", "vid": "3654", "pid": "6901", "usage_page": null,   "protocol": "jlrcsp"}
  },
  "calibration": {
    "3654:6901": {"report": "input", "report_id": 0, "byte_index": 7, "scale": 1, "offset": 0}
  },
  "island_pos": [1174, 8],
  "island_autohide": true
}
```

换设备时把 `vid/pid` 改成新设备、`protocol` 改成 `auto`，就会走兜底链。
`devices` 的 key 只是名字，可以任意（新增的是 `dev3`、`dev4`……），顺序就是面板/托盘顺序；
UI 里添加、删除设备改的就是这里，不会碰 `calibration` 和 `island_*`。
`report` 可以是 `feature` / `output`（需带 `request` 十六进制）/ `input`。

## 调试版

```powershell
python debugtool.py list                    # 所有 HID 接口（usage page、报文长度、产品名）
python debugtool.py dump 3654:6901          # 转储 Feature Report
python debugtool.py probe 373B:1216         # 逐个探测 Report ID
python debugtool.py send 373B:1216 "08 7D 72 02 00 01 07 01"
python debugtool.py watch 3654:6901 --seconds 5
python debugtool.py calibrate 3654:6901     # 交互式标定，写入 config.json
python debugtool.py scan                    # 对所有可写接口跑一遍兜底链
```

## 关键实现点（对应易踩的坑）

* 读、写永远用两个独立句柄：读句柄 `FILE_FLAG_OVERLAPPED` + 事件超时 + `CancelIoEx`；
  绝不在同一句柄上「阻塞 ReadFile + 并发 WriteFile」。
* 系统独占的顶层集合（鼠标/键盘/笔/触摸）只用 `dwDesiredAccess=0` 打开。
* 托盘窗口 `WM_DESTROY` 里先 `NIM_DELETE` 两个图标，再 `KillTimer`，最后 `PostQuitMessage(0)`。
* 托盘图标更新用 `NIM_MODIFY`；只有 modify 失败才重新 `NIM_ADD`（删掉的图标 modify 改不回来）。
* `SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)`，失败退 `SetProcessDPIAware`，图标不糊。
* 图标绘制：4 倍超采样后缩到 16/32px，数字边缘不糊；三位数的 `100%` 自动降一档字号，避免贴边被裁。
* `IShellLinkW` vtable 下标：SetPath=20、SetArguments=11、SetWorkingDirectory=9、SetDescription=7、
  SetIconLocation=17；`IPersistFile` Load=5、Save=6。GUID 解析只 split 3 次。
* Tk 不是线程安全的：后台线程只写 `queue.Queue`，主线程 `after(100, pump)` 取。

## 自测

```powershell
python selftest.py
```

回放已抓到的报文验证协议（CRC 标准向量、帧解析/反例、鼠标 resp[7]、耳机 TLV 0x01、YJX resp[9]、
读数迟滞与拒绝 `AA FA` 推送帧、设备列表与新 key、删除后不复活、图标绘制、.lnk 创建），本机 10/10 通过。实测：连续启停托盘 3 次都干净退出；
空闲 75 秒 CPU 增量 0.03 秒；工作集约 38 MB。

增删设备实测：临时加一台后托盘打印 `图标已注册 uid=3`，删掉并广播 `ConfigChanged` 后立即
`图标移除 uid=3 ok=True`，读写都跟着新列表走；改完按字节还原了 `config.json`。

灵动岛改版另做了独立自测：收起/展开尺寸（212×52 / 400×312 @96 DPI）、12 帧缓动动画、拖拽落点写入
`island_pos`、刷新间隔与自启开关回调、15 秒无操作自动收起，全部通过；带岛常驻空闲 18 秒 CPU 增量
0.031 秒、内存约 43 MB。

## 文件

| 文件 | 作用 |
|---|---|
| `my_devices.py` | 统一入口（--once / --tray / --panel / --classic / --quit / --setup / --debug-tool） |
| `hidkit.py` | ctypes HID 枚举 + 重叠读写 + 标准电量字段解析 |
| `protocols.py` | Nordic 鼠标 / 杰理 JL_RCSP / YJX 组合接收器 组帧、CRC、解析 |
| `battery.py` | 单设备读取、兜底链、手动标定 |
| `tray.py` | 隐藏窗口、SetTimer、按设备数量生成图标、右键菜单、单实例与广播 |
| `island.py` / `panel.py` / `app.py` | 灵动岛面板、旧版卡片面板、线程编排 |
| `adddevice.py` | 添加设备对话框（枚举可写接口、猜协议、起名字） |
| `autostart.py` | 启动文件夹 .lnk、StartupApproved 读取、桌面 junction/硬链接 |
| `debugtool.py` | 完整调试版 |
| `selftest.py` | 不依赖硬件的协议/图标/快捷方式自测 |
| `runtime/tcl8.6`、`runtime/tk8.6` | 本机补的 Tcl/Tk 脚本库（正常 Python 不需要，未入库） |
| `config.example.json` | 配置模板；复制成 `config.json` 后改设备 |
| `config.json` | 刷新间隔、设备列表、窗口位置（运行后生成，不入库） |

