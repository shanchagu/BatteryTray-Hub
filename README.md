# OVO — 无线外设电量托盘

在 Windows 任务栏托盘直接显示无线鼠标 / 键盘电量，不依赖厂商驱动或控制软件。

## 工具一览

| 工具 | 源码目录 | 最新 Release 安装包 | 支持设备 |
| --- | --- | --- | --- |
| 鼠标电量托盘（MouseBatteryTray v1.3.0） | [`devices/mouse-tray/`](devices/mouse-tray/README.md) | [`MouseBatteryTray-v1.3.0-win64.zip`](https://github.com/shanchagu/OVO/releases/download/v1.4.0/MouseBatteryTray-v1.3.0-win64.zip) | `1956:3031` 2.4G 接收器 / `1956:3065` USB 有线 |
| 键盘电量托盘（KeyboardBatteryTray v1.0.0） | [`devices/keyboard-tray/`](devices/keyboard-tray/README.md) | [`KeyboardBatteryTray-v1.0.0-win64.zip`](https://github.com/shanchagu/OVO/releases/download/v1.4.0/KeyboardBatteryTray-v1.0.0-win64.zip) | Compx `3554:FA09` 2.4G 键盘接收器 |

两个工具的安装包都放在 [Releases](https://github.com/shanchagu/OVO/releases)（当前最新为 `v1.4.0`，同一 Release 内含上述两个 zip）；源码在仓库中，二进制不入库。

## 仓库结构

```
.
├── README.md                  # 仓库总说明（本文件）
├── LICENSE
├── .gitignore
├── docs/
│   └── device-support.md      # 设备支持矩阵
└── devices/
    ├── mouse-tray/            # 鼠标电量托盘（完整源码 + 图标 + 构建脚本）
    └── keyboard-tray/         # 键盘电量托盘（完整源码 + 图标 + 构建脚本）
```

- 两个工具目录完全对称、互不依赖：各自带有 `README.md`、`requirements.txt`、`build.ps1`、入口脚本、`app/`、`tests/`、`tools/`、`assets/`、`docs/`。
- 仓库根目录不再放某个工具专属的 `requirements.txt` 或 `build.ps1`；依赖与构建各自在本工具目录内完成。
- 目前没有抽公共模块；两套托盘代码各自独立，后续如有需要再引入 `shared/`。

## 快速安装

1. 打开 [Releases](https://github.com/shanchagu/OVO/releases)，按需要的工具下载对应 zip。
2. 解压到任意普通文件夹（桌面、`%LOCALAPPDATA%\Programs` 等）。
3. 运行 `MouseBatteryTray.exe` 或 `KeyboardBatteryTray.exe`。开机自启默认关闭，需要时在托盘右键菜单勾选。

设备支持矩阵（协议、充电状态、休眠行为）见 [docs/device-support.md](docs/device-support.md)。

## 开发与自检

每个工具目录独立构建，以键盘工具为例：

```powershell
cd devices/keyboard-tray
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe keyboard_battery_tray.py --selftest
powershell -ExecutionPolicy Bypass -File build.ps1
```

鼠标工具同理（`cd devices/mouse-tray`，入口 `mouse_battery_tray.py`）。安装与卸载说明见各工具目录内的 README。

## 隐私与发布约定

- 源码进 Git，构建产物（`dist/`、`build/`、`.venv/`、`__pycache__/`、`data/`、`selftest_tmp/`）由 `.gitignore` 排除，二进制只放 Releases。
- 发布包在中性路径 + 独立 venv 中干净构建，并做字符串 / UTF-16 / 字节码 `co_filename` 体检；仓库与产物中不含本机用户名、盘符路径或工作区路径。
- 两个工具均只发送只读电量查询，不写键盘/鼠标设置、灯光或固件。

## 许可

MIT，见 [LICENSE](LICENSE)。
