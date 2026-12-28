# BatteryTray-Hub — 外设电量托盘

在 Windows 任务栏托盘显示外设电量。当前唯一产品是 **BatteryTray Hub v2.0.7**：经典蓝牙 HFP 与可选 BLE 由内置通道管理；2.4G HID 只提供通用发现 / 读写引擎，私有电量协议全部通过外部 Profile 或外部桥接 Provider 扩展。

> **2.4G 私有协议边界：** 2.4G 鼠标、键盘和手柄使用厂商私有电量协议，没有统一标准。本仓库**不内置任何厂商 2.4G 电量协议解析，也不附带厂商 Profile**；只提供 HID 发现 / 读写通道与外部 Profile 扩展点。没有匹配规则的设备默认显示**「已连接（无电量协议）」**，这是刻意降级，不是 Bug。

## Hub 能力

- **经典蓝牙 HFP**：读取 Windows 的 Hands-Free AG 电量缓存，按 MAC 合并多个 PnP 节点；实测 Sony WH-CH520 为 70%。
- **可选 BLE GATT**：默认不启用；安装可选依赖后读取广播 `0x180F` 设备的 `0x2A19`。
- **通用 2.4G HID 引擎**：PnP 分组、Feature / Input Report、Feature / Output 查询、Report ID、签名、offset/mask/scale、合法区间、延迟首读、热插拔与短生命周期句柄。
- **LogicalKey 稳定身份**：2.4G 优先序列号，否则 VID+PID+DeviceRole；USB 实例路径只作 SessionKey。换口时新在线会话接管并删除同 LogicalKey 的离线旧记录，仅允许多个同时在线会话并存；离线历史 24 小时 TTL，或从右键离线菜单手动移除。
- **父级去重与主列表准入**：同一 ContainerId 或父 USB 复合节点的所有 HID Collection 合并为一条；未识别且无 Profile 的 HID 默认隐藏，可在菜单打开「显示未识别设备」。菜单「已识别 / 已接入」直接按最终渲染列表统计。
- **外部 Profile**：`profiles/*.json` 在启动和手动刷新时加载；单文件 / 单规则解析失败只隔离该项。
- **降级状态**：未匹配规则为 `ConnectionState=Connected, BatteryPercent=null, StatusReason=NoProfile`；规则匹配但读取失败 / 越界为 `Unsupported`；UI 都显示「已连接（无电量协议）」。
- **外部桥接 Provider**：`bridges/` 下的用户模块与内置通道并列注册，可对接本地厂商服务或已有工具；核心不导入厂商库。

## 2.4G Profile 最小模板

规则放在程序旁 `profiles/`（或 `BATTERY_HUB_PROFILES`）。完整字段、可选 `signature` / `query` / `reportLength` 见 [Profile 契约](devices/tray-hub/profiles/README.md)。下面全是占位值：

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

`offset` 从 0 开始，`round((report[offset] & mask) * scale)` 必须落在 `min..max`（且为 0–100）。只有明文 Input / Feature Report 的字节提取；加密包、动态校验或厂商服务需要使用 [外部桥接 Provider](devices/tray-hub/bridges/README.md)。

## 仓库结构

```text
.
├── README.md
├── LICENSE
├── docs/
│   └── device-support.md
└── devices/
    └── tray-hub/
        ├── tray_hub/             # 托盘、Hub、统一电量模型、HFP / BLE / 通用 HID 引擎
        ├── profiles/README.md    # 外部 Profile 契约与模板
        ├── bridges/README.md     # 外部桥接 Provider 契约
        ├── providers/            # Hub Provider 适配
        ├── tests/
        └── tools/
```

旧的独立鼠标 / 键盘托盘源码已从当前仓库移除，避免继续在仓库内维护私有 2.4G 协议；历史安装包仍保留在旧 Releases 中，仅作回滚，不再推荐使用。

## 安装

1. 打开 [Releases](https://github.com/shanchagu/OVO/releases)，下载 [`BatteryTrayHub-v2.0.7-win64.zip`](https://github.com/shanchagu/OVO/releases/download/v1.16.0/BatteryTrayHub-v2.0.7-win64.zip)。
2. 解压到普通文件夹。
3. 运行 `BatteryTrayHub.exe`；开机自启默认关闭，可在托盘右键菜单开启。

从 v1.x 升级：之前内置的双飞燕 / Compx / 飞智等 2.4G 适配已移除。需要继续读取时，请向 `profiles/` 放入自己的规则，或使用 `bridges/`；没有规则的设备会显示为“已连接（无电量协议）”。

设备边界和降级矩阵见 [docs/device-support.md](docs/device-support.md)，详细协议和扩展说明见 [BatteryTray Hub README](devices/tray-hub/README.md)。

## 开发与自检

```powershell
cd devices/tray-hub
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe battery_tray_hub.py --selftest
powershell -ExecutionPolicy Bypass -File build.ps1
```

## 隐私与发布

- 源码进 Git；二进制不入库，只放 Releases。
- 发布包在中性路径的独立 venv 中构建，并扫描字符串 / UTF-16 / 字节码 `co_filename`。
- Hub 只发送只读电量查询，不写外设设置、灯光或固件。

## 许可

MIT，见 [LICENSE](LICENSE)。
