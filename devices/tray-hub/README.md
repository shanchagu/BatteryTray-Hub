# BatteryTray Hub

一个 Windows 托盘图标，统一显示已接入设备的电量。**BatteryTray Hub v2.0.7** 把 2.4G 私有协议从核心代码中移除：核心只提供 HID 发现、分组、查询、读取和句柄管理，具体厂商协议由外部 `profiles/` JSON 规则或 `bridges/` 外部桥接 Provider 提供。

> **2.4G 私有协议边界：** 2.4G 鼠标、键盘和手柄使用厂商私有电量协议，没有统一标准。本仓库的 Hub 核心**不内置任何厂商 2.4G 电量解析分支，也不附带厂商 Profile**；仅提供通用 HID 发现 / 读写通道与外部 Profile 扩展点。未匹配规则的设备默认显示**「已连接（无电量协议）」**，这是预期降级，不是 Bug。

![托盘图标预览](docs/tray-icons-preview.png)

## 功能

- **一个托盘入口**：默认只显示电量最低、未在充电的设备；可选 15 秒 / 30 秒 / 60 秒 / 5 分钟轮播，支持暂停、固定显示、低电 15% / 10% 两档提醒和开机自启。
- **原生像素图标**：大号粗体数字 + 底部状态条，支持原生 16 / 24 / 32 像素尺寸；≤15% 琥珀黄、≤10% 红色、充电亮蓝、休眠灰、无读数空轨道。
- **经典蓝牙 HFP**：按归一化 MAC 合并蓝牙主节点、音频 Endpoint 与 Hands-Free AG 节点，只读 Windows 电量缓存。当前实测 Sony WH-CH520 为 70%。属性缺失或 HFP 节点消失时不会复用旧百分比。
- **可选 BLE GATT**：默认不安装 `bleak`；设置 `BATTERY_HUB_BLE=1` 并安装 `requirements-ble.txt` 后，对广播 `0x180F` 的设备主动读取 `0x2A19`。
- **通用 2.4G HID 引擎**：按 PnP ContainerId / 完整 USB 实例路径分组，Profile 的 VID/PID 与目标 Usage 在每个子 HID 接口上逐一匹配并读取，支持 Feature Report、Input Report、Feature/Output 查询、Report ID、签名前缀、offset/mask/scale 和合法区间；同型号两个接收器按实例路径隔离。
- **外部 Profile**：`profiles/*.json` 在启动和手动刷新时加载；单个文件或单条规则解析失败只隔离该项并写日志，不影响其他规则。
- **按物理接收器合并**：同一 DEVPKEY_Device_ContainerId（忽略空值和全零值）下的全部 HID 子接口合并为一条记录；ContainerId 不可用时用去掉 `&MI_xx` / HID 子节点后缀的父级 USB 实例路径分组。无论接收器暴露几个 MI_00 / MI_01 / MI_02，都只生成 1 条设备记录，不再拆出多条鼠标或键盘。
- **合并后统一角色**：产品名 / PnP 友好名能明确识别为鼠标（例如 `Wired Gaming Mouse`）时保留鼠标；否则按键盘 Usage `0x01/0x06` > 鼠标 `0x01/0x02` > 手柄 `0x01/0x04` 或 `0x01/0x05` 的优先级决定唯一角色。同一接收器的兼容键盘集合不会把鼠标接收器改名为键盘。
- **发现与准入解耦**：HID 枚举、ContainerId 归并和角色识别不依赖 Profile 命中；无 Profile 时只把 `BatteryPercent` 置空并标 `NoProfile`，不会跳过或丢弃鼠标 / 键盘 / 手柄 / 耳机记录。只有无法识别为上述角色的其他 HID 节点才受「显示未识别设备」开关控制。
- **Profile 不串角色**：外部规则的 `kind` 必须匹配设备角色（或为 `other`）；删除键盘规则不会让同一接收器的鼠标规则接管，也就不会出现“键盘消失、鼠标恢复”。
- **连接方式识别**：按 `bus_type=2` / `BTHENUM` → 蓝牙 HID；Profile 显式 `"transport": "2.4g"` → 2.4G 接收器；产品名含 `2.4G` / `Wireless Receiver` → 2.4G 接收器；其余 USB HID → USB 有线。菜单可选「显示 USB 未知连接」把最后的兜底显示为“USB HID（有线/接收器未知）”。
- **名称 / 角色回退**：Profile 名称 > 非泛化产品串 > Windows PnP 友好名 > 角色默认名（`2.4G 鼠标/键盘/手柄/耳机`），不会把 `USB DEVICE` 之类占位名直接展示到主菜单。
- **键盘兜底扫描**：角色识别同时检查 `UsagePage 0x01 / Usage 0x06` 键盘集合、PnP 友好名 / 产品串中的角色关键字，以及同一接收器的 Consumer Control 关联节点；即使某个 HID 句柄被占用、PnP 映射缺失，也会走路径回退而不是静默漏扫。
- **统计口径**：主菜单标题的「已识别」直接取最终过滤 / 合并后的渲染列表长度；「已接入」取其中 `status∈{online,sleeping}` 的数量，不再引用可能包含隐藏设备或未合并子项的缓存计数。
- **降级不丢设备**：未匹配规则 → `ConnectionState=Connected, BatteryPercent=null, StatusReason=NoProfile`；规则匹配但读取失败 / 数据越界 → `Connected, null, Unsupported`。UI 统一显示「已连接（无电量协议）」。
- **热插拔与句柄**：设备接入 / 重新插入后延迟 2 秒首读，已匹配设备按“电量刷新间隔”轮询（默认 45 秒，可设到 1 小时）；LogicalKey 或物理会话迁移后立即重新触发一次 `TryReadBattery()`，不复用旧的“无电量协议”缓存；拔掉后清空当前值并置离线；每次 HID 查询在 `finally` 中关闭全部句柄。
- **可区分日志**：每次 2.4G 读取输出 `[24G-Battery] LogicalKey=<key> MatchedProfile=<id|-> ChildCount=<n> ReadResult=<Matched|NoProfile|AccessDenied|ParseError>`，用于区分未匹配规则、权限不足、协议解析失败和读取成功。
- **发现丢弃日志**：真正无法归组的条目输出 `[Discover-Drop] Reason=<原因> ContainerId=<id> VidPid=<VID:PID> UsagePage=<page> Usage=<usage> Role=<role>`；PnP 映射暂时缺失但能从路径/ContainerId 恢复的条目不会被丢弃。
- **外部桥接 Provider**：可从程序旁 `bridges/` 目录加载用户自己的本地工具 / 服务适配器，与 HFP、HID 规则引擎和 BLE 并列注册；核心不导入厂商库。

