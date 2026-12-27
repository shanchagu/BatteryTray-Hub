# BatteryTray Hub

一个托盘图标，统一轮播鼠标、键盘以及以后接入的蓝牙耳机、手柄电量。

**BatteryTray Hub v1.0.0** 内置的是鼠标和键盘两个 Provider；耳机、手柄的采集器接口已经预留，但还没有对应硬件的协议实现。

![托盘图标预览](docs/tray-icons-preview.png)

## 功能

- **唯一托盘入口**：所有设备共用一个图标；图标左上角的 `M / K / H / G` 圆角标表示鼠标 / 键盘 / 耳机 / 手柄。
- **防眼花轮播**：
  - 只轮播当前已接入、且至少成功读到过一次电量的设备；
  - 只有 1 台可轮播设备时固定显示，不切换；
  - 轮播间隔可选 3 / 4 / 5 秒，默认 4 秒；
  - 可以「暂停轮播」，也可以在任意设备子菜单里「固定显示该设备」；
  - 新出现的低电量设备（≤20% 且不在充电）会立即插队，并停留两个轮播间隔；同时按电量从低到高排在队首。
- **低电与充电提示**：
  - ≤20%：电量数字和底部电量条变琥珀色；
  - ≤10%：变红色；
  - 充电中：右上角显示蓝色闪电、底部电量条变蓝；
  - 沿用旧工具的低电通知：15% / 10% 各提醒一次，回充或恢复到 17% 以上才重新触发。
- **休眠不丢读数**：设备进入休眠时保留上次电量并用灰色显示，提示里注明「休眠，上次读数」；超过 10 分钟仍无新电量就转为离线，移出轮播。
- **离线不删除记录**：离线设备继续留在右键菜单中、置灰显示，底部「重新扫描设备」可立即重试；重新连上并读到电量后自动恢复。
- **悬停摘要**：例如 `当前：鼠标 85%｜共 3 台已接入`；暂停、固定、低电、休眠时都会在摘要里注明。
- **缓存图标**：只在「切换到另一台设备 / 电量、充电或在线状态变化」时更新 `icon.icon`；相同图标从 LRU 缓存复用，定时轮询或空转时不会反复创建 HICON。
- **自动刷新节奏**：正常按配置的 10 / 15 / 30 / 60 分钟刷新；有低电设备时最多每 5 分钟刷新；有休眠 / 离线设备时最多每 2 分钟重试。
- **开机自启**：当前用户级 `HKCU\...\Run`，默认关闭，菜单内可勾选。

## 右键菜单

```text
已识别 2 台 · 已接入 2 台
鼠标  ·  85%  ·  2.4G 接收器            ▸ 详情 / 固定显示 / 立即刷新
键盘  ·  休眠  ·  上次 91%              ▸ 详情 / 固定显示 / 立即刷新
手柄  ·  离线                            （灰显，不可点击）
────────────────────────
暂停轮播
轮播间隔                              ▸ 3 秒 / 4 秒 / 5 秒
固定显示                              ▸ 自动轮播 / 鼠标 / 键盘 / 离线设备（灰显）
电量刷新间隔                          ▸ 10 / 15 / 30 / 60 分钟
────────────────────────
重新扫描设备
开机自启（当前用户）
────────────────────────
退出
```

设备子菜单里会列出：设备名、在线状态和最后在线时间、电量、连接方式、充电状态、最后更新时间、休眠 / 离线原因。

## 安装与使用

