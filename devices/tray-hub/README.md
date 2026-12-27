# BatteryTray Hub

一个托盘图标，统一显示鼠标、键盘和蓝牙耳机的电量，并为以后接入手柄预留了 Provider 接口。

**BatteryTray Hub v1.4.0** 内置鼠标、键盘、蓝牙耳机三个 Provider；手柄的采集器接口已经预留，但还没有对应硬件的协议实现。

原来的 `MouseBatteryTray`（鼠标）和 `KeyboardBatteryTray`（键盘）已并入本工具；它们的独立版仅保留作回滚、单独使用和协议参考，新安装无需再单独下载。

![托盘图标预览](docs/tray-icons-preview.png)

## 功能

- **唯一托盘入口，默认只盯最需要关注的设备**：
  - 平时只显示电量最低、且未在充电的设备；低电量会一直留在图标上。
  - 如果所有候选都在充电，才在充电设备里选电量最低的；同电量按发现顺序稳定选择，不闪。
  - 只有 1 台可接入设备时固定显示；没有可显示设备时显示 `--`。
  - 需要看全部设备时，可在菜单「显示模式」里切到「轮播全部设备」，轮播间隔可选 **15 秒 / 30 秒 / 60 秒 / 5 分钟（默认 30 秒）**。
- **极简数字 + 底部状态条**：
  - 不再有顶部圆标、背景圆盘或外圈环；透明底上只有大号粗体数字和底部 2 px（24×24 下）进度条。
  - 设备身份用**正常状态条颜色**：蓝色＝鼠标、紫色＝键盘、青色＝耳机、橙色＝手柄、灰蓝＝其他。
  - ≤15%：数字和状态条**一起变琥珀黄**；≤10%：数字和状态条**一起变红**。
  - 充电中：状态条变亮蓝色（高亮，不做闪烁；闪烁需要持续重绘 HICON，违背图标缓存原则）。
  - 休眠保留旧读数：数字和状态条一起变灰。没有读数时显示灰色 `--`，只保留空轨道。
  - 状态条从左向右按百分比填充，剩余部分是暗轨道，一眼能扫出大概比例。
  - 不补前导零：9% 显示 `9`、85% 显示 `85`；`100%` 是唯一三位例外，会缩字适配而不是截断。
- **原生像素绘制，不再大图缩小**：
  - 启动托盘前启用 per-monitor-v2 DPI 感知，并通过 `GetSystemMetrics(SM_CXSMICON)` / `SM_CYSMICON` 取真实小图标物理像素；本机 150% 缩放下是 **24×24**，100% 是 16×16，200% 是 32×32。
  - 图标直接在 `16 / 24 / 32 ...` 像素网格上按整数坐标绘制数字和状态条，没有 128→24 的缩放，也没有预乘下采样。
  - 数字专用字体为 **Bahnschrift Bold Condensed**（DIN 风格，Windows 10 1709+ / 11 自带；可变字重 700、字宽 75%），按实际字形取最大字号；系统没有该字体时依次退到 Segoe UI Bold / Arial Bold。
  - 数字与状态条之间固定留 **2 个原生像素**；24×24 下状态条高 2 px，数字目标墨迹高度为 17 px。
- **Tooltip 列出全部设备明细**：
  - 例如 `鼠标: 85% | 键盘: 91% | 耳机: 9%`。
  - 休眠显示 `键盘: 91%（休眠）`，充电显示 `鼠标: 85%（充电中）`，离线显示 `手柄: 离线`。
  - Windows 托盘 `szTip` 上限 127 字符；短种类名使 5–6 台设备仍能完整显示，极端数量才会截断。
