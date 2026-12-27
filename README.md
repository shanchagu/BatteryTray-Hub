# OVO — 无线外设电量托盘

在 Windows 任务栏托盘显示无线外设电量，不依赖厂商驱动或控制软件。

现在推荐使用 **BatteryTray Hub**：鼠标、键盘共用一个图标，默认只显示最低电量设备，悬停查看全部明细；两个旧版独立托盘仍保留，方便回滚或单独使用。

## 工具一览

| 工具 | 源码目录 | 最新 Release 安装包 | 支持设备 |
| --- | --- | --- | --- |
| BatteryTray Hub（统一托盘，新） | [`devices/tray-hub/`](devices/tray-hub/README.md) | 待发布（v1.3.0 源码可用） | 鼠标 + 键盘共用一个原生像素「大数字 + 状态条」托盘；默认最低电量优先、可慢速轮播（15 秒 / 30 秒 / 60 秒 / 5 分钟）、Tooltip 全设备明细；已预留耳机 / 手柄 Provider 接口，当前未内置其采集器 |
| 鼠标电量托盘（MouseBatteryTray v1.3.0） | [`devices/mouse-tray/`](devices/mouse-tray/README.md) | [`MouseBatteryTray-v1.3.0-win64.zip`](https://github.com/shanchagu/OVO/releases/download/v1.4.0/MouseBatteryTray-v1.3.0-win64.zip) | `1956:3031` 2.4G 接收器 / `1956:3065` USB 有线 |
| 键盘电量托盘（KeyboardBatteryTray v1.0.0） | [`devices/keyboard-tray/`](devices/keyboard-tray/README.md) | [`KeyboardBatteryTray-v1.0.0-win64.zip`](https://github.com/shanchagu/OVO/releases/download/v1.4.0/KeyboardBatteryTray-v1.0.0-win64.zip) | Compx `3554:FA09` 2.4G 键盘接收器 |

两个旧工具的安装包在 [Releases](https://github.com/shanchagu/OVO/releases)（当前最新 Release 为 `v1.4.0`，内含上述两个旧版 zip）；Hub 源码已入库，安装包尚未上传。二进制不入库。

## 仓库结构

```
.
├── README.md                  # 仓库总说明（本文件）
├── LICENSE
├── .gitignore
├── docs/
│   └── device-support.md      # 设备支持矩阵
└── devices/
    ├── tray-hub/              # BatteryTray Hub（统一托盘：tray_hub/ + providers/）
    ├── mouse-tray/            # 旧版鼠标电量托盘（完整源码 + 图标 + 构建脚本）
    └── keyboard-tray/         # 旧版键盘电量托盘（完整源码 + 图标 + 构建脚本）
```

- 三个工具目录都各自带有 `README.md`、`requirements.txt`、`build.ps1`、入口脚本、测试、工具与图标资源，分别构建、互不依赖。
- `tray-hub/tray_hub/` 放统一模型、显示调度、菜单渲染、原生图标绘制和托盘循环；`tray-hub/providers/` 放鼠标、键盘采集器和 Provider 协议。
- 两个旧工具仍保留自己的 `app/`，Hub 不导入它们；要加耳机、手柄，只需在 `tray-hub/providers/` 写一个新采集器。旧工具不会自动退出，只用一个图标前请先退出旧版并取消旧版自启。

## 快速安装

1. 打开 [Releases](https://github.com/shanchagu/OVO/releases)，按需要的工具下载对应 zip。
2. 解压到任意普通文件夹（桌面、`%LOCALAPPDATA%\Programs` 等）。
3. 运行 `MouseBatteryTray.exe` 或 `KeyboardBatteryTray.exe`。开机自启默认关闭，需要时在托盘右键菜单勾选。

BatteryTray Hub 目前从源码构建（见 [`devices/tray-hub/README.md`](devices/tray-hub/README.md)），发布后同样可以从 Releases 下载。它不会自动退出旧版托盘。

设备支持矩阵（协议、充电状态、休眠行为）见 [docs/device-support.md](docs/device-support.md)。

## 开发与自检

每个工具目录独立构建。统一托盘：

```powershell
cd devices/tray-hub
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe battery_tray_hub.py --selftest
powershell -ExecutionPolicy Bypass -File build.ps1
```

旧版键盘工具同样可以独立构建：

```powershell
cd devices/keyboard-tray
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe keyboard_battery_tray.py --selftest
powershell -ExecutionPolicy Bypass -File build.ps1
```

旧版鼠标工具同理（`cd devices/mouse-tray`，入口 `mouse_battery_tray.py`）。安装、卸载和升级说明见各工具目录内的 README。

## 隐私与发布约定

- 源码进 Git，构建产物（`dist/`、`build/`、`.venv/`、`__pycache__/`、`data/`、`selftest_tmp/`）由 `.gitignore` 排除，二进制只放 Releases。
- 发布包在中性路径 + 独立 venv 中干净构建，并做字符串 / UTF-16 / 字节码 `co_filename` 体检；仓库与产物中不含本机用户名、盘符路径或工作区路径。
- 三个工具均只发送只读电量查询，不写键盘/鼠标设置、灯光或固件。

## 许可

MIT，见 [LICENSE](LICENSE)。