## 2.4G HID 规则引擎负责什么

核心代码 `tray_hub/battery/hid_24g.py` 只做通用工作：

- 枚举 `GUID_DEVINTERFACE_HID`（通过 hidapi）的全部接口，不先按 Profile 或候选 Usage 过滤；只有缺少 DevicePath 等无法归组的条目才记录 `[Discover-Drop]` 并跳过。
- 用 Windows PnP 的非空非全零 ContainerId，或去掉 `&MI_xx` / HID 子节点后缀的父级 USB 实例路径，把同一接收器的全部 HID 集合归并为一条记录，并保留每个子接口的 DevicePath、UsagePage 与 Usage。
- 在合并组的全部子接口上匹配角色相符的外部 Profile（VID/PID 与 target Usage），打开短生命周期 HID 句柄，按规则发送查询并读取 Feature / Input Report；不拿父 USB 节点的单一身份代替子接口。
- 维护在线、延迟首读、轮询、断开和 `StatusReason`；不包含任何 VID、PID、报告字节或偏移量常量。

它**不负责**识别加密包、生成厂商动态校验、安装驱动或调用厂商 SDK。这类能力只能通过外部桥接 Provider 对接已有工具 / 服务。

## Profile 契约

规则文件放在程序旁 `profiles/` 目录（或环境变量 `BATTERY_HUB_PROFILES` 指向的目录），文件后缀为 `.json`。一个文件可以是一个规则对象，也可以是规则数组；数组里某条非法时只跳过该条。完整字段说明见 [profiles/README.md](profiles/README.md)。