- **可选的轮播 / 暂停 / 固定**：
  - 默认模式：最低电量优先，单纯停留但不会自动切换。
  - 开启「轮播全部设备」后：只轮播当前已接入、且成功读到过电量的设备；新出现的低电量设备（≤15% 且不在充电）会立即插队，停留 `min(2 × 轮播间隔, 60 秒)`——普通档位是两倍间隔，5 分钟档位最多占屏 60 秒；同时按电量从低到高排在队首。
  - 低电抢占不会覆盖「固定显示」：固定某台设备后，即使另一台掉到 ≤15% 也不会被抢走；此时仍会通过数字/状态条变色、Tooltip 和低电通知提示。
  - 任意设备子菜单仍可「固定显示该设备」；轮播模式下可「暂停轮播」，恢复后先完整显示当前设备一个间隔再切换。
- **休眠与离线**：
  - 休眠时保留上次读数，图标灰色数字和状态条、菜单和 Tooltip 同步标注；超过 10 分钟仍无新电量就转为离线，移出候选。
  - 离线设备继续留在右键菜单中、置灰显示，底部「重新扫描设备」可立即重试；重新连上并读到电量后自动恢复。
  - 离线超过阈值后不会永久占着图标；不会再出现幽灵条目。
- **低电通知**：沿用旧工具的 15% / 10% 两档，各提醒一次，回充或恢复到 17% 以上才重新触发；充电中不提醒。
- **缓存图标**：只在「显示的设备 / 电量、充电或在线状态变化」时更新 `icon.icon`；相同图标（包括切换回之前那台设备）从 LRU 缓存复用，定时轮询、暂停、无变化时不会反复创建 HICON。缓存键还包含原生尺寸，DPI 变化会重绘。
- **蓝牙耳机（v1.4.0）**：读取 Windows 设置界面已经在用的那一个电量缓存，不另开蓝牙连接、不主动发 HFP 查询；Windows 显示 70% 时这里同步显示 70%。只把当前真正连接的耳机标为在线，之前配对但未连接的设备不会拿旧缓存冒充当前电量。
- **自动刷新节奏**：正常按配置的 10 / 15 / 30 / 60 分钟刷新；有低电设备时最多每 5 分钟刷新；有休眠 / 离线设备时最多每 2 分钟重试。
- **开机自启**：当前用户级 `HKCU\...\Run`，默认关闭，菜单内可勾选。

## 图标设计

| 区域 | 作用 | 规则 |
| --- | --- | --- |
| 大号数字 | 电量百分比 | Bahnschrift Bold Condensed；白色正常，≤15% 琥珀黄、≤10% 红、休眠灰；不补前导零 |
| 底部状态条 | 设备身份 + 电量比例 + 状态 | 正常：鼠标蓝 `#3B82F6` / 键盘紫 `#A855F7` / 耳机青 `#14B8A6` / 手柄橙 `#F97316`；≤15% 与数字一起变琥珀黄 `#FBBF24`；≤10% 一起变红 `#F87171`；充电亮蓝 `#38BDF8`；休眠灰 `#6B7280` |
| 空白 | 背景 | 透明，没有顶部圆标、没有背景圆盘、没有外圈环 |

- 状态条高度：`max(2, round(pixels × 0.10))`；24×24 下是 2 px，与数字之间固定留 2 px。
- 数字区域：最大宽度 `pixels − 2`，目标高度 `min(pixels − bar_h − 2, round(pixels × 0.70))`。
- 24×24 的典型墨迹：`85` 用 24 px 字号、墨迹 20×17 px；`9` 用 24 px 字号、墨迹 9×17 px；`100` 降到 20 px 字号、墨迹 21×14 px。数字字体均按实际字形拟合，不用固定 pt 值。

正常状态示例如下（24×24 原生像素放大 4 倍显示，未做平滑处理）：

- 鼠标 85%：白色数字 + 蓝色填充条
- 键盘 91%：白色数字 + 紫色填充条
- 耳机 76%：白色数字 + 青色填充条
- 手柄 88%：白色数字 + 橙色填充条
- 手柄 15%：琥珀黄数字 + 琥珀黄条
- 耳机 9%：红色数字 + 红色条
- 鼠标 70%：充电中，白色数字 + 亮蓝条
- 键盘 91%（休眠）：灰色数字 + 灰色条
- 无读数：灰色 `--` + 空轨道

## 布局与字体验证

