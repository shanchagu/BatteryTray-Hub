# 设备支持矩阵

| 工具 | 版本 | 设备 / 接收器 | 电量协议通道 | 充电状态 | 休眠 / 无响应 | 备注 |
| --- | --- | --- | --- | --- | --- | --- |
| 统一托盘 BatteryTray Hub | v1.5.1 | 统一自动发现：经典蓝牙 HFP、2.4G HID（双飞燕 / Compx）、飞智 Xbox 模式手柄、可选 BLE GATT | HFP 读 Windows 电量缓存 `DEVPKEY_Bluetooth_Battery`；2.4G 鼠标走 `FF02:0001` / `FF01:0001`，键盘走 `FF02:0002` 报告 `0x13` 命令 `0x4A`；飞智 XInput 手柄经空间站只读管道 `fcs.sock`；BLE 需可选 `bleak`，读 `0x180F` / `0x2A19` | 鼠标有；键盘未知；蓝牙 / BLE / 飞智服务未知或按连接方式推断 | 统一层接入延迟 2 秒首读，每 30–60 秒兜底；拔掉接收器 / 断开蓝牙即离线并清空当前值；HFP 节点缺失、HID `ERROR_ACCESS_DENIED`、飞智空间站缺失时显示在线、电量未知 `--`，不复用旧值 | 一个托盘、默认最低电量优先；原生 `SM_CXSMICON` 像素直接绘制，极简大数字 + 底部状态条（数字与条之间 2 px），设备色/告警色/充电色由状态条表达；Tooltip 全设备明细；可选慢速轮播（15 秒 / 30 秒 / 60 秒 / 5 分钟，默认 30 秒）、暂停 / 固定；低电 ≤15% 抢占且最多停留 60 秒，固定显示不被抢占；HFP / BLE 按 MAC 归并，2.4G 按 PnP 容器 / USB 实例路径隔离多接收器 |
| 旧版独立鼠标托盘 MouseBatteryTray（已并入 Hub） | v1.3.0 | `1956:3031` 2.4G 接收器 | `FF02:0001` 写 + `FF01:0001` 读；回包 `06 56 <percent> <charging>` | 有（独立 charging 字节） | 保留上次读数，最多每 10 分钟重试 | 另支持 `1956:3065` USB 有线节点，插线时优先；同主机另一只 `09DA:72FB` 不读取 |
| 旧版独立键盘托盘 KeyboardBatteryTray（已并入 Hub） | v1.0.0 | Compx `3554:FA09` 2.4G 键盘接收器 | `FF02:0002`，报告 `0x13`，命令 `0x4A`（只读 BY 通道） | 未知（无已证实充电位） | 显示灰色 `--` 并保留上次读数，每 2 分钟重试 | 凌豹 / 狼蛛 AULA 同源固件；**不使用**不可靠的 Feature 06 字段；同接收器被多品牌共用，其他品牌键盘请先按自身协议核对 |

## 说明

- **鼠标**：`1956:3031`（2.4G 接收器）与 `1956:3065`（USB 有线）使用同一套 0x80 / 0xFF 只读状态与型号查询；详情见 [mouse-tray/README.md](../devices/mouse-tray/README.md)。
- **键盘**：`3554:FA09` 的 BY 电量查询为 20 字节报告（含 Report ID `0x13`），查询帧 `13 4A 01 … 5E`，电量在回复 `byte[5]`（1–100，0 视为休眠/不可达）。该接收器的 Feature Report `0x06` 备用字段经社区耗电对照确认不随电量变化，已在本工具中排除。详情见 [keyboard-tray/README.md](../devices/keyboard-tray/README.md)。
- **Hub**：v1.5.0 起不再把三套型号 Provider 简单并排，而是由 `BatteryAggregator` 先按物理设备归并与通道仲裁，再交给现有调度 / 菜单 / 图标层；旧 `MouseProvider` / `KeyboardProvider` / `HeadsetProvider` 仍保留作协议对照。结构和新增协议步骤见 [tray-hub/README.md](../devices/tray-hub/README.md)。
- **经典蓝牙耳机**：Sony WH-CH520 实测，Windows 蓝牙界面显示 70% 时，Hub 从 `Hands-Free AG` 节点的 `DEVPKEY_Bluetooth_Battery` 读到同一个 70%。按归一化 MAC 合并蓝牙主节点、音频 Endpoint 和 HFP 节点，用 `BluetoothFindFirstDevice` 的 `fConnected` 判断连接；未连接的 SRS-XB100 残留 40% 不会被当作当前读数。连接但 HFP 不可用时显示在线 `--`。HFP 不提供充电状态。
- **2.4G 接收器**：同一个接收器的多个 HID 集合按 PnP ContainerId / 复合 USB 实例路径分组，键包含 VID、PID 与实例路径；同型号两个接收器不会串台。句柄每次查询即关，`ERROR_ACCESS_DENIED` 降级在线未知电量。未知厂商仍需新增只读协议处理器。
- **飞智 Xbox 模式手柄**：Direwolf 4 的 2.4G 接收器呈现为 `045E:028E` Xbox 360 手柄，HID 没有电量输出通道。Hub 按 `Flydigi` / `Direwolf` 产品串或 `FLYDIGI_*` 实例识别并显示为在线手柄；安装并运行飞智空间站后台服务后，从只读管道 `\\.\pipe\fcs.sock` 的 `GetConnectedDevices` 取 0–5 档（20% 步进，0 档视为未知）。未安装服务时电量显示 `--`，不会误报。
- **BLE（可选）**：默认包不安装 `bleak`。设置 `BATTERY_HUB_BLE=1` 并安装 `requirements-ble.txt` 后，对广播 `0x180F` 的设备主动读 `0x2A19`；与同一 MAC 的 HFP 只保留一条，BLE 优先级更高。不是常驻通知订阅。
- 旧版独立工具的功能已并入 Hub，两个旧目录保留用于回滚、单独运行或协议对照；新安装从 [Releases](https://github.com/shanchagu/OVO/releases) 下载统一托盘即可。
- 三个工具都不会在设备休眠时主动唤醒设备，只按各自的重试节奏发送只读查询。
