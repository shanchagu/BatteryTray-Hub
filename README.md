# OVO — 无线外设电量托盘

在 Windows 任务栏托盘显示无线外设电量，不依赖厂商驱动或控制软件。

现在统一使用 **BatteryTray Hub v1.5.1**：经典蓝牙耳机、2.4G 接收器设备、飞智 Xbox 模式手柄和可选 BLE 设备自动发现、去重后共用一个图标，默认只显示最低电量设备，悬停查看全部明细。原来的两个独立托盘已经并入 Hub，只保留作回滚、单独使用和协议参考；新安装不再推荐单独使用它们。

> **2.4G 私有协议说明：** 2.4G 鼠标、键盘和手柄使用厂商私有电量协议，没有统一标准；未内置的型号需要自行添加对应的只读电量协议后才能读取，不保证自动支持。

## 工具一览

| 工具 | 源码目录 | 最新 Release 安装包 | 支持设备 |
| --- | --- | --- | --- |
| BatteryTray Hub（统一托盘，推荐） | [`devices/tray-hub/`](devices/tray-hub/README.md) | [`BatteryTrayHub-v1.5.1-win64.zip`](https://github.com/shanchagu/OVO/releases/download/v1.8.0/BatteryTrayHub-v1.5.1-win64.zip) | 鼠标 / 键盘 / 蓝牙耳机 / 飞智 Xbox 模式手柄等统一托盘；默认最低电量优先、可慢速轮播（15 秒 / 30 秒 / 60 秒 / 5 分钟）、Tooltip 全设备明细；HFP 缓存、2.4G HID 与可选 BLE GATT 自动发现并按物理设备去重；飞智手柄电量经空间站只读管道；支持多接收器、热插拔、延迟首读与 30–60 秒兜底轮询 |
| 鼠标电量托盘（旧版独立，MouseBatteryTray v1.3.0） | [`devices/mouse-tray/`](devices/mouse-tray/README.md) | [`MouseBatteryTray-v1.3.0-win64.zip`](https://github.com/shanchagu/OVO/releases/download/v1.4.0/MouseBatteryTray-v1.3.0-win64.zip) | `1956:3031` 2.4G 接收器 / `1956:3065` USB 有线；**功能已并入 Hub** |
| 键盘电量托盘（旧版独立，KeyboardBatteryTray v1.0.0） | [`devices/keyboard-tray/`](devices/keyboard-tray/README.md) | [`KeyboardBatteryTray-v1.0.0-win64.zip`](https://github.com/shanchagu/OVO/releases/download/v1.4.0/KeyboardBatteryTray-v1.0.0-win64.zip) | Compx `3554:FA09` 2.4G 键盘接收器；**功能已并入 Hub** |

最新 Release `v1.8.0` 提供统一托盘 **BatteryTray Hub v1.5.1**；更早的 Release 保留历史版本和两个旧版独立工具的 zip。旧版继续可用，但只用于回滚、单独运行旧鼠标/旧键盘，或对照协议。二进制不入库，源码都在仓库内。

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
    ├── mouse-tray/            # 旧版鼠标托盘（已并入 Hub，保留独立/回滚）
    └── keyboard-tray/         # 旧版键盘托盘（已并入 Hub，保留独立/回滚）
```

- 三个工具目录都带有 `README.md`、`requirements.txt`、`build.ps1`、入口脚本、测试、工具与图标资源；两个旧工具已在各自 README 顶部标注「已并入 BatteryTray Hub」。
- `tray-hub/tray_hub/` 放统一模型、显示调度、菜单渲染、原生图标绘制和托盘循环；`tray-hub/tray_hub/battery/` 放统一电量模型、HFP / HID / 可选 BLE 通道和聚合器；`tray-hub/providers/` 保留旧版协议采集器与 Hub 适配。
- 两个旧工具仍保留自己的 `app/`，Hub 不导入它们；要加新 2.4G 协议，只需在 `tray-hub/tray_hub/battery/hid_24g.py` 加只读处理器。旧工具不会自动退出，只用一个图标前请先退出旧版并取消旧版自启。

## 快速安装

1. 打开 [Releases](https://github.com/shanchagu/OVO/releases)，下载统一托盘 [`BatteryTrayHub-v1.5.1-win64.zip`](https://github.com/shanchagu/OVO/releases/download/v1.8.0/BatteryTrayHub-v1.5.1-win64.zip)。
2. 解压到任意普通文件夹（桌面、`%LOCALAPPDATA%\Programs` 等）。
3. 运行 `BatteryTrayHub.exe`；开机自启默认关闭，需要时在托盘右键菜单勾选。

只需要旧版独立工具时，仍从上方的 `v1.4.0` 链接下载 `MouseBatteryTray.exe` 或 `KeyboardBatteryTray.exe`。Hub 不会自动退出旧版托盘；只用一个图标前，请先退出旧版并取消旧版自启。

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