24×24 下：状态条高 2 px、与数字间隔 2 px；数字可用区域高度 20 px，最大宽度 22 px。`85` 的墨迹是 20×17 px，左右各留 2 px、上方留 3 px、距状态条 2 px；`9` 是 9×17 px；`100` 是 21×14 px。

![Bahnschrift 与 Segoe UI Bold 对比](docs/tray-font-compare.png)

上图为同一套 24×24 参数、相同放大方式的字体验证：Bahnschrift Bold Condensed 的 `85` 用 24 px 字号、墨迹 20×17 px；静态 `segoeuib.ttf` 因字面更宽只能降到 19 px 字号、墨迹 22×13 px，`100` 更是降到 13 px 字号、墨迹 22×10 px。两条渲染都没有明显可变轴 hinting 崩坏；保留 Bahnschrift Bold Condensed，以换取小尺寸下更高的数字可读性。

## 右键菜单

```text
已识别 2 台 · 已接入 2 台
鼠标  ·  85%  ·  2.4G 接收器            ▸ 详情 / 固定显示 / 立即刷新
键盘  ·  休眠  ·  上次 91%              ▸ 详情 / 固定显示 / 立即刷新
手柄  ·  离线                            （灰显，不可点击）
────────────────────────
显示模式                              ▸ 最低电量优先 / 轮播全部设备
暂停轮播                                （仅轮播模式可用）
轮播间隔                              ▸ 15 秒 / 30 秒 / 60 秒 / 5 分钟（仅轮播模式可用）
固定显示                              ▸ 自动选择 / 鼠标 / 键盘 / 离线设备（灰显）
电量刷新间隔                          ▸ 10 / 15 / 30 / 60 分钟
────────────────────────
重新扫描设备
开机自启（当前用户）
────────────────────────
退出
```

设备子菜单里会列出：设备名、在线状态和最后在线时间、电量、连接方式、充电状态、最后更新时间、休眠 / 离线原因。

## 蓝牙耳机（v1.4.0）

当前实测设备是 **Sony WH-CH520**：Windows 蓝牙界面显示 70% 时，Hub 从系统属性中读到同一个 70%。测试时同机未连接的 SRS-XB100 也残留着旧的 40%，因此采集器不会只凭属性存在就报在线。

### 它走的是什么协议

- 这是经典蓝牙的 **HFP（Hands-Free Profile）** 电量上报，不是 2.4G 接收器的厂商 HID 协议，也不是这条链路上的 BLE GATT Battery Service。
- 耳机通过 HFP 向 Windows 上报电量，Windows 把它缓存在 `Hands-Free AG` 设备节点的 `DEVPKEY_Bluetooth_Battery`（`{104EA319-6EE2-4701-BD47-8DDBF425BBE5}` 属性 2）里，系统设置和蓝牙快捷开关显示的就是这个值。
- 本实现只读 Windows 已经缓存的值，不建立蓝牙连接、不发送 HFP 命令、不主动唤醒耳机。因此系统界面能看到电量是前提；系统还没收到电量的设备，Hub 不会凭空算出来。
- 连接状态另由 Windows Classic Bluetooth 的 `BluetoothFindFirstDevice` / `fConnected` 判断。耳机断开后，缓存值可能还在；Provider 会忽略这个旧值，并在之前见过该耳机时保留名称、把条目转为离线。
- 连接 / 断开会在 2 秒内的拓扑检查中被发现，立即触发一次刷新；电量本身的刷新仍遵循 Hub 的「电量刷新间隔」，也可以右键「立即刷新」。
- HFP 这个缓存值不提供充电状态，所以耳机只显示「充电状态未知」，不会出现充电条。耳机电量降到 15% / 10% 时仍会参与 Hub 的低电通知。