下面是最小可复制模板，全部是占位值，**不是任何真实厂商的协议**：

```json
{
  "id": "my-2g-mouse",
  "name": "我的 2.4G 鼠标",
  "kind": "mouse",
  "vid": "0x1234",
  "pid": "0x5678",
  "usagePage": "0xFF00",
  "usage": "0x0001",
  "reportId": 0,
  "reportType": "input",
  "offset": 2,
  "mask": 255,
  "scale": 1,
  "min": 0,
  "max": 100
}
```

- `vid` / `pid`、`usagePage` / `usage` 支持十进制或 `0x` 十六进制。
- `reportId=0` 表示没有 Report ID；`reportType` 只能是 `input` 或 `feature`。
- 电量计算：`round((report[offset] & mask) * scale)`，结果必须落在 `min..max` 且为 0–100；否则按读取失败处理。
- 可选 `signature`（报告开头十六进制前缀）、`reportLength`（Feature 最大读取长度）、`query`（先发送 Feature 或 Output 查询；`data` 是完整十六进制帧）。
- 只有明文 Input / Feature Report 的字节提取；加密包、动态校验或厂商服务请走 `bridges/`。

## 降级状态与 UI

| 情况 | `ConnectionState` | `BatteryPercent` | `StatusReason` | UI |
| --- | --- | --- | --- | --- |
| Profile 读到合法电量 | `Connected` | 0–100 | `Ok` | 正常电量 |
| 没有匹配任何规则 | `Connected` | `null` | `NoProfile` | 已连接（无电量协议） |
| 有规则但读取失败 / 数据越界 / 访问被拒绝 | `Connected` | `null` | `Unsupported` | 已连接（无电量协议），详情给出失败原因 |
| 设备被拔掉 / 断开 | `Disconnected` | `null` | `Disconnected` | 离线，保留最后更新时间但不冒充当前电量 |

没有匹配规则的设备**不会再从列表消失**。例如飞智 Xbox 模式手柄、未适配的 2.4G 接收器都会显示为已连接但没有电量协议；这属于设计内的边界，不应被当作“搜不到”来报 Bug。

## 外部桥接 Provider

`tray_hub/battery/bridge.py` 定义可选桥接接口。把导出了 `create_provider()` 或 `create_source()` 的 Python 模块放到程序旁 `bridges/`（或 `BATTERY_HUB_BRIDGES`）即会与内置通道并列注册；单个模块失败只跳过它自己。接口模板和记录约定见 [bridges/README.md](bridges/README.md)。发布包不附带任何厂商桥接实现。

## 经典蓝牙 HFP