发布后可从 [Releases](https://github.com/shanchagu/OVO/releases) 下载 `BatteryTrayHub-v1.0.0-win64.zip`，解压后运行 `BatteryTrayHub.exe`，托盘即出现一个图标。如果 Releases 页还没有这个包，可按下面「开发与构建」从源码打包。

旧版 `MouseBatteryTray` / `KeyboardBatteryTray` 仍保留在仓库里，方便回滚。**Hub 不会自动关闭旧程序**；要只留下一个图标，请先在旧托盘菜单里退出旧版，并取消旧版的开机自启，再运行 Hub 并勾选 Hub 的开机自启。

运行时数据默认写在程序旁的 `data/`（不可写时退到 `%LOCALAPPDATA%\BatteryTrayHubData`），里面有 `config.json`、`state.json` 和 `logs/app.log`。

## 仓库位置

```text
devices/tray-hub/
├── battery_tray_hub.py        # 入口脚本
├── build.ps1                  # PyInstaller 打包
├── requirements.txt
├── tray_hub/
│   ├── models.py              # Device / DeviceObservation / 状态判定
│   ├── scheduler.py           # 轮播、暂停、固定、低电插队（纯逻辑）
│   ├── hub.py                 # 轮询总管、状态机、设置、提醒
│   ├── state.py               # 配置、持久化、低电阈值与刷新间隔
│   ├── menu.py                # 菜单和提示文字渲染
│   ├── icons.py               # 64px 图标绘制与 LRU 缓存
│   └── app.py                 # 托盘循环、单实例、自启、自检
├── providers/
│   ├── base.py                # Provider 协议
│   ├── mouse.py               # 1956:3031 / 1956:3065 鼠标采集器
│   ├── keyboard.py            # 3554:FA09 键盘采集器
│   └── __init__.py            # 注册默认采集器
├── tests/                     # 104 项单元与协议测试
├── tools/make_assets.py
├── assets/app_icon.ico
└── docs/tray-icons-preview.png
```

## 统一数据模型

Provider 只返回最简的 `DeviceObservation`：

```python
DeviceObservation(
    id, name, kind, percent, charging, transport, present, note
)
```

Hub 把它整理成 UI 使用的 `Device`：

```python
Device(
    id, name, kind, percent, charging, transport, updated_at,
    status, last_seen, note
)
```

- `id`：稳定且全局唯一的设备 ID，建议带 Provider 前缀，例如 `mouse:a4tech-1956`。
- `kind`：`mouse / keyboard / headset / gamepad / other`，决定角标和中文称呼。
- `percent / charging`：最近一次成功读到的电量与充电状态；`charging=None` 表示协议无法判断。
- `transport`：`2.4G 接收器 / USB 有线 / 蓝牙` 等，仅用于显示。
- `updated_at`：最近一次成功读到电量的时间。
- `last_seen`：最近一次确认设备在线的电量读数时间；设备休眠时**不会**被刷新，否则幽灵条目永远不会过期。
- `status`：`online / sleeping / offline`。
  - `online`：本次轮询拿到了电量；
  - `sleeping`：采集器能看到接收器 / 设备，但本次没拿到电量，保留上次读数；
  - `offline`：设备 / 接收器不存在，或休眠超过 10 分钟，或采集器异常。

## 加一个新 Provider

以耳机为例，在 `providers/headset.py` 里写一个类，不需要改菜单、轮播或托盘代码：

```python
from providers.base import ProviderInfo
from tray_hub.models import DeviceKind, DeviceObservation


class HeadsetProvider:
    id = "headset"
    info = ProviderInfo(id, "蓝牙耳机")

    def poll(self, now: float) -> list[DeviceObservation]:
        # 只做只读查询；把接收器 / 设备枚举结果转成 Observation。
        return [
            DeviceObservation(
                id="headset:aa-bb-cc-dd",
                name="我的耳机",
                kind=DeviceKind.HEADSET,
                percent=76,
                charging=None,
                transport="蓝牙",
                present=True,
                note="",
            )
        ]

    def topology_signature(self) -> tuple[object, ...]:
        # 插拔 / 配对变化时返回不同的值即可，Hub 会立即重扫。
        return (("headset", "aa-bb-cc-dd"),)
```

然后在 `providers/__init__.py` 的 `default_providers()` 里追加：

```python
return [MouseProvider(), KeyboardProvider(), HeadsetProvider()]
```

要点：

- 一个 Provider 可以返回多台设备；`id` 必须稳定，否则固定显示和提醒状态会对不上。
- 设备休眠时返回 `present=True, percent=None`，不要报 0%；
- 接收器拔掉时返回 `present=False`；
- 不要主动唤醒设备或写任何固件 / 灯效设置，只发只读电量查询；
- `poll(now)` 要自己处理后端异常并尽量返回结果；Hub 会隔离抛出的异常，但那次轮询会把该 Provider 的设备标为离线。

## 开发与构建

```powershell
cd devices/tray-hub
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe battery_tray_hub.py --selftest
battery_tray_hub.py --version
powershell -ExecutionPolicy Bypass -File build.ps1
```

`build.ps1` 会把图标和预览重新生成到 `assets/`、`docs/`，产物在 `dist/BatteryTrayHub/BatteryTrayHub.exe`。所有 `dist/ build/ .venv/ data/ selftest_tmp/ __pycache__/` 都被 `.gitignore` 排除。

## 当前支持矩阵

| 设备 | 接收器 / 接口 | 电量协议 | 充电状态 | 休眠行为 |
| --- | --- | --- | --- | --- |
| 双飞燕鼠标 | `1956:3031` 2.4G；`1956:3065` USB 有线 | `FF02:0001` 写 + `FF01:0001` 读，`06 56 <percent> <charging>` | 有 | 保留上次读数；10 分钟后离线 |
| 凌豹 / Compx 键盘 | `3554:FA09` 2.4G | `FF02:0002` 报告 `0x13`、命令 `0x4A`（只读 BY） | 未知（无已证实充电位） | 0% 视为休眠；保留上次读数；10 分钟后离线 |

协议来源和设备限制见 [设备支持矩阵](../../docs/device-support.md) 与旧工具 README。

## 已知边界

- Windows 原生托盘菜单没有逐项自定义颜色的能力；菜单里的「标灰」是用禁用项实现的，离线设备因此不能再从该行点「立即刷新」，请用底部「重新扫描设备」。
- 键盘的 BY 协议不提供已证实的充电位，所以键盘只显示「充电状态未知」，不会出现闪电或蓝色充电条。
- 鼠标型号名映射来自旧工具（`0x01` 本地显示为 RM65 Ultra），不是唯一零售型号识别。
- 只有 Windows 支持托盘运行；其他系统可以运行纯逻辑单元测试，`main()` 会直接返回 2。

## 许可

MIT，见仓库根目录 [LICENSE](../../LICENSE)。