协议依据：[Microsoft Bluetooth Accessory Guidelines](https://learn.microsoft.com/en-us/windows-hardware/design/accessory-guidelines/bluetooth-accessory-guidelines/microsoft_bluetooth_accessory_guidelines_version_1.0.pdf) 中 HFP 电量上报一节；Windows 属性键与 `Hands-Free AG` 节点由本机实测确认。

### 支持范围

- 通用支持：在 Windows 蓝牙界面中能看到电量、使用经典蓝牙 HFP 电量缓存的耳机。
- 当前只适配 Classic Bluetooth HFP 的 Windows 缓存。仅通过 BLE GATT Battery Service（`0x180F` / `0x2A19`）暴露电量、Windows 属性里也没有这个缓存值的纯 BLE 耳机，尚未接入。
- 同一台电脑连接多副此类耳机时，Provider 会按蓝牙地址分别列出；未连接过的耳机不会在启动时凭空出现。
- 诊断探针：`tools/probe_bluetooth_battery.py` 可打印配对的 Classic 设备、HFP 电量节点和 Provider 生成的 Observation。

## 安装与使用

从 [Releases](https://github.com/shanchagu/OVO/releases/download/v1.6.0/BatteryTrayHub-v1.4.0-win64.zip) 下载 `BatteryTrayHub-v1.4.0-win64.zip`，解压后运行 `BatteryTrayHub.exe`，托盘即出现一个图标。

旧版 `MouseBatteryTray` / `KeyboardBatteryTray` 仍保留在仓库里，方便回滚。**Hub 不会自动关闭旧程序**；要只留下一个图标，请先在旧托盘菜单里退出旧版，并取消旧版的开机自启，再运行 Hub 并勾选 Hub 的开机自启。

运行时数据默认写在程序旁的 `data/`（不可写时退到 `%LOCALAPPDATA%\BatteryTrayHubData`），里面有 `config.json`、`state.json` 和 `logs/app.log`。首次启动或旧配置升级后，`rotation_enabled` 默认是 `false`，即最低电量优先；旧的 3 / 4 / 5 秒轮播配置会回落到新的默认 30 秒。

## 仓库位置

```text
devices/tray-hub/
├── battery_tray_hub.py        # 入口脚本
├── build.ps1                  # PyInstaller 打包
├── requirements.txt
├── tray_hub/
│   ├── models.py              # Device / DeviceObservation / 状态判定
│   ├── scheduler.py           # 最低电量优先、轮播、暂停、固定、低电插队（纯逻辑）
│   ├── hub.py                 # 轮询总管、状态机、设置、提醒
│   ├── state.py               # 配置、持久化、低电阈值与刷新间隔
│   ├── menu.py                # 菜单和全设备 Tooltip 渲染
│   ├── icons.py               # 原生像素数字+状态条、Bahnschrift 字体与 LRU 缓存
│   └── app.py                 # 托盘循环、单实例、自启、自检
├── providers/
│   ├── base.py                # Provider 协议
│   ├── mouse.py               # 1956:3031 / 1956:3065 鼠标采集器
│   ├── keyboard.py            # 3554:FA09 键盘采集器
│   ├── headset.py             # Windows HFP 蓝牙耳机采集器
│   └── __init__.py            # 注册默认采集器
├── tests/                     # 154 项单元、协议、Windows 蓝牙与图标测试
├── tools/make_assets.py、probe_bluetooth_battery.py
├── assets/app_icon.ico
└── docs/tray-icons-preview.png、tray-font-compare.png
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
- `kind`：`mouse / keyboard / headset / gamepad / other`，决定正常状态条颜色和中文称呼。
- `percent / charging`：最近一次成功读到的电量与充电状态；`charging=None` 表示协议无法判断。
- `transport`：`2.4G 接收器 / USB 有线 / 蓝牙` 等，仅用于显示。
- `updated_at`：最近一次成功读到电量的时间。
- `last_seen`：最近一次确认设备在线的电量读数时间；设备休眠时**不会**被刷新，否则幽灵条目永远不会过期。
- `status`：`online / sleeping / offline`。
  - `online`：本次轮询拿到了电量；
  - `sleeping`：采集器能看到接收器 / 设备，但本次没拿到电量，保留上次读数；
  - `offline`：设备 / 接收器不存在，或休眠超过 10 分钟，或采集器异常。

默认显示选择规则：所有「已接入且至少读到过一次电量」的设备里，优先选未充电的；这些设备中取 `percent` 最小的。若全部充电，则在充电设备中取最小。`charging=True` 不参与 `low` 告急排序；`sleeping` 的旧读数仍可被选中，但它用灰色数字和灰色条标记为陈旧的最后读数。

## 加一个新 Provider

以手柄为例，在 `providers/gamepad.py` 里写一个类，不需要改菜单、调度或托盘代码：

```python
from providers.base import ProviderInfo
from tray_hub.models import DeviceKind, DeviceObservation


class GamepadProvider:
    id = "gamepad"
    info = ProviderInfo(id, "无线手柄")

    def poll(self, now: float) -> list[DeviceObservation]:
        # 只做只读查询；把接收器 / 设备枚举结果转成 Observation。
        return [
            DeviceObservation(
                id="gamepad:aa-bb-cc-dd",
                name="我的手柄",
                kind=DeviceKind.GAMEPAD,
                percent=88,
                charging=None,
                transport="2.4G 接收器",
                present=True,
                note="",
            )
        ]

    def topology_signature(self) -> tuple[object, ...]:
        # 插拔 / 配对变化时返回不同的值即可，Hub 会立即重扫。
        return (("gamepad", "aa-bb-cc-dd"),)
```

然后在 `providers/__init__.py` 的 `default_providers()` 里追加：

```python
return [MouseProvider(), KeyboardProvider(), HeadsetProvider(), GamepadProvider()]
```

要点：

- 一个 Provider 可以返回多台设备；`id` 必须稳定，否则固定显示和提醒状态会对不上。
- 新 `kind` 需要扩展 `DeviceKind` 与 `icons.py` 的状态条配色表；现有 `DeviceKind` 已包含耳机和手柄。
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
| 蓝牙耳机（WH-CH520 实测） | Windows Classic Bluetooth，`Hands-Free AG` 节点 | HFP 电量缓存 `DEVPKEY_Bluetooth_Battery`；只读，不发 HFP 查询 | 未知 | 断开即离线，不采用残留缓存；上次读数保留在菜单中 |

协议来源和设备限制见 [设备支持矩阵](../../docs/device-support.md) 与旧工具 README。

## 已知边界

- 设备身份只靠状态条颜色；低电时状态条按告警色覆盖、充电时按亮蓝色覆盖，这是有意让状态优先于设备色。菜单和 Tooltip 始终显示设备名称。
- 充电中若同时低于 15%，数字仍按低电显示琥珀黄/红，状态条则显示亮蓝充电色；这样能同时看出「在充」和「偏低」。
- 不做闪烁动画：亮蓝色高亮已能表达充电，并避免为动画持续重绘 HICON。
- Windows 原生托盘菜单没有逐项自定义颜色的能力；菜单里的「标灰」是用禁用项实现的，离线设备因此不能再从该行点「立即刷新」，请用底部「重新扫描设备」。
- 键盘的 BY 协议不提供已证实的充电位，所以键盘只显示「充电状态未知」，不会出现充电条；充电中也不会触发低电提醒。
- 蓝牙耳机只读取 Windows HFP 缓存：充电状态未知；纯 BLE GATT 电量设备尚未支持；刷新上限取决于 Windows 收到耳机电量的时间。`DEVPKEY_Bluetooth_Battery` 在断开后可能继续保留旧值，因此 Provider 会把未连接的已知耳机判为离线，而不会把旧值当作在线读数。
- Tooltip 受 Windows `szTip` 的 127 字符限制；设备极多时末尾会被截断，这是系统限制。
- `100%` 会以三位数字显示并自动缩小字号；其余电量直接显示整数（如 `9`、`85`）。
- 鼠标型号名映射来自旧工具（`0x01` 本地显示为 RM65 Ultra），不是唯一零售型号识别。
- 只有 Windows 支持托盘运行；其他系统可以运行纯逻辑单元测试，`main()` 会直接返回 2。

## 许可

MIT，见仓库根目录 [LICENSE](../../LICENSE)。