- 读取 Windows 已缓存的 HFP 电量：`Hands-Free AG` 节点的 `DEVPKEY_Bluetooth_Battery`（`{104EA319-6EE2-4701-BD47-8DDBF425BBE5}` 属性 2），不建立蓝牙连接、不发 HFP 命令。
- 通过 InstanceId 提取 MAC，无地址的音频 Endpoint 用相同 ContainerId 归并；每个 MAC 只输出一条，`primary_node_id` 为蓝牙主节点，`source_node_id` 为实际提供数据的 HFP AG 节点。
- 只把当前 `fConnected=True` 且为音频类别的设备在本次运行首次挂载。断开后清空当前电池值；HFP 属性缺失时保持在线、显示“已连接（无电量协议）”。HFP 不提供充电状态。
- 参考：[Microsoft Bluetooth Accessory Guidelines](https://learn.microsoft.com/en-us/windows-hardware/design/accessory-guidelines/bluetooth-accessory-guidelines/microsoft_bluetooth_accessory_guidelines_version_1.0.pdf)。

## BLE（可选）

默认包不安装 `bleak`。安装 `requirements-ble.txt` 并设置 `BATTERY_HUB_BLE=1` 后，对广播带 Battery Service `0x180F` 的设备短暂连接并读取 `0x2A19`；同一 MAC 同时有 HFP 时只保留一条，BLE 置信度更高。当前是主动读取，不是常驻通知订阅。

## 调度与去重

- **LogicalKey 用于列表与持久化**：蓝牙为 `bluetooth:<归一化 MAC>`；2.4G 优先使用有效设备序列号 `hid24g:sn:<VID>:<PID>:<serial>`，没有有效序列号时退化到 `hid24g:<VID>:<PID>:<DeviceRole>`（DeviceRole 为 mouse / keyboard / gamepad / other）。占位序列号（全 0、`N/A`、重复字符等）会被判为无效。
- **SessionKey 只作当前会话句柄键**：2.4G 的完整 USB 实例路径仍用于区分物理接收器、追踪当前句柄和插拔，但不再进入 DeviceKey / 持久化主键；同一接收器只保留一个 SessionKey。
- **换口接管**：同一 LogicalKey 的新会话在线时，旧离线记录会被原地接管并删除；同一 LogicalKey 只有**同时在线**的多个会话才允许各占一张卡片。没有在线设备时最多保留一条最近的离线历史。
- **迁移即重试**：LogicalKey 从序列号键退化为 VID/PID/角色键、角色/Profile 变更或物理会话迁移后，若已有历史记录或外部 Profile 仍有效，立即重新触发一次 `TryReadBattery()`；旧的 `NoProfile` 缓存不能直接沿用。
- **历史清理**：离线记录默认保留 24 小时 TTL 后自动清理；右键离线设备 →「移除离线记录」可手动删除。基础设备 ID 由 LogicalKey 推导，固定显示与提醒状态不随 USB 换口变化；只有并发在线副本才附加 Session 后缀。
- **启动从零构建**：设备列表只来自本次 HID 发现，不读取任何持久化设备行。首轮发现后会清理 `state.json` 中已不在当前列表的旧设备键，因此旧版本拆卡遗留的历史键不会继续出现在提醒缓存里。
- 接入或重新插入后延迟 2 秒首读；已匹配的 HID / HFP / BLE 设备按右键「电量刷新间隔」查询，默认 45 秒；应用每 2 秒检查一次拓扑签名，插拔 / 连接变化立即刷新（不额外询问电量）。
- 未匹配 Profile 的设备不做无意义的轮询；手动刷新会重新加载 `profiles/`，因此补上规则后无需重启 Hub。
- 右键「电量刷新间隔」可选 30 秒 / 45 秒 / 60 秒 / 5 分钟 / 15 分钟 / 30 分钟 / 1 小时。该间隔就是向 HID / HFP / BLE 设备询问电量的周期，低电量或离线状态不会把它缩短回 30 秒；旧配置字段 `poll_minutes` 不再按分钟解释，升级后使用 45 秒默认值。

## 统一数据模型

```python
UnifiedDeviceBattery(
    device_key, display_name, transport, battery_percent, confidence,
    connection_state, status_reason, last_updated_utc, source_node_id,
    device_kind, charging, note, primary_node_id, adapter_id
)
```

- `transport`：`BluetoothHfp / BluetoothBle / BluetoothHid / Dongle24G / UsbWired`，展示为蓝牙 HFP / 蓝牙 BLE / 蓝牙 HID / 2.4G 接收器 / USB 有线。
- `confidence`：HID Profile / BLE 主动读取为 High，HFP 缓存为 Medium，无当前读数为 Low。
- `connection_state`：`Connected / Disconnected`；`is_connected` 是它的只读属性。
- `status_reason`：`Ok / NoProfile / Unsupported / Disconnected`。
- `last_updated_utc`：最近一次成功读到电量的时间，断开后保留；`source_node_id`：HFP PnP InstanceId、BLE 特征来源或完整 HID DevicePath。
- Hub 层用 `DeviceObservation.status_reason` 保留降级原因，菜单和 Tooltip 据此显示「已连接（无电量协议）」。

## 安装与使用

从 [Releases](https://github.com/shanchagu/OVO/releases/download/v1.16.0/BatteryTrayHub-v2.0.7-win64.zip) 下载 `BatteryTrayHub-v2.0.7-win64.zip`，解压后运行 `BatteryTrayHub.exe`。

运行时数据默认写在程序旁的 `data/`（不可写时退到 `%LOCALAPPDATA%\BatteryTrayHubData`）。**从 v1.x 升级到 v2.0.0：** 之前内置的双飞燕 / Compx / 飞智等 2.4G 适配已从核心移除；需要继续读取这些设备时，请按上面的契约把自己的规则放进 `profiles/`，或使用外部桥接。未提供规则时设备仍然显示，但电量为未知。

## 仓库位置

```text
devices/tray-hub/
├── battery_tray_hub.py
├── build.ps1
├── requirements.txt
├── requirements-ble.txt
├── profiles/README.md          # 外部 Profile 契约与最小模板（运行时放 *.json）
├── bridges/README.md           # 外部桥接 Provider 契约
├── tray_hub/
│   ├── models.py               # Device / DeviceObservation / 状态判定
│   ├── scheduler.py
│   ├── hub.py
│   ├── state.py
│   ├── menu.py
│   ├── icons.py
│   ├── app.py
│   └── battery/
│       ├── models.py           # UnifiedDeviceBattery / ConnectionState / StatusReason
│       ├── aggregator.py       # 同键归并、冲突裁决、异常隔离
│       ├── provider.py         # 对旧 Hub 的 Provider 适配
│       ├── profiles.py         # 外部 JSON Profile 加载 / 校验 / 隔离
│       ├── bridge.py           # 可选外部桥接 Provider 加载
│       ├── bluetooth_hfp.py    # HFP 自动发现与缓存读取
│       ├── hid_24g.py          # 通用 HID 发现/分组/读写引擎
│       ├── ble.py              # 可选 GATT 0x180F / 0x2A19 通道
│       └── windows_pnp.py      # SetupAPI/ConfigManager 只读拓扑
├── providers/
│   ├── base.py
│   ├── headset.py              # 旧版 HFP 采集器，保留作对照
│   └── __init__.py             # 默认只注册 unified 门面
├── tests/
├── tools/make_assets.py、probe_bluetooth_battery.py、probe_unified_battery.py、probe_pnp_topology.py
├── assets/app_icon.ico
└── docs/tray-icons-preview.png、tray-font-compare.png
```

## 开发与构建

```powershell
cd devices/tray-hub
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe battery_tray_hub.py --selftest
powershell -ExecutionPolicy Bypass -File build.ps1
```

`build.ps1` 会把图标和预览重新生成到 `assets/`、`docs/`，产物在 `dist/BatteryTrayHub/BatteryTrayHub.exe`。发布目录额外包含 `profiles/README.md` 与 `bridges/README.md`。`dist/ build/ .venv/ data/ selftest_tmp/ __pycache__/` 都被 `.gitignore` 排除。

## 已知边界

- 未匹配规则 / 读取失败的 2.4G 设备显示「已连接（无电量协议）」，不会显示百分比；用户需要自己补外部 Profile 或桥接。
- 通用 HID 引擎只解析明文 Input / Feature Report 的字节与掩码，不处理加密包、动态挑战响应、需要专有驱动或厂商 SDK 的数据。
- Profile 变更需要手动刷新触发重新加载；不会后台监视规则文件。解析失败会隔离并写日志。
- 排查 2.4G 电量时可按 `[24G-Battery]` 过滤日志：`NoProfile` 表示没有匹配规则，`AccessDenied` 表示 HID 句柄被拒绝访问，`ParseError` 表示规则已匹配但报告未通过签名/范围/超时校验，`Matched` 表示已读到合法百分比。
- 无 Profile 的候选 HID 设备不做电量轮询，但每 2 秒拓扑检查仍会发现插拔；有 Profile 的设备按用户设置的「电量刷新间隔」轮询。
- HFP 缓存没有写入时间，连接中属性长期保持同一值时无法区分真实稳定电量与停止更新的缓存；HFP 节点消失、属性缺失和断开能够立即识别。
- BLE 默认关闭，主动读取不是常驻通知；只处理广播里明确带 Battery Service UUID 的设备。
- 旧的独立 `MouseBatteryTray` / `KeyboardBatteryTray` 源码已从当前仓库移除；历史安装包仍保留在旧 Releases，仅作回滚。

## 许可

MIT，见仓库根目录 [LICENSE](../../LICENSE)。
